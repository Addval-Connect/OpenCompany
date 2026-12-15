# Bitácora — corrección PR #86: bloqueantes de la revisión de JotaConts (2026-12-09)

Revisión de **JotaConts** sobre `90ba2050` (retiro de executors + sidecar):
**REQUEST_CHANGES** con 2 bloqueantes. Corrección ejecutada rojo-primero
siguiendo el estándar del PR #82 (test que falla sobre el código pre-fix,
mostrado fallando, luego verde; decisiones D-1…D-n registradas aquí).

## Evidencia roja (pre-fix, sobre la rama del PR)

```
tests/test_executors_removal_contract.py — 4 failed in 0.26s
- TestSeedWorkflowsValidate::test_shipped_seeds_validate_without_unknown_node_type
- TestSeedWorkflowsValidate::test_shipped_seeds_do_not_mention_retired_types_in_nodes
- TestNoPhantomSuccess::test_removed_node_type_fails_closed
    assert True is False  ← {'success': True, 'result': {'message':
                            'Node node-x executed'}} — el éxito fantasma
- TestNoPhantomSuccess::test_fallback_generic_success_message_is_gone
```

## Bloqueante 1 — semillas de onboarding rotas → D-1: remover, no migrar

**D-1.** Los grafos semilla (`AI_Assistant.json`, `AI_Employee.json`,
`import.json`) declaraban `pythonExecutor` (nodo + edge + `nodeParameters` +
manifiesto `requirements.nodes` + snapshot inline `python-skill` con la
instrucción de conectar el nodo retirado). Decisión: **remover** el nodo y su
cableado, no migrar a `processManager` — el snapshot de `python-skill`
describía un sandbox de ejecución (módulos pre-inyectados, variable `output`,
sin red) que `processManager` no provee; una "migración" habría mentido en el
onboarding. Los agentes de ejemplo conservan el resto de sus tools.

**D-2.** Los snapshots inline (`skills_config` de los nodos `masterSkill`) son
estado del editor, no prompts vivos — el runtime carga las instrucciones del
registro (`server/skills/**/SKILL.md` vía `services/skills/handlers.py`), que
el retiro ya había migrado a `process_manager`. Se sincronizaron las copias
viejas (`multi-tool-orchestration-skill`, `code-mode-skill`,
`progressive-discovery-skill`) con el body actual de cada SKILL.md real, y se
eliminó la entrada `python-skill` (su skill ya no existe en el registro).

Residuo en la skill real: la fila `javascript_code` de la matriz de
`multi-tool-orchestration-skill/SKILL.md` (tool_name del `javascriptExecutor`
retirado) → fila corregida a `process_manager`.

## Bloqueante 2 — éxito fantasma → D-3: fail closed en el fallback

**D-3.** `NodeExecutor._dispatch` devolvía `success: True` con el mensaje
genérico «Node {id} executed» para cualquier tipo sin handler. Tomada la
opción (b) de la revisión: el fallback ahora devuelve
`success: False` + `UNKNOWN_NODE_TYPE` con guía de remediación (reabrir el
canvas, reemplazar el nodo, re-sguardar). Justificación de cambiar el fallback
completo y no solo los tipos retirados: el propio comentario Wave 11.C declara
que todo tipo legítimo vive en el registro de plugins — cualquier llegada al
fallback es un tipo genuinamente desconocido (typo o tipo retirado), y cubre
la vía `handle_execute_node`, que no valida `node_type` y donde `force=true`
salta el gate de `execute_workflow`. Sin guarda parcial que deje el fantasma
vivo para el próximo tipo retirado.

Verificación: 171 tests de dispatch/execute_node en verde tras el cambio
(ninguno fijaba el éxito fantasma).

## No bloqueantes y residuos (mismo pase)

- `CLAUDE.md`: 726-727 («Code Editor» / «JS Executor Sidecar» → bullets
  actualizados a processManager), :999 (`workspace_dir` → processManager),
  :1010 (fila `server/nodes/code/` → `server/nodes/utility/`),
  :2725 («two sanctioned helpers» → «three», incluye
  `services.temporal._install._main`).
- `server/nodes/__init__.py:28`: árbol de docstring sin `code/`.
- `server/nodes/groups.py:42`: `register_group("code")` eliminado (ningún
  plugin declara el grupo; verificado con grep).
- `cli/commands/build.py:219`: comentario `[N/6]` → `[N/5]` (el código ya
  usaba `[N/5]`).
- `server/start.sh`: sin el bloque Node.js (`cd /app/nodejs && npm start &`).
- `.env.template`: cola `code-exec` fuera de la lista de ejemplo y fuera de
  los defaults documentados; `TEMPORAL_CODE_EXEC_CONCURRENCY` fuera de los
  ejemplos.
- `deploy/ec2/bootstrap.sh:64`: la justificación de Node 22 ya no cita
  «npm-installed plugin CLIs».
- `.github/actions/setup/action.yml:18`: «Nothing shipped needs Node» ya no
  menciona el sidecar.
- `docs-internal/desktop_host_contract.md:183`: los invariants del desktop ya
  no «bootean el sidecar».
- Tarjetas `node-logic-flows/` con «code executors» como toolset vigente:
  `autonomous_agent.md:20` → processManager; `chatAgent.md:114`,
  `aiAgent.md:146`, `_AGENT_BRIEF.md:53` → sin «code executors».
- `docs-internal/TEMPORAL_ARCHITECTURE.md`: cajas de los diagramas :71 y :294
  sin `python` / `js exec` / `ts exec` (reemplazos reales por cola).
- `docs-internal/release_build_pipeline.md`: overview alineado con el §3
  RETIRED (tercer objetivo del goal marcado como superseded, fila de la
  tabla marcada RETIRED, consumidores de bun sin el sidecar).

## Verificación final

```
( ulimit -v 4194304; python -m pytest tests/ -q )
→ 4105 passed / 0 failed (incluye los 4 tests de contrato nuevos)
python -m ruff check nodes/groups.py services/node_executor.py \
  tests/test_executors_removal_contract.py nodes/__init__.py
→ All checks passed
grep pythonExecutor/python_code/javascript_code en las 3 semillas → 0
```

## Item abierto (S1) — cobertura CI del contrato de tarjetas

`company docs nodes --check` hoy falla: 6 nodos sin tarjeta congelada
(`odooJsonRpc`, `telegramGetAttachment`, `telegramTool`, `blueflowReceive`,
`jev`, `msTodo`). Cardarlos e incorporar el chequeo al job de CLI tests queda
como ítem de seguimiento separado — inflar este PR con 6 tarjetas nuevas lo
desenfoca (la mitad correspondiente a semillas reales queda cubierta aquí por
`test_executors_removal_contract.py`, que ya valida los JSON que shippean).
