# Blueflow — Acción API (`blueflowAction`)

| Field | Value |
|------|-------|
| **Category** | ai_tools (group `tool`/`ai`) |
| **Backend handler** | [`server/nodes/blueflow/blueflow_action/__init__.py`](../../../server/nodes/blueflow/blueflow_action/__init__.py) — `BlueflowActionNode`; dispatched via `BaseNode.execute()` + the `@Operation("call")` method, which routes through the shared call matrix [`server/nodes/blueflow/_api.py`](../../../server/nodes/blueflow/_api.py) (`perform`, `resolve_base`) — the same matrix [`blueflowTool`](./blueflowTool.md) uses, so the two surfaces cannot drift |
| **Tests** | [`server/tests/nodes/test_blueflow.py`](../../../server/tests/nodes/test_blueflow.py) — `TestBlueflowAction` (6 tests: shared-matrix dispatch, URL precedence, nested paths, missing ids, HTTP errors) |
| **Skill (if any)** | none dedicated — agent-facing access to the same API goes through [`blueflowTool`](./blueflowTool.md) ([`blueflow-tool-skill`](../../../server/skills/blueflow/blueflow-tool-skill/SKILL.md)) |
| **Dual-purpose tool** | no (classic action node; no `usable_as_tool`) |

## Purpose

Runs operations against the Blue Process v1 API on behalf of a workflow or
agent: list processes, create records, advance/reject/comment on a record's
stage, and manage webhooks. It is the actuator pair of `blueflowReceive`
(which listens to the webhooks this node registers).

## Inputs (handles)

| Handle | Connection type | Required | Purpose |
|--------|-----------------|----------|---------|
| `input-main` | main | no | Canvas convention |

## Parameters

| Name | Type | Default | Required | displayOptions.show | Description |
|------|------|---------|----------|---------------------|-------------|
| `api_url` | string | `http://localhost:3000` | no | - | Blue Process base URL (without `/api/v1`); falls back to the one stored in Credentials |
| `operation` | Literal (13 ops) | `list_records` | yes | - | `list_processes` / `get_process` / `list_records` / `create_record` / `get_record` / `get_record_nodes` / `complete_node` / `reject_node` / `comment_node` / `list_webhooks` / `register_webhook` / `delete_webhook` / `test_webhook` |
| `process_id` | string\|null | `null` | yes when `operation=get_process` | - | Target process |
| `record_id` | string\|null | `null` | yes when `operation` in `get_record`/`get_record_nodes`/node ops | - | Target record |
| `node_id` | string\|null | `null` | yes when `operation` in `complete_node`/`reject_node`/`comment_node` | - | Record stage |
| `webhook_id` | string\|null | `null` | yes when `operation` in `delete_webhook`/`test_webhook` | - | Target webhook |
| `body` | object (JSON) | `null` | POSTs | - | JSON payload sent as-is, built to each endpoint's v1 contract. Examples: `create_record` → `{"processId": "…", "name": "…", "startDate": "YYYY-MM-DD"}` (v1 contract; extra keys are ignored); `complete_node` → `{"comment": "Approved"}`; `register_webhook` → `{"url": "https://…", "events": ["record.created"]}` |

## Outputs (handles)

| Handle | Shape | Description |
|--------|-------|-------------|
| `output-main` | object | v1 API response in the uniform envelope |

### Output payload (TypeScript shape)

```ts
{
  ok: boolean;        // true whenever nothing was raised (>=400 raises)
  operation: string;
  status_code: number;
  data?: unknown;     // JSON response body, or raw text if it does not parse
  error?: string;     // declared but never populated: failures raise NodeUserError
}
```

## Logic Flow

