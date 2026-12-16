# JEV (`jev`)

| Field | Value |
|------|-------|
| **Category** | ai_agents (group `model`/`tool`) |
| **Backend handler** | [`server/nodes/model/jev/__init__.py`](../../../server/nodes/model/jev/__init__.py) — `JevNode`; dispatched via `BaseNode.execute()` + the `@Operation("evaluate")` method |
| **Tests** | [`server/tests/nodes/test_jev.py`](../../../server/tests/nodes/test_jev.py) |
| **Skill (if any)** | [`server/skills/decision/jev-decisions/SKILL.md`](../../../server/skills/decision/jev-decisions/SKILL.md), [`server/skills/odoo_impl/jev-decisiones-agentes/SKILL.md`](../../../server/skills/odoo_impl/jev-decisiones-agentes/SKILL.md), [`server/skills/odoo_impl/jev-decisiones-coordinador/SKILL.md`](../../../server/skills/odoo_impl/jev-decisiones-coordinador/SKILL.md) |
| **Dual-purpose tool** | yes — tool name `jev` (keeps both canvas handles: state/answers flow through the graph in addition to being an agent call) |

## Purpose

TypeSafe's **System One** decision model (JEV) as a node + tool: instead of
generating strings, it evaluates a *state* against *typed questions* (the three
primitives `choice` / `score` / `noul`) and returns structured, type-safe
answers with calibrated probability and confidence. No parsing layer: answers
land directly in the workflow branching. Deliberately NOT registered as a chat
LLM provider (it renounces string generation — it cannot be an agent's chat
model); it appears in the model catalog and in the credentials modal.

## Inputs (handles)

| Handle | Connection type | Required | Purpose |
|--------|-----------------|----------|---------|
| `input-main` | main | no | Canvas convention (state travels via params) |

## Parameters

| Name | Type | Default | Required | displayOptions.show | Description |
|------|------|---------|----------|---------------------|-------------|
| `state` | string | — (min 1) | yes | - | State to evaluate: plain text, or serialized JSON (dict/array is sent structured) |
| `questions` | string (JSON) | — (min 2) | yes | - | Object `{id: {type, instructions, criteria?}}` — types: `choice` (criteria map ≤255), `score` (array of 2-10 levels), `noul` (yes/no) |
| `jev_model` | string | `jev-latest` | no | - | Model id (`jev-latest` follows the flagship; `jev-1.14` pins a version) — NOT named `model` to avoid the params-panel magic |
| `provider` | Literal typesafe/openrouter | `openrouter` | no | - | Who answers: OpenRouter (System One SDK-compatible, key openrouter.ai) or TypeSafe direct (console.typesafe.ai) — same question contract |

## Outputs (handles)

| Handle | Shape | Description |
|--------|-------|-------------|
| `output-main` | object | Flattened typed answers for direct branching |

### Output payload (TypeScript shape)

```ts
{
  model: string;
  answers: Record<string, Record<string, unknown>>;  // raw API shape
  decisions: Record<string, unknown>;   // choice: label | score: number (may fall between levels) | noul: prob 0-1
  confidence: Record<string, number>;   // choice/score (noul IS a probability: no confidence)
  probabilities: Record<string, Record<string, number>>;
  legends?: Record<string, Record<string, string>>;
  input_tokens?: number;
  output_tokens?: number;
}
```

## Logic Flow

```mermaid
flowchart TD
  A[Receive state + questions] --> B[Parse questions JSON]
  B -- invalid --> Z[NodeUserError: char + msg + see jev-decisions]
  B -- ok --> C[Validate choice/score/noul types + criteria]
  C -- malformed --> Z2[NodeUserError actionable per question]
  C -- ok --> D[POST {provider}/v1/systemone]
  D -- 429/529 --> E[Sleep 1s + one retry]
  E -- 429/529 again --> Z3[HTTP error bubbles up]
  D -- timeout 30s --> Z4[NodeUserError: retry the workflow]
  D -- 401 --> Z5[NodeUserError: connect credential]
  D -- ok --> F[Flatten answers: decisions/confidence/probabilities/legends]
  F --> G[Return JevOutput]
```

