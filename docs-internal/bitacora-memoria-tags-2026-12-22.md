# Bitácora — PR de memoria: tolerancia de `tags` en Simple Memory (2026-12-22)

> Ejecución de `~/.opencode/plan/plan-memoria-tags-2026-12-22.md`.
> Metodología: cronología, decisión explícita por paso, 4 ejes
> (contrato · comportamiento · semántica de fallo · tests).

## Contexto

- 09-dic: alta BPO escrita por SQL directo con `tags` en texto plano.
- 18-dic: primer `recall()`/`list()` real → `JSONDecodeError`; `list()`/`recall()`
  muertos para todo el namespace. Reparación manual de datos el mismo día.
- El código seguía expuesto: cualquier escritura fuera de banda lo repite.

## Ejecución (rama `fix/simple-memory-tags-tolerance`, desde `main`)

- `server/services/memory/tool_store.py`:
  - Nuevo `TagsJSON(TypeDecorator)`: en carga, tolera `NULL`/`''` → `[]`,
    JSON válido → lista normalizada, texto plano → `[valor.strip()]`
    (criterio de la reparación manual) con `logger.warning` — observable,
    nunca silencioso.
  - `MemoryToolItem.tags` pasa de `Column(JSON)` a `Column(TagsJSON)`.
  - `_normalize_tags` acepta un string suelto (coerción defensiva ante
    callers que salten Pydantic).
- Tests en `server/tests/services/memory/test_tool_store.py` (39/39):
  - **contrato**: los 4 tests previos intactos (firmas de
    `list/recall/get` sin cambios).
  - **comportamiento**: fila cruda texto plano → ítem listado y
    recordable con `tags=["bpo credenciales odoo"]`; `tags=''` → `[]`;
    JSON válido intacto.
  - **semántica de fallo**: nunca crash, nunca ítem invisible; warning
    registrado solo para filas corruptas (test dedicado: JSON limpio no
    emite warning).
  - **regresión**: caso exacto BPO (`bpo credenciales odoo`) por SQL
    directo, `list()`/`recall()`/`get()` sobreviven.

## Decisiones técnicas (con su por qué)

1. **`result_processor` override en el TypeDecorator**, no el patrón
   estándar `process_result_value`-only: el tipo JSON de SQLAlchemy y el
   dialecto SQLite deserializan *antes* del hook del TypeDecorator, y el
   crash ocurría antes de que la tolerancia corriera. Tomando el pipeline
   de carga completo, el valor llega crudo y la coerción es ours; la
   serialización al escribir queda en el `impl` JSON (DDL compila como
   JSON, sin cambio de schema).
2. **`recall()` sí encuentra filas fuera de banda**: la primera versión solo
   garantizaba no-crash (el índice FTS no contiene esas filas). En revisión la
   operadora cuestionó que el test se hubiera aflojado en vez de endurecer el
   código — razón asistida. El fix final: cuando FTS corre, `recall()` **une**
   el ranking FTS con el barrido léxico (`fts+lexical`), y el barrido léxico
   ahora incluye los `tags` (cast a texto). Las filas fuera de banda vuelven a
   ser encontrables sin reindexado manual; los tests exigen encontrarlas.
3. **Interceptar el warning en test**: `structlog.configure(cache_logger_
   on_first_use=True)` hace que `capture_logs`/`caplog` no vean los
   loggers ya cacheados; el test sustituye el logger del módulo por un
   recorder (determinista, sin tocar config global).

## Verificación

- `uv run pytest tests/services/memory/ -q` → 39/39.
- `ruff check` + `ruff format` → limpios.
- Suite completa: **4.167 passed, 2 skipped, 0 fallos** (7:32) sobre el
  commit final (con la unión léxica de `recall()`).

## Para la daily (mañana)

- El PR se abre durante la daily (nada fuera de hora): rama ya commiteada
  localmente, borrador de cuerpo en `~/.opencode/plan/pr-borrador-memoria-2026-12-22.md`.
- Verificación adicional pedida por la operadora: someter el PR al
  ejercicio de corrección con skills (Daniel/JotaConts) que se usó en
  PRs anteriores; también alimenta el registro de patrones de vibe coding.
- Decisiones ya tomadas por la operadora (22-dic): blindar también
  `vector` (misma exposición) y prohibir por documentación el SQL directo
  contra memoria. El blindaje de `vector` va en un PR separado para
  mantener este pequeño.
