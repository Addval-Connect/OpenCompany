# odoo_migracion — skills del flujo ArmandoMigrador

Skills del flujo **ArmandoMigrador** (`addval-connect`): migración contable de un sistema de
origen a Odoo 19. La fuente del diseño es el paquete `skills-migracion-odoo`; de su material
versionado en el repo queda `docs-internal/paquete-migracion/adaptado/backups/` (los originales
no están en git).

## Relación con lo que corre

El flujo en canvas lleva estos skills **inline** en los `skills_config` de sus 5 nodos
`masterSkill`, marcados `isCustomized: true`. Este folder es el espejo de ese contenido
(snapshot del 2026-11-18): mismo cuerpo, con frontmatter. La sincronización es **manual**
(hoy no hay mecanismo ni test que la garantice); la fuente de verdad en runtime es la
skill cargada en el nodo, y el `SKILL.md` es la semilla/reset — corrige un hecho aquí,
actualiza también el snapshot inline (en la próxima sesión de mutación) y viceversa.

## Distribución por agente

| Agente | Skills propios | Compartidos |
|---|---|---|
| Coordinador | `orquestacion-migracion`, `puntos-de-control-migracion`, `correo-consultor-migracion`, `jev-migracion` | `contrato-migracion` |
| Analista | `migracion-analisis`, `migracion-diseno` | `dominio-migracion`, `contrato-migracion`, `jev-migracion`, `migracion-odoo-rpc-transporte`, `migracion-taxonomia-errores-odoo`, `migracion-localizacion-chile`, `migracion-convencion-ids-externos` |
| Transformador | `migracion-transformacion` | `dominio-migracion`, `contrato-migracion`, `migracion-convencion-ids-externos`, `migracion-localizacion-chile` |
| Auditor | `migracion-auditoria` | `dominio-migracion`, `contrato-migracion`, `migracion-taxonomia-errores-odoo`, `migracion-odoo-rpc-transporte`, `migracion-localizacion-chile` |
| CARGA | `migracion-carga`, `bucle-de-correccion-migracion` | `migracion-odoo-rpc-transporte`, `migracion-taxonomia-errores-odoo`, `migracion-entornos-y-seguridad`, `contrato-migracion`, `dominio-migracion`, `migracion-localizacion-chile`, `migracion-odoo19-diferencias`, `migracion-scripts-verificados-de-carga-odoo` |

Más los skills de plataforma que refleja cada nodo: `skill`, `task-manager`, `write-todos-skill`,
`ms-mail-skill`, `jev-decisions`, `process-manager-skill`. Y la skill de biblioteca `voz-humana`
(tono y contenido del correo al consultor; la invocan `correo-consultor-migracion` y
`lenguaje-consultor-migracion`).

## Nota sobre duplicados con odoo_impl

Siete skills de este paquete (`migracion-odoo-rpc-transporte`, `migracion-taxonomia-errores-odoo`,
`migracion-entornos-y-seguridad`, `migracion-localizacion-chile`, `migracion-odoo19-diferencias`,
`migracion-convencion-ids-externos`, `migracion-scripts-verificados-de-carga-odoo`) comparten diseño
con skills de `server/skills/odoo_impl/` de las que **no son copias exactas**: están adaptadas al
dominio migración (rutas `07-auditoria/` en vez de `07-validacion/`, roles Transformador/Analista,
fases de carga en vez del grafo `depende_de`, `06-lotes/` en vez de `05-plantillas/`). Las 7 llevan
el **prefijo `migracion-`**: el registro global (`skill_loader.scan_skills`) indexa por `name` y una
skill con nombre repetido ensombrece a la otra sin aviso. `bucle-de-correccion-migracion` no colisiona
(en `odoo_impl` la skill se llama `bucle-de-correccion`). Regla de sincronización:
un hecho de Odoo (campo, método, versión) se corrige en AMBOS folders — el paquete original ya
traía la misma advertencia.

## Adaptaciones de plataforma aplicadas (21-oct-2026)

- `sandboxed_python` / `sandbox-de-codigo-en-opencompany` (retirados el 20-oct) →
  **`process_manager` + `data`**: script escrito con `data` en el workspace, `python3` real vía
  `process_manager`, salida por stdout en una línea JSON. El Transformador escribe `06-lotes/`
  así.
- `archivos` / `fileRead` → `data` (dataSource: CSV/JSON/XLSX/PDF/HTML paginado).
- `migracion-odoo-rpc-transporte` ganó la sección **Override de instancia por llamada** (PR #50), ausente
  en el paquete; y su ruta de introspección alineada al contrato migración
  (`02-instancia/introspeccion.json`).
- `migracion-convencion-ids-externos`: validador → Auditor (`migracion-auditoria`), abreviaturas
  `account.move` → `move` y `account.move.line` → `move_line`.
- `migracion-scripts-verificados-de-carga-odoo`: rutas al contrato migración
  (`06-lotes/lotes/…`, `08-carga/capacidades-instancia.json`).
