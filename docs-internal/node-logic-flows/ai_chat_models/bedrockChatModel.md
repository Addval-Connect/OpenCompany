# Claude on Bedrock (`bedrockChatModel`)

| Field | Value |
|------|-------|
| **Category** | ai_chat_models |
| **Backend handler** | [`server/nodes/model/bedrock_chat_model/__init__.py`](../../../server/nodes/model/bedrock_chat_model/__init__.py) (dispatch via `BaseNode.execute()` -> `@Operation("chat")` in [`server/nodes/model/_base.py`](../../../server/nodes/model/_base.py)) |
| **AI service** | [`server/services/ai.py::AIService.execute_chat`](../../../server/services/ai.py) |
| **Tests** | [`server/tests/test_chat_model_dual_purpose.py`](../../../server/tests/test_chat_model_dual_purpose.py) (tool wiring), [`server/tests/llm/test_bedrock_provider.py`](../../../server/tests/llm/test_bedrock_provider.py) (provider) |
| **Skill (if any)** | [`server/skills/assistant/advisor/SKILL.md`](../../../server/skills/assistant/advisor/SKILL.md) (declares `allowed-tools: … bedrock_chat_model …`; teaches the advisor pattern) |
| **Dual-purpose tool** | yes — tool name `bedrock_chat_model` (advisor: a stronger model that guides the agent's reasoning) |

## Purpose

Anthropic Claude served by AWS Bedrock — billed through AWS, with region-scoped
inference profile ids (`us.anthropic.*`). Same knobs as the first-party Claude
node (`anthropicChatModel`) with two differences: `top_k` is not carried over
(declared there but read by nothing on the execution path, and rejected by the
4.7+ generations), and the inherited `top_p` field is inert — `AIService.execute_chat`
never reads it. Brings the extended-thinking knobs.

## Inputs (handles)

| Handle | Connection type | Required | Purpose |
|--------|-----------------|----------|---------|
| `input-main` | main | no | Upstream data; not consumed directly |

## Parameters

| Name | Type | Default | Required | displayOptions.show | Description |
|------|------|---------|----------|---------------------|-------------|
| `prompt` | string | `""` | yes | - | User message |
| `system_prompt` | string | `""` | no | - | System prompt |
| `model` | string | `""` (injected) | no | - | Bedrock inference profile id (`us.anthropic.*`) |
| `temperature` | number\|null | `null` | no | - | |
| `max_tokens` | number\|null | `null` | no | - | |
| `top_p` | number\|null | `1.0` | no | - | Inert on this node: declared via the inherited `ChatModelParams` but `AIService.execute_chat` never reads it |
| `thinking_enabled` | boolean | `false` | no | - | Claude extended thinking |
| `thinking_budget` | number\|null | `2048` | no | `thinking_enabled=[true]` | 1024-16000 |
| `api_key` | string\|null | `null` (injected) | no | - | `auth_service.get_api_key('bedrock', 'default')` |

(No `top_k` — design decision documented on `BedrockChatModelParams`. `top_p`
is still declared by the inherited base but is equally unread.)

## Outputs (handles)

| Handle | Shape | Description |
|--------|-------|-------------|
| `output-model` | object | Model output; standard envelope payload |

### Output payload (TypeScript shape)

```ts
{
  response: string;
  thinking: string | null;     // Claude extended thinking content, if enabled
  thinking_enabled: boolean;
  model: string;
  provider: 'bedrock';
  finish_reason: string;
  timestamp: string;
  input: { prompt: string; system_prompt: string };
}
```

Wrapped in `{ success, node_id, node_type, result, execution_time }`.

## Logic Flow

```mermaid
flowchart TD
  A[Receive params] --> B[AIService.execute_chat]
  B --> C[Bedrock runtime via BedrockCredential]
  C -- ok --> D[Return envelope]
  C -- error --> E[Error envelope]
```

(The internal flow is the chat-model family one: `ChatModelBase.chat` →
`AIService.execute_chat`; see [cerebrasChatModel.md](./cerebrasChatModel.md).)

## Decision Logic

- **Advisor pattern** (tool_description): the agent calls it at the START of a
  complex task (plan), when STUCK (recurring errors) and BEFORE declaring done
  (sanity check) — ONE focused question in `prompt` with the needed context:
  the advisor does NOT see the agent's conversation. The agent must NOT set
  `model`/`api_key`/`temperature` — the operator configured those.
- **`top_k` absent / `top_p` inert**: `top_k` is declared on
  `anthropicChatModel` but read by nothing; `top_p` is inherited here but also
  unread by `AIService.execute_chat` — neither reaches the Bedrock call.
- **Error paths**: the chat-model family ones (invalid credential, API
  error) via `AIService`.

## Side Effects

- **Database writes**: none on the bare chat path (no cost metrics are written;
  `OperationSpec.cost` is metadata no executor consumes).
- **Broadcasts**: standard node-executor broadcasts
- **External API calls**: AWS Bedrock runtime (region configured in the
  credential/AWS environment)
- **File I/O**: none
- **Subprocess**: none

## External Dependencies

- **Credentials**: `BedrockCredential` (AWS — Bedrock key in the credentials
  modal + AWS region configuration)
- **Services**: AWS Bedrock (region-scoped inference profiles `us.anthropic.*`)
- **Python packages**: Bedrock SDK via `AIService` (`boto3`, loaded lazily by
  the provider)
- **Environment variables**: the standard AWS credential chain ones

## Edge cases & known limits

- No `top_k` (not inherited from the first-party Claude family); `top_p` is
  declared but inert.
- `thinking_budget` clamped 1024-16000 and only visible with
  `thinking_enabled=true`.
- As an advisor (tool), the agent does not see its conversation context — it
  must be passed in `prompt`.

## Related

- **Skills using this as a tool**: [`advisor`](../../../server/skills/assistant/advisor/SKILL.md)
  (advisor: a stronger model guiding the agent's reasoning)
- **Other nodes that consume this output**: agents (`input-tools`), downstream
  nodes
- **Sibling**: [`cerebrasChatModel`](./cerebrasChatModel.md) — same family,
  different provider
- **Base class**: [`server/nodes/model/_base.py`](../../../server/nodes/model/_base.py) —
  the chat-model base this node extends
- **Architecture docs**: [Native LLM SDK](../../native_llm_sdk.md).
