# Microsoft To Do (`msTodo`)

| Field | Value |
|------|-------|
| **Category** | microsoft |
| **Backend handler** | [`server/nodes/microsoft/todo/__init__.py`](../../../server/nodes/microsoft/todo/__init__.py) — `TodoNode`; dispatched via `BaseNode.execute()` + the `@Operation("dispatch")` method |
| **Tests** | [`server/tests/nodes/test_microsoft.py`](../../../server/tests/nodes/test_microsoft.py) |
| **Skill (if any)** | [`server/skills/productivity_agent/ms-todo-skill/SKILL.md`](../../../server/skills/productivity_agent/ms-todo-skill/SKILL.md) |
| **Dual-purpose tool** | yes — tool name `ms_todo` |

## Purpose

Manages Microsoft To Do via Microsoft Graph (list folders and tasks:
create/list/update/complete/delete) from a workflow or as an AI Agent tool.
To Do lives under the signed-in user (`/me/todo`): unlike Mail and Calendar
there is no shared-mailbox routing — Graph exposes To Do per account and
shared lists are not part of the v1.0 surface.

## Inputs (handles)

| Handle | Connection type | Required | Purpose |
|--------|-----------------|----------|---------|
| `input-main` | main | no | Upstream data (not injected into this node's params) |

## Parameters

| Name | Type | Default | Required | displayOptions.show | Description |
|------|------|---------|----------|---------------------|-------------|
| `operation` | Literal (8 ops) | `list_tasks` | yes | - | `list_lists` / `create_list` / `delete_list` / `create_task` / `list_tasks` / `update_task` / `complete_task` / `delete_task` |
| `list_id` | string | `""` | yes except `list_lists`/`create_list` | task ops, not `create_list` | Target list — obtained from `list_lists`. The handler requires it for `delete_list` too |
| `list_name` | string | `""` | yes (`create_list`) | `create_list` | New list name |
| `title` | string | `""` | yes (`create_task`) | `create_task` | Task title |
| `body` | string | `""` | no | `create_task` | Task body (always Text) |
| `due_date` | string | `""` | no | `create_task` | Due date ISO (`2026-08-10T17:00:00`) |
| `timezone` | string | `UTC` | no | `create_task` | Due-date timezone |
| `importance` | Literal low/normal/high | `normal` | no | `create_task` | Importance (only sent if ≠ normal) |
| `show_completed` | bool | `false` | no | `list_tasks` | Include completed tasks (`$filter status ne 'completed'` when false) |
| `max_results` | int | `25` | no | `list_tasks` | 1-100 (`$top`, `$orderby createdDateTime desc`) |
| `task_id` | string | `""` | yes (update/complete/delete) | task target ops | Target task |
| `update_title` | string | `""` | no | `update_task` | New title |
| `update_body` | string | `""` | no | `update_task` | New body (Text) |
| `update_due_date` | string | `""` | no | `update_task` | New due date (ISO) |
| `update_status` | Literal | `""` | no | `update_task` | `notStarted` / `inProgress` / `completed` / `waitingOnOthers` / `deferred` |

## Outputs (handles)

| Handle | Shape | Description |
|--------|-------|-------------|
| `output-main` | object | One shape per operation (optional fields depending on op) |

### Output payload (TypeScript shape)

```ts
{
  operation: string;
  // list_lists / list_tasks
  lists?: Array<{ list_id: string; list_name: string; is_owner?: boolean }>;
  tasks?: Array<{ task_id: string; title: string; status: string;
                  importance: string; due?: string; created?: string; body: string }>;
  count?: number;
  // create_list
  list_id?: string; list_name?: string;
  // task ops
  task_id?: string; title?: string; due?: string;
  importance?: string; status?: string; completed?: boolean; deleted?: boolean;
}
```

## Logic Flow

```mermaid
flowchart TD
  A[Receive params] --> B{operation}
  B -- list_lists --> C[GET /me/todo/lists $top=100]
  B -- create_list --> D{list_name?} -- empty --> Z[NodeUserError]
  B -- task ops --> E{list_id? task_id?} -- missing --> Z
  D -- ok --> F[POST /me/todo/lists]
  E -- ok --> G[GET/PATCH/DELETE /me/todo/lists/{id}/tasks/...]
  C --> H[track_microsoft_usage]
  F --> H
  G --> H
  H --> I[Return typed summary]
```

## Decision Logic

- **Per-operation validation**: `create_list` requires `list_name`; task
  operations require `list_id` (+ `task_id` for update/complete/delete), and
  `delete_list` also requires `list_id` (only `list_lists`/`create_list` are
  exempt) — actionable messages («call list_lists first»).
- **`update_task`**: patches only the present `update_*` fields; none →
  `NodeUserError("No update fields provided")`.
- **`create_task`**: `importance` only sent if ≠ `normal`; `body` always
  `contentType: "Text"`.
- **`list_tasks`**: `$filter status ne 'completed'` unless `show_completed`;
  `$top` clamped to 100.
- **Error paths**: unknown op → `NodeUserError`; Graph errors surface from
  `graph_request`: one forced token refresh + retry on 401, then every
  status ≥ 400 (429/5xx included) raises `NodeUserError` — which Temporal
  does NOT retry (`NON_RETRYABLE_ERROR_TYPES`). `MicrosoftGraphTransientError`
  exists but today only the mail-folder probe uses it, not `graph_request`.

## Side Effects

- **Database writes**: Microsoft usage tracking (`todo_list` / `todo_create` /
  `todo_update` / `todo_delete`) via `track_microsoft_usage`
- **Broadcasts**: standard node-executor broadcasts
- **External API calls**: Graph `/me/todo/lists[/{id}[/tasks[/{id}]]]` with
  bearer token
- **File I/O**: none
- **Subprocess**: none

## External Dependencies

- **Credentials**: `MicrosoftCredential` (Graph token; automatic refresh in
  `_base.graph_request`)
- **Services**: Microsoft Graph v1.0 (`/me/todo`)
- **Python packages**: via `_base.graph_request` (httpx)
- **Environment variables**: scope `Tasks.ReadWrite` declared in
  `server/config/microsoft_apis.json`

## Edge cases & known limits

- No shared mailbox nor shared lists: always `/me/todo` of the signed-in user.
- `list_lists` paginates at `$top=100` with no `@odata.nextLink` — more than
  100 lists are truncated.
- `complete_task` is a PATCH of `status: "completed"` (not a dedicated
  endpoint).
- The task body is always plain text (`Text`), never HTML.
- Panel gap (code bug, not this card's contract): the model's
  `displayOptions` does not reveal `list_id` for `delete_list`, so the panel
  hides a field the handler requires.

## Related

- **Skills using this as a tool**: [`server/skills/productivity_agent/ms-todo-skill/SKILL.md`](../../../server/skills/productivity_agent/ms-todo-skill/SKILL.md)
- **Other nodes that consume this output**: agents via `input-tools`
- **Architecture docs**: [docs-internal/node-logic-flows/microsoft/msMail.md](./msMail.md)
  (operation-matrix pattern)
