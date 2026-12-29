# Bitácora — Hardening PR-H2: guarda de payload en el paso LLM (incidente 29-12)

> Plan: `~/.opencode/plan/plan-hardening-workers-2026-12-29.md` · PR-H2
> Rama: `fix/worker-pool-watchdog` (misma rama del PR-H1; commit separado —
> decisión: H1 y H2 comparten rama para rebase limpio del PR-a del plan 4;
> los PRs en GitHub se separan por commit range si la revisión lo pide)
> Circuito: plan → trabajo → bitácora → auditoría (estándar Daniel).

## El incidente, con la corrección de hipótesis que la investigación produjo

La bitácora del incidente (`bitacora-hardening-watchdog-2026-12-29.md`,
tabla del contexto) registra el atasco: el paso LLM `llm-step-24` reintentó
**16 veces** y en el intento 15 el upload midió **10.665.452 B** contra el
límite de error de Temporal (2.097.152 B — `blob_size_limit_error` del
namespace en `temporal server start-dev`, verificado en el SDK
`temporalio/converter/_data_converter.py::_validate_limits` →
`_PayloadSizeError`).

**Hipótesis inicial del plan (CORREGIDA)**: el plan atribuyó el payload
gigante a un *snapshot vencido* — el run `execution:17` creado el 3-nov
habría leído `tool_result_max_chars = 0` (sin cap) porque el payload fue
grabado antes de que existieran las claves. **Es falso**:
`prepare_agent_payload` corre **fresco al inicio de cada run** (incluido cada
continue_as_new — verificado en `app.log`: `Preparing AgentWorkflow payload`
aparece en el run de 15:06:22) y computa el cap de los settings actuales del
usuario (100.000 chars). El cap **sí estaba activo**.

**Mecanismo real** (verificado en código, no inferido):

- El cap (`bound_tool_output`, `agent_workflow.py`) acota los **resultados de
  herramientas** que entran a la conversación del modelo.
- **Nada acota los argumentos que el modelo mismo emite** en un tool_call.
  El `llm-step` result incluye `assistant_message` (el wire del mensaje del
  asistente, con sus calls): un solo argumento gigante — la forma observada
  en los logs es `name=data args_keys=['content', 'operation', 'path']`, el
  agente escribiendo un archivo de un golpe — pesa 10.6 MB y el upload del
  resultado del paso muere en el límite del server.
- La política de reintentos del paso (`LLM_STEP_RETRY`) es
  `maximum_attempts=0` (ilimitada, "liveness comes from heartbeats") y el
  error de payload no estaba en `non_retryable_error_types` → **bucle
  silencioso sin error descriptivo**: 16 reintentos, la tarea "running"
  con `progress: 0` durante 12 h y el hilo con la consultora esperando.

## El cambio

**La guarda vive en `agent.execute_llm_step`** — el único punto donde el
tamaño de ambos lados se conoce antes de que Temporal los suba:

1. **Lado input** (antes de la llamada al modelo): tamaño de
   `json.dumps(payload, default=str)`. Un transcript que de algún modo
   creció sobre la guarda se detecta **antes** de facturar el modelo con una
   llamada cuyo upload Temporal rechazaría.
2. **Lado result** (después de la llamada): tamaño de
   `json.dumps(result, default=str)`. Es el caso exacto del incidente.
3. Cualquiera de los dos sobre el umbral →
   `ApplicationError(type="PayloadGuardExceeded", non_retryable=True)` con
   mensaje descriptivo y accionable por lado (input: compactar la
   conversación / procesar archivos por script; result: reintentar la tarea
   pidiendo escrituras por bloques, no un argumento gigante).
4. **Terminal, no retriable**: el tipo entra en
   `NON_RETRYABLE_ERROR_TYPES` (`_retry_policies.py`) y en la lista
   `safe_activity_types` del `AgentWorkflow` — el mensaje llega al operador
   verbatim en el estado del nodo, y ninguna política de reintentos
   (incluida la `unlimited` del paso) puede girar sobre él.

Umbral: `TEMPORAL_LLM_STEP_PAYLOAD_GUARD_BYTES` (default 1 MB — ~50% del
límite de error del server start-dev; deja margen para el resto del payload
del workflow task). `0` desactiva la guarda.

