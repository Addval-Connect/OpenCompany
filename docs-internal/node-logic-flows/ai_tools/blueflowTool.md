# Blueflow — Tool de Agente (`blueflowTool`)

> **Transitory — PR #91 owns this card.** This copy exists only so this
> branch's `docs nodes --check` gate stays green until #91 merges; at merge
> time it is deleted in favor of main's version. Do not review this copy —
> it is known stale relative to #91's reviewed card: tests count (12 vs 11),
> Parameters table width (5 vs 6 columns), `Required` column without the
> `yes (...)` convention, `record_name` (API-side requirement, not
> pre-validated), `output-tool` Shape, credential broadcast (lives in
> `validate`, not `dispatch`), `httpx` (HTTP goes through the `Connection`
> facade), Related section, and Spanish beyond the H1.

| Field | Value |
|------|-------|
| **Category** | ai_tools (group `tool`/`ai`) |
| **Backend handler** | [`server/nodes/blueflow/blueflow_tool/__init__.py`](../../../server/nodes/blueflow/blueflow_tool/__init__.py) — `BlueflowToolNode`; dispatched via `BaseNode.execute()` + the `@Operation("dispatch")` method, which routes through the shared call matrix [`server/nodes/blueflow/_api.py`](../../../server/nodes/blueflow/_api.py) (`perform`, `resolve_base`) — the same matrix [`blueflowAction`](./blueflowAction.md) uses, so the two surfaces cannot drift |
| **Tests** | [`server/tests/nodes/test_blueflow.py`](../../../server/tests/nodes/test_blueflow.py) — `TestBlueflowTool` (12 tests, including the parity anchor `test_tool_operation_literal_tracks_the_shared_matrix` and `test_the_agent_cannot_retarget_the_api`) |
| **Skill (if any)** | [`server/skills/blueflow/blueflow-tool-skill/SKILL.md`](../../../server/skills/blueflow/blueflow-tool-skill/SKILL.md) (`allowed-tools: blueflow_tool`) |
| **Dual-purpose tool** | yes — tool name `blueflow_tool` (`usable_as_tool = True`, `tool_name` class attr on an `ActionNode`) |
| **Task queue** | `TaskQueue.REST_API` |
| **Annotations** | `destructive: false`, `readonly: false`, `open_world: true` |

## Purpose

Exposes the Blue Process v1 API to an AI Agent as a single tool: list
processes and records, create records (expedientes), read record stages,
complete/reject/comment stage nodes, and manage webhooks. It is the
agent-facing twin of [`blueflowAction`](./blueflowAction.md) — same
operations, same matrix, different parameter surface. Every action is
attributed to the API key's linked user (`executedBy`).

## Inputs (handles)

