"""Shared helpers for Microsoft Graph plugins.

Every Microsoft plugin follows the same pattern:

    ensure a fresh access token -> ctx.connection("microsoft").<verb>(url)
    -> response.json() -> track usage -> return Output

``graph_request`` captures the token-freshness + base-URL + error
handling so each ``@Operation`` shrinks to the Graph-specific call +
argument shaping. Graph is plain bearer REST, so — unlike Google — no
SDK object is built; the :class:`Connection` facade injects the token
and retries once on 401/403.
"""

from __future__ import annotations

from typing import Any, Dict, Optional
from urllib.parse import quote

import httpx

from core.logging import get_logger
from core.namespace_context import get_active_namespace
from services.plugin import NodeUserError
from services.pricing import get_pricing_service

from ._auth_helper import ensure_fresh_microsoft_token, force_refresh_microsoft_token

logger = get_logger(__name__)

GRAPH_BASE_URL = "https://graph.microsoft.com/v1.0"


class MicrosoftGraphTransientError(Exception):
    """A transient Graph failure (401-after-refresh, 429, 5xx).

    Deliberately NOT a ``NodeUserError``: Temporal's activity retry policy
    filters non-retryable errors by type name
    (``NON_RETRYABLE_ERROR_TYPES``), so keeping this a plain ``Exception``
    preserves the retries a rate limit or brief outage needs. Configuration
    and permission problems keep raising ``NodeUserError`` (fatal,
    user-correctable). See PR #82 review comment R10 / decision D-2.
    """


def mailbox_base(mailbox: Optional[str] = None) -> str:
    """Return the Graph path prefix for the target mailbox.

    Empty / None -> ``/me`` (the signed-in user's own mailbox, unchanged
    behaviour). A shared/other mailbox address -> ``/users/{address}``.

    Accessing another mailbox over the delegated flow requires the caller
    to have been granted Full Access (and Send As, to send) on it, plus the
    ``.Shared`` OAuth scopes (Mail.ReadWrite.Shared / Mail.Send.Shared /
    Calendars.ReadWrite.Shared) — see microsoft_apis.json.
    """
    addr = (mailbox or "").strip()
    if not addr:
        return "/me"
    # Guard against a path-breaking value; the address becomes a URL segment.
    if "/" in addr or " " in addr:
        raise NodeUserError(f"Invalid mailbox address: {addr!r}")
    return f"/users/{addr}"


async def graph_request(
    ctx,
    method: str,
    path: str,
    *,
    params: Optional[Dict[str, Any]] = None,
    json: Optional[Any] = None,
) -> Optional[Dict[str, Any]]:
    """Issue an authed Microsoft Graph request.

    Args:
        ctx: NodeContext (provides the Connection factory + user_id).
        method: HTTP verb.
        path: Graph path beginning with ``/`` (appended to ``GRAPH_BASE_URL``),
            or an absolute URL (used verbatim, e.g. an ``@odata.nextLink``).
        params: Query string params.
        json: JSON request body.

    Returns:
        Parsed JSON dict, or ``None`` for empty-body responses (e.g. 202
        from sendMail, 204 from delete).

    Raises:
        NodeUserError: on a non-2xx Graph response, carrying Graph's own
            error message so the user/LLM can correct the input.
    """
    # Guarantee the STORED access token is fresh before the Connection
    # facade resolves + injects it (get_oauth_tokens does not refresh).
    await ensure_fresh_microsoft_token(getattr(ctx, "user_id", "owner"))

    url = path if path.startswith("http") else f"{GRAPH_BASE_URL}{path}"

    async with ctx.connection("microsoft") as conn:
        response = await conn.request(method, url, params=params, json=json)

    if response.status_code == 401:
        # The pre-call refresh ran against the in-process expiry cache, which
        # a deploy restart empties — the stored token may be dead exactly
        # then. Force one real refresh (raise an actionable error naming the
        # reason if it cannot) and retry once with the rotated token. 403 is
        # deliberately NOT retried: it means the token was accepted and the
        # action denied — a permission problem, not a token problem.
        user_id = getattr(ctx, "user_id", "owner")
        await force_refresh_microsoft_token(user_id)
        async with ctx.connection("microsoft") as conn:
            response = await conn.request(method, url, params=params, json=json)

    if response.status_code >= 400:
        raise NodeUserError(_format_graph_error(response))

    if response.status_code == 204 or not response.content:
        return None
    try:
        return response.json()
    except (ValueError, httpx.DecodingError):
        return None