## Decision Logic

- **`questions` is a JSON string** (flat contract for the tool schema); parsed
  + validated with fast failure and actionable messages — a malformed question
  is an operator error, not a retryable API failure.
- **`choice`**: `criteria` map `{option: description}` (max 255; a list of
  labels is converted to `{label: null}`); `score`: ordered array of 2-10 level
  descriptions; `noul`: optional `{true, false}` criteria.
- **`state`**: if it starts with `{`/`[` and parses as dict/list, it travels
  structured; otherwise as a raw string.
- **`provider`**: typed as `Literal["typesafe", "openrouter"]` — Pydantic
  rejects any other value with a validation error before the request is built
  (there is no runtime fallback to a default provider).
- **Retry**: exactly ONE polite retry on 429/529 (sleep 1s).
- **Error paths**: timeout (30s) / HTTP / 401 / ≥400 with extracted detail →
  all `NodeUserError` (visible failure, no infinite retries); a non-dict
  `answers` payload → `NodeUserError`.
- **Malformed answers**: three distinct behaviors. `_flatten_answers`
  skips answer entries whose type is unknown (silently dropped) and
  omits entries that are not dicts; a falsy `answers` (`[]`, `""`, `0`,
  `None`) becomes `{}` via `data.get("answers") or {}` — no raise; a
  truthy non-dict `answers` payload is rejected before flattening with
  `NodeUserError` ("TypeSafe returned a malformed answers payload."); and
  a dict `answers` whose *entries* are not dicts raises `ValidationError`
  at `JevOutput` construction (those same entries are omitted by
  `_flatten_answers`). Dropping only affects incomplete entries of
  otherwise well-shaped responses: the call succeeds with incomplete
  `decisions`, but malformed entries are not guaranteed to be silently
  dropped.
- **Cost**: the `evaluate` op declares `cost={"service": "jev", "action":
  "system_one", "count": 1}` — declared metadata only; no executor consumes
  `OperationSpec.cost` today.

## Side Effects

- **Database writes**: none (the op's declared `cost` is metadata; nothing
  writes usage metrics on this path)
- **Broadcasts**: standard node-executor broadcasts
- **External API calls**: `POST https://openrouter.ai/api/v1/systemone` or
  `POST https://api.typesafe.ai/v1/systemone` (bearer); the TypeSafe
  credential probe lists `GET /v1/models` with fallback to a minimal evaluation
  (one `noul` question)
- **File I/O**: none
- **Subprocess**: none

## External Dependencies

- **Credentials**: `OpenRouterCredential` (default) or `TypesafeCredential`
  (console.typesafe.ai/keys)
- **Services**: OpenRouter System One surface / TypeSafe API
- **Python packages**: `httpx`
- **Environment variables**: none

## Edge cases & known limits

- `jev-router` (OpenRouter's *chat* routing model) does NOT answer through
  this node.
- `score` may return a between-levels value (probability-weighted) — do not
  assume integers.
- Typical calls: 70-500ms; the node timeout is 30s.
- Atomic questions (one judgment per question) and compose in code — the
  `jev-decisions` skill teaches the contract and composition patterns.

## Related

- **Skills using this as a tool**: [jev-decisions](../../../server/skills/decision/jev-decisions/SKILL.md),
  [jev-decisiones-agentes](../../../server/skills/odoo_impl/jev-decisiones-agentes/SKILL.md),
  [jev-decisiones-coordinador](../../../server/skills/odoo_impl/jev-decisiones-coordinador/SKILL.md)
- **Other nodes that consume this output**: any downstream branching node /
  agents via `input-tools`
- **Architecture docs**: [docs-internal/node-logic-flows/ai_agents/aiAgent.md](./aiAgent.md)
  (contrast: JEV does not generate text)
