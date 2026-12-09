# Blueflow — Acción API (`blueflowAction`)

| Field | Value |
|------|-------|
| **Category** | ai_tools (grupo `tool`/`ai`) |
| **Backend handler** | [`server/nodes/blueflow/blueflow_action/__init__.py`](../../../server/nodes/blueflow/blueflow_action/__init__.py) — `BlueflowActionNode`; dispatched via `BaseNode.execute()` + the `@Operation("call")` method |
| **Tests** | sin tests dedicados hoy (lo cubren los contract tests de plugins) |
| **Skill (if any)** | ninguna |
| **Dual-purpose tool** | n/a (nodo de acción clásico; sin `usable_as_tool`) |

## Purpose

Ejecuta operaciones en la API v1 de Blue Process en nombre de un workflow o agente: listar procesos, crear expedientes, avanzar/rechazar/comentar etapas de un expediente, y administrar webhooks. Es el par accionador de `blueflowReceive` (que escucha los webhooks que este nodo registra).

## Inputs (handles)

| Handle | Connection type | Required | Purpose |
|--------|-----------------|----------|---------|
| `input-main` | main | no | Convención del canvas |

## Parameters

| Name | Type | Default | Required | displayOptions.show | Description |
|------|------|---------|----------|---------------------|-------------|
| `api_url` | string | `http://localhost:3000` | no | - | URL base de Blue Process (sin `/api/v1`); cae a la guardada en Credentials |
| `operation` | Literal (13 ops) | `list_records` | yes | - | `list_processes` / `get_process` / `list_records` / `create_record` / `get_record` / `get_record_nodes` / `complete_node` / `reject_node` / `comment_node` / `list_webhooks` / `register_webhook` / `delete_webhook` / `test_webhook` |
| `process_id` | string\|null | `null` | `get_process`, `create_record` | - | Proceso destino |
| `record_id` | string\|null | `null` | get/create de expedientes y ops de nodo | - | Expediente destino |
| `node_id` | string\|null | `null` | complete/reject/comment_node | - | Etapa del expediente |
| `webhook_id` | string\|null | `null` | delete/test_webhook | - | Webhook destino |
| `body` | object (JSON) | `null` | POSTs | - | Payload JSON (p. ej. `{"processId": "…", "fields": {}}` para create_record; `{"comment": "Aprobado"}` para complete_node) |

## Outputs (handles)

| Handle | Shape | Description |
|--------|-------|-------------|
| `output-main` | object | Respuesta de la API v1 con envelope uniforme |

### Output payload (TypeScript shape)

```ts
{
  ok: boolean;        // true siempre que no se haya lanzado (>=400 lanza)
  operation: string;
  status_code: number;
  data?: unknown;     // JSON de respuesta, o texto crudo si no parsea
  error?: string;     // presente solo en fallo
}
```

## Logic Flow

```mermaid
flowchart TD
  A[Receive params] --> B[Resolver secrets: api_key + blueflow_api_url]
  B --> C[base = api_url o credencial, + /api/v1]
  C --> D{operation}
  D -- ops de proceso/registro --> E{¿ids requeridos presentes?}
  E -- faltan --> Z[NodeUserError accionable]
  E -- ok --> F[GET/POST/DELETE con Bearer]
  D -- webhooks --> F
  F -- HTTP >= 400 --> Z2[NodeUserError: código + msg del body]
  F -- excepción --> Z3[NodeUserError: Error al llamar a Blue Process]
  F -- ok --> G[Return {ok: true, data}]
```

## Decision Logic

- **Validación por operación**: cada op exige sus ids (`process_id`, `record_id`+`node_id`, `webhook_id`) — `NodeUserError` accionable antes de llamar; op desconocida → `NodeUserError`.
- **URL base**: `params.api_url` gana; sin él, el `blueflow_api_url` guardado como extra field de la credencial; sin ambos, `http://localhost:3000`.
- **HTTP ≥ 400**: lanza `NodeUserError` con el código y el `error`/`message` del body de Blue Process (nunca devuelve `ok=false` silencioso).
- **Error paths**: toda excepción de transporte se envuelve en `NodeUserError("Error al llamar a Blue Process: …")`; los `NodeUserError` de validación suben tal cual.
- **Credencial**: probe contra `GET /api/v1/processes` con Bearer; `validate` guarda la URL del servidor junto a la key (extra field `blueflow_api_url`).

## Side Effects

- **Database writes**: en Blue Process (create/complete/reject/comment/webhooks) — el nodo es la vía de ESCRITURA del flujo Blue Process
- **Broadcasts**: estándar del executor; estado de la credencial via `update_api_key_status`
- **External API calls**: `/api/v1/processes|records|webhooks` con `Authorization: Bearer`
- **File I/O**: ninguna
- **Subprocess**: ninguno

## External Dependencies

- **Credentials**: `BlueflowCredential` (API key + URL del servidor, categoría Productivity)
- **Services**: servidor Blue Process v1 (`github.com/Addval-Connect/blueprocess`)
- **Python packages**: `httpx`
- **Environment variables**: ninguna

## Edge cases & known limits

- `body` viaja tal cual — el modelo debe respetar el contrato de cada endpoint (los ejemplos viven en la descripción del parámetro).
- Si la API no devuelve JSON, `data` es el texto crudo de la respuesta.
- Pareja natural: `blueflowReceive` escucha los webhooks que `register_webhook`/`test_webhook` administran.

## Related

- **Skills using this as a tool**: agentes que orquestan Blue Process
- **Other nodes that consume this output**: `blueflowReceive` (el lado receptor de los webhooks registrados aquí)
- **Architecture docs**: [docs-internal/node-logic-flows/workflow_triggers/blueflowReceive.md](../workflow_triggers/blueflowReceive.md)
