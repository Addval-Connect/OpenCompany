# Outlook Mail Receive (`msMailReceive`)

| Field | Value |
|------|-------|
| **Category** | microsoft / trigger (class `group = ("microsoft", "trigger")`) |
| **Backend handler** | [`server/nodes/microsoft/mail_receive/__init__.py`](../../../server/nodes/microsoft/mail_receive/__init__.py) (`MailReceiveNode`, on `PollingTriggerNode`); ctx-free Graph helpers in [`_base.py`](../../../server/nodes/microsoft/_base.py) (`graph_get_raw`, `mark_message_read_raw`); base loop in [`services/plugin/polling.py`](../../../server/services/plugin/polling.py); canary registration in [`nodes/microsoft/__init__.py`](../../../server/nodes/microsoft/__init__.py) |
| **Tests** | [`server/tests/nodes/test_microsoft.py`](../../../server/tests/nodes/test_microsoft.py) |
| **Skill (if any)** | none |
| **Dual-purpose tool** | no (trigger) |

## Purpose

Fire when a new message appears in an Outlook mail folder. Microsoft Graph
has no push channel here, so the node polls `mailFolders/{folder}/messages`
on an interval, diffs the visible ids against the previous cycle, fetches
each new message and emits its summary. Three execution paths share the same
four hooks: the Temporal `PollingTriggerWorkflow` (deployed, canary type
`com.opencompany.msmail.message.received`), the legacy asyncio collector, and
an inline `execute()` override for the canvas Run button.

## Inputs (handles)

None - this is a trigger; it is the head of a run.

## Parameters

`MailReceiveParams`, `extra="ignore"`. No `displayOptions` on any field.

| Name | Type | Default | Required | displayOptions.show | Description |
|------|------|---------|----------|---------------------|-------------|
| `mailbox` | string | `""` | no | - | Shared mailbox address to watch; empty = `/me` |
| `only_unread` | bool | `true` | no | - | Adds `$filter=isRead eq false` |
| `from_filter` | string | `""` | no | - | Adds `from/emailAddress/address eq '<addr>'` (single quotes doubled) |
| `folder` | string | `inbox` | no | - | What to watch, three accepted forms: a well-known name (all 17 documented names, used verbatim, no Graph call), a raw Graph folder id (probed via `GET mailFolders/{id}`, returned verbatim), or a human display name (e.g. `Migración`) resolved case-insensitively against the mailbox's top-level folder listing. Resolution runs once in `setup_service`; the resolved id persists across Temporal cycles and `continueAsNew`. Subfolders are out of scope. |
| `mark_as_read` | bool | `false` | no | - | PATCH `isRead: true` after emitting |
| `poll_interval` | int (10..3600) | `60` | no | - | Seconds between cycles; clamped by `poll_interval_clamp` |

## Outputs (handles)

| Handle | Shape | Description |
|--------|-------|-------------|
| `output-main` | object | The summary dict from `_summarize` (plus `id` on the deployed paths) |

### Output payload (TypeScript shape)

The declared `MailReceiveOutput` model names the sender field `from_`, but
every path emits the raw `_summarize` dict without passing through
`_serialize_result` (the canvas path returns the dict from the `execute`
override; the deployed paths hand `fetch_detail`'s dict straight to the
queue / activity result). The wire key is therefore `from`:

```ts
{
  message_id: string;
  id?: string;                 // deployed paths only: stable dedup key (= message_id)
  conversation_id: string | null;
  from: string;                // sender address ("" when absent)
  from_name: string;
  to: string[];
  subject: string;
  body_preview: string;
  body: string;                // full body content
  received: string | null;     // receivedDateTime
  is_read: boolean | null;
  has_attachments: boolean | null;
  web_link: string | null;
}
```

## Logic Flow

