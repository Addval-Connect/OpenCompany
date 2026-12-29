# Bitácora — Auditoría de la pila de hardening (PRs #96/#97/#98) · 29-dic

> La pata 4 del circuito (plan → trabajo → bitácora → **auditoría**), sobre
> la propia pila: revisión cambio a cambio con el ojo del revisor (el estándar
> de las correcciones #82 y #86 — buscar el "éxito fantasma", el camino
> declarado sin test, el mensaje que no llega al operador). Ejecutada el
> 29-dic tarde, después de abrir los PRs y antes de cualquier merge.

## Cómo se hizo

Relectura completa del diff de cada PR contra las afirmaciones de su
bitácora, con tres preguntas de revisor por cambio: (1) ¿cada afirmación de
la bitácora tiene un test que la lleve? (2) ¿el modo de fallo descriptivo
llega de verdad al operador? (3) ¿qué colisión o carrera no se miró? Los
hallazgos entraron **rojo-primero** (test que falla sobre el código
pre-fix, mostrado fallando, luego verde) — mismo estándar del PR #82.

## Hallazgos y correcciones

| # | PR | Hallazgo | Clase | Corrección (rojo→verde) |
|---|---|---|---|---|
| A1 | #98 | La memoria de alertas del zombie watch estaba claveada por `task_id` **solo** — los ids se acuñan por namespace; una colisión cross-namespace habría silenciado la alerta real de un namespace | Defecto real | `test_same_task_id_in_two_namespaces_alerts_each` rojo (1 alerta de 2) → memoria claveada por `(namespace, task_id)` |
| A2 | #96 | `_rebuild_queue` sin actividades en el rebuild: afirmado en la bitácora ("log y no restart"), sin test | Camino sin test | `test_rebuild_with_no_activities_leaves_the_queue_unarmed` |
| A3 | #96 | Carrera `stop()` × tick del watchdog: un worker cancelado por el shutdown no debe ser re-armado por la sonda en vuelo — la bandera `_stopping` existía sin test | Carrera sin test | `test_stop_mid_sweep_does_not_rearm_a_cancelled_worker` (check bloqueado dentro del sweep + release post-stop) |
| A4 | #96 | El resolver del intervalo sólo atrapaba `TypeError/ValueError` — un Settings que **lanzara** en construcción propagaría la excepción | Defecto real (rojo) | `test_interval_falls_back_to_60s_when_settings_double_is_not_numeric` → resolver fail-safe a 60 s (el watchdog sigue vivo) |
| A5 | #97 | La afirmación central de la bitácora H2 ("el mensaje llega al operador verbatim vía `safe_activity_types`") **no tenía test** a nivel workflow | Afirmación sin test | `test_payload_guard_error_reaches_the_operator_verbatim` — la propagación funciona, pero el test destapó el **contrato de transporte**: el SDK construye el `ActivityError` desde el historial (6 kwargs obligatorios) y el error de la actividad viaja como `__cause__` (`raise … from`) — el primer fake era infiel y habría dado un verde vacío |
| A6 | #98 | El orden del barrido (oldest-first) sin test | Camino sin test | `test_database_cutoff_orders_by_started_at_oldest_first` (Database real en sqlite) |
| A7 | #98 | El broadcast WS sin afirmar (scope del tenant, tipo del mensaje) | Camino sin test | `test_alert_broadcast_targets_the_owning_namespace` |
| A8 | #95 | El borrador del PR declara "ejercicio de corrección con skills antes de aprobar" — **pendiente del revisor**, no ejecutado por la sesión operadora | Pendiente humano | Queda en el PR para la revisión (no se simula por fuera: es el paso de corrección del revisor) |

## Balance honesto

- **Lo que la auditoría validó sin cambios**: los números reales de los
  bodies (diff stats verificados contra git), las decisiones D-1..D-n de las
  bitácoras, el fail-safe de las sondas, el corte por fecha en la DB, la
  idempotencia de alertas (tras A1, con la clave correcta), el
  `is_running`/`stop()` de los tres mecanismos.
- **Lo que la auditoría corrigió**: 2 defectos reales (A1, A4), 5 caminos
  declarados sin test (A2, A3, A5, A6, A7), 1 contrato de transporte
  documentado por el test (A5).
- **Lo que queda fuera de la auditoría (por diseño)**: la revisión humana de
  Daniel/JP sobre los PRs; el ejercicio de corrección con skills de #95;
  la verificación en producción post-deploy (marcada en cada bitácora).

## Evidencia final

```
uv run pytest tests/ -q          (server/, rama H3 con las auditorías rebasadas)
4192 passed, 2 skipped, 40 deselected in 396.52s (0:06:36)
```

Commits de auditoría: `305ef194` (#96, A2-A4), `6a8a5515` (#97, A5),
`04b6f03e` (#98, A1/A6/A7). ruff limpio en todo el delta.
