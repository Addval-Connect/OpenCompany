# Bitácora — Corrección final del PR #91 (tarjeta blueflowTool) · 16 de diciembre de 2026

Circuito: plan → trabajo → bitácora → auditoría. Responde al re-review de
JotaConts (16-dic, head `2cee4472`, CHANGES_REQUESTED): de los 4 threads
previos, 3 quedaron resueltos y queda un residuo de contrato en la tarjeta
más la limpieza del body. Todo es documentación — cero código. Filtro de los
4 ejes de Daniel: una afirmación vale lo que vale su traza verificable.

## Entorno y línea base

- Worktree `/tmp/opencode/wt-blueflowtool` sobre `docs/blueflowtool-card`
  @ `2cee4472` (el head exacto del re-review).
- Línea base (pegada antes de tocar nada):
  - `uv run pytest tests/nodes/test_blueflow.py tests/test_node_spec.py -q`
    → **130 passed in 1.94s**
  - `python -m cli docs nodes --check` → **MISSING DOCS for 8/154 nodes**
    (bedrockChatModel, blueflowAction, blueflowReceive, jev, msTodo,
    odooJsonRpc, telegramGetAttachment, telegramTool — exactamente el set
    de #87; `blueflowTool` ya no está).

## C1 — Residuo de contrato: `Failure paths` dice `NodeUserError` para op desconocida

**Hallazgo (comentario anclado del re-review):** la línea 127 de la tarjeta
decía `unknown operation → NodeUserError`, contradiciendo las líneas 75-77
(y el código). Además la línea 78 quedó como fragmento huérfano:
`(surfaced by the framework's standard error envelope.)` colgando tras un
párrafo que ya cerró.

**Traza contra el código (no por memoria):**

- `server/nodes/blueflow/blueflow_tool/__init__.py:54` —
  `BlueflowToolOperation = Literal[...]`: Pydantic valida `operation` al
  parsear los params, antes de que corra `dispatch`.
- `server/nodes/blueflow/_api.py:112` — el guard `Operación desconocida` de
  `perform` levanta `NodeUserError`, pero es **paridad defensiva**:
  inalcanzable desde la tool porque el `Literal` ya filtró.
- Demostración ejecutable del tipo de excepción:

  ```
  $ uv run python -c "
  from nodes.blueflow.blueflow_tool import BlueflowToolNode
  try:
      BlueflowToolNode.Params(operation='no_existe')
  except Exception as e:
      print(f'exception type: {type(e).__name__}')
      print(f'is pydantic ValidationError: {type(e).__module__}')
  "
  exception type: ValidationError
  is pydantic ValidationError: pydantic_core._pydantic_core
  ```

**Corrección:**

- `Failure paths` ahora dice: `unknown operation → ValidationError`
  (rechazado en la validación Pydantic antes de correr `dispatch`; el guard
  de op desconocida de la matriz levanta `NodeUserError` pero es paridad
  defensiva solamente) — alineado con las líneas 75-77 y con la traza.
- El fragmento huérfano se re-ancló a su párrafo: `...all raise
  NodeUserError (surfaced by the framework's standard error envelope).`

**Verde:**

- `uv run pytest tests/nodes/test_blueflow.py tests/test_node_spec.py -q`
  → **130 passed in 2.10s**
- `uv run pytest tests/test_plugin_contract.py -q` → **27 passed in 0.56s**
- `python -m cli docs nodes` → regenera **sin diff** (índice byte-idéntico;
  `git status` muestra solo la tarjeta modificada).
- `python -m cli docs nodes --check` → **8/154**, sin cambios.

## C2 — Body del PR: línea stale del orden de merge + cifra previa al merge de #86

**Hallazgo (nivel PR, del re-review):** el body seguía conteniendo
`Merge order sugerido: #87 → este PR` en *Out of scope*, contradiciendo la
instrucción correcta `Orden de merge: #91 ANTES que #87` de *Por qué ahora*;
y *Por qué ahora* decía `8/158`, cifra anterior al merge de #86 (el check
actual da `8/154`).

**Corrección (edición del body vía API, `gh pr edit` falla por la
deprecación de Projects classic):**

- Borrada la línea stale — la instrucción de orden de merge queda única y
  correcta: `#91 ANTES que #87`.
- `8/158 sin tarjeta` → `8/154 sin tarjeta`, con nota explícita de que la
  cifra previa era anterior al merge de #86.

**Traza de la corrección** (el re-review ya detectó una vez que se declaró
una corrección de body que no estaba aplicada — por eso la traza, no la
declaración):

```
$ gh api -X PATCH repos/Addval-Connect/OpenCompany/pulls/91 -F body=@... --jq .body
$ grep -c "#87 → este PR"   → 0
$ grep -o "8/154 sin tarjeta" → 8/154 sin tarjeta
```

## Auditoría — los 4 ejes

1. **La promesa ≠ el código:** la única afirmación de contrato editada
   (`unknown operation → ValidationError`) está contrastada con el código
   (`Literal` en `:54` + demostración ejecutable pegada).
2. **Criterio ejecutable:** suites en verde con outputs pegados (130 + 27),
   índice byte-idéntico, check estable en 8/154.
3. **Documentación contradictoria:** grep de residuos sobre tarjeta y body:
   cero ocurrencias de `8/158`, `#87 → este PR`, y de
   `unknown operation → NodeUserError` sin la aclaración de paridad
   defensiva.
4. **La evidencia debe existir:** esta bitácora viaja con el PR (commit
   separado, mismo patrón que `e79e208f`), y la respuesta punto por punto
   al re-review quedó como comentario en GitHub con los outputs.

## Cola

Merge order: **#91 → #87**. Con #87 aterrizado, el gate `docs nodes --check`
nace ya cubierto (8/154 + 8 de #87 = 154/154).
