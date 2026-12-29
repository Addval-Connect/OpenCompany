# Bitácora — Hardening PR-H1: watchdog del pool de workers (incidente 29-12)

> Plan: `~/.opencode/plan/plan-hardening-workers-2026-12-29.md` · PR-H1
> Rama: `fix/worker-pool-watchdog` (desde `main` @ `a2edc8a5`)
> Circuito: plan → trabajo → bitácora → auditoría (estándar Daniel).

## Contexto — el incidente que motiva el PR (cronología UTC, 29-dic)

| Hora | Hecho | Fuente |
|---|---|---|
| 02:58:41Z | Delegación de la ola 1 de la limpieza staging Promill: 4 tareas; la de Inventario (`task_65a9e87ff4d6`) arranca | `team_tasks` EC2 |
| 03:01 → 15:06 | El paso LLM `llm-step-24` reintenta 16 veces; el intento 15 muere con `[TMPRL1103] error limit: 10.665.452 B > 2.097.152 B` (el agente leyó planillas xlsx completas por el nodo Data y la conversación creció más allá del límite de Temporal) | `error.log`/`app.log` EC2 |
| 15:06:22Z | `continue_as_new` al terminar la iteración 24; el nuevo run programa `llm-step-25` a las 15:06:23Z | historial Temporal (35 events) |
| 15:06 → 15:38 | `llm-step-25` queda en SCHEDULED **sin que ningún worker la tome** (verificado con `DescribeWorkflowExecution` a las 15:32: pending activity, attempt 1) | sesión operadora |
| 15:33 | `DescribeTaskQueue` (namespace `addval-connect`): `machina-default` **0 pollers**, `ai-heavy` **0 pollers**, `machina-tasks` 1 poller (workflow tasks) | sesión operadora |
| 15:38Z | Reinicio del backend (`supervisorctl restart opencompany`) — el pool se re-crea (`[Pool] Built worker queue='machina-default' activities=30 slots=20`) | `app.log` |
| 15:43:58Z → 15:45Z | Instrucción por chat al Coordinador → cancela la tarea atascada (15:44:56Z, motivo documentado), re-delega por script (`task_16ce1fa30864`) y envía el acuse a vureta (15:45Z) | `chat_messages`, `team_tasks`, `estado.json` |

**Causa raíz infraestructural**: el pool de workers son tareas asyncio arrancadas
**una sola vez al boot**. La supervisión de crash-restart
(`TemporalWorkerManager._run_worker`, `TemporalWorkerPool._run_queue_worker`)
solo actúa cuando `run()` **lanza una excepción**. Dos muertes son invisibles
para ella:

1. `run()` **sale limpio** → `return  # clean shutdown only` → la cola queda
   sin worker para siempre (la tarea supervisora simplemente terminó).
2. `run()` **sigue vivo pero el poller murió** (core colgado) → la tarea
   supervisora existe, la cola no recibe polls, y cada actividad encolada
   queda en SCHEDULED para siempre. Única huella: un `Aborted!` sin traceback
   al final de `error.log`.

El punto 2 es la forma exacta del incidente: el poller de **actividades** del
worker murió mientras el de **workflow tasks** del mismo worker seguía vivo
(mismo `identity`, una sola entrada en el listado por defecto de pollers).

## El cambio

Un **watchdog por cola**: cada `TEMPORAL_WORKER_WATCHDOG_INTERVAL_SECONDS`
(default 60; `0` = apagado) se pregunta a Temporal cuántos **pollers de
actividad** vivos tiene la cola, y si la cola dejó de ser pollada se re-arma
(cancelar la tarea supervisora muerta/colgada + reconstruir el worker — el
SDK `Worker` es single-use, la reconstrucción es obligatoria).

- **Sonda precisa**: `DescribeTaskQueueRequest(task_queue_type=ACTIVITY)` —
  la sonda por defecto (sin tipo) muestra 1 poller aunque solo el poller de
  workflow tasks esté vivo, que es exactamente la forma del incidente.
  `services/temporal/worker.py::queue_has_activity_pollers` es el helper
  compartido por manager y pool.
- **Dos sondas muertas consecutivas** antes de reconstruir
  (`_dead_probe_streaks()`): una sonda muerta aislada no es evidencia — el
  primer poll de un worker puede no haber aterrizado y la sonda puede fallar
  de forma esporádica. El streak se resetea cuando la cola vuelve a tener
  pollers.
- **Fail-safe**: si la sonda falla (server caído) se devuelve `True`
  (desconocido ≠ muerto) — un pico de server no debe reiniciar workers
  sanos. Si el chequeo o el restart lanzan, el loop loguea y sigue: el
  watchdog no debe tirar el proceso mientras intenta salvarlo.
- **Cobertura**: `TemporalWorkerPool` (las 8 colas de plugins, una sonda por
  cola) y `TemporalWorkerManager` (su cola propia, `machina-tasks` — el
  incidente afectó también sus actividades: `llm-step-25` iba para ahí).
