# Telegram Get Attachment (`telegramGetAttachment`)

| Field | Value |
|------|-------|
| **Category** | telegram_social |
| **Backend handler** | [`server/nodes/telegram/telegram_get_attachment.py`](../../../server/nodes/telegram/telegram_get_attachment.py) — `TelegramGetAttachmentNode`; dispatched via `BaseNode.execute()` + the `@Operation("get_attachment")` method |
| **Tests** | [`server/tests/nodes/test_telegram_social.py`](../../../server/tests/nodes/test_telegram_social.py) |
| **Skill (if any)** | ninguna dedicada (patrón Outlook: `msMailReceive` entrega metadata → `msMail.download_attachments` trae bytes) |
| **Dual-purpose tool** | yes — tool name `telegram_get_attachment` (derivado del tipo; conserva ambos handles del canvas visibles) |

## Purpose

Descarga UN archivo de Telegram (por `file_id`) al folder `attachments/` del workspace del workflow. Existe como nodo explícito porque el trigger de recepción solo trae la metadata del archivo (`media.file_id`) — los bytes hay que traerlos del Bot API — y el path desplegado (TriggerListenerWorkflow) pre-ejecuta el trigger con el evento crudo sin pasar por `NodeExecutor.execute`: un auto-download dentro del trigger sería código muerto ahí. Un nodo downstream siempre corre con `NodeContext` completo (workspace resuelto).

## Inputs (handles)

| Handle | Connection type | Required | Purpose |
|--------|-----------------|----------|---------|
| `input-main` | main | no | Convención del canvas; el `file_id` llega por params (template `{{Telegram Receive.media.file_id}}`) |

## Parameters

| Name | Type | Default | Required | displayOptions.show | Description |
|------|------|---------|----------|---------------------|-------------|
| `file_id` | string | `""` | yes | - | `file_id` de Telegram — del `media.file_id` del trigger de recepción |
| `file_name` | string | `""` | no | - | Nombre original; se sintetiza de kind + extensión si falta |
| `kind` | string | `""` | no | - | Tipo de media (`photo|video|audio|voice|animation|video_note|sticker|document`) para el naming de fallback |
| `mime_type` | string | `""` | no | - | MIME para sintetizar extensión faltante |

## Outputs (handles)

| Handle | Shape | Description |
|--------|-------|-------------|
| `output-main` | object | Resultado de la descarga; `file_path` absoluto es lo que consumen los nodos downstream |

### Output payload (TypeScript shape)

```ts
{
  downloaded: boolean;
  filename?: string;
  file_path?: string;   // absoluto — alimenta documentParser.file_path
  rel_path?: string;    // relativo al workspace: attachments/<name>
  file_id?: string;
  kind?: string;
  mime_type?: string;
  size_bytes?: number;
  sha256?: string;
  download_error?: string;  // presente solo en fallo
}
```

## Logic Flow

```mermaid
flowchart TD
  A[Receive params] --> B{¿file_id?}
  B -- vacío --> Z[NodeUserError: template del media.file_id]
  B -- ok --> C{¿bot conectado?}
  C -- no --> Z2[NodeUserError: bot token en Credentials]
  C -- ok --> D[_download_media_to_workspace — helper compartido con el trigger]
  D -- excepción --> Z3[NodeUserError: download failed]
  D -- downloaded=false --> Z4[NodeUserError: download_error]
  D -- ok --> E[Return file_path absoluto + rel_path + sha256]
```

## Decision Logic

- **Validación**: `file_id` vacío (o solo espacios) → `NodeUserError` accionable antes de cualquier red.
- **Naming**: `file_name` del params o el del servicio; sin nombre, se sintetiza de `kind` + extensión de `mime_type`.
- **Atomicidad/naming**: idénticos al path del trigger — comparten `_download_media_to_workspace` (mismo helper), así el nombre y la escritura atómica son byte-idénticos entre trigger y nodo.
- **Error paths**: toda excepción del download se envuelve en `NodeUserError` (fallo usuario-correctable, sin reintentos).

## Side Effects

- **Database writes**: ninguna
- **Broadcasts**: estándar del executor de nodos
- **External API calls**: Bot API `getFile` + download del file (via `get_telegram_service`)
- **File I/O**: escribe el archivo en `<workspace>/attachments/<name>` (workspace-contained)
- **Subprocess**: ninguno

## External Dependencies

- **Credentials**: `TelegramCredential` (bot token en Credentials)
- **Services**: Telegram Bot API via `server/nodes/telegram/_service.py`
- **Python packages**: `httpx` (via servicio)
- **Environment variables**: ninguna

## Edge cases & known limits

- El archivo NUNCA viaja como bytes ni base64 por el grafo: el output es una ruta persistida/broadcast/serializable (los bytes viven en el workspace).
- El nodo baja UN archivo por ejecución — un evento con N media requiere N llamadas.
- Si el bot no está conectado el fallo es inmediato y accionable.
- `rel_path` asume siempre `attachments/` como folder destino.

## Related

- **Skills using this as a tool**: agentes con `input-tools` (típicamente tras un `telegramReceive`)
- **Other nodes that consume this output**: `documentParser` (toma `file_path`/`input_dir` directo)
- **Architecture docs**: [docs-internal/node-logic-flows/telegram_social/telegramReceive.md](./telegramReceive.md) (entrega `media.file_id`)
