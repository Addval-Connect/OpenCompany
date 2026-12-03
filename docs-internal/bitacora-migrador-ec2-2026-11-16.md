# Bitácora — ArmandoMigrador/EC2: análisis de consistencia prompts ↔ nodo `ms_mail` (2026-11-16)

Sesión de **investigación de solo lectura** (no se modificó código ni flujos). Objetivo de la usuaria:
saber si el flujo **ArmandoMigrador** en EC2 (id `82cf40bda56a4daba32cb8cde027caaa`, namespace
`addval-connect`) es consistente entre los prompts/system messages de sus agentes y el código/uso del
nodo Outlook (`ms_mail`), de cara a activar el correo contra la **casilla compartida `atask@addval.cl`**
con el flujo ArmandoOdoo. Todo el análisis vive en este repo; no se conectó al host (eso queda pendiente).

## Evidencia usada

| Fuente | Qué contiene |
|---|---|
| `docs-internal/paquete-migracion/adaptado/backups/armandomigrador-ec2-pre-reemplazo-20261112.json` | Backup **pre-reemplazo** del grafo EC2 (27 nodos / 37 aristas) + 29 params. Solo sirve como referencia del cableado; los params del cerebro ya fueron reescritos después (Fase D del 12-nov). |
| `docs-internal/paquete-migracion/adaptado/backups/ai_employee_1_params-local-2026-11-12.json` | Versión **Fase 1** del Coordinador: regla de entrada, chat-only, correo y `jev` pausados hasta Fase 2. |
| `docs-internal/bitacora-migrador-local-2026-11-12.md` | El reemplazo en EC2 del 12-nov: los 9 nodos del cerebro (`ai_employee:1`, `aiAgent:1-4`, `masterSkill:1-5`) reescritos con params corregidos locales, re-GET idéntico. Grafo EC2 intacto; correo cableado real (`msMail:1` → COORD `input-tools`, `msMailReceive:1` → COORD `input-main`). |
| `server/skills/odoo_migracion/correo-consultor-migracion/SKILL.md` (versión local, **sin commit**) docs-lint: ignore (va en el PR #76, no en esta rama) | API de correo exigida al Coordinador: `send` para hilo nuevo, `reply` + `reply_all: true` para respuestas, `body_type="html"` siempre, `to`/`cc` explícitos, anclas por `message_id`/`conversation_id` entrantes. |
| `server/nodes/microsoft/mail/__init__.py` y `server/nodes/microsoft/mail_receive/__init__.py` en `origin/main` vs HEAD | La comparación clave (ver tabla abajo). |

Estado git al cierre: rama de trabajo `feat/correo-v2-repo` (`d4d102ee`), 28 commits adelante de
`origin/main` (`66d11413`, idéntico a `main` local — **repo sincronizado con GitHub**) + 10 archivos
modificados sin commit (skills .md corregidos, `workflow_introspect` sanitizador, `tools.py`, test)
y 11 sin seguimiento (bitácoras/backups). El commit del reply-HTML (`0b649326`, 28-oct, Mayarí)
**solo existe en la máquina local**: sin push, sin PR.

## Hallazgo 1 — Capacidades del nodo `ms_mail`: main (EC2) vs rama feature (local)

| Capacidad | `origin/main` (código que EC2 corre) | Rama feature (local) |
|---|---|---|
| `send` con HTML y adjuntos | ✅ (PR #7 de José Tomás, sep-2026) | ✅ |
| `reply` con `body_type="html"` (plantilla) | ❌ solo `comment` texto plano; con solo `body` → `NodeUserError: Reply comment is required` | ✅ (`0b649326`) |
| `reply` con adjuntos | ❌ | ✅ |
| `reply` con override `to`/`cc` (evita re-incluir `atask@addval.cl` → bucle) | ❌ | ✅ |
| `move` de correos | ❌ | ✅ (`8a49639c`, en PR #75) |
| `mail_receive` carpeta por **nombre** visible ("Migración" → ID) | ❌ pasa el nombre verbatim → Graph 404 | ✅ (`resolve_mail_folder`) |
| `mail_receive` carpeta por ID / well-known | ✅ | ✅ |
| `send` no devuelve `message_id` | ✅ (correcto en ambas) | ✅ |
| Hilos anclados por `message_id`/`conversation_id` del entrante | ✅ (`_summarize` los incluye) | ✅ |

**Conclusión:** los prompts/skills del Migrador describen la API de la **rama feature**, no la del
código desplegado en EC2. El día que el correo se active, `reply` HTML con adjuntos y el override de
destinatarios fallarán o se comportarán mal (reply en texto plano; imposible evitar el reenvío a la
casilla propia). La carpeta "Migración" por nombre también fallaría en el receptor.

**Atenuante:** hoy el riesgo está dormido — `estado.json` de EC2 declara
`canales.correo.operativo: false` (falta confirmar la credencial Microsoft del tenant; pendiente 1 de
la bitácora del 12-nov). Nada explota hasta activar el canal.

## Hallazgo 2 — Consistencia LÓGICA de los prompts (independiente del código)

Coherente entre sí:

- Solo el Coordinador tiene correo (prompt + grafo + skills + "No tienes correo" en los 4 agentes). ✓
- Casilla compartida ya diseñada en el prompt: solo carpeta `Migración`, solo asuntos `[MIG:`,
  **no mover/reenviar correos ("de eso se encarga ArmandoOdoo")**, nunca mandar a la casilla propia. ✓
- Autoridad en archivos: `estado.json` manda sobre memoria/contexto; P1–P5 se cierran leyendo
  archivos; producción exige `produccion_habilitada: true` en archivo (lección D-48). ✓
- Roles aislados: Analista no escribe, Transformador no se audita, Auditor solo lectura,
  CARGA único escritor; nadie delega ni decide avance salvo el Coordinador. ✓
- Regla de entrada Fase 1 ya prevé conflictos ("si cualquier skill te ordena llamar a `jev`,
  prevalece esta sección"). ✓

**Una contradicción a corregir (Fase 2 del correo):** el principio 8 del Coordinador dice
*"Todo correo al consultor sale con `send`, en HTML"*, mientras el skill
`correo-consultor-migracion` manda *"respuestas y seguimientos salen por `reply` con
`reply_all: true`; responder con send rompe el hilo"*. Órdenes opuestas al LLM. La cláusula de
precedencia existente solo resuelve prompt vs skills de plataforma, no prompt vs skill del proyecto.
Arreglo sugerido (una línea): "todo correo sale en HTML con las plantillas del skill de correo; el
skill define si va por `send` o `reply`". En la versión Fase 1 (correo pausado) el problema es de
facto esquivo, pero para reactivar el correo hay que corregirlo.

## Hallazgo 3 — PRs abiertos (los 4 de Mayarí, todos MERGEABLE pero sin review)

| PR | Contenido | Lectura del 15/16-nov |
|---|---|---|
| #73 | Guard del script de actualización de EC2: rechaza árbol sucio o rama inexistente en origin. | Inofensivo y útil para deploys; decidir si vive o muere. |
| #74 | workflowIntrospect (**draft**) | La usuaria no lo subirá: indecisión sobre seguridad del nodo cross-namespace. Ojo: el fix del sanitizador de api_key (`workflow_introspect`, sin commit) va con ese nodo — si se cierra #74, ese fix necesita PR propio pequeño. |
| #75 | Dos cosas juntas: (a) op `move`, (b) resolución de carpeta por nombre en `mail_receive` | (a) prescindible para Migrador (el prompt asigna el mover a ArmandoOdoo/Outlook). **(b) sí es necesario** para `folder: "Migración"`. Opción: dividir el PR dejando solo (b), o configurar carpeta por ID y descartarlo entero. |
| #76 | Núcleo de skills de migración Odoo | Quedó a medias frente a lo ya subido al flujo; o actualizar la rama con las versiones corregidas (sin commit hoy) o cerrar y reabrir. |

**Falta un PR que no existe aún:** el reply-HTML/adjuntos/override (`0b649326`) va después de #75
(mismo archivo `mail/__init__.py`) para evitar conflictos.

## Cadena para dejar el correo operativo en EC2 (orden)

1. Committear los cambios pendientes (skills corregidos + sanitizador) y definir el set de PRs
   (ver tabla de arriba).
2. Merge a `main` de: #75 (o su mitad de resolución de carpetas), el PR nuevo del reply-HTML,
   y los skills que correspondan.
3. Deploy a EC2 (workflow `Deploy to EC2` — manual dispatch, corre predeploy completo — o
   `./deploy/ec2/deploy.sh` local).
4. Confirmar credencial Microsoft del tenant en EC2 y poner `canales.correo.operativo: true`.
5. Corregir el principio 8 del Coordinador (contradicción send/reply) antes de la Fase 2.

## Pendientes de verificación en el host (requieren sesión AWS válida, vía `deploy/ec2/ssh.sh`)

- Versión/código realmente desplegado en `/opt/opencompany` (el análisis asume ≈ `origin/main`;
  confirmarlo evita sorpresas).
- Re-GET de `masterSkill:1-5` y `ai_employee:1` en EC2 para certificar que el reemplazo del 12-nov
  quedó como registra la bitácora.
- Estado de `estado.json` EC2 (`canales.correo.operativo`) y credencial Microsoft del tenant.