Resolución del umbral (`_llm_step_payload_guard_bytes`): sólo un número real
configura la guarda — un doble de Settings cuyo atributo es un mock
coacciona a `int(mock) == 1` sin lanzar, lo que pondría una guarda de **1
byte** en la suite entera; la coerción explícita `isinstance(raw, (int, float))`
lo resuelve a `0` (apagada). Decisión registrada: la guarda por defecto en
tests con Settings doble es **apagada**, no 1 byte.

## Trabajo — red → verde

1. **Rojo**: `server/tests/temporal/test_llm_step_payload_guard.py` (5 tests)
   — 4 fallan (`PayloadGuardExceeded` no existe), 1 pasa (contrato del
   resultado pequeño, que valida los mocks).

   ```
   assert error.type == "PayloadGuardExceeded"
   ...
   4 failed, 1 passed in 0.28s
   ```

2. Implementación: guarda bidireccional en `execute_llm_step`,
   `_payload_guard_error`, `_llm_step_payload_guard_bytes`, el tipo en
   `NON_RETRYABLE_ERROR_TYPES`, en `safe_activity_types` del AgentWorkflow,
   el campo en `Settings` + `.env.template`.

3. **Verde** con los ajustes que el camino obligó:

   - El helper de test inyecta el umbral **setattr sobre `core.config.Settings`**
     (el conftest stubs Settings con MagicMock — `int(MagicMock)` = 1, la
     trampa de arriba); el setenv puro no alcanza porque el conftest sustituye
     la clase entera.
   - El test "env_overridable" se renombra a
     `test_guard_threshold_comes_from_settings`: con Settings doble, la vía
     env real la cubre el propio campo pydantic (verificado aparte con el
     proceso real: env `TEMPORAL_LLM_STEP_PAYLOAD_GUARD_BYTES=1024` → 1024;
     default → 1048576), no por un test con Settings doble.

4. **Regresión encontrada y corregida en el mismo commit**: el primer edit
   colocó los helpers **entre** el `@activity.defn(name="agent.execute_llm_step")`
   y su función — el decorador quedó huérfano y `execute_llm_step` sin
   registrar, lo que rompió `TestWorkerRegistrationParity` /
   `TestAutoRebindTools` (`AttributeError: 'function' object has no attribute
   '__temporal_activity_definition'`) en la suite completa. Corregido moviendo
   los helpers antes del decorador; lección: un helper de módulo no puede
   vivir entre un decorator defn y su función.

5. **Verde final**:
   - `test_llm_step_payload_guard.py` **5 passed**.
   - Vecinos: `test_agent_workflow.py` + `test_agent_llm_contract.py` +
     `test_agent_workflow_replay.py` + `test_agent_workflow_pressure.py`
     **104 passed**.

## Los 4 ejes

- **Contrato**: `execute_llm_step` mantiene la forma de su resultado y sus
  claves (el test de contrato pequeño pasa intacto); `bound_tool_output` y el
  cap de resultados no cambian; la guarda es aditiva.
- **Comportamiento**: input sobre el umbral → error terminal ANTES de llamar
  al modelo (`run_step.assert_not_awaited`); result sobre el umbral → error
  terminal con el lado y los tamaños en el mensaje; bajo el umbral → paso
  normal.
- **Semántica de fallo**: `PayloadGuardExceeded` es terminal en
  `NON_RETRYABLE_ERROR_TYPES` y su mensaje sale verbatim al operador; umbral
  `0` = apagada; Settings doble = apagada (no 1 byte).
- **Tests**: 5 nuevos (4 modos de fallo + contrato de paso pequeño) + el test
  de tipo en las tres políticas de reintento.

## Suite completa (evidencia)

```
uv run pytest tests/ -q          (worktree, server/)
4177 passed, 2 skipped, 40 deselected in 528.16s (0:08:48)
```

`ruff check` limpio en los 5 archivos tocados. Sin cambios de cliente; sin
cambios en `pyproject.toml` ni `uv.lock`.

## Verificación en producción (pendiente del deploy)

Con la guarda viva en EC2: un paso LLM cuyo result supere 1 MB termina el run
con el estado `PayloadGuardExceeded` visible en el nodo (no 12 h de
"running"); `app.log` registra `Agent LLM step payload guard (result)` con
los tamaños reales. La tarea zombi (PR-H3) es la red de detección para el
resto de modos de atasco.
