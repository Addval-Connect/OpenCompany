# Bitácora — Hardening PR-H3: alerta de tarea zombi (incidente 29-12)

> Plan: `~/.opencode/plan/plan-hardening-workers-2026-12-29.md` · PR-H3
> Rama: `fix/worker-pool-watchdog` (misma rama; commit separado)
> Circuito: plan → trabajo → bitácora → auditoría (estándar Daniel).

## El hueco que cubre

El 29-dic la tarea `task_65a9e87ff4d6` quedó **12,5 h** en `running` con
`progress: 0` y `completed_at: NULL` mientras su child workflow estaba
atascado — y **nada la señaló**: ni error, ni alerta, ni correlato en la UI.
La operadora la descubrió cavando en Temporal. Los PRs H1 (watchdog) y H2
(guarda de payload) atacan las causas; este PR es la **red de detección**
para cualquier modo de atasco que quede (los dos arriba y los que vengan).

## El cambio

**Watch de barrido read-only, cross-namespace** (`services/temporal/
zombie_task_watch.py`), residente en el proceso del backend:

1. Cada `TEMPORAL_ZOMBIE_TASK_INTERVAL_SECONDS` (default 900 s; `0` = apagado)
   barre **cada namespace con DB** (`default` + los tenants ready del
   `client_registry` — el atasco vivía en `addval-connect`, no en `default`).
2. Consulta nueva en `core/database.py`:
   `get_stale_running_team_tasks(started_before)` — `status='running'`,
   `completed_at IS NULL`, `started_at < cutoff`, orden por `started_at` asc,
   spanning de todos los teams (el atasco es una condición del workflow, no
   del team). Read-only por contrato.
3. **Alerta** por tarea: log de error con id/título/namespace/started_at +
   broadcast WS `zombie_task_alert` scoped al namespace (el canal que ya
   escucha la consola del operador).
4. **Alerta una vez por tarea**: la misma tarea zombi alertando cada 15 min
   es spam que el operador silencia. La memoria (`_alerted`) se olvida de la
   tarea en cuanto deja de ser stale (completó/canceló/progress movió), así
   que una tarea que se re-atasca después vuelve a alertar.
5. **Nunca auto-cancela** (precedente del 27-dic: una notificación del trigger
   decía "Completed Successfully" mientras el registro durable decía
   `cancelled` — la decisión exige leer el estado real; cancelar es humano).
6. Fail-safe: una DB que falla es un warning y el próximo tick reintenta;
   el namespace cuyo query falla no bloquea a los demás.

Umbral: `TEMPORAL_ZOMBIE_TASK_STALE_HOURS` (default 1.0). Defaults en
`.env.template`.

Wiring: `lifecycle.py::start_zombie_task_watch` / `stop_zombie_task_watch`
+ 2 líneas en el lifespan de `main.py` (arranque tras el `temporal-init`,
stop explícito en el shutdown — la tarea es residente del proceso, no del
ciclo del lifecycle, para que sobreviva a los reintentos de conexión).

## Trabajo — red → verde

1. **Rojo**: `server/tests/temporal/test_zombie_task_watch.py` — 7 tests
   fallan (el módulo no existe).

   ```
   7 failed in 0.34s
   ```

2. Implementación: módulo + query en `core/database.py` + wiring en
   lifecycle/main.py + Settings + `.env.template`.

3. **Verde** con las decisiones que el camino obligó:

   - El corte por fecha vive en la **query de la DB** (`started_at <
     cutoff`), no en el watch — el test del watch usa un fake que respeta el
     cutoff (el primer intento filtraba en el fake por tamaño de fila y
     alertaba tareas frescas: el corte no es del watch). El comportamiento
     real del corte lo fija un test contra la **Database real** en sqlite
     (patrón `test_subagent_concurrency.py`: `core/database.py` cargado por
     archivo, DB efímera): tarea fresca fuera, tarea backdateada entra,
     tarea cancelada sale para siempre.
   - `create_durable_team_task` exige `created_by` (NOT NULL) — el test real
     lo declara.
   - El doble de Settings con mock no arma el watch (misma protección que H2:
     `int(mock) == 1` sin lanzar) — sólo números reales configuran.
   - `core/database.py` se carga por archivo en el test → `TeamTask` se
     importa del módulo file-loaded, no de `core.database` (que el conftest
     stubs).

4. **Verde final**: `test_zombie_task_watch.py` **8 passed**.

## Los 4 ejes

- **Contrato**: `get_team_tasks` y las demás APIs de tareas intactas; la
  query nueva es aditiva y read-only; el broadcast no cambia el contrato del
  broadcaster (mensaje tipado nuevo).
- **Comportamiento**: tarea stale → 1 alerta (log + broadcast con el payload
  serializable y scoped); tarea fresca → silencio; la misma tarea no repite
  hasta resolverse; barrido por namespace con el namespace en la alerta.
- **Semántica de fallo**: DB caída → warning + próximo tick (el loop
  sobrevive); namespace con query fallida → warning, los demás siguen;
  `interval=0`/`stale_hours=0` → apagado sin tarea; shutdown → cancelación
  limpia.
- **Tests**: 7 del watch (alerta, silencio, idempotencia, fallo DB,
  cobertura de tenants, loop/stop, disabled) + 1 de la Database real
  (corte por fecha y salida definitiva de las tareas resueltas).

## Suite completa (evidencia)

```
uv run pytest tests/ -q          (worktree, server/)
4185 passed, 2 skipped, 40 deselected in 535.11s (0:08:55)
```

`ruff check` limpio en los 6 archivos tocados. Sin cambios de cliente; sin
cambios en `pyproject.toml` ni `uv.lock`.

## Verificación en producción (pendiente del deploy)

Con el watch vivo en EC2: la tarea atascada del incidente (si volviera)
produce en ≤ 15 min el log `[ZombieWatch] task task_XXX … is 'running'` y el
broadcast en la consola del operador; dos barridos sobre la misma tarea no
duplican la alerta.

## Auditoría (la pata 4 del circuito — 29-dic tarde)

La primera pasada del PR dejó tres caminos **declarados en la bitácora sin
test**. La auditoría los entra rojo-primero (commit de auditoría):

- **A1 (real, red→verde)**: la memoria de alertas estaba claveada por
  `task_id` solo — los ids se acuñan por namespace, así que una colisión
  cross-namespace habría silenciado la alerta real de un namespace. Test
  (`test_same_task_id_in_two_namespaces_alerts_each`) rojo (1 alerta de 2
  esperadas) → memoria claveada por `(namespace, task_id)`.
- **A7**: el broadcast WS no estaba afirmado — test
  (`test_alert_broadcast_targets_the_owning_namespace`) fija que el
  `broadcast` va con `tenant_id` del namespace dueño, nunca global.
- **A6**: el orden del barrido (oldest-first) sin test — extendido el test
  de la Database real (`test_database_cutoff_orders_by_started_at_oldest_first`).

Suite completa tras la auditoría: **4192 passed, 2 skipped, 0 fallos**
(396.52 s). ruff limpio.
