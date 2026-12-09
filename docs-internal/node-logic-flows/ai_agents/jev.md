# JEV (`jev`)

| Field | Value |
|------|-------|
| **Category** | ai_agents (grupo `model`/`tool`) |
| **Backend handler** | [`server/nodes/model/jev/__init__.py`](../../../server/nodes/model/jev/__init__.py) — `JevNode`; dispatched via `BaseNode.execute()` + the `@Operation("evaluate")` method |
| **Tests** | [`server/tests/nodes/test_jev.py`](../../../server/tests/nodes/test_jev.py) |
| **Skill (if any)** | [`server/skills/decision/jev-decisions/SKILL.md`](../../../server/skills/decision/jev-decisions/SKILL.md), [`server/skills/odoo_impl/jev-decisiones-agentes/SKILL.md`](../../../server/skills/odoo_impl/jev-decisiones-agentes/SKILL.md), [`server/skills/odoo_impl/jev-decisiones-coordinador/SKILL.md`](../../../server/skills/odoo_impl/jev-decisiones-coordinador/SKILL.md) |
| **Dual-purpose tool** | yes — tool name `jev` (conserva ambos handles del canvas: state/answers fluyen por el grafo además de ser llamada de agente) |

## Purpose

El modelo de decisión **System One** de TypeSafe (JEV) como nodo + herramienta: en lugar de generar strings, evalúa un *estado* contra *preguntas tipadas* (las tres primitivas `choice` / `score` / `noul`) y devuelve respuestas estructuradas y type-safe con probabilidad y confianza calibradas. Sin capa de parseo: las respuestas caen directamente en el branching del workflow. Deliberadamente NO registrado como chat LLM provider (renuncia a la generación de strings — no puede ser el modelo de chat de un agente); aparece en el catálogo de modelos y en el modal de credenciales.

## Inputs (handles)

| Handle | Connection type | Required | Purpose |
|--------|-----------------|----------|---------|
| `input-main` | main | no | Convención del canvas (el state va por params) |

## Parameters

| Name | Type | Default | Required | displayOptions.show | Description |
|------|------|---------|----------|---------------------|-------------|
| `state` | string | — (min 1) | yes | - | Estado a evaluar: texto plano, o JSON serializado (dict/array se envía estructurado) |
| `questions` | string (JSON) | — (min 2) | yes | - | Objeto `{id: {type, instructions, criteria?}}` — types: `choice` (criteria mapa ≤255), `score` (array de 2-10 niveles), `noul` (sí/no) |
| `jev_model` | string | `jev-latest` | no | - | Id del modelo (`jev-latest` sigue el flagship; `jev-1.14` fija versión) — NO se llama `model` para evitar la magia del panel de parámetros |
| `provider` | Literal typesafe/openrouter | `openrouter` | no | - | Quién responde: OpenRouter (System One SDK-compatible, key openrouter.ai) o TypeSafe directo (console.typesafe.ai) — mismo contrato de preguntas |

## Outputs (handles)

| Handle | Shape | Description |
|--------|-------|-------------|
| `output-main` | object | Respuestas tipadas aplanadas para branching directo |

### Output payload (TypeScript shape)

```ts
{
  model: string;
  answers: Record<string, Record<string, unknown>>;  // shape crudo de la API
  decisions: Record<string, unknown>;   // choice: label | score: número (puede caer entre niveles) | noul: prob 0-1
  confidence: Record<string, number>;   // choice/score (noul ES una probabilidad: sin confidence)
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
  B -- inválido --> Z[NodeUserError: char + msg + ver jev-decisions]
  B -- ok --> C[Validar tipos choice/score/noul + criteria]
  C -- malformada --> Z2[NodeUserError accionable por pregunta]
  C -- ok --> D[POST {provider}/v1/systemone]
  D -- 429/529 --> E[Sleep 1s + un retry]
  E -- de nuevo 429/529 --> Z3[HTTP error sube]
  D -- timeout 30s --> Z4[NodeUserError: retry the workflow]
  D -- 401 --> Z5[NodeUserError: conectar credencial]
  D -- ok --> F[Flatten answers: decisions/confidence/probabilities/legends]
  F --> G[Return JevOutput]
```

## Decision Logic

- **`questions` es un JSON string** (contrato flat para el schema del tool); se parsea + valida con fallo rápido y mensajes accionables — una pregunta malformada es error del operador, no falla de API reintentable.
- **`choice`**: `criteria` mapa `{opción: descripción}` (máx 255; una lista de labels se convierte a `{label: null}`); `score`: array ordenado de 2-10 descripciones de nivel; `noul`: criteria `{true, false}` opcional.
- **`state`**: si empieza con `{`/`[` y parsea como dict/list, viaja estructurado; si no, como string crudo.
- **`provider` inválido**: cae a `typesafe` (default del nodo: `openrouter`).
- **Retry**: exactamente UN reintento educado en 429/529 (sleep 1s).
- **Error paths**: timeout (30s) / HTTP / 401 / ≥400 con detail extraído → todos `NodeUserError` (falla visible, sin reintentos infinitos); payload `answers` malformado → `NodeUserError`.
- **Costo**: la op `evaluate` declara `cost={"service": "jev", "action": "system_one", "count": 1}` para el tracking de uso.

## Side Effects

- **Database writes**: tracking de costo via el envelope de la Operation
- **Broadcasts**: estándar del executor de nodos
- **External API calls**: `POST https://openrouter.ai/api/v1/systemone` o `POST https://api.typesafe.ai/v1/systemone` (bearer); el probe de la credencial TypeSafe lista `GET /v1/models` con fallback a una evaluación mínima (una pregunta `noul`)
- **File I/O**: ninguna
- **Subprocess**: ninguno

## External Dependencies

- **Credentials**: `OpenRouterCredential` (default) o `TypesafeCredential` (console.typesafe.ai/keys)
- **Services**: OpenRouter System One surface / TypeSafe API
- **Python packages**: `httpx`
- **Environment variables**: ninguna

## Edge cases & known limits

- `jev-router` (el modelo de routing *chat* de OpenRouter) NO responde por este nodo.
- `score` puede devolver un valor entre niveles (probability-weighted) — no asumir enteros.
- Llamadas típicas: 70-500ms; el timeout del nodo es 30s.
- Preguntas atómicas (un juicio por pregunta) y componer en código — el skill `jev-decisions` enseña el contrato y los patrones de composición.

## Related

- **Skills using this as a tool**: `jev-decisions`, `jev-decisiones-agentes`, `jev-decisiones-coordinador` (y `jev-migracion` en el flujo de migración Odoo)
- **Other nodes that consume this output**: cualquier nodo de branching downstream / agentes vía `input-tools`
- **Architecture docs**: [docs-internal/node-logic-flows/ai_agents/aiAgent.md](./aiAgent.md) (contraste: JEV no genera texto)
