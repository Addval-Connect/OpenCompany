# Blueflow — Tool de Agente (`blueflowTool`)

| Field | Value |
|------|-------|
| **Category** | ai_tools (group `("tool", "ai")`) |
| **Backend handler** | [`server/nodes/blueflow/blueflow_tool/__init__.py`](../../../server/nodes/blueflow/blueflow_tool/__init__.py) — `BlueflowToolNode`; dispatched via `BaseNode.execute()` + the `@Operation("dispatch")` method |
| **Tests** | [`server/tests/nodes/test_blueflow.py`](../../../server/tests/nodes/test_blueflow.py) — `TestBlueflowTool` (11 tests: wire contract of `create_record`, guards, credential fallback, retargeting lock, matrix parity) + the plugin contract tests ([`server/tests/test_plugin_contract.py`](../../../server/tests/test_plugin_contract.py)) |
| **Skill (if any)** | [`server/skills/blueflow/blueflow-tool-skill/SKILL.md`](../../../server/skills/blueflow/blueflow-tool-skill/SKILL.md) — domain model, 13-operation table and worked examples; `allowed-tools: blueflow_tool` |
| **Dual-purpose tool** | yes — `usable_as_tool = True`, exposed to the LLM as `blueflow_tool` (`tool_name` class attr) |
| **Task queue** | `TaskQueue.REST_API` |
| **Annotations** | `destructive: false`, `readonly: false`, `open_world: true` |

## Purpose

Exposes the Blue Process v1 API to an AI Agent as one tool. The agent picks an
`operation`; everything routes through a single `dispatch` backed by the shared
call matrix in [`server/nodes/blueflow/_api.py`](../../../server/nodes/blueflow/_api.py) —
the same matrix [`blueflowAction`](blueflowAction.md) uses, so the two surfaces
cannot drift. Params are flat, LLM-schema-safe strings (blank tolerated at
dispatch); the base URL always comes from the stored credential, never from
the agent.

## Inputs (handles)

| Handle | Connection type | Required | Purpose |
|--------|-----------------|----------|---------|
| `input-main` | main | no | Canvas convention (the agent calls via `output-tool` → `input-tools`) |

## Parameters

Flat and LLM-schema-safe (`extra="ignore"`: unknown LLM arguments do not fail
validation). No parameter declares `displayOptions.show` — every field is
always visible. Ids and texts are plain strings defaulting to `""`.

| Name | Type | Default | Required | displayOptions.show | Description |
|------|------|---------|----------|---------------------|-------------|
| `operation` | Literal (13 ops) | `list_records` | yes | - | `list_processes` / `get_process` / `list_records` / `create_record` / `get_record` / `get_record_nodes` / `complete_node` / `reject_node` / `comment_node` / `list_webhooks` / `register_webhook` / `delete_webhook` / `test_webhook` |
| `process_id` | string | `""` | yes (`get_process`, `create_record`) | - | Process id (`create_record` assigns the new record to it) |
| `record_id` | string | `""` | yes (`get_record`, `get_record_nodes`, node ops) | - | Target record |
| `node_id` | string | `""` | yes (`complete_node`, `reject_node`, `comment_node`) | - | Record stage |
| `webhook_id` | string | `""` | yes (`delete_webhook`, `test_webhook`) | - | Target webhook |
| `record_name` | string | `""` | API-side (`create_record`) | - | Human name for the new record: the v1 API rejects a blank `name` with 400; `_build_body` only checks `process_id` |
| `start_date` | string | `""` | no (`create_record`) | - | ISO `yyyy-mm-dd`; defaults to today when blank |
| `comment` | string | `""` | yes (`reject_node`, `comment_node`); optional (`complete_node`) | - | Evidence, verdict or rejection reason |
| `webhook_url` | string | `""` | yes (`register_webhook`) | - | Callback URL to register |
| `events` | list of strings | `[]` | no (`register_webhook`) | - | Event names to subscribe, e.g. `["record.created"]` |

**No `api_url` parameter — by design.** This is a security property, not an
omission: the base URL comes from the credential's stored `blueflow_api_url`
(or the default), so a prompt-injected agent cannot point the Bearer key at
another host. Frozen by `test_the_agent_cannot_retarget_the_api`. The workflow
surface [`blueflowAction`](blueflowAction.md) keeps the override because a
human builds that panel.

## Outputs (handles)

| Handle | Shape | Description |
|--------|-------|-------------|
| `output-main` | object | One shape for all 13 operations, wrapped in the standard executor envelope |
| `output-tool` | object | Tool result returned to the LLM — the `BlueflowToolOutput` payload (`operation`, `ok`, `status_code`, `data`); the handle itself registers the node in an agent's `input-tools` as `blueflow_tool` |

### Output payload (TypeScript shape)

```ts
{
  ok: boolean;        // true on success — failures RAISE, ok is never false
  operation: string;  // echo of the requested operation
  status_code: number;
  data?: unknown;     // JSON response body, or raw text when it does not parse
}
```