async def graph_get_raw(
    path: str,
    *,
    params: Optional[Dict[str, Any]] = None,
    user_id: str = "owner",
) -> Dict[str, Any]:
    """Authed Graph GET for contexts without a NodeContext / Connection.

    The polling-trigger hooks (``fetch_ids`` / ``fetch_detail``) run inside
    the deployment loop and the Temporal poll activity — neither has a
    ``ctx`` to source the :class:`Connection` factory from. This helper
    resolves a fresh token via :func:`ensure_fresh_microsoft_token` and
    issues a plain httpx GET with the bearer header.

    Raises:
        NodeUserError: on a non-2xx Graph response.
    """
    response = await _graph_get_response(path, params=params, user_id=user_id)
    if response.status_code >= 400:
        raise NodeUserError(_format_graph_error(response))
    if not response.content:
        return {}
    try:
        return response.json()
    except (ValueError, httpx.DecodingError):
        return {}


async def _graph_get_response(
    path: str,
    *,
    params: Optional[Dict[str, Any]] = None,
    user_id: str = "owner",
) -> httpx.Response:
    """Authed Graph GET returning the raw ``httpx.Response``.

    Shared by :func:`graph_get_raw` (which turns non-2xx into
    ``NodeUserError``) and the folder probe (which must treat a 404 as
    "not a folder id" instead of raising). Carries the deploy-restart
    401 story: one forced token refresh + retry.
    """
    token = await ensure_fresh_microsoft_token(user_id)
    url = path if path.startswith("http") else f"{GRAPH_BASE_URL}{path}"
    async with httpx.AsyncClient(timeout=30.0) as client:
        response = await client.get(url, params=params, headers={"Authorization": f"Bearer {token}"})
    if response.status_code == 401:
        # Same deploy-restart story as graph_request: the stored token may be
        # dead on the first poll after a restart; force one refresh + retry.
        token = await force_refresh_microsoft_token(user_id)
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.get(url, params=params, headers={"Authorization": f"Bearer {token}"})
    return response


async def mark_message_read_raw(message_id: str, *, mailbox: Optional[str] = None, user_id: str = "owner") -> None:
    """PATCH a message's ``isRead`` flag to true (ctx-free; best-effort caller).

    ``mailbox`` targets a shared/other mailbox (``/users/{addr}``); empty = ``/me``.
    """
    token = await ensure_fresh_microsoft_token(user_id)
    url = f"{GRAPH_BASE_URL}{mailbox_base(mailbox)}/messages/{message_id}"
    async with httpx.AsyncClient(timeout=30.0) as client:
        await client.patch(url, json={"isRead": True}, headers={"Authorization": f"Bearer {token}"})


def _format_graph_error(response: httpx.Response) -> str:
    """Extract Microsoft Graph's structured error message for a user-facing warning."""
    try:
        body = response.json()
    except (ValueError, httpx.DecodingError):
        body = None
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict):
            code = err.get("code", "")
            message = err.get("message", "")
            detail = f"{code}: {message}".strip(": ") if (code or message) else ""
            if detail:
                return f"Microsoft Graph error ({response.status_code}): {detail}"
    return f"Microsoft Graph request failed with HTTP {response.status_code}"


# Well-known folder names Graph accepts directly in the mailFolders/{id} path
# segment — the full documented set of 17 (R1: the first cut listed only seven
# and the missing ten regressed to the scan path). Anything else must be
# resolved to a real folder id first.
_WELL_KNOWN_FOLDERS = {
    "inbox",
    "archive",
    "drafts",
    "sentitems",
    "deleteditems",
    "junkemail",
    "outbox",
    "clutter",
    "conflicts",
    "conversationhistory",
    "localfailures",
    "msgfolderroot",
    "recoverableitemsdeletions",
    "scheduled",
    "searchfolders",
    "serverfailures",
    "syncissues",
}