```mermaid
flowchart TD
  A[Receive params] --> B[Resolve secrets: api_key + blueflow_api_url]
  B --> C[base = api_url or credential, + /api/v1]
  C --> D{operation}
  D -- process/record ops --> E{required ids present?}
  E -- missing --> Z[NodeUserError actionable]
  E -- ok --> F[GET/POST/DELETE with Bearer]
  D -- webhooks --> F
  F -- HTTP >= 400 --> Z2[NodeUserError: code + body msg]
  F -- exception --> Z3[NodeUserError: Error al llamar a Blue Process]
  F -- ok --> G[Return {ok: true, data}]
```

## Decision Logic

- **Per-operation validation**: each op demands its ids — `get_process` needs
  `process_id`; `get_record`/`get_record_nodes` need `record_id`;
  `complete_node`/`reject_node`/`comment_node` need `record_id` + `node_id`;
  `delete_webhook`/`test_webhook` need `webhook_id` — actionable
  `NodeUserError` before the call. `create_record` requires NO id params: it
  is a plain `POST /records` with `body` (`processId` travels inside `body`).
  Unknown op → `ValidationError`: the `operation` `Literal` in
  `BlueflowActionParams` rejects it at Pydantic validation, before the node
  runs — the matrix's own unknown-op guard raises `NodeUserError` but is
  defensive parity only.
- **Base URL**: `params.api_url` wins; without it, the `blueflow_api_url`
  stored as an extra field of the credential; without both,
  `http://localhost:3000`.
- **HTTP ≥ 400**: raises `NodeUserError` with the code and the
  `error`/`message` of the Blue Process body (never a silent `ok=false`).
- **Error paths**: every transport exception is wrapped in
  `NodeUserError("Error al llamar a Blue Process: …")`; validation
  `NodeUserError`s bubble up as-is.
- **Credential**: probe against `GET /api/v1/processes` with Bearer;
  `validate` stores the server URL next to the key (extra field
  `blueflow_api_url`).

## Side Effects

- **Database writes**: on Blue Process (create/complete/reject/comment/
  webhooks) — the node is the WRITE path of the Blue Process flow
- **Broadcasts**: standard executor ones; credential status via
  `update_api_key_status`
- **External API calls**: `/api/v1/processes|records|webhooks` with
  `Authorization: Bearer`
- **File I/O**: none
- **Subprocess**: none

## External Dependencies

- **Credentials**: `BlueflowCredential` (API key + server URL, Productivity
  category)
- **Services**: Blue Process v1 server (`github.com/Addval-Connect/blueprocess`)
- **Python packages**: `httpx`
- **Environment variables**: none

## Edge cases & known limits

- `body` travels as-is — the model must respect each endpoint's v1
  contract (the examples live in the parameter description).
- The output model declares `error`, but it is never set: dispatch-path
  failures raise `NodeUserError` instead (missing id, HTTP `>=400`,
  transport exception) — the same dispatch-path contract as
  [`blueflowTool`](./blueflowTool.md), which however wraps its credential
  failure in `NodeUserError` because its `resolve()` runs inside the
  `try`; here `resolve()` runs before it and `PermissionError` propagates
  raw (the framework's credential envelope). A third failure class never
  reaches the node: invalid params (unknown `operation`, bad types) are
  rejected by Pydantic with `ValidationError`.
- If the API does not return JSON, `data` is the raw response text.
- **Wiring the pair**: `register_webhook` takes `{"url": "https://…",
  "events": [...]}` in `body`; point `url` at the backend's
  `/webhook/{namespace}/{path}` and set `blueflowReceive`'s `path` +
  `filter` (compared against the body's `webhookName`) to match — see
  [`blueflowReceive`](../workflow_triggers/blueflowReceive.md).

## Related

- **Skills using this as a tool**: none dedicated — agent-facing access
  goes through [`blueflowTool`](./blueflowTool.md)
- **Other nodes that consume this output**: [`blueflowReceive`](../workflow_triggers/blueflowReceive.md)
  (the receiving side of the webhooks registered here)
- **Architecture docs**: [docs-internal/node-logic-flows/workflow_triggers/blueflowReceive.md](../workflow_triggers/blueflowReceive.md)