```mermaid
flowchart TD
  subgraph deployed: poll.msMailReceive.v{version} activity / legacy coroutine
    D0[setup_service: resolve folder -- well-known verbatim, else GET base/mailFolders/folder probe, 404 falls to displayName listing; failure = NodeUserError config / MicrosoftGraphTransientError transient] --> D1[fetch_ids: GET base/mailFolders/folder/messages $select $top 25 + $filter or $orderby]
    D1 -- baseline_only --> D2[return events empty, seen_ids = current, resolved_folder]
    D1 --> D3[new_ids = current - prior_seen]
    D3 --> D4[per id: fetch_detail GET base/messages/id $select -> _summarize + id]
    D4 --> D5[post_emit: mark read if mark_as_read, failures logged]
    D5 --> D6[return events, seen_ids = current, resolved_folder]
    D6 --> D7[workflow merges resolved_folder into next cycle params -- persists across continueAsNew]
  end
  subgraph canvas Run: execute override
    C0[broadcast waiting status] --> C0b[resolve folder same as setup -- failure returns success false error envelope, no poll cycle runs]
    C0b --> C1[baseline fetch_ids, failure treated as empty]
    C1 --> C2[sleep poll_interval]
    C2 --> C3[fetch_ids; new_ids = current - seen]
    C3 -- none --> C4[seen = current] --> C2
    C3 -- some --> C5[pick next iter new_ids; seen = current]
    C5 --> C6[fetch_detail + post_emit + track usage read 1] --> C7[return success envelope with result = detail]
    C2 -- CancelledError --> C8[return success false, Cancelled by user]
  end
  T[every Graph call: ensure_fresh_microsoft_token -> httpx GET with Bearer; status >= 400 raises NodeUserError]
```

## Decision Logic

- **Query construction** (`_query`): `$select` =
  `id,subject,from,toRecipients,receivedDateTime,bodyPreview,body,isRead,
  hasAttachments,webLink,conversationId`, `$top = 25`. With `only_unread`
  and / or `from_filter` a `$filter` is sent and `$orderby` is dropped
  (Graph returns `InefficientFilter` for filter + orderby on different
  properties without the advanced-query header); with no filter,
  `$orderby=receivedDateTime desc`. Because the trigger dedups by id it does
  not depend on ordering.
- **Dedup / window**: `seen_ids` is rebased to the provider's current window
  every cycle (both the activity and the coroutine), so a message that
  leaves the 25-item window and re-enters it later fires again. On the
  baseline pass nothing is emitted.
- **Temporal activity** (`as_poll_activity`): `setup_service` failure
  re-raises (Temporal retry policy owns it) — but the error class matters
  (D-2): `NodeUserError` (folder not found / invalid shape / 400/403) is
  non-retryable and fails fast each cycle; `MicrosoftGraphTransientError`
  (401 after refresh / 429 / 5xx) retries under the activity policy's 3
  attempts; any exhausted cycle is logged and continued next interval, and
  the workflow broadcasts a `status: "error"` trigger update (see
  Broadcasts). A `fetch_detail` failure skips that id with a warning;
  `post_emit` failures are swallowed; the result is
  `{"events": [...], "seen_ids": list(current), "resolved_folder": params.folder}`.
- **Legacy coroutine** (`_build_poll_coroutine`): a `NodeUserError` setup
  failure ends the poller with a visible error log (configuration — no
  retry burn); any other setup exception is transient and retries with
  backoff 5/10/20/40/60 s (~2 min, six attempts) before ending the poller
  with an error log; baseline failure logs a warning and treats everything
  as new on the next cycle; per-cycle exceptions are logged and retried
  next interval.
- **Canvas Run** (`execute` override): folder resolution happens BEFORE the
  baseline try — a resolution failure returns
  `{success: False, error}` and no poll cycle ever runs (pre-fix it
  degraded to a warning and re-emitted already-delivered messages). It
  registers no `event_waiter`; instead
  it polls inline until the first cycle with new ids, then returns ONE
  message - `next(iter(new_ids))`, an arbitrary member of the set (the
  variable is named `newest_id` but set iteration is unordered). The
  remaining new ids are folded into `seen` and never emitted on that run.
  Cancellation returns `{success: False, error: "Cancelled by user"}`; any
  other exception outside the cycle returns `{success: False, error}`.
- **Folder resolution contract** (`resolve_mail_folder`, decision D-1(b)):
  well-known names (17 documented) return verbatim without any Graph call;
  anything else is probed as `GET {base}/mailFolders/{value}` (URL-encoded)
  — 200 returns the value verbatim, 404 falls to the top-level listing
  `$top=100, $select=id,displayName` following `@odata.nextLink` (max 50
  pages ≈ 5,000 folders), matching `displayName` case-insensitively. A
  matched row without an `id` raises not-found (never returns the display
  name). Resolution is idempotent: the returned id re-resolves via the
  probe. `user_id` defaults to the active namespace, never `"owner"`
  (R2 — a principal is not a namespace).
