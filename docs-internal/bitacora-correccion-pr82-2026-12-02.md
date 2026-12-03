# Bitácora — Corrección del PR #82 (Outlook) · 2 de diciembre de 2026

Circuito: plan → trabajo → bitácora → auditoría. Cada hallazgo de la revisión de
Daniel (DHerrmannP, 18-nov, CHANGES_REQUESTED: 12 comentarios en línea + cuerpo,
`R1–R12` / `B1–B6`) con su corrección red-green: test en rojo antes de tocar
código, verde después, comando y output pegados. Decisiones de diseño tomadas
por la operadora (Maya) sobre la prescripción de Daniel; JP aprueba; Daniel
re-revisa. Plan rector: `OCDocs/Planes JP/Plan 1 v2 — Corrección del PR 82.plan`.

## Entorno y línea base

- Worktree `~/OpenCompany-pr82` sobre `feat/ms-mail-reply-html` @ `8d6d6b05`
  (el árbol `~/OpenCompany` en `postgres-migration` quedó intacto, con su
  trabajo en curso).
- `cd server && uv sync` desde `server/uv.lock` (163 paquetes).
- Línea base: `uv run pytest tests/nodes/test_microsoft.py -q` → **79 passed**;
  `uv run ruff check` sobre los 3 archivos objetivo → limpio. Coincide con los
  «79 tests en verde» que declara el body del PR.
- El `ulimit -v` del comando original resultó innecesario en este entorno.

## Descubrimiento previo: los tests existían, en otra rama

