# Telegram Get Attachment (`telegramGetAttachment`)

| Field | Value |
|------|-------|
| **Category** | telegram_social |
| **Backend handler** | [`server/nodes/telegram/telegram_get_attachment.py`](../../../server/nodes/telegram/telegram_get_attachment.py) — `TelegramGetAttachmentNode`; dispatched via `BaseNode.execute()` + the `@Operation("get_attachment")` method |
| **Tests** | [`server/tests/nodes/test_telegram_social.py`](../../../server/tests/nodes/test_telegram_social.py) |
| **Skill (if any)** | [`telegram-get-attachment-skill/SKILL.md`](../../../server/skills/social_agent/telegram-get-attachment-skill/SKILL.md) (`allowed-tools: telegram_get_attachment`; token mismatch → Edge cases) |
| **Dual-purpose tool** | yes — tool name `tool_telegram_get_attachment` (no `tool_name` is declared; the resolver falls back to `tool_<label>` since `__init_subclass__` only auto-derives names for `component_kind == "agent"`) |

## Purpose

Downloads ONE Telegram file (by `file_id`) to the workflow workspace's
`attachments/` folder. It exists as an explicit node because the receive
trigger only carries the file metadata (`media.file_id`) — the bytes must be
fetched from the Bot API (Outlook pattern: `msMailReceive` delivers metadata
→ `msMail.download_attachments` fetches bytes) — and the deployed path (`WorkflowControlWorkflow`)
pre-executes the trigger with the raw event without going through
`NodeExecutor.execute`: an auto-download inside the trigger would be dead code
there. A downstream node always runs with full `NodeContext` (workspace
resolved).

## Inputs (handles)

| Handle | Connection type | Required | Purpose |
|--------|-----------------|----------|---------|
| `input-main` | main | no | Canvas convention; the `file_id` arrives via params (template `{{Telegram Receive.media.file_id}}`) |

## Parameters

| Name | Type | Default | Required | displayOptions.show | Description |
|------|------|---------|----------|---------------------|-------------|
| `file_id` | string | `""` | yes | - | Telegram `file_id` — from the receive trigger's `media.file_id` |
| `file_name` | string | `""` | no | - | Original name; synthesized from kind + extension when missing |
| `kind` | string | `""` | no | - | Media type (`photo|video|audio|voice|animation|video_note|sticker|document`) for fallback naming |
| `mime_type` | string | `""` | no | - | MIME to synthesize a missing extension |

## Outputs (handles)

| Handle | Shape | Description |
|--------|-------|-------------|
| `output-main` | object | Download result; absolute `file_path` is what downstream nodes consume |

### Output payload (TypeScript shape)

```ts
{
  downloaded: boolean;
  filename?: string;
  file_path?: string;   // absolute — feeds documentParser.file_path
  rel_path?: string;    // workspace-relative: attachments/<name>
  file_id?: string;
  kind?: string;
  mime_type?: string;
  size_bytes?: number;
  sha256?: string;
  // download_error is declared on the output model but never populated:
  // the handler raises NodeUserError instead of returning a failure payload
}
```

## Logic Flow

```mermaid
flowchart TD
  A[Receive params] --> B{file_id?}
  B -- empty --> Z[NodeUserError: template the media.file_id]
  B -- ok --> C{bot connected?}
  C -- no --> Z2[NodeUserError: bot token in Credentials]
  C -- ok --> D[_download_media_to_workspace — helper shared with the trigger]
  D -- exception --> Z3[NodeUserError: download failed]
  D -- downloaded=false --> Z4[NodeUserError: download_error]
  D -- ok --> E[Return absolute file_path + rel_path + sha256]
```

## Decision Logic

- **Validation**: empty (or whitespace-only) `file_id` → actionable
  `NodeUserError` before any network.
- **Naming**: `file_name` from params or the service's; without a name, it is
  synthesized from `kind` + the `mime_type` extension.
- **Atomicity/naming**: identical to the trigger path — they share
  `_download_media_to_workspace` (same helper), so name and atomic write are
  byte-identical between trigger and node.
- **Error paths**: every download exception is wrapped in `NodeUserError`
  (user-correctable failure, no retries) — failures raise rather than
  populate a `download_error` output field.

## Side Effects

- **Database writes**: none
- **Broadcasts**: standard node-executor broadcasts
- **External API calls**: Bot API `getFile` + file download (via
  `get_telegram_service`)
- **File I/O**: writes the file to `<workspace>/attachments/<name>`
  (workspace-contained)
- **Subprocess**: none

## External Dependencies

- **Credentials**: `TelegramCredential` (bot token in Credentials)
- **Services**: Telegram Bot API via `server/nodes/telegram/_service.py`
- **Python packages**: `python-telegram-bot` (via the service)
- **Environment variables**: none

## Edge cases & known limits

- **Skill token mismatch**: the skill declares `allowed-tools:
  telegram_get_attachment`, but the tool name actually resolved is
  `tool_telegram_get_attachment` (the skill's token predates the resolver
  fix). Aligning the skill's declared token belongs to a code PR.
- The file NEVER travels as bytes or base64 through the graph: the output is
  a persisted/broadcast/serializable path (bytes live in the workspace).
- The node downloads ONE file per execution — an event with N media items
  needs N calls.
- If the bot is not connected the failure is immediate and actionable.
- `rel_path` always assumes `attachments/` as the target folder.
- The output model declares `download_error`, but it is never set: any
  download failure surfaces as a `NodeUserError` instead.

## Related

- **Skills using this as a tool**: agents with `input-tools` (typically after
  a `telegramReceive`)
- **Other nodes that consume this output**: `documentParser` (takes
  `file_path`/`input_dir` directly)
- **Architecture docs**: [docs-internal/node-logic-flows/telegram_social/telegramReceive.md](./telegramReceive.md)
  (delivers `media.file_id`)