There is no structured error shape inside the payload: missing ids, HTTP
>= 400, credential and transport failures all raise `NodeUserError`
(surfaced by the framework's standard error envelope).
An unknown operation never reaches the node: the `operation` Literal in
`BlueflowToolParams` rejects it at Pydantic validation (`ValidationError`)
— the matrix's own unknown-op guard is defensive parity only.

## Logic Flow

```mermaid
flowchart TD
  A[Receive tool args] --> B[Pydantic validation: operation Literal + flat params]
  B -- ValidationError --> X[ValidationError: unknown operation or bad type]
  B -- ok --> C[Resolve BlueflowCredential secrets]
  C -- PermissionError --> Z0[NodeUserError: credential missing]
  C --> D[base = stored blueflow_api_url or default, + /api/v1]
  D --> G[_build_body guards for POSTs]
  G -- guard fails --> Z3[NodeUserError: process_id / comment / webhook_url requerido]
  G -- ok --> E[Shared matrix perform]
  E -- missing id --> Z2[NodeUserError: id es requerido]
  E --> H[GET / POST / DELETE with Bearer]
  H -- HTTP >= 400 --> Z4[NodeUserError: code + provider message]
  H -- exception --> Z5[NodeUserError: Error al llamar a Blue Process]
  H -- ok --> R[Return ok true, operation, status_code, data]
```

## Decision Logic

- **Operation matrix** (`_api.py`): each entry carries method, path template
  and required ids. `get_process` needs `process_id`;
  `get_record`/`get_record_nodes` need `record_id`; the three node ops need
  `record_id` + `node_id`; `delete_webhook`/`test_webhook` need `webhook_id`.
  The tool's `operation` `Literal` must enumerate exactly the matrix —
  parity is frozen by `test_tool_operation_literal_tracks_the_shared_matrix`
  (an op added on one side only fails the suite instead of being silently
  unreachable from agents).
- **Body guards** (`_build_body`) — the tool builds the POST body from the
  flat fields, unlike [`blueflowAction`](blueflowAction.md) which sends its
  `body` object as-is:
  - `create_record` **requires `process_id`** and sends exactly
    `{"processId", "name", "startDate"}` with `startDate` defaulting to
    today (ISO). Frozen by `test_create_record_sends_the_v1_wire_contract`
    and `test_create_record_defaults_start_date_to_today`. Extra keys are
    ignored by the API — fields cannot be seeded at creation.
  - `reject_node` requires `comment` (frozen by
    `test_reject_node_requires_a_comment`); `comment_node` requires it too
    (frozen by `test_comment_node_sends_the_flat_comment`);
    `complete_node` takes it optionally (empty body `{}` when blank).
  - `register_webhook` requires `webhook_url` and sends
    `{"url", "events"}` (`[]` when no events are given).
- **Base URL resolution**: `resolve_base(stored_url=...)` — the tool passes
  no `api_url`, so the value is always the stored `blueflow_api_url` extra
  field of the credential, else `http://localhost:3000`; `/api/v1` is
  appended.
- **Failure paths**: unknown operation → `ValidationError` (rejected at
  Pydantic validation before `dispatch` runs; the matrix's own unknown-op
  guard raises `NodeUserError` but is defensive parity only); missing ids →
  `NodeUserError` with the original phrasing (`record_id y node_id son
  requeridos`); HTTP >= 400 → `NodeUserError` with the code and the
  provider's `error`/`message`; any transport exception is wrapped as
  `Error al llamar a Blue Process: ...`. Missing credential
  (`PermissionError`) becomes `NodeUserError` too.
- **Attribution**: the Bearer key is linked to a real Blue Process user, so
  every complete/reject/comment is logged with `executedBy` = that user and
  filtered by their visibility (see the skill).

## Side Effects

- **Database writes**: none inside the plugin — writes happen in the remote
  Blue Process instance (records, node transitions, webhooks), never in a
  local store.
- **Broadcasts**: standard node-executor ones (credential status
  broadcasting happens in the credential `validate` flow, not in `dispatch`).
- **External API calls**: HTTP `GET`/`POST`/`DELETE` against
  `{base}/api/v1/processes|records|webhooks` with
  `Authorization: Bearer <api_key>`.
- **File I/O**: none.
- **Subprocess**: none.

## External Dependencies

- **Credentials**: `BlueflowCredential` (imported from
  [`blueflow_action`](../../../server/nodes/blueflow/blueflow_action/__init__.py) —
  Bearer API key + `blueflow_api_url` stored as extra field, Productivity
  category; probe against `GET /api/v1/processes`).
- **Services**: Blue Process v1 server (`github.com/Addval-Connect/blueprocess`).
- **Python packages**: none imported directly — HTTP goes through the
  platform `Connection` facade (`ctx.connection(BlueflowCredential.id)`).
- **Environment variables**: none.

## Edge cases & known limits

- Failures **raise**; there is no `{"ok": false}` payload shape to branch on.
- If the API response is not JSON, `data` degrades to the raw response text.
- `list_records` returns the 100 most recent records; the upstream `?status=`
  query filter is documented but not implemented — filter client-side.
- There is **no record delete operation**; a mistaken record must be removed
  from the Blueflow UI.
- Non-admin keys only see stages matching their user's area/role rule — 403s
  or empty node lists are a visibility artifact, not a bug (use an
  admin-linked key for full visibility).
- A node that is not yet active (`notStarted`) refuses completion — a
  predecessor must finish first; re-read `get_record` and work `activeNodes`.
- Blank-string tolerance: every string param defaults to `""` and blank
  values are tolerated at dispatch; only the ops that require the value
  (per the matrix and `_build_body` guards) reject it with an actionable
  `NodeUserError`.

## Related

- **Workflow pair (same matrix, free-form `body`, `api_url` override)**:
  [`blueflowAction`](blueflowAction.md)
- **Inbound webhooks**: [`blueflowReceive`](../workflow_triggers/blueflowReceive.md)
  — the trigger that receives the deliveries registered by `register_webhook`
- **Agent skill**: [`blueflow-tool-skill/SKILL.md`](../../../server/skills/blueflow/blueflow-tool-skill/SKILL.md)
- **Shared call matrix**: [`server/nodes/blueflow/_api.py`](../../../server/nodes/blueflow/_api.py)
- **Docs index**: [../README.md](../README.md)