# Safety cap on @odata.nextLink pages followed by the displayName listing
# (R3): 50 pages x 100 folders = 5,000 top-level folders, far beyond any real
# mailbox, while a corrupted (self-referential) nextLink can never hang the
# trigger. Subfolders (childFolders) are out of scope by design.
_MAX_LISTING_PAGES = 50


async def _probe_mail_folder(base: str, folder: str, *, user_id: str) -> bool:
    """Return True when ``folder`` is a live Graph folder id under ``base``.

    D-1(b): a non-well-known ``folder`` value is probed as a raw folder id
    first (``GET mailFolders/{folder}``); only a 404 means "not an id" and
    falls through to the displayName listing. 401/429/5xx raise
    :class:`MicrosoftGraphTransientError` (retryable); other non-2xx
    responses (400/403) raise ``NodeUserError`` (configuration).
    """
    response = await _graph_get_response(f"{base}/mailFolders/{quote(folder, safe='')}", user_id=user_id)
    if response.status_code == 200:
        return True
    if response.status_code == 404:
        return False
    if response.status_code in (401, 408, 429) or response.status_code >= 500:
        raise MicrosoftGraphTransientError(_format_graph_error(response))
    raise NodeUserError(_format_graph_error(response))


async def resolve_mail_folder(
    mailbox: Optional[str],
    folder: str,
    user_id: Optional[str] = None,
) -> str:
    """Resolve a mail folder reference to its Graph folder ID (ctx-free helper).

    ``user_id`` defaults to the active namespace (R2, Daniel's PR #82
    review): ``"owner"`` is a principal, never a namespace — a forgotten
    argument must not silently read another tenant's credential store.

    ``folder`` may be:
    - a well-known name (all 17 documented names, inbox/archive/...) ->
      returned verbatim, without any Graph call;
    - an explicit Graph folder id -> probed via ``GET mailFolders/{id}`` and
      returned verbatim;
    - a human folder display name (e.g. ``Migración``) -> when the probe
      404s, resolved by listing the mailbox's top-level mail folders and
      matching ``displayName`` case-insensitively. The listing requests
      ``$top=100, $select=id,displayName`` and follows ``@odata.nextLink``
      up to ``_MAX_LISTING_PAGES`` pages. Nested folders (``childFolders``)
      are out of scope by design.

    Resolution is idempotent: the id this function returns re-resolves to
    itself (``setup_service`` writes it back into params, and a second pass
    over that dict hits the probe, not the listing).

    Raises:
        NodeUserError: when the folder cannot be found or the value is not a
            usable single-segment folder reference.
    """
    name = (folder or "").strip()
    if not name:
        return "inbox"
    # R2: "owner" is a principal (auth), never a namespace — default to the
    # active namespace so a forgotten argument can't cross tenants.
    user_id = user_id or get_active_namespace()
    if name.lower() in _WELL_KNOWN_FOLDERS:
        return name.lower()

    # A value containing '/' can never be a single folder path segment.
    if "/" in name:
        raise NodeUserError(f"Invalid folder reference: {name!r}")

    base = mailbox_base(mailbox)

    # D-1(b): probe as a raw id first; a display name 404s and falls through.
    if await _probe_mail_folder(base, name, user_id=user_id):
        return name

    # R3: search every page of the listing, not just the first 100 folders.
    url: Optional[str] = f"{base}/mailFolders"
    params: Optional[Dict[str, Any]] = {"$top": "100", "$select": "id,displayName"}
    for _ in range(_MAX_LISTING_PAGES):
        data = await graph_get_raw(url, params=params, user_id=user_id)
        for item in (data.get("value") or []) if isinstance(data, dict) else []:
            if not isinstance(item, dict):
                continue
            display = (item.get("displayName") or "").strip().lower()
            if display == name.lower():
                # R4: a matched row without an id must not silently return the
                # display name (that value would 404 far from the cause); keep
                # scanning and raise not-found below if no row carries an id.
                item_id = (item.get("id") or "").strip()
                if item_id:
                    return item_id
        next_link = data.get("@odata.nextLink") if isinstance(data, dict) else None
        if not next_link:
            break
        # nextLink is an absolute URL that already carries its own query.
        url = next_link
        params = None
    raise NodeUserError(f"Mail folder not found: {name!r}")