- **Auth**: `graph_get_raw` / `mark_message_read_raw` default their
  `user_id` to `"owner"` but every trigger call site passes the active
  namespace explicitly; `resolve_mail_folder` defaults to
  `get_active_namespace()` (R2). Ctx-free helpers issue plain `http`
  requests with a 30 s timeout; no stored tokens ->
  `PermissionError(provider="microsoft", reason="missing", auth="oauth2")`.
- **`_clamp_interval`**: non-numeric -> `default_poll_interval` (60);
  result clamped to 10..3600.

## Side Effects

- **Database writes**: canvas Run records one `api_usage_metrics` row
  (`service="microsoft_graph"`, action `read`, cost 0.0) when a message
  fires; the deployed paths record none. Token refresh persists new tokens
  via `auth_service.store_oauth_tokens`.
- **Broadcasts**: canvas Run sends `update_node_status(node_id, "waiting",
  {"message": "Waiting for Outlook mail (polling every Ns)...",
  "event_type": "ms_mail_received"}, workflow_id=...)`. Deployed status
  broadcasts come from the trigger manager / `PollingTriggerWorkflow`, which
  additionally broadcasts `status: "error"` (with the failure message) when
  a poll cycle exhausts its retry policy (R10).
- **External API calls**: at resolution time (setup / canvas start),
  `GET {base}/mailFolders/{folder}` (id probe) and
  `GET {base}/mailFolders?$top=100&$select=id,displayName` (plus
  `@odata.nextLink` pages) when the value is not an id; per cycle,
  `GET {base}/mailFolders/{folder}/messages`,
  `GET {base}/messages/{id}`, `PATCH {base}/messages/{id}` (`isRead: true`)
  on `https://graph.microsoft.com/v1.0` with `Authorization: Bearer`.
- **Mutation**: `mark_as_read` flips `isRead` on the source mailbox (the
  only write; best-effort, failure logged at WARNING).

## External Dependencies

- **Credentials**: `MicrosoftCredential` (`id = "microsoft"`, OAuth2,
  `Mail.ReadWrite` / `Mail.ReadWrite.Shared` scopes; `microsoft_client_id`
  and `microsoft_client_secret` api-key rows for refresh). Shared-mailbox
  polling needs Full Access on that mailbox.
- **Services**: Microsoft Graph v1.0; Temporal when deployed
  (`TaskQueue.TRIGGERS_POLL`; `register_canary_trigger_type("msMailReceive",
  "com.opencompany.msmail.message.received")` opts it into
  `PollingTriggerWorkflow`).
- **Python packages**: `httpx`, `pydantic`, `temporalio` (activity
  decorator on the deployed path).
- **Environment variables**: none read directly.

## Edge cases & known limits

- `$top` is fixed at 25: with `only_unread=true` (default) the window is
  the 25 most relevant unread messages in Graph's order; a burst of more
  than 25 new messages between cycles emits only the ones inside the window.
- Output key is `from`, not the `from_` declared on `MailReceiveOutput` -
  the model documents the shape but is not enforced on any path (contrast
  [`msMail`](./msMail.md), whose `read` op emits `from_`).
- `mark_as_read=true` combined with `only_unread=true` removes fired
  messages from the next window, which is the stable configuration; with
  `only_unread=false` and no `from_filter`, the window is the 25 newest
  messages and old ids churn out as mail arrives.
- The trigger never downloads attachments; it carries `has_attachments`
  and `message_id` so a downstream [`msMail`](./msMail.md)
  `download_attachments` can fetch them.
- Folder resolution covers top-level folders only (`childFolders` is out of
  scope); more than 100 top-level folders are covered by `@odata.nextLink`
  pagination (50-page cap). The listing round-trip is paid once per deploy
  start — the resolved id persists across Temporal cycles and
  `continueAsNew` (D-3) — and once per legacy poller start.
- Canvas Run returns one message per run and swallows the rest of that
  cycle's new ids.
- `event_type = "ms_mail_received"` is the legacy event-waiter key; the
  canvas path does not use the event waiter at all.

## Related

- **Consumers**: [`msMail`](./msMail.md) (`reply`, `download_attachments` on the emitted `message_id`)
- **Sibling pattern**: `googleGmailReceive` (same `PollingTriggerNode` hooks)
- **Architecture docs**: [Event Framework](../../event_framework.md), [Temporal Architecture](../../TEMPORAL_ARCHITECTURE.md), [Plugin System](../../plugin_system.md)
