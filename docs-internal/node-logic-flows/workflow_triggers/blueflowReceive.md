# Blueflow — Recibir evento (`blueflowReceive`)

| Field | Value |
|------|-------|
| **Category** | workflow_triggers |
| **Backend handler** | [`server/nodes/blueflow/blueflow_receive/__init__.py`](../../../server/nodes/blueflow/blueflow_receive/__init__.py) — `BlueflowReceiveNode` (TriggerNode, `mode="event"`, `event_type="webhook_received"`); la entrega es por `TriggerNode.execute` + `build_filter` |
| **Tests** | sin tests dedicados hoy (clon de `webhookTrigger` + filtro `webhookName`; lo cubren los contract tests de plugins) |
| **Skill (if any)** | ninguna |
| **Dual-purpose tool** | no — trigger puro, solo handle de salida |

## Purpose

Trigger de webhook clonado de `webhookTrigger` con un campo adicional `filter`: restringe la ejecución a los eventos cuyo campo `webhookName` (dentro del JSON body) coincida con el valor configurado. Pensado para los webhooks de Blue Process: `POST /webhook/{namespace}/{path}` con body JSON `{"webhookName": "BluedocOrg", "event": "node.rejected", ...}`.

## Inputs (handles)

| Handle | Connection type | Required | Purpose |
|--------|-----------------|----------|---------|
| — | — | — | Trigger: solo handle de salida (`ui_hints.isTrigger`) |

## Parameters

| Name | Type | Default | Required | displayOptions.show | Description |
|------|------|---------|----------|---------------------|-------------|
| `path` | string | `""` | no | - | Fragmento de URL — el webhook llega a `/webhook/{namespace}/{path}` |
| `filter` | string | `""` | no | - | Texto exacto a comparar con `webhookName` del JSON body; vacío = acepta todos los eventos del path |
| `method` | Literal GET/POST/PUT/DELETE/ALL | `POST` | no | - | Método HTTP aceptado |
| `response_mode` | Literal immediate/responseNode | `immediate` | no | - | `immediate`: 200 OK de inmediato; `responseNode`: espera un `webhookResponse` aguas abajo |
| `authentication` | Literal none/header | `none` | no | - | Sin autenticación o header requerido |
| `header_name` | string | `X-API-Key` | no | `authentication=header` | Nombre del header |
| `header_value` | string | `""` | no | `authentication=header` | Valor esperado (campo secreto) |

## Outputs (handles)

| Handle | Shape | Description |
|--------|-------|-------------|
| `output-main` | object | El evento HTTP crudo (role: Evento) |

### Output payload (TypeScript shape)

```ts
{
  method?: string;
  path?: string;
  headers?: Record<string, string>;
  query?: Record<string, string>;
  body?: string;
  json?: Record<string, unknown>;  // body parseado (campo json_)
}
```

## Logic Flow

```mermaid
flowchart TD
  A[POST /webhook/{ns}/{path}] --> B[Backend arma evento webhook_received]
  B --> C{¿path coincide?}
  C -- no --> D[Ignorado]
  C -- ok --> E{¿filter configurado?}
  E -- sí --> F{¿json.webhookName == filter?}
  F -- no --> D
  E -- vacío --> G{¿authentication=header?}
  F -- ok --> G
  G -- sí --> H{¿header_value coincide?}
  H -- no --> D
  G -- none --> I[Trigger dispara el workflow]
  H -- ok --> I
```

## Decision Logic

- **Filtro por path**: si `path` está configurado, el `event.path` del evento debe ser igual (misma lógica de `webhookTrigger`).
- **Filtro `webhookName`**: se lee del JSON body **parseado** (`event.json.webhookName`) — comparación exacta contra `filter`; vacío acepta todo.
- **Header auth**: solo si `authentication="header"` y `header_value` configurado — comparación case-insensitive de nombres de header.
- **Entrega**: `TriggerNode.execute` (event waiter); la op `wait` del cuerpo no se usa (raise `NotImplementedError` — los triggers de evento regresan por el evento, no por la op).
- **Canary**: registrado en `register_canary_trigger_type` como `com.opencompany.webhook.received`.

## Side Effects

- **Database writes**: registro del evento via el pipeline de triggers (event waiter)
- **Broadcasts**: los del pipeline de triggers (estado del trigger en el canvas)
- **External API calls**: ninguno (recibe; no llama)
- **File I/O**: ninguna
- **Subprocess**: ninguno

## External Dependencies

- **Credentials**: ninguna (header auth es un secreto del panel, no del modal de credenciales)
- **Services**: el backend HTTP que expone `/webhook/{namespace}/{path}`
- **Python packages**: ninguno
- **Environment variables**: ninguna

## Edge cases & known limits

- `filter` compara contra `webhookName` solo si el body JSON parseó — un body no-JSON con filtro configurado no matchea (queda descartado si `filter` está activo).
- La comparación de `webhookName` es exacta y case-sensitive.
- Sin `filter`, TODO evento al path dispara — cuidar el path como discriminator.
- `response_mode="responseNode"` requiere un `webhookResponse` aguas abajo que responda.

## Related

- **Skills using this as a tool**: no aplica (trigger)
- **Other nodes that consume this output**: `webhookResponse` (en modo `responseNode`), cualquier nodo downstream
- **Architecture docs**: [docs-internal/node-logic-flows/workflow_triggers/webhookTrigger.md](./webhookTrigger.md) (el clonado), [webhookResponse.md](./webhookResponse.md)
