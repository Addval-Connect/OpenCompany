---
name: blueflow-tool-skill
description: Operate the Blue Process workflow engine (Blueflow) — list processes, create records (expedientes), read stages with acceptance/rejection checklists, comment with evidence, complete or reject nodes, and manage webhooks.
allowed-tools: blueflow_tool
metadata:
  author: opencompany
  version: "1.0"
  category: productivity

---

# Blueflow Tool (Blue Process v1)

One tool exposing the Blue Process v1 API to an agent. Blue Process is
the business workflow engine behind the Blueflow deployment: **processes**
(sales, ops, lab, logistics flows) run as **records** — one per real-world
case — whose **stage nodes** carry instructions and checklists that a
human or an agent must satisfy before completing the stage.

## How It Works

This skill provides instructions for the **Blueflow — Tool de Agente**
node (`blueflowTool`). Connect it to an AI Agent's `input-tools` handle.
The API URL comes from the stored credential (the agent cannot retarget
it); auth is a Bearer API key linked to a real user, so every action is
attributed to that user and filtered by their visibility.

## Domain Model (30 seconds)

- **Process** — a flow definition, e.g. `P1 · Captura y calificación de prospectos`. It has an ordered set of **stages** (the design-time view).
- **Record (expediente)** — one running instance of a process, one per real case. `create_record` instantiates a process into a record.
- **Record nodes** — the live stages of a record. Status flow: `notStarted → pending → completed | rejected`. Nodes activate as the flow graph allows — completing one may activate several in parallel, or finish the whole record.
- **Terminators** — `success` / `fail` nodes end the flow; they are hidden from the API output. A `record.status` of `completed` or `rejected` means the flow reached one of them.
- **Attribution** — every complete/reject/comment is logged with `executedBy` = the API key's linked user.

## blueflow_tool Schema Fields

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| operation | string | Yes | One of the 13 operations below |
| process_id | string | If get_process / create_record | Process id (from `list_processes`) |
| record_id | string | If get_record, get_record_nodes, complete_node, reject_node, comment_node | Record id (from `list_records`) |
| node_id | string | If complete_node, reject_node, comment_node | Stage node id (from `get_record` / `get_record_nodes`) |
| webhook_id | string | If delete_webhook, test_webhook | Webhook id (from `list_webhooks`) |
| record_name | string | If create_record | Human name for the new record — make it identify the real case |
| start_date | string | No (create_record) | ISO `yyyy-mm-dd`; **defaults to today** |
| comment | string | comment_node, reject_node (**required**); complete_node (recommended) | Evidence, verdict or rejection reason |
| webhook_url | string | If register_webhook | Callback URL |
| events | list | No (register_webhook) | Event names to subscribe, e.g. `["record.created"]` |

## Operations

| Operation | Required fields | Returns |
|-----------|-----------------|---------|
| `list_processes` | — | Array of `{_id, name, description}` — the process catalogue |
| `get_process` | process_id | `{_id, name, description, stages[]}` — the design-time stage list |
| `list_records` | — | Array of records (100 most recent), each `{_id, name, process, status, startDate, nodes}` |
| `create_record` | process_id, record_name | `{recordId}` — 201 |
| `get_record` | record_id | `{_id, name, process, status, startDate, activeNodes[], completedNodes[], edges[]}` |
| `get_record_nodes` | record_id | Array of full stage payloads (visibility-filtered) |
| `comment_node` | record_id, node_id, comment | `{ok: true}` |
| `complete_node` | record_id, node_id | `{nodeId, nodeStatus, recordStatus, activatedNodes[]}` |
| `reject_node` | record_id, node_id, **comment** | Same shape as complete; record becomes `rejected` |
| `list_webhooks` | — | Array of registered webhooks |
| `register_webhook` | webhook_url | The created webhook |
| `delete_webhook` | webhook_id | Deletion confirmation |
| `test_webhook` | webhook_id | Fires a sample delivery |

## Reading a Record — the Payload That Matters

`get_record` is the work queue. Work only with `activeNodes`
(`status: pending`, `isActive: true`); `completedNodes` is history.

Each node carries:

| Field | Meaning |
|-------|---------|
| `name` | Stage name (Spanish in real data) |
| `description` | **The stage instructions** — what must be done and where (CRM, visit, call…) |
| `acceptanceCriteria[]` | Checklist that justifies **completing** the stage |
| `rejectionCriteria[]` | Checklist that justifies **rejecting** it |
| `assignedUserName` | Responsible person, when assigned |
| `plannedEndDate` / `duration` | Planned end date / duration in days |
| `dueDate` | Hard due date, when set |
| `status` | `notStarted`, `pending`, `completed`, `rejected` |

