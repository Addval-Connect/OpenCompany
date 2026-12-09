# Claude on Bedrock (`bedrockChatModel`)

| Field | Value |
|------|-------|
| **Category** | ai_chat_models |
| **Backend handler** | [`server/nodes/model/bedrock_chat_model/__init__.py`](../../../server/nodes/model/bedrock_chat_model/__init__.py) (dispatch via `BaseNode.execute()` -> `@Operation("chat")` in [`server/nodes/model/_base.py`](../../../server/nodes/model/_base.py)) |
| **AI service** | [`server/services/ai.py::AIService.execute_chat`](../../../server/services/ai.py) |
| **Tests** | [`server/tests/nodes/test_ai_chat_models.py`](../../../server/tests/nodes/test_ai_chat_models.py) |
| **Skill (if any)** | n/a |
| **Dual-purpose tool** | yes — tool name `bedrock_chat_model` (asesor/advisor: un modelo más fuerte que guía el razonamiento del agente) |

## Purpose

Anthropic Claude servido por AWS Bedrock — facturado por AWS, con ids de
inference profile region-scoped (`us.anthropic.*`). Mismos knobs que el nodo
first-party Claude (`anthropicChatModel`) MENOS `top_k`: `top_k` se declara
allá pero nadie lo lee en el execution path y las generaciones 4.7+ lo
rechazan — no se hereda. Aporta los knobs de thinking extendido.

## Inputs (handles)

| Handle | Connection type | Required | Purpose |
|--------|-----------------|----------|---------|
| `input-main` | main | no | Upstream data; no se consume directamente |

## Parameters

| Name | Type | Default | Required | displayOptions.show | Description |
|------|------|---------|----------|---------------------|-------------|
| `prompt` | string | `""` | yes | - | User message |
| `system_prompt` | string | `""` | no | - | System prompt |
| `model` | string | `""` (inyectado) | no | - | Id de inference profile Bedrock (`us.anthropic.*`) |
| `temperature` | number\|null | `null` | no | - | |
| `max_tokens` | number\|null | `null` | no | - | |
| `top_p` | number\|null | `null` | no | - | |
| `thinking_enabled` | boolean | `false` | no | - | Thinking extendido Claude |
| `thinking_budget` | number\|null | `2048` | no | `thinking_enabled=[true]` | 1024-16000 |
| `api_key` | string\|null | `null` (inyectada) | no | - | `auth_service.get_api_key('bedrock', 'default')` |

(Sin `top_k` — decisión de diseño documentada en `BedrockChatModelParams`.)

## Outputs (handles)

| Handle | Shape | Description |
|--------|-------|-------------|
| `output-model` | object | Model output; standard envelope payload |

## Logic Flow

```mermaid
flowchart TD
  A[Receive params] --> B[AIService.execute_chat]
  B --> C[Bedrock runtime via BedrockCredential]
  C -- ok --> D[Return envelope]
  C -- error --> E[Error envelope]
```

(El flujo interno es el de la familia chat model: `ChatModelBase.chat` →
`AIService.execute_chat`; ver [cerebrasChatModel.md](./cerebrasChatModel.md).)

## Decision Logic

- **Advisor pattern** (tool_description): el agente lo llama AL INICIO de una
  tarea compleja (plan), AL ATASCARSE (errores recurrentes) y ANTES de
  declarar done (sanity check) — UNA pregunta focalizada en `prompt` con el
  contexto necesario: el asesor NO ve la conversación del agente. El agente
  NO debe fijar `model`/`api_key`/`temperature` — los configuró el operador.
- **`top_k` ausente**: declarado en `anthropicChatModel` pero leído por nada;
  rechazado por las generaciones 4.7+.
- **Error paths**: los de la familia chat model (credencial inválida, API
  error) vía `AIService`.

## Side Effects

- **Database writes**: tracking de costo del envelope estándar
- **Broadcasts**: estándar del executor de nodos
- **External API calls**: AWS Bedrock runtime (región configurada en la
  credencial/entorno AWS)
- **File I/O**: ninguna
- **Subprocess**: ninguno

## External Dependencies

- **Credentials**: `BedrockCredential` (AWS — key de Bedrock en el modal de
  credenciales + configuración AWS de región)
- **Services**: AWS Bedrock (region-scoped inference profiles `us.anthropic.*`)
- **Python packages**: SDK Bedrock vía `AIService`
- **Environment variables**: las de la cadena de credenciales AWS estándar

## Edge cases & known limits

- Sin `top_k` (no se hereda de la familia Claude first-party).
- `thinking_budget` acotado 1024-16000 y solo visible con
  `thinking_enabled=true`.
- Como asesor (tool), el agente no ve el contexto de su conversación — hay
  que pasarlo en `prompt`.

## Related

- **Skills using this as a tool**: n/a (se cablea como herramienta del agente)
- **Other nodes that consume this output**: agentes (`input-tools`), nodos
  downstream
- **Architecture docs**: [cerebrasChatModel.md](./cerebrasChatModel.md) (misma
  familia), [`server/nodes/model/_base.py`](../../../server/nodes/model/_base.py)