- **Shutdown limpio**: `stop()` marca `_stopping=True` antes de cancelar las
  tareas de worker y cancela el watchdog — un worker cancelado durante el
  shutdown no debe ser re-armado por el watchdog.
- **Observabilidad**: `[Watchdog] … rebuilt worker (incident N)` con contador
  acumulado; el correlato esperado en producción es un `Aborted!` en
  `error.log` — así la bitácora puede medir el modo de fallo real.
- **Rollback**: `TEMPORAL_WORKER_WATCHDOG_INTERVAL_SECONDS=0` apaga el
  watchdog sin revertir el PR.

Decisión de diseño explicitada: **no** se modifica la API de
`TemporalWorkerManager`/`TemporalWorkerPool` (`start()`/`stop()` intactos, el
chequeo de `test_task_queue_coverage.py` no se toca); el watchdog viaja dentro
de ambos, así el lifespan de `main.py` no cambia (cero wiring nuevo).

## Trabajo — red → verde

1. **Rojo**: `server/tests/temporal/test_worker_watchdog.py` escrito primero —
   8 tests fallan por lo que falta (`_queue_tasks`, `_rebuilds`,
   `_watchdog_task`, `queue_has_activity_pollers` no existen).

   ```
   AttributeError: 'TemporalWorkerPool' object has no attribute '_queue_tasks'
   1 failed in 0.25s
   ```

2. Implementación: `queue_has_activity_pollers` + `_watchdog_interval_seconds`
   + `_dead_probe_streaks` (helpers de módulo), watchdog en manager y pool,
   `Settings.temporal_worker_watchdog_interval_seconds`
   (`TEMPORAL_WORKER_WATCHDOG_INTERVAL_SECONDS`, default 60, `ge=0`),
   `.env.template` con el default y su comentario.

3. **Verde** (los ajustes que el camino obligó, con su decisión):

   - `test_watchdog_restarts_queue_when_supervising_task_exits_cleanly`: el
     fake sale limpio en cada rebuild, así que el assert correcto es "la tarea
     fue reemplazada", no "la tarea nueva corre" — la re-armada constante es
     semántica del fake, no del watchdog.
   - `test_watchdog_requires_two_consecutive_dead_probes`: el flip de pollers
     debe ocurrir después de la **primera** sonda (sleep 0.012 s con intervalo
     0.01 s) — la primera versión del test hizo el flip tras dos sondas y
     dispara el rebuild (lo que confirma el comportamiento, pero no el caso
     que el test quería fijar).
   - `start()` solo crea el watchdog si `interval > 0` — con `0` el atributo
     queda `None` (contrato: apagado = sin tarea).
   - `_stopping` en `stop()` de ambos: sin esa bandera, un worker cancelado
     durante el shutdown podría ser re-armado por el watchdog en el tick
     intermedio.

4. **Verde final**: `tests/temporal/test_worker_watchdog.py` **8 passed**;
   vecinos del cambio intactos
   (`test_worker_restart.py` + `test_task_queue_coverage.py` **18 passed**).

## Los 4 ejes

- **Contrato**: `start()`/`stop()` de manager y pool con la misma firma y
  semántica de cancelación; `is_running` intacto; el chequeo de cobertura de
  colas (`test_task_queue_coverage.py`) sin cambios.
- **Comportamiento**: cola con poller muerto (2 sondas) → worker
  reconstruido y poller de vuelta; tarea supervisora muerta → re-armada;
  streak reseteado por una sonda viva.
- **Semántica de fallo**: sonda fallida = desconocido (no reconstruye);
  error del chequeo = log + siguiente tick; `interval=0` = apagado (sin
  tarea); shutdown = `_stopping` evita re-arms en el interín; reconstrucción
  sin actividades = log + no restart (el estado pre-existente de colas vacías
  se respeta).
- **Tests**: 8 nuevos cubriendo los 5 modos de fallo + la forma exacta de la
  sonda (`task_queue_type=ACTIVITY`, namespace y cola en el request).

## Suite completa (evidencia)

```
uv run pytest tests/ -q          (worktree, server/)
4172 passed, 2 skipped, 40 deselected in 393.78s (0:06:33)
```

`ruff check` limpio en los 3 archivos tocados. Sin cambios de cliente (el
gate TypeScript no aplica); sin cambios en `pyproject.toml` ni `uv.lock`.

## Verificación en producción (pendiente del deploy)

Después del merge + deploy: en el EC2, `DescribeTaskQueue` debe mostrar
pollers de actividad en las 8 colas y `machina-tasks`; matar el worker de una
cola de prueba debe producir el log `[Watchdog] … rebuilding worker
(incident 1)` y el retorno del poller en ≤ 2 intervalos. Este bloque se
cierra con la evidencia pegada (queda marcado en el plan).

## Cambios fuera del PR (constancia)

- `~/.opencode/plan/plan-hardening-workers-2026-12-29.md`: la bitácora queda
  fechada 29-dic (el PR se trabaja el mismo día del incidente, no 30-dic como
  estimaba el plan).
- El PR-memoria (#95) se abrió antes de este trabajo (vía rápida de la cola).