`edges[]` shows the flow graph and, once traversed, each edge's
`traversal.outcome` — useful to explain why a node is or isn't active.

## Stage Lifecycle — the Working Pattern

**1. Comment the evidence, then decide.** Never complete a stage silently:
first `comment_node` with what was actually done — concrete facts, data
and statements from the case, not adjectives. Then `complete_node`
(acceptance criteria met) or `reject_node` (rejection criteria met),
restating the verdict in the completion comment.

**2. Read the checklists literally.** `acceptanceCriteria` and
`rejectionCriteria` are the contract: address every item in the comment
before completing. If evidence is missing, report what is missing instead
of completing.

**3. Report what woke up.** `complete_node` returns `activatedNodes` —
the node ids that just became pending. Fetch `get_record` again to name
them. `recordStatus` in the response is `""` while the record keeps
running, and `completed` / `rejected` when the stage you just resolved
ended the whole flow.

**4. Qualification-style stages.** Some stages (e.g. a *Calificar* stage)
are explicit accept/reject gates: the description tells you what to
gather (discovery summary with the prospect's own data and figures), the
acceptance criteria define a qualified case, and the rejection criteria
define a discarded one (price-only interest, no portfolio fit, unresolved
dissatisfaction). Write the verdict and the reasons, then complete or
reject accordingly.

## Creating Records

```
create_record: process_id="…", record_name="Cotización Acme — línea relleno"
```

- `start_date` defaults to today; pass it explicitly for backdated cases.
- The API accepts exactly `processId`, `name`, `startDate` — extra keys
  are ignored, so don't try to seed fields at creation.
- Creating a record may send inbox notifications to the users assigned to
  its first stages — create deliberately, not speculatively.
- There is **no delete operation**: a test or mistaken record must be
  removed from the Blueflow UI.

## Listing Records

`list_records` returns the 100 most recent records with their `status`
(`in_progress`, `completed`, `rejected`). **The `?status=` query filter is
documented upstream but not implemented** — filter the returned array
client-side instead of expecting the API to do it.

## Webhooks

Register with a public `webhook_url` and the events to subscribe
(e.g. `["record.created"]`); Blueflow POSTs the event JSON to that URL.
`test_webhook` fires a sample delivery; `delete_webhook` removes it. The
OpenCompany side receives these on the `blueflowReceive` trigger.

## Errors and Gotchas

| Symptom | Cause | Fix |
|---------|-------|-----|
| `400 'X' es requerido para <op>` | Missing id or comment named in the message | Fill it and retry |
| `400 processId, name and startDate required` | create_record without one of the three | They all come from the tool's flat fields |
| `401 Invalid API key` | Key revoked or expired | Reconnect the credential |
| `403 … visibilidad` / empty node lists | Non-admin keys only see stages matching their user's area/role rule | Use an admin-linked key for full visibility |
| `404 Record not found` | Wrong record_id or record from another organization | Re-list records |
| Node refuses to complete | Stage not active yet (`notStarted`) — a predecessor must finish first | Re-read `get_record` and work the active nodes |

## Worked Example (real P1 flow)

**Qualify an incoming lead and advance the flow:**

```json
{"operation": "list_records"}
```
→ pick the record, then:
```json
{"operation": "get_record", "record_id": "6b201dca…"}
```
→ `activeNodes` shows *Calificar* (pending). Comment the discovery:
```json
{"operation": "comment_node", "record_id": "6b201dca…", "node_id": "6b048e…8864",
 "comment": "Descubrimiento realizado: el prospecto necesita automatizar su
 facturación (calza con ERP de Addval); el costo manual actual es 12 hrs/semana
 según lo afirmado por ellos."}
```
→ acceptance criteria met, so complete with the verdict:
```json
{"operation": "complete_node", "record_id": "6b201dca…", "node_id": "6b048e…8864",
 "comment": "Calificación: APROBADO. Necesidad calzada con ERP; disposición a invertir confirmada."}
```
→ report the response: `nodeStatus: completed`, `recordStatus: ""`
(the record continues), next stages activated. When the last stage is a
flow gate, completing it can end the record (`recordStatus: completed`).

**Rejecting a case** (e.g. price-only interest, no portfolio fit):
```json
{"operation": "reject_node", "record_id": "…", "node_id": "…",
 "comment": "Rechazo: el interés se plantea solo por precio; la necesidad no
 calza con ningún servicio del portafolio."}
```
→ `recordStatus: rejected` immediately; the rejection reason is mandatory
and audited under the key's user.
