"""Single source of truth for what ``telegramSend`` can send.

Both entry points — the workflow node (``telegram_send.py``) and the direct
WebSocket command (``_handlers.py:handle_telegram_send``) — route through
``perform_send`` here. They used to carry two independent copies of the
message-type dispatch, which had already drifted: the WebSocket copy never
forwarded ``silent`` or ``reply_to_message_id`` (neither name appeared in that
file), so a caller could ask for a silent threaded reply over the socket and
get a loud top-level message instead. Its per-type checks were otherwise
equivalent to the node's; validating through ``TelegramSendParams`` now keeps
the two from diverging again as message types are added.

Dispatch is a table keyed by message type, so adding a type is one entry plus
one ``Literal`` member rather than a new branch in two files.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, Optional, Union

from services.plugin import NodeUserError

from .telegram_send import TelegramSendParams

# Outgoing media values that are handed to the Bot API verbatim: HTTP(S)
# URLs (the API fetches them) and Telegram file_ids — which never contain a
# path separator or a dot, so a string with either is a filesystem path, not
# a file_id. Deep links (`tg://`) are deliberately NOT accepted: the Bot API
# cannot use them as media, so they surface as the clear workspace error
# instead of travelling to a guaranteed Bad Request.
_PASSTHROUGH_PREFIXES = ("http://", "https://")

# Containers the Bot API accepts for ``sendVoice``: .ogg encoded with Opus,
# .mp3 or .m4a. Anything else uploads but renders as an unplayable bubble,
# which is worse than a clear error.
_VOICE_CONTAINERS = (".ogg", ".oga", ".opus", ".mp3", ".m4a")


def _resolve_outgoing_media(value: Union[str, Dict[str, Any]], *, ctx: Any) -> Any:
    """Turn ``media_url`` into something the Bot API can send.

    URL / file_id strings pass through untouched. A filesystem path — an
    upstream textToSpeech output lands here — resolves to a contained
    workspace :class:`Path` so PTB uploads the bytes instead of asking the
    Bot API to fetch a URL it cannot reach. Resolution needs the node
    context, so a workspace file over the direct socket path is a clear
    user error rather than a cryptic Bad Request.
    """
    if not value:
        return ""
    if isinstance(value, str):
        low = value.lower()
        if low.startswith(_PASSTHROUGH_PREFIXES):
            return value
        if "/" not in value and "\\" not in value and "." not in value:
            # Bare token: a Telegram file_id (their base64url alphabet has no
            # slash and no dot, so any separator or extension means a path).
            return value
    if ctx is None:
        raise NodeUserError(
            "Sending a workspace file needs the workflow node. A direct "
            "socket send accepts a URL or a Telegram file_id."
        )
    from services.media import resolve_media

    return resolve_media(str(value), ctx=ctx)


def _check_voice_container(media: Any) -> None:
    """Refuse local voice files whose container Telegram cannot play."""
    if isinstance(media, Path) and media.suffix.lower() not in _VOICE_CONTAINERS:
        raise NodeUserError(
            f"Voice messages must be .ogg/Opus, .mp3 or .m4a — '{media.name}' "
            "is not. Render the TTS clip as mp3 (or ogg) before sending."
        )


async def resolve_chat_id(service: Any, params: TelegramSendParams) -> str | int:
    """Resolve the destination chat, restoring a stored owner if needed.

    ``recipient_type="self"`` targets the bot owner, who is normally captured
    on the first private message. After a process restart the in-memory value
    is gone but the credential row survives, so fall back to it before giving
    up.
    """
    from core.logging import get_logger

    log = get_logger(__name__)

    if params.recipient_type != "self":
        if not params.chat_id:
            raise NodeUserError("chat_id is required")
        return params.chat_id

    chat_id = service.owner_chat_id
    if chat_id:
        return chat_id

    try:
        from services.plugin.deps import get_auth_service

        saved = await get_auth_service().get_api_key("telegram_owner_chat_id")
        if saved:
            owner_id = int(saved)
            await service.set_owner(owner_id)
            log.info(f"[Telegram] Owner restored from credentials: {owner_id}")
            return owner_id
    except Exception as exc:  # noqa: BLE001
        log.warning(f"[Telegram] Failed to restore owner: {exc}")

    raise NodeUserError(
        "Bot owner not detected. Send any private message to your bot "
        "on Telegram to auto-detect, or set TELEGRAM_OWNER_CHAT_ID in .env",
    )


async def _send_text(service: Any, params: TelegramSendParams, common: Dict[str, Any], ctx: Any = None) -> Dict[str, Any]:
    if not params.text:
        raise NodeUserError("text is required for text message")
    return await service.send_message(
        text=params.text,
        parse_mode=params.parse_mode or None,
        **common,
    )


async def _send_photo(service: Any, params: TelegramSendParams, common: Dict[str, Any], ctx: Any = None) -> Dict[str, Any]:
    if not params.media_url:
        raise NodeUserError("media_url is required for photo message")
    return await service.send_photo(
        photo=_resolve_outgoing_media(params.media_url, ctx=ctx),
        caption=params.caption or None,
        parse_mode=params.parse_mode or None,
        **common,
    )


async def _send_document(service: Any, params: TelegramSendParams, common: Dict[str, Any], ctx: Any = None) -> Dict[str, Any]:
    if not params.media_url:
        raise NodeUserError("media_url is required for document message")
    return await service.send_document(
        document=_resolve_outgoing_media(params.media_url, ctx=ctx),
        caption=params.caption or None,
        parse_mode=params.parse_mode or None,
        **common,
    )


async def _send_voice(service: Any, params: TelegramSendParams, common: Dict[str, Any], ctx: Any = None) -> Dict[str, Any]:
    if not params.media_url:
        raise NodeUserError("media_url is required for voice message")
    voice = _resolve_outgoing_media(params.media_url, ctx=ctx)
    _check_voice_container(voice)
    return await service.send_voice(
        voice=voice,
        caption=params.caption or None,
        parse_mode=params.parse_mode or None,
        duration=params.duration,
        **common,
    )


async def _send_audio(service: Any, params: TelegramSendParams, common: Dict[str, Any], ctx: Any = None) -> Dict[str, Any]:
    if not params.media_url:
        raise NodeUserError("media_url is required for audio message")
    return await service.send_audio(
        audio=_resolve_outgoing_media(params.media_url, ctx=ctx),
        caption=params.caption or None,
        parse_mode=params.parse_mode or None,
        duration=params.duration,
        **common,
    )


async def _send_location(service: Any, params: TelegramSendParams, common: Dict[str, Any], ctx: Any = None) -> Dict[str, Any]:
    if params.latitude is None or params.longitude is None:
        raise NodeUserError("latitude and longitude are required for location message")
    return await service.send_location(
        latitude=float(params.latitude),
        longitude=float(params.longitude),
        **common,
    )


async def _send_contact(service: Any, params: TelegramSendParams, common: Dict[str, Any], ctx: Any = None) -> Dict[str, Any]:
    if not params.phone_number or not params.first_name:
        raise NodeUserError("phone_number and first_name are required for contact message")
    return await service.send_contact(
        phone_number=params.phone_number,
        first_name=params.first_name,
        last_name=params.last_name or None,
        **common,
    )


_DISPATCH: Dict[str, Callable[..., Awaitable[Dict[str, Any]]]] = {
    "text": _send_text,
    "photo": _send_photo,
    "document": _send_document,
    "voice": _send_voice,
    "audio": _send_audio,
    "location": _send_location,
    "contact": _send_contact,
}


async def perform_send(
    service: Any,
    chat_id: str | int,
    params: TelegramSendParams,
    ctx: Any = None,
) -> Dict[str, Any]:
    """Validate the type-specific params and dispatch to the service.

    ``ctx`` is the workflow node context; it is what lets a local workspace
    file (an upstream textToSpeech output, say) resolve into an upload. The
    direct socket path passes nothing, so its media must be a URL or a
    file_id.

    Returns the raw service result; callers shape their own envelope.
    """
    handler = _DISPATCH.get(params.message_type)
    if handler is None:
        raise NodeUserError(f"Unsupported message type: {params.message_type}")

    reply_to: Optional[int] = (
        int(params.reply_to_message_id) if params.reply_to_message_id else None
    )
    common = dict(
        chat_id=chat_id,
        disable_notification=params.silent,
        reply_to_message_id=reply_to,
    )
    return await handler(service, params, common, ctx)


__all__ = ["perform_send", "resolve_chat_id"]