def write_attachment_bytes(payload, *, ctx, filename, mime_type=None):
    """Write attachment bytes into the workspace; return ``(FileRef, abs_path)``.

    Mirrors ``services.media.workspace.write_audio``'s proven pattern
    (workspace_root -> resolve_media -> atomic_write_bytes) but returns a
    plain ``kind="file"`` :class:`FileRef` rather than an ``AudioRef`` — a PDF
    is not audio and must never claim ``kind="audio"`` (that asserts an
    ``inspect_audio`` probe that never ran). Files land under
    ``<workspace>/attachments/`` with a random-suffixed name so retries and
    repeated runs never collide or overwrite.

    The absolute path is returned alongside the ref because the downstream
    ``documentParser`` node consumes a plain path string (``file_path`` /
    ``input_dir``), not a FileRef.

    Raises:
        NodeUserError: on empty payload.
    """
    import hashlib
    import mimetypes
    from uuid import uuid4

    from nodes.filesystem._backend import atomic_write_bytes
    from services.media.refs import FileRef
    from services.media.workspace import _slugify, resolve_media, workspace_file_url, workspace_root
    from services.plugin import NodeUserError

    if not payload:
        raise NodeUserError("Refusing to write an empty attachment file.")

    root = workspace_root(ctx)
    node_id = str(getattr(ctx, "node_id", "") or "node")
    workflow_id = getattr(ctx, "workflow_id", None)

    # Preserve the real extension (documentParser globs on *.pdf); slugify the stem.
    dot = filename.rfind(".") if filename else -1
    stem = filename[:dot] if dot > 0 else (filename or "attachment")
    ext = filename[dot + 1 :].lower() if dot > 0 else ""
    safe = f"{_slugify(stem)}-{node_id[:8]}-{uuid4().hex[:6]}"
    name = f"{safe}.{ext}" if ext else safe
    rel = f"attachments/{name}"

    target = resolve_media(rel, ctx=ctx)
    target.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_bytes(target, payload, root_dir=root)

    ref = FileRef(
        kind="file",
        path=rel,
        workflow_id=workflow_id,
        filename=filename or name,
        mime_type=mime_type or mimetypes.guess_type(filename or name)[0] or "application/octet-stream",
        size_bytes=len(payload),
        sha256=hashlib.sha256(payload).hexdigest(),
        url=workspace_file_url(workflow_id, rel),
    )
    return ref, str(target)


async def track_microsoft_usage(
    node_id: str,
    action: str,
    resource_count: int,
    context: Dict[str, Any],
) -> Dict[str, float]:
    """Record a Microsoft Graph call in ``api_usage_metrics``.

    ``action`` maps through ``pricing.json``'s ``microsoft_graph``
    operation_map (send / read / search / reply / create / update /
    delete / list). Graph is free at our tier — analytics bookkeeping,
    cost is $0.
    """
    from services.plugin.deps import get_database

    pricing = get_pricing_service()
    cost_data = pricing.calculate_api_cost("microsoft_graph", action, resource_count)

    db = get_database()
    await db.save_api_usage_metric(
        {
            "session_id": context.get("session_id", "default"),
            "node_id": node_id,
            "workflow_id": context.get("workflow_id"),
            "service": "microsoft_graph",
            "operation": cost_data.get("operation", action),
            "endpoint": action,
            "resource_count": resource_count,
            "cost": cost_data.get("total_cost", 0.0),
        }
    )
    return cost_data
