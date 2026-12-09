# Telegram Bot Tool (`telegramTool`)

| Field | Value |
|------|-------|
| **Category** | telegram_social |
| **Backend handler** | [`server/nodes/telegram/telegram_tool.py`](../../../server/nodes/telegram/telegram_tool.py) — `TelegramToolNode`; dispatched via `BaseNode.execute()` + the `@Operation("dispatch")` method |
| **Tests** | [`server/tests/nodes/test_telegram_social.py`](../../../server/tests/nodes/test_telegram_social.py), [`server/tests/nodes/test_telegram_service.py`](../../../server/tests/nodes/test_telegram_service.py) |
| **Skill (if any)** | ninguna dedicada (el `tool_description` lleva el contrato corto) |
| **Dual-purpose tool** | yes — tool name `telegram_tool` |

## Purpose

Un solo nodo que expone al AI Agent la porción útil del Telegram Bot API (forma de matriz de operaciones, mismo molde que `msCalendar`): descargar un archivo al workspace, mostrar indicador de escritura, enviar texto, e inspeccionar el bot o un chat. El agente elige `operation` y todo despacha por un solo `dispatch`.

## Inputs (handles)

| Handle | Connection type | Required | Purpose |
|--------|-----------------|----------|---------|
| `input-main` | main | no | Convención del canvas (el agente llama por `output-tool` → `input-tools`) |

## Parameters

| Name | Type | Default | Required | displayOptions.show | Description |
|------|------|---------|----------|---------------------|-------------|
| `operation` | Literal (5 ops) | `send_typing` | yes | - | `download` / `send_typing` / `send_message` / `get_me` / `get_chat` |
| `chat_id` | string | `""` | no | send_typing / send_message / get_chat | Chat destino u `@username` — VACÍO = chat del dueño del bot |
| `text` | string | `""` | sí (`send_message`) | send_message | Texto del mensaje |
| `chat_action` | Literal (11 acciones) | `typing` | no | send_typing | Indicador a mostrar |
| `file_id` | string | `""` | sí (`download`) | download | `file_id` a descargar |
| `file_name` | string | `""` | no | download | Nombre original (sintetizado si falta) |
| `kind` | string | `""` | no | download | Tipo de media para naming de fallback |
| `mime_type` | string | `""` | no | download | MIME para sintetizar extensión |
| `parse_mode` | Literal `""`/Auto/HTML/Markdown/MarkdownV2 | `Auto` | no | send_message | `Auto` convierte markdown a HTML de Telegram |

## Outputs (handles)

| Handle | Shape | Description |
|--------|-------|-------------|
| `output-main` | object | Un shape, campos según operación |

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
  A[Receive params] --> B{¿bot conectado?}
  B -- no --> Z[NodeUserError: bot token en Credentials]
  B -- ok --> C{operation}
  C -- download --> D{¿file_id?} -- vacío --> Z2
  D -- ok --> E[_download_media_to_workspace]
  C -- send_typing --> F{¿chat?} --> G[sendChatAction]
  C -- send_message --> H{¿text?} --> I[send_message: markdown→HTML + chunk 4096 + parse-fallback]
  C -- get_me --> J[getMe]
  C -- get_chat --> K{¿chat?} --> L[getChat]
  E --> M[Return shape por op]
  G --> M
  I --> M
  J --> M
  L --> M
```

## Decision Logic

- **`_resolve_chat`** (send_typing / send_message / get_chat): `chat_id` explícito gana; sin explícito usa el chat del dueño del bot (`owner_chat_id` capturado en la primera interacción); sin dueño detectado → `NodeUserError` accionable («send the bot a message first, or pass chat_id explicitly»).
- **`send_message`**: `text` vacío → `NodeUserError`; `parse_mode=Auto` convierte markdown → HTML de Telegram y hace chunking a 4096 con fallback de parseo por el path del servicio compartido.
- **`download`**: mismo helper `_download_media_to_workspace` del trigger — naming y atomicidad byte-idénticos con `telegramGetAttachment`.
- **Fuera de propósito**: `get_updates` (pelearía con el polling del trigger de recepción — Telegram permite un solo consumidor getUpdates por token) y lecturas de historial (el Bot API no las ofrece a bots).
- **Error paths**: op desconocida o bot desconectado → `NodeUserError`; fallos de download envueltos en `NodeUserError`.

## Side Effects

- **Database writes**: ninguna (el dueño del chat lo captura el receive trigger)
- **Broadcasts**: estándar del executor de nodos; los mensajes salen con sus `message_id`/`parts`
- **External API calls**: Bot API `sendChatAction` / `sendMessage` / `getMe` / `getChat` / `getFile`+download
- **File I/O**: `download` escribe en `<workspace>/attachments/<name>`
- **Subprocess**: ninguno

## External Dependencies

- **Credentials**: `TelegramCredential` (bot token en Credentials)
- **Services**: Telegram Bot API via `server/nodes/telegram/_service.py`
- **Python packages**: `httpx` (via servicio)
- **Environment variables**: ninguna

## Edge cases & known limits

- Mensajes >4096 caracteres se parten en varias partes (`parts`/`message_ids`).
- `chat_id` del dueño solo existe DESPUÉS de que alguien le escribió al bot.
- El download baja un archivo por llamada.
- `parse_mode=""` envía el texto crudo sin formatear.

## Related

- **Skills using this as a tool**: agentes con `input-tools`
- **Other nodes that consume this output**: `documentParser` (toma `file_path` del download)
- **Architecture docs**: [docs-internal/node-logic-flows/telegram_social/telegramReceive.md](./telegramReceive.md), [telegramGetAttachment.md](./telegramGetAttachment.md)
