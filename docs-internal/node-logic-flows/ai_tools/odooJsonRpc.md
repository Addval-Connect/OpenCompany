# Odoo JSON-RPC (`odooJsonRpc`)

| Field | Value |
|------|-------|
| **Category** | tool / ai |
| **Backend handler** | [`server/nodes/tool/odoo_jsonrpc/__init__.py`](../../../server/nodes/tool/odoo_jsonrpc/__init__.py) — `OdooJsonRpcNode` (ToolNode); dispatched via `BaseNode.execute()` + the `@Operation("query")` method |
| **Tests** | [`server/tests/nodes/test_odoo_jsonrpc_tool_args.py`](../../../server/tests/nodes/test_odoo_jsonrpc_tool_args.py) |
| **Skill (if any)** | [`odoo-rpc-transporte/SKILL.md`](../../../server/skills/odoo_impl/odoo-rpc-transporte/SKILL.md), [`taxonomia-errores-odoo/SKILL.md`](../../../server/skills/odoo_impl/taxonomia-errores-odoo/SKILL.md), [`introspeccion-odoo-solo-lectura/SKILL.md`](../../../server/skills/odoo_impl/introspeccion-odoo-solo-lectura/SKILL.md) — all declare `allowed-tools: odoo_jsonrpc`; the node is the only Odoo read/write path of those flows |
| **Dual-purpose tool** | yes — tool name `odoo_jsonrpc` (output handle only, no input handle; `tool_schema_locked = True`) |

## Purpose

Calls the Odoo ORM over JSON-RPC (`https://<host>/jsonrpc`, service `object`)
from a workflow or from an AI Agent as a tool. The operator configures ONE
instance in the panel (host, db, username, api_key); the model only picks the
business call (model + method + domain/ids/values) and can optionally pass a
full per-call connection override. It is the node with which the Odoo migration
flows (ArmandoOdoo, ArmandoMigrador) read and write on client instances.

## Inputs (handles)

| Handle | Connection type | Required | Purpose |
|--------|-----------------|----------|---------|
| — | — | — | No input handle: the node is tool-only (`ui_hints.isToolPanel`, `hideRunButton`); the call is made by the agent connected to the `output-tool` handle |

## Parameters

| Name | Type | Default | Required | displayOptions.show | Description |
|------|------|---------|----------|---------------------|-------------|
| `host` | string | `""` | yes (panel) | - | Odoo hostname WITHOUT scheme or path; the node calls `https://<host>/jsonrpc` |
| `db` | string | `""` | yes (panel) | - | Odoo database name |
| `username` | string | `""` | yes (panel) | - | Odoo login (usually the account email) |
| `api_key` | string | `""` | yes (panel) | - | API key / password for the JSON-RPC login (`secret`) |
| `timeout` | int | `60` | no | - | HTTP timeout in seconds (1-600); also applied to override calls |

Tool input schema (what the model sees, `extra="forbid"`): `model` (required),
`method` (Literal: `search_read` / `read` / `search` / `search_count` /
`create` / `write` / `unlink` / `fields_get` / `load` / `call`), `method_name`,
`domain`, `fields`, `ids`, `values`, `limit` (≤1000), `offset`, `order`,
`args`, `kwargs` — plus the optional `host`/`db`/`username`/`api_key` override.

## Outputs (handles)

| Handle | Shape | Description |
|--------|-------|-------------|
| `output-tool` | object | On success `{ok: true, model, method, result}` toward the agent (role: tools); every RPC/config failure raises `NodeUserError` instead |

### Output payload (TypeScript shape)

```ts
// success (the only shape `query` returns — failures raise NodeUserError)
{
  ok: true;
  model: string;
  method: string;
  result: unknown;           // rows / ids / count / fields_get, depending on method
}
// tool-boundary error shape: the agent receives a flat {"error": "<string>"}
// (no ok/model/method, no structured error object)
```

## Logic Flow