Los 5 tests de `resolve_mail_folder` que cubren el comportamiento implementado
(`TestResolveMailFolder`) viven solo en `postgres-migration`, traídos por
`83cb7de1` (linaje `correo-v2-repo`, «deuda de #75»). La rama del PR tenía
**cero cobertura** — Daniel revisó con razón. Los 5 se portaron al PR en el
commit de A1 (verdes de inmediato: fijan comportamiento ya existente).

## A1 — Passthrough de folder-id + idempotencia (R5, R4) · `15cbf529`

- Rojo: 3 tests nuevos → `3 failed`
  (`Mail folder not found: 'AQMk…'` para la id explícita; lo mismo para la id
  re-consumida — idempotencia; `DID NOT RAISE` para la fila sin id).
- Handler (D-1(b)): `_probe_mail_folder` — `GET mailFolders/{valor}`
  URL-encoded; 200 → verbatim; 404 → listado por `displayName`; fila sin id →
  error, nunca devolución silenciosa. `_graph_get_response` extrae el GET con
  reintento 401 compartido. De paso: quitado el re-import de `NodeUserError`
  (`_base.py:204`, nit de Daniel).
- Verde: **87 passed** (79 + 5 portados + 3) + ruff ok. Los 3 portados
  necesitaron su mock del sondeo (la secuencia de llamadas Graph cambió).

## A2 — Well-known completo + paginación (R1, R3) · `d1cc7af8`

- Rojo: 12 failed (10 well-known del segundo decena parametrizados — hoy
  golpeaban Graph y fallaban; carpeta en página 2 no encontrada;
  `KeyError: '$select'`).
- Handler: `_WELL_KNOWN_FOLDERS` con los 17 nombres documentados; listado por
  `params={"$top": "100", "$select": "id,displayName"}` siguiendo
  `@odata.nextLink` (tope 50 páginas ≈ 5.000 carpetas, anti-bucle);
  subcarpetas declaradas fuera de alcance.
- Verde: **99 passed** + ruff ok. Un descuido del test corregido en el camino
  (el mock del sondeo de «Archivo 2023» con su `%20`).

## A3 — Clases de error en triggers (R10, D-2) · `fc662dd1`

- Rojo: 4 failed / 22 passed (`test_probe_503…`, `…propagates_transient…`,
  `…retries_and_survives`, `…broadcasts_error_status`).
- Handler: `MicrosoftGraphTransientError` (NO `NodeUserError` — Temporal
  filtra no-reintentables **por nombre de tipo**); sondeo: 401/429/5xx →
  transitorio, 400/403 → config; `_ensure_resolved_folder` propaga sin
  reenvolver ni duplicar logs; `polling.py` legacy: config → stop visible sin
  quemar reintentos, transitorio → backoff 5/10/20/40/60 s (~2 min);
  `PollingTriggerWorkflow` difunde `status: "error"` por el canal de
  trigger-status al agotarse un ciclo.
- Verde: **117 passed** + ruff ok (7 archivos). Un bug del arnés de test
  corregido (`is_running` era async; la corutina la llama sin await — un
  objeto-corutina es siempre truthy y el loop no terminaba).

## A4 — Id persistente + baseline visible (R9, R11, D-3(i)) · `ea4b39a3`

- Rojo: 3 failed (`KeyError: 'resolved_folder'`; el merge no ocurría —
  `assert 'Migración' == 'FIDMIG'`; `DID NOT RAISE` — el fallo se tragaba).
- Handler: la actividad devuelve `resolved_folder`; el workflow lo mergea en
  los params del ciclo siguiente (`params` ES `listener_data["filter_params"]`,
  sobrevive `continueAsNew`) — elimina ~1.440 llamadas Graph/día por trigger;
  `execute()` resuelve ANTES del `try` del baseline: el fallo termina con
  envelope de error y ningún ciclo corre.
- Verde: **120 passed** + ruff ok. Matiz de contrato: `execute()` nunca lanza,
  devuelve envelope — el test se ancló a eso. El arnés debía snapear params
  (aliasing: el mismo dict mutado reescribía el pasado).

## A5 — Notas de la mitad de reply (R2, R6, R7, R12) · `3eb8032e`

- Rojo: 2 failed (tope total de payload — hoy send/reply salían felices
  excediéndolo; el reply no contaba su cuerpo embebido). Más 1 test R2 rojo
  (`token.assert_awaited_with("ns-test-1")`). Una falla de arnés corregida
  (el op `send` exige `body`; el test no lo mandaba).
- Handler: `_attachment_objects(paths, ctx, body_length)` compartido por
  `_send`/`_reply` — tope por **mensaje** (body + adjuntos) con mensaje claro
  en vez del 4xx opaco; comentarios sin RTF (R6); `resolve_mail_folder` con
  default `get_active_namespace()` (R2 — «owner» es principal, no namespace).
- R12: restauradas las aserciones endpoint+body de
  `test_reply_all_uses_replyall_endpoint` (guardia, verde con código correcto).
- Verde: **106 passed** + ruff ok.

## C — Cards congeladas + ayuda (B2, B3, R6-cards) · `b17e25eb`

`msMailReceive.md`: contrato del param `folder` (tres formas, paginación,
subcarpetas fuera de alcance), resolución una vez + persistencia entre ciclos
y `continueAsNew`, clases de error por camino, broadcast de error, llamadas
Graph de resolución. `msMail.md`: params de reply (to/cc/body/body_type/
attachments; comment XOR body), output con `attachments_sent`, tope por
mensaje (el cuerpo embebido del reply cuenta), override de destinatarios.
`MailReceiveParams.folder`: ayuda con las tres formas (B3). Verde: **339
passed** (nodos + contrato + self-containment) + ruff ok.

## D4 — Nits mecánicos (B5) · `625f3742`

`and` sin efecto quitado; `import json` al bloque stdlib; test duplicado
parametrizado (comment / html-body); default `inbox` consolidado —
`resolve_mail_folder` es la única autoridad del caso vacío. **106 passed**.

## Puerta completa antes de pushear

`cd server && uv run pytest tests/ -q` →
**4140 passed, 2 skipped, 36 deselected (live), 0 failed** en 5m23s.

## Números del PR tras la corrección

`git diff --stat origin/main...HEAD` → 11 archivos, +1303 −77, 10 commits
(2 originales + 1 merge de origin/main + 7 de corrección).

## Decisiones registradas (operadora, 2-dic, sobre la prescripción de Daniel)

- **D-1(b)**: probe `GET mailFolders/{valor}` primero, 404 → displayName.
- **D-2**: prescripción de Daniel ratificada (transporte reintentable, config
  fatal, not-found visible por estado del nodo).
- **D-3(i)**: id resuelta persistida en el estado del workflow.
- **D-4(i)**: verificación sandbox del override de cc en `replyAll` (S1) —
  pendiente de ejecución, con aprobación explícita (envía un correo real).

## Pendientes al cierre de la bitácora

- S1 (envío sandbox, R8) — pendiente.
- Body del PR con números reales + línea del cambio `comment`+`body` (D1/B6).
- Respuesta punto por punto a Daniel (D5) y push (D6).
- Nota honesta: el commit 1 (`f36814cb`) anuncia un fix de
  `test_workflow_introspect` que no está en este PR — el fix vive en su gemelo
  de contenido `0b649326` (linaje `correo-v2-repo` → `postgres-migration`). No
  se reescribe historia (rompería los anclajes de los 12 comentarios de
  revisión); se documenta aquí y en el body del PR.
