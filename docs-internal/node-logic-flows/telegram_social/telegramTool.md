# Telegram Bot Tool (`telegramTool`)

| Field | Value |
|------|-------|
| **Category** | telegram_social |
| **Backend handler** | [`server/nodes/telegram/telegram_tool.py`](../../../server/nodes/telegram/telegram_tool.py) — `TelegramToolNode`; dispatched via `BaseNode.execute()` + the `@Operation("dispatch")` method |
| **Tests** | [`server/tests/nodes/test_telegram_social.py`](../../../server/tests/nodes/test_telegram_social.py), [`server/tests/nodes/test_telegram_service.py`](../../../server/tests/nodes/test_telegram_service.py) |
| **Skill (if any)** | [`telegram-tool-skill/SKILL.md`](../../../server/skills/social_agent/telegram-tool-skill/SKILL.md) (`allowed-tools: telegram_tool`) |
| **Dual-purpose tool** | yes — tool name `telegram_tool` |

## Purpose

A single node exposing the useful slice of the Telegram Bot API to the AI
Agent (operation-matrix shape, same mold as `msCalendar`): download a file to
the workspace, show a typing indicator, send text, and inspect the bot or a
chat. The agent picks `operation` and everything dispatches through one
`dispatch`.

## Inputs (handles)

| Handle | Connection type | Required | Purpose |
|--------|-----------------|----------|---------|
| `input-main` | main | no | Canvas convention (the agent calls via `output-tool` → `input-tools`) |

## Parameters

(No parameter declares `displayOptions.show` on `TelegramToolParams` — every
field is always visible.)

| Name | Type | Default | Required | displayOptions.show | Description |
|------|------|---------|----------|---------------------|-------------|
| `operation` | Literal (5 ops) | `send_typing` | yes | - | `download` / `send_typing` / `send_message` / `get_me` / `get_chat` |
| `chat_id` | string | `""` | no | - | Target chat id or `@username` (send_typing / send_message / get_chat) — EMPTY = the bot owner's chat |
| `text` | string | `""` | yes (`send_message`) | - | Message text |
| `chat_action` | Literal (11 actions) | `typing` | no | - | Indicator to show |
| `file_id` | string | `""` | yes (`download`) | - | `file_id` to download |
| `file_name` | string | `""` | no | - | Original name (synthesized when missing) |
| `kind` | string | `""` | no | - | Media type for fallback naming |
| `mime_type` | string | `""` | no | - | MIME to synthesize a missing extension |
| `parse_mode` | Literal `""`/Auto/HTML/Markdown/MarkdownV2 | `Auto` | no | - | `Auto` converts markdown to Telegram HTML |

## Outputs (handles)

| Handle | Shape | Description |
|--------|-------|-------------|
| `output-main` | object | One shape, fields depending on the operation |

### Output payload (TypeScript shape)

```ts
{
  operation: string;
  // download
  downloaded?: boolean; filename?: string; file_path?: string; rel_path?: string;
  file_id?: string; mime_type?: string; size_bytes?: number; sha256?: string;
  // send_typing / send_message
  chat_id?: string | number; chat_action?: string; sent?: boolean;
  message_id?: number; parts?: number; message_ids?: number[];
  // get_me
  bot_id?: number; bot_username?: string; bot_name?: string;
  // get_chat
  chat_info?: Record<string, unknown>;
}
```

## Logic Flow

```mermaid
flowchart TD
  A[Receive params] --> B{bot connected?}
  B -- no --> Z[NodeUserError: bot token in Credentials]
  B -- ok --> C{operation}
  C -- download --> D{file_id?} -- empty --> Z2
  D -- ok --> E[_download_media_to_workspace]
  C -- send_typing --> F{chat?} --> G[sendChatAction]
  C -- send_message --> H{text?} --> I[send_message: markdown→HTML + chunk 4096 + parse-fallback]
  C -- get_me --> J[getMe]
  C -- get_chat --> K{chat?} --> L[getChat]
  E --> M[Return per-op shape]
  G --> M
  I --> M
  J --> M
  L --> M
```

## Decision Logic

- **`_resolve_chat`** (send_typing / send_message / get_chat): explicit
  `chat_id` wins; without one it uses the bot owner's chat (`owner_chat_id`
  captured on the first interaction); no owner detected → actionable
  `NodeUserError` ("send the bot a message first, or pass chat_id
  explicitly").
- **`send_message`**: empty `text` → `NodeUserError`; `parse_mode=Auto`
  converts markdown → Telegram HTML and chunks at 4096 with parse fallback
  through the shared service path.
- **`download`**: same `_download_media_to_workspace` helper as the trigger —
  naming and atomicity byte-identical with `telegramGetAttachment`.
- **Out of scope**: `get_updates` (it would fight the receive trigger's
  polling — Telegram allows a single getUpdates consumer per token) and
  history reads (the Bot API does not offer them to bots).
- **Error paths**: unknown op or disconnected bot → `NodeUserError`; download
  failures wrapped in `NodeUserError`.

## Side Effects

- **Database writes**: none (the owner chat is captured by the receive trigger)
- **Broadcasts**: standard node-executor ones; outgoing messages carry their
  `message_id`/`parts`
- **External API calls**: Bot API `sendChatAction` / `sendMessage` / `getMe` /
  `getChat` / `getFile`+download
- **File I/O**: `download` writes to `<workspace>/attachments/<name>`
- **Subprocess**: none

## External Dependencies

- **Credentials**: `TelegramCredential` (bot token in Credentials)
- **Services**: Telegram Bot API via `server/nodes/telegram/_service.py`
- **Python packages**: `python-telegram-bot` (via the service)
- **Environment variables**: `TELEGRAM_OWNER_CHAT_ID` (optional fallback for
  the owner chat read by `server/nodes/telegram/_service.py`)

## Edge cases & known limits

- Messages over 4096 characters are split into several parts
  (`parts`/`message_ids`).
- The owner's `chat_id` only exists AFTER someone messaged the bot.
- The download fetches one file per call.
- `parse_mode=""` sends the raw text unformatted.

## Related

- **Skills using this as a tool**: agents with `input-tools`
- **Other nodes that consume this output**: `documentParser` (takes the
  download's `file_path`)
- **Related nodes**: [`telegramReceive`](./telegramReceive.md) (metadata
  delivery), [`telegramGetAttachment`](./telegramGetAttachment.md) (the
  download node this tool exposes)