```mermaid
flowchart TD
  A[Model picks model+method+args] --> B{Connection override?}
  B -- complete (host+db+user+key) --> C[Use override]
  B -- absent --> D[Use node persisted config]
  B -- partial --> X[ValidationError: atomic override]
  C --> E[https://host/jsonrpc — login uid]
  D --> E
  E --> F[service=object: method with built args]
  F -- HTTP/transport error --> X2[NodeUserError with host in message]
  F -- JSON-RPC error --> X3[NodeUserError: Odoo error: msg]
  F -- ok --> G[Return {ok: true, result}]
```

## Decision Logic

- **Atomic override**: all 4 connection fields (`host`,`db`,`username`,
  `api_key`) come together or not at all — a partial override fails the
  `@model_validator` of `OdooJsonRpcToolInput` with `ValueError`, which
  the boundary returns as `{"error": ..., "error_type":
  "ValidationError"}` (not `NodeUserError`). A hallucinated host can
  never pair with another instance's persisted credentials.
- **`timeout`**: always from the panel (operational knob, not instance
  identity).
- **`load` vs `create`**: for rows with external id, `load` is idempotent
  (re-running updates) and registers the xmlid in `ir.model.data`; `create`
  does not register xmlid and hand-writing it fails with duplicate-key on the
  second run. For `load`, `fields` is the import header (first entry `'id'`,
  relational columns `<field>/id`) and `values` are rows of strings
  (everything string, including numbers and `'1'`/`'0'`).
- **`method='call'`**: arbitrary Odoo method via `method_name` +
  `args`/`kwargs` positional; the ORM helpers ignore `args` except
  `fields_get`, which re-sends them positionally. `call` can run mutators
  too — it is part of the write surface.
- **Error paths**: transport/HTTP non-200/non-JSON response/JSON-RPC error →
  all `NodeUserError` with the host or the Odoo message in the text (visible
  operator failure, no retries). `OdooJsonRpcOutput(ok=False, ...)` is never
  constructed — there is no `{ok: false}` return path.

## Side Effects

- **Database writes**: on the target Odoo instance (`create`/`write`/`unlink`/
  `load`/`call` — `call` can run arbitrary mutators). No backend-side usage
  tracking: `ToolNode` only serializes the result.
- **Broadcasts**: standard node-executor broadcasts
- **External API calls**: `POST https://<host>/jsonrpc` (login + ORM call per
  execution)
- **File I/O**: none
- **Subprocess**: none

## External Dependencies

- **Credentials**: the node panel ones (`api_key` marked secret) or the
  per-call override ones; does not use the credentials modal
- **Services**: Odoo instance reachable over HTTPS (JSON-RPC 2.0, services
  `common`/`db`/`object`)
- **Python packages**: `httpx`
- **Environment variables**: none

## Edge cases & known limits

- The override host goes through the same sanitization as the panel one
  (scheme/path stripped, single hostname) — pasting a full URL into the field
  works.
- `limit` capped at 1000 per call; paginate with `offset`.
- A partial override (e.g. host without api_key) is rejected before
  connecting.
- A call WITHOUT the override uses the persisted config as-is — the lock only
  covers override calls (extending the lock to non-override calls is pending;
  tracked in the PR/issue, not frozen here).
- `call` with custom methods is the model's responsibility: positional args
  pass through as-is.

## Related

- **Skills using this as a tool**: [`odoo-rpc-transporte/SKILL.md`](../../../server/skills/odoo_impl/odoo-rpc-transporte/SKILL.md)
  (operator core), [`taxonomia-errores-odoo/SKILL.md`](../../../server/skills/odoo_impl/taxonomia-errores-odoo/SKILL.md),
  [`introspeccion-odoo-solo-lectura/SKILL.md`](../../../server/skills/odoo_impl/introspeccion-odoo-solo-lectura/SKILL.md)
- **Other nodes that consume this output**: any agent with `output-tool` →
  `input-tools`
- **Architecture docs**: [docs-internal/node-logic-flows/README.md](../README.md)
