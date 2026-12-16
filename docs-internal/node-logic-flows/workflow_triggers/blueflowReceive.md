# Blueflow — Recibir evento (`blueflowReceive`)

| Field | Value |
|------|-------|
| **Category** | workflow_triggers |
| **Backend handler** | [`server/nodes/blueflow/blueflow_receive/__init__.py`](../../../server/nodes/blueflow/blueflow_receive/__init__.py) — `BlueflowReceiveNode` (TriggerNode, `mode="event"`, `event_type="webhook_received"`); delivery on the canvas-Run path is via `TriggerNode.execute` + `build_filter` (in controlled deployment the definitions/events live in `WorkflowControlWorkflow`) |
| **Tests** | no dedicated tests today (clone of `webhookTrigger` + `webhookName` filter; covered by the plugin contract tests: [`server/tests/test_plugin_contract.py`](../../../server/tests/test_plugin_contract.py)) |
| **Skill (if any)** | none |
| **Dual-purpose tool** | no — pure trigger, output handle only |

## Purpose

Webhook trigger cloned from `webhookTrigger` with one extra `filter` field:
restricts execution to events whose `webhookName` field (inside the JSON body)
matches the configured value. Meant for Blue Process webhooks:
`POST /webhook/{namespace}/{path}` with JSON body
`{"webhookName": "BluedocOrg", "event": "node.rejected", ...}`.

## Inputs (handles)

| Handle | Connection type | Required | Purpose |
|--------|-----------------|----------|---------|
| — | — | — | Trigger: output handle only (`ui_hints.isTrigger`) |

## Parameters

| Name | Type | Default | Required | displayOptions.show | Description |
|------|------|---------|----------|---------------------|-------------|
| `path` | string | `""` | no | - | URL fragment — the webhook arrives at `/webhook/{namespace}/{path}` |
| `filter` | string | `""` | no | - | Exact text compared against the JSON body's `webhookName`; empty = accept all events on the path |
| `method` | Literal GET/POST/PUT/DELETE/ALL | `POST` | no | - | Declared but NOT enforced by this plugin's filter — see caveats |
| `response_mode` | Literal immediate/responseNode | `immediate` | no | - | `responseNode` currently has NO effect (the router always answers immediately) — see caveats |
| `authentication` | Literal none/header | `none` | no | - | No authentication or required header |
| `header_name` | string | `X-API-Key` | no | `authentication=header` | Header name |
| `header_value` | string | `""` | no | `authentication=header` | Expected value (secret field) |

## Outputs (handles)

| Handle | Shape | Description |
|--------|-------|-------------|
| `output-main` | object | The raw HTTP event (role: Event) |

### Output payload (TypeScript shape)

```ts
{
  method?: string;
  path?: string;
  headers?: Record<string, string>;
  query?: Record<string, string>;
  body?: string;
  json?: Record<string, unknown>;  // parsed body (json_ field)
}
```

## Logic Flow

```mermaid
flowchart TD
  A[POST /webhook/{ns}/{path}] --> B[Backend builds webhook_received event]
  B --> C{path matches?}
  C -- no --> D[Ignored]
  C -- ok --> E{filter configured?}
  E -- yes --> F{json.webhookName == filter?}
  F -- no --> D
  E -- empty --> G{authentication=header?}
  F -- ok --> G
  G -- yes --> H{header_value matches?}
  H -- no --> D
  G -- none --> I[Trigger fires the workflow]
  H -- ok --> I
```

## Decision Logic

- **Path filter**: if `path` is configured, the event's `event.path` must be
  equal (same logic as `webhookTrigger`).
- **`webhookName` filter**: read from the **parsed** JSON body
  (`event.json.webhookName`) — exact comparison against `filter`; empty
  accepts everything.
- **Header auth**: only if `authentication="header"` and `header_value` set —
  case-insensitive header-name comparison.
- **What the filter does NOT check**: `method` is not re-checked inside
  `build_filter` (path, `webhookName` and header auth only), and the
  `/webhook/{namespace}/{path}` router accepts GET/POST/PUT/DELETE/PATCH
  regardless of the declared value — inherited caveat, same as
  `webhookTrigger`.
- **Delivery**: on the canvas-Run path, `TriggerNode.execute` (event waiter);
  the `wait` op body is unused (raises `NotImplementedError` — event triggers
  return via the event, not the op). In controlled deployment mode the
  trigger definition and queued CloudEvents live in `WorkflowControlWorkflow`.
- **Canary**: registered in `register_canary_trigger_type` as
  `com.opencompany.webhook.received`.

## Side Effects

- **Database writes**: none inside the plugin (event persistence happens in
  the trigger/event pipeline, outside the plugin — same as `webhookTrigger`)
- **Broadcasts**: the trigger pipeline's ones (trigger status on the canvas)
- **External API calls**: none (it receives; it does not call)
- **File I/O**: none
- **Subprocess**: none

## External Dependencies

- **Credentials**: none (header auth is a panel secret, not a credentials-modal one)
- **Services**: the backend HTTP server exposing `/webhook/{namespace}/{path}`
- **Python packages**: none
- **Environment variables**: none

## Edge cases & known limits

- `filter` compares against `webhookName` only if the JSON body parsed — a
  non-JSON body with a configured filter does not match (discarded when
  `filter` is active).
- The `webhookName` comparison is exact and case-sensitive.
- Without `filter`, EVERY event on the path fires — treat the path as the
  discriminator.
- `method` is not enforced inside the filter, and `response_mode="responseNode"`
  has no effect on this head: the webhook router always responds immediately
  and `_pending_responses` has no writer — `webhookResponse` downstream never
  gets consumed. Declared for parity with `webhookTrigger`; enforcing either
  belongs to a code PR.

## Related

- **Skills using this as a tool**: not applicable (trigger)
- **Pair node**: [`blueflowAction`](../ai_tools/blueflowAction.md) registers/administers the
  webhooks this trigger listens to (`register_webhook` takes
  `{"url", "events"}` in `body`; point it at `/webhook/{namespace}/{path}` and
  match `path` + `filter`/`webhookName`)
- **Agent-side tool**: [`blueflowTool`](../ai_tools/blueflowTool.md) — agents
  that consume this trigger's payload act on the Blue Process records through
  it (`comment_node`/`complete_node`/`reject_node`)
- **Other nodes that consume this output**: `webhookResponse` (in
  `responseNode` mode, currently inert), any downstream node
- **Architecture docs**: [docs-internal/node-logic-flows/workflow_triggers/webhookTrigger.md](./webhookTrigger.md)
  (the cloned node), [webhookResponse.md](./webhookResponse.md)
