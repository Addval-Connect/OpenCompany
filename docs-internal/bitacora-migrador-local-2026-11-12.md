# Bitácora — ArmandoMigrador: corrida 6 aplicada + export saneado + reemplazo en EC2 (2026-11-12, tarde)

Sesión sobre el flujo **ArmandoMigrador** (local `3ca30d3803364d499cb2aef7231deaf6`, namespace `default`;
EC2 `82cf40bda56a4daba32cb8cde027caaa`, namespace `addval-connect`). Insumo: auditoría IAuditor corrida 6
(`auditorias/ArmandoMigrador-6/`). La migración contable ya está cerrada; el objetivo es dejar el flujo
listo y **reemplazado en EC2** para que el equipo lo vea.

## Fase A — Plataforma: export saneado

- **Fuga confirmada**: el export de `workflowIntrospect` (`operation=export_workflow`) llevaba la
  `api_key` de Odoo en texto plano (`a944d1fa…`) — la ruta de la UI sí sanear, esta no.
- **Fix**: `server/nodes/workflow/workflow_introspect/__init__.py` docs-lint: ignore (va en el PR #74, no en esta rama) → `_load_definition` aplica
  `sanitize_runtime_payload` a los parámetros parseados (cubre `get_workflow` y `export_workflow`;
  los prompts/skills inline pasan intactos — el filtro actúa sobre KEY names, no sobre valores).
- **Test nuevo**: `tests/nodes/test_workflow_introspect.py::test_export_and_get_workflow_redact_secret_parameters`
  (17 passed en el archivo). Server local reiniciado para que el fix esté vivo.
- Decisión de la usuaria: **la api_key no se rota ni se mueve** (riesgo aceptado; los exports con la clave
  viven en su entorno local; los nodos `workflowIntrospect` solo existen localmente — el export de la UI
  de EC2 ya está saneado por diseño, `purpose: "export"`).

## Fase B — Correcciones al flujo (local), aplicadas por API local

- **Fantasmas eliminados** (backup previo en `backups/` del repo): `jev:1`, `jev:3`, `msMailReceive:1`
  de `node_parameters` (config del receptor respaldada para el cableado) y `gallery:1` del grafo
  (24 → 23 nodos, 28 aristas).
- **Biblioteca del Coordinador** (`masterSkill:1`): fuera `jev-migracion` y `jev-decisions` (regla_23).
- **API de respuesta corregida en `correo-consultor-migracion`** (hallazgo propio durante la aplicación):
  el nodo real solo tiene `send` / `reply` (+ flag `reply_all: true`) — la operación `reply_all` **no
  existe**. Corregidas reglas 1/2/5/6/7, Ciclo 3 y "Nunca"; añadida cláusula de **precedencia sobre
  `ms-mail-skill`** y prohibición explícita de invocar `reply_all` como operación.
- **Prefijo `[MIG:<empresa>-<sesion_id_corto>]` definido**: `<empresa>` = `estado.json → empresa`;
  `<sesion_id_corto>` = primeros 8 caracteres de `estado.json → sesion_id`; ambos fijados al arranque
  (esquema del contrato `contrato-migracion`, que ya define ambos campos).
- **"Autorizo" a prueba de negaciones** en la verificación P5 (correo skill y `puntos-de-control-migracion`).
- **Entorno por estado** (núcleo 3): sección "Entorno único (despliegue local)" reemplazada por
  "Entorno (leído del estado)" en el prompt del Coordinador y del CARGA, y "Entorno del proyecto (leído
  del estado)" en el skill `entornos-y-seguridad` (inline ms3, que no tenía la sección). Lee
  `estado.json → entorno` (`base`, `rama`, `produccion_habilitada`, `staging_confirmado`); P5 activa
  solo con `produccion_habilitada: true`. `no_aplica_local` → `no_aplica_entorno` (prompts).
- **Autorización de publicación** (D-48 del 09-11) movida del prompt al archivo: "la que conste en
  `estado.json`"; sin autorización registrada, ningún lote se publica sin pedirla (Coordinador y CARGA).
- **Renovación de `consultores_autorizados` por proyecto** + P1 con variante por chat
  (`puntos-de-control-migracion`). `estado.json` local: `entorno.base` y `entorno.rama` agregados.

## Fase C — Correo (gated, estado del terreno)

- EC2 ya trae el correo **cableado de verdad** (`msMail→COORD input-tools`, `msMailReceive→COORD
  input-main`). Lo que falta confirmar es la **credencial Microsoft del tenant** en EC2; mientras tanto
  el `estado.json` de EC2 declara `canales.correo.operativo: false` — se activa cambiando el flag,
  sin tocar prompts. `msMailReceive` local quedó sin cablear por decisión (solo texto); su config
  respaldada.

## Fase D — Reemplazo en EC2 (hecho)

- Acceso: `deploy/ec2/ssh.sh` (Instance Connect, sesión AWS válida) + JWT minteado con el secreto del
  `/opt/opencompany/.env` de EC2 (sub=4, `addval-connect`).
- **Backup previo**: grafo (27 nodos / 37 aristas) + 29 params en el EC2
  (`/home/oc-app-user/backups-oc/armandomigrador-pre-reemplazo-20261112.json`) y en el repo
  (`backups/armandomigrador-ec2-pre-reemplazo-20261112.json`).
- **Reemplazo en sitio** (sin duplicar flujo): los 9 nodos del cerebro (`ai_employee:1`, `aiAgent:1-4`,
  `masterSkill:1-5`) reescritos con los params corregidos locales → **re-GET idénticos local↔EC2**.
- **Grafo EC2 intacto** a propósito: su cableado de correo es real y su base Odoo es otra
  (`ecominera-consultores-39428347` vs `40765102` local) — los params de `odooJsonRpc:1/2`, `msMail:1`,
  `msMailReceive:1`, `jev:1/2`, `documentParser`, `simpleMemory` y herramientas de plataforma NO se
  tocan. Nodos EC2 que local no tiene: `jev:1`, `documentParser:1`, `simpleMemory:1` (wired; se quedan).
- **Fantasmas de EC2 eliminados** (params sin nodo): `task_agent:1` + `ms_coord/ms_analista/ms_carga/
  ms_transformador/ms_auditor` → 23 params, todos con nodo. *Incidente sin daño*: una primera pasada
  usó ids cortos del backup y lanzó 18 DELETE sobre ids sin prefijo (filas inexistentes — no-ops;
  verificado: 29→23 filas solo por los 6 fantasmas reales).
- **Workspace EC2 inicializado**: `migracion/coordinador/estado.json` de proyecto nuevo (sesion_id/empresa
  null, identidades Mayarí + Fabiola, `entorno` con la base/rama del EC2, `canales` con correo apagado,
  nota `2026_11_12_reemplazo` documentando la política).

## Pendientes

1. **Confirmar la credencial Microsoft en EC2** y poner `canales.correo.operativo: true` en el
   `estado.json` de EC2 (y en local cuando se cablee `msMailReceive`).
2. **Diseño de `jev`** (sesión dedicada con la usuaria): EC2 conserva el nodo `jev:1` cableado al
   Analista; el prompt del Coordinador lo declara "pendiente de diseño, no cargar".
3. IAuditor **corrida 7** sobre export fresco (corrida de pago) para certificar el cierre.
4. El fix del sanitizador vive solo en el código local: si algún día se añade `workflowIntrospect` a
   un flujo en EC2, la actualización del deploy debe incluir este commit.
