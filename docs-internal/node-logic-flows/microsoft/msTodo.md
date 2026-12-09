# Microsoft To Do (`msTodo`)

| Field | Value |
|------|-------|
| **Category** | microsoft |
| **Backend handler** | [`server/nodes/microsoft/todo/__init__.py`](../../../server/nodes/microsoft/todo/__init__.py) — `TodoNode`; dispatched via `BaseNode.execute()` + the `@Operation("dispatch")` method |
| **Tests** | [`server/tests/nodes/test_microsoft.py`](../../../server/tests/nodes/test_microsoft.py) |
| **Skill (if any)** | [`server/skills/productivity_agent/ms-todo-skill/SKILL.md`](../../../server/skills/productivity_agent/ms-todo-skill/SKILL.md) |
| **Dual-purpose tool** | yes — tool name `ms_todo` |

## Purpose

Gestiona Microsoft To Do vía Microsoft Graph (carpetas de listas y tareas: crear/listar/actualizar/completar/eliminar) desde un workflow o como herramienta de un AI Agent. To Do vive bajo el usuario firmado (`/me/todo`): a diferencia de Mail y Calendar no hay routing a buzón compartido — Graph expone To Do por cuenta y las listas compartidas no forman parte de la superficie v1.0.

## Inputs (handles)

| Handle | Connection type | Required | Purpose |
|--------|-----------------|----------|---------|
| `input-main` | main | no | Upstream data (no se inyecta en los params de este nodo) |

## Parameters

| Name | Type | Default | Required | displayOptions.show | Description |
|------|------|---------|----------|---------------------|-------------|
| `operation` | Literal (8 ops) | `list_tasks` | yes | - | `list_lists` / `create_list` / `delete_list` / `create_task` / `list_tasks` / `update_task` / `complete_task` / `delete_task` |
| `list_id` | string | `""` | sí salvo list ops | task ops, `create_list` no | Lista destino — se obtiene de `list_lists` |
| `list_name` | string | `""` | sí (`create_list`) | `create_list` | Nombre de la lista nueva |
| `title` | string | `""` | sí (`create_task`) | `create_task` | Título de la tarea |
| `body` | string | `""` | no | `create_task` | Cuerpo de la tarea (siempre Text) |
| `due_date` | string | `""` | no | `create_task` | Vencimiento ISO (`2026-08-10T17:00:00`) |
| `timezone` | string | `UTC` | no | `create_task` | Timezone del vencimiento |
| `importance` | Literal low/normal/high | `normal` | no | `create_task` | Importancia (solo se envía si ≠ normal) |
| `show_completed` | bool | `false` | no | `list_tasks` | Incluir tareas completadas (`$filter status ne 'completed'` si false) |
| `max_results` | int | `25` | no | `list_tasks` | 1-100 (`$top`, `$orderby createdDateTime desc`) |
| `task_id` | string | `""` | sí (update/complete/delete) | task target ops | Tarea destino |
| `update_title` / `update_body` / `update_due_date` / `update_status` | string/Literal | `""` | no | `update_task` | Campos a parchear (los presentes se envían) |

## Outputs (handles)

| Handle | Shape | Description |
|--------|-------|-------------|
| `output-main` | object | Un shape por operación (campos opcionales según op) |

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
  B -- create_list --> D{¿list_name?} -- vacío --> Z[NodeUserError]
  B -- task ops --> E{¿list_id? ¿task_id?} -- faltan --> Z
  D -- ok --> F[POST /me/todo/lists]
  E -- ok --> G[GET/PATCH/DELETE /me/todo/lists/{id}/tasks/...]
  C --> H[track_microsoft_usage]
  F --> H
  G --> H
  H --> I[Return resumen tipado]
```

## Decision Logic

- **Validación por operación**: `create_list` exige `list_name`; las operaciones de tarea exigen `list_id` (+ `task_id` para update/complete/delete) — mensajes accionables («call list_lists first»).
- **`update_task`**: parchea solo los campos `update_*` presentes; sin ninguno → `NodeUserError("No update fields provided")`.
- **`create_task`**: `importance` solo se envía si ≠ `normal`; `body` siempre `contentType: "Text"`.
- **`list_tasks`**: `$filter status ne 'completed'` salvo `show_completed`; `$top` acotado a 100.
- **Error paths**: op desconocida → `NodeUserError`; errores de Graph suben desde `graph_request` (token 401 tras refresh / 429 / 5xx → error transitorio por la clase de error del PR #82).

## Side Effects

- **Database writes**: tracking de uso Microsoft (`todo_list` / `todo_create` / `todo_update` / `todo_delete`) vía `track_microsoft_usage`
- **Broadcasts**: estándar del executor de nodos
- **External API calls**: Graph `/me/todo/lists[/{id}[/tasks[/{id}]]]` con bearer token
- **File I/O**: ninguna
- **Subprocess**: ninguno

## External Dependencies

- **Credentials**: `MicrosoftCredential` (token Graph; refresh automático en `_base.graph_request`)
- **Services**: Microsoft Graph v1.0 (`/me/todo`)
- **Python packages**: via `_base.graph_request` (httpx)
- **Environment variables**: scope `Tasks.ReadWrite` declarado en `server/config/microsoft_apis.json`

## Edge cases & known limits

- Sin buzón compartido ni listas compartidas: siempre `/me/todo` del usuario firmado.
- `list_lists` pagina a `$top=100` sin `@odata.nextLink` — más de 100 listas se truncan.
- `complete_task` es un PATCH de `status: "completed"` (no un endpoint dedicado).
- El cuerpo de la tarea es siempre texto plano (`Text`), nunca HTML.

## Related

- **Skills using this as a tool**: `server/skills/productivity_agent/ms-todo-skill/SKILL.md`
- **Other nodes that consume this output**: agentes vía `input-tools`
- **Architecture docs**: [docs-internal/node-logic-flows/microsoft/msMail.md](./msMail.md) (patrón de matriz de operaciones)