| Handle | Connection type | Required | Purpose |
|--------|-----------------|----------|---------|
| `input-main` | main | no | Canvas convention (also usable from an agent's `input-tools`) |

## Parameters

Flat, LLM-schema-safe surface: ids and texts are plain strings defaulting
to `""` (blank strings are tolerated at dispatch; the shared matrix
validates what each operation requires). `events` is the only list.

| Name | Type | Default | Required | Description |
|------|------|---------|----------|-------------|
| `operation` | Literal (13 ops) | `list_records` | yes | Same matrix as `blueflowAction`: `list_processes` / `get_process` / `list_records` / `create_record` / `get_record` / `get_record_nodes` / `complete_node` / `reject_node` / `comment_node` / `list_webhooks` / `register_webhook` / `delete_webhook` / `test_webhook` |
| `process_id` | string | `""` | `get_process`, `create_record` | Target process |
| `record_id` | string | `""` | `get_record`, `get_record_nodes`, node ops | Target record |
| `node_id` | string | `""` | complete/reject/comment_node | Record stage |
| `webhook_id` | string | `""` | delete/test_webhook | Target webhook |
| `record_name` | string | `""` | `create_record` | Human name for the new record |
| `start_date` | string | `""` | no (`create_record`) | ISO `yyyy-mm-dd`; defaults to today |
| `comment` | string | `""` | `reject_node`, `comment_node` (required); `complete_node` (recommended) | Evidence, verdict or rejection reason |
| `webhook_url` | string | `""` | `register_webhook` | Callback URL |
| `events` | list | `[]` | no (`register_webhook`) | Event names to subscribe, e.g. `["record.created"]` |

**No `api_url` param** — unlike `blueflowAction`, the agent cannot set the
base URL. It comes from the `blueflow_api_url` stored in the credential
(or the default); a prompt-injected agent must not be able to point the
Bearer key at another host.

## Outputs (handles)

| Handle | Shape | Description |
|--------|-------|-------------|
| `output-main` | object | Operation result in the uniform envelope |
| `output-tool` | tool | Added by the backend for `usable_as_tool` nodes: registers the node in an agent's `input-tools` as `blueflow_tool` |

### Output payload (TypeScript shape)

```ts
{
  ok: boolean;        // true whenever the call returned < 400 (>= 400 raises)
  operation: string;
  status_code: number;
  data?: unknown;     // JSON response body, or raw text if it does not parse
}
```

Failures never return this shape with `ok: false` — every failure mode
raises `NodeUserError` (missing id, HTTP ≥ 400, transport error, missing
credential). An unknown operation never reaches the node: the `operation`
Literal in `BlueflowToolParams` rejects it at Pydantic validation
(`ValidationError`) — the matrix's unknown-op guard is defensive parity only.

## Logic Flow

```mermaid
flowchart TD
  A[Receive flat params] --> B[Pydantic validation: operation Literal + flat params]
  B -- ValidationError --> X[ValidationError: unknown operation or bad type]
  B -- ok --> C[Resolve secrets: BlueflowCredential]
  C -- PermissionError --> Z0[NodeUserError: credential missing]
  C --> D[base = credential's stored blueflow_api_url or default, + /api/v1]
  D --> G[Build body from flat fields - create_record/reject/comment/register_webhook]
  G -- guard fails --> Z3[NodeUserError: process_id / comment / webhook_url requerido]
  G -- ok --> E[Shared matrix perform]
  E -- missing required id --> Z2[NodeUserError: id es requerido]
  E --> H[GET / POST / DELETE with Bearer]
  H -- HTTP >= 400 --> Z4[NodeUserError: code + provider message]
  H -- exception --> Z5[NodeUserError: Error al llamar a Blue Process]
  H -- ok --> R[Return {ok: true, operation, status_code, data}]
```

## Decision Logic

- **One matrix, one operation**: the `operation` Literal mirrors
  `_api.py`'s `OPERATIONS` table; an operation added there without
  updating the Literal fails `test_blueflow.py` instead of being silently
  unreachable from agents.
- **Bodies are built, not passed**: `create_record` builds
  `{processId, name, startDate}` from the flat `process_id` /
  `record_name` / `start_date` fields (the v1 wire contract — `startDate`
  defaults to today); `reject_node` demands a `comment`;
  `complete_node`/`comment_node` send `{"comment": …}` (empty `{}` when
  `complete_node` has none); `register_webhook` builds
  `{url, events}`. Missing required flat fields raise `NodeUserError`
  before the call.
- **Base URL**: credential's stored `blueflow_api_url` wins; without it,
  `http://localhost:3000`. Never taken from agent input.
- **HTTP ≥ 400**: raises `NodeUserError` with the code and the
  `error`/`message` of the Blue Process body (never a silent `ok=false`).
- **Error paths**: every transport exception is wrapped in
  `NodeUserError("Error al llamar a Blue Process: …")`; missing
  credential surfaces as `NodeUserError` (the `PermissionError` from
  `resolve`).

## Side Effects

- **Database writes**: on Blue Process (create record, complete/reject/
  comment node, register/delete webhook) — every action is attributed to
  the API key's linked user
- **Broadcasts**: standard executor ones; credential status via
  `update_api_key_status`
- **External API calls**: `/api/v1/processes|records|webhooks` with
  `Authorization: Bearer`
- **File I/O**: none
- **Subprocess**: none

## External Dependencies

- **Credentials**: `BlueflowCredential` (API key + server URL, Productivity
  category — shared with `blueflowAction`)
- **Services**: Blue Process v1 server (`github.com/Addval-Connect/blueprocess`);
  the call matrix lives in [`server/nodes/blueflow/_api.py`](../../../server/nodes/blueflow/_api.py)
- **Python packages**: `httpx`
- **Environment variables**: none

## Edge cases & known limits

- **Read-only fields are ignored on create**: `create_record` sends
  exactly `processId`/`name`/`startDate` — extra keys are ignored by the
  v1 API, so there is no `fields`-style payload on this surface.
- `start_date` is passed as-is — the node does not validate the ISO
  format; a malformed value degrades to a provider-side error.
- Blank string params are tolerated at the schema level; required-id
  validation happens in the shared matrix (one `NodeUserError` naming the
  id, or both ids joined with " y " when two are missing).
- If the API does not return JSON, `data` is the raw response text.
- **Wiring the pair**: `register_webhook` takes `webhook_url` +
  `events`; point `webhook_url` at the backend's
  `/webhook/{namespace}/{path}` and set `blueflowReceive`'s `path` +
  `filter` to match — see [`blueflowReceive`](../workflow_triggers/blueflowReceive.md).

## Related

- **Skills using this as a tool**: [`blueflow-tool-skill`](../../../server/skills/blueflow/blueflow-tool-skill/SKILL.md)
- **Other nodes that consume this output**: [`blueflowAction`](./blueflowAction.md)
  (the workflow twin — same matrix, operator-facing parameters),
  [`blueflowReceive`](../workflow_triggers/blueflowReceive.md) (the receiving
  side of the webhooks registered here)
- **Architecture docs**: [docs-internal/node-logic-flows/ai_tools/blueflowAction.md](./blueflowAction.md)
