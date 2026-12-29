# Bitácora — Plan 3: sincronización de `main` en local (2026-12-22)

> Ejecución del plan `~/.opencode/plan/plan-3-sincronizacion-local.md`.
> Metodología: cronología UTC, decisión explícita por paso, backup-verificado-antes-de-tocar.

## Estado inicial (23:00 UTC−3)

- Rama activa `postgres-migration` @ `cc49e8e4`. Árbol sucio: `.env` modificado
  (+8 líneas: `DATABASE_URL`, `WORKFLOW_CONTROL_CRASH_RECOVERY`,
  `API_KEY_ENCRYPTION_KEY` ya existente con valor real) y
  `docs-internal/bitacora-deploy-namespaces-owner-2026-12-14.md` sin trackear. docs-lint: ignore (esa bitácora vive commiteada en la rama `postgres-migration`, commit `cd20cc95` — la cita del plan 3 es a la otra rama, no a este árbol)
- `origin/main` @ `d4c63461` (PR #93).

## Fase 0 — Preservación

- **Bitácora sin trackear** → commiteada en `postgres-migration` (`cd20cc95`),
  rama donde se escribió, patrón `899cd7fe`.
- **`.env`** → respaldo íntegro en `/tmp/opencode/sync-backup/.env` antes de
  tocar nada. Descubierto que `.env` está **trackeado** en el repo (no
  gitignored como sugiere AGENTS.md) y difiere entre ramas — decisión
  pendiente para la daily (ver hallazgos).
- **`server/config/model_registry.json`** → tenía el bit **skip-worktree**
  activo y una regeneración local del 15-dic sin commitear (477 modelos).
  Respaldo en `/tmp/opencode/sync-backup/model_registry.json`. Decisión: el
  árbol toma la versión de `main` (464 modelos, ya revisada por PR) y el bit
  skip-worktree queda **retirado** — el archivo vuelve a ser visible para git.

## Fase 1 — Traer main

- `git fetch --prune` (2 remotas viejas eliminadas: `docs/blueflowtool-card-fix`,
  `docs/node-logic-cards`).
- `main` fast-forward a `d4c63461`.

## Fase 2 — Worktree

- `git worktree add ~/OpenCompany-pg -b postgres-migration-clean
  postgres-migration` + `git merge origin/main`.
- **17 conflictos add/add**, resueltos así:
  - `server/skills/odoo_migracion/**` + `server/skills/autonomous/multi-tool-orchestration-skill/SKILL.md`
    → **versión de `main`** (revisada por #88 / retiro executors #86; nomenclatura
    `migracion-*` y snapshot 2026-11-18).
  - `CLAUDE.md`, `deploy/ec2/bootstrap.sh` → **`main`** (revisada; el diff de la
    rama era una frase informativa sobre CLIs npm).
  - `server/nodes/workflow/workflow_introspect/meta.json` docs-lint: ignore (el nodo completo solo existe en `postgres-migration`; la cita describe el estado de la rama, no de este árbol) → **se conserva el de
    la rama**: el nodo completo solo existe en `postgres-migration` (main nunca
    lo tuvo; verificado con `git grep` sobre `main` — 0 referencias). Parte del
    material a trocear en el plan 4.
  - `server/pyproject.toml` → base de `main` + re-añadidos `asyncpg>=0.29.0`,
    `alembic>=1.20.1` y el marker `postgres:` (el resto del diff era formatting).
  - `server/requirements.txt` → base de `main` (pins más nuevos) + `asyncpg==0.32.0`.
- Merge commit `e3014cb7`.

## Re-medición del diff (insumo del plan 4)

- **Antes** (referencia 18-dic): 281 archivos, +26.547/−6.590.
- **Después del merge**: **157 archivos, +24.910/−2.882** (`git diff --stat
  origin/main...HEAD`). Baja ~124 archivos: el contenido ya absorbido cayó
  solo del diff, como preveía el plan.

## Fase 3 — Sanity del worktree

- `uv lock` + `uv sync` OK (222 paquetes); `bun install` OK (1.151 paquetes).
- `bun run --filter react-flow-client typecheck` → **exit 0**.
- `uv run pytest tests/ -q` → **4.216 passed, 8 skipped, 0 fallos** (7:42;
  referencia orden-repo: 4.165/0 — crece con los PRs #86-#93 absorbidos).

## Hallazgos que escapan del plan (para la daily)

1. **`.env` está trackeado en git** — AGENTS.md lo describe como local y
   gitignored, pero está commiteado y difiere entre ramas (main eliminó
   `AUDITABLE_NAMESPACES`). Decidir política: des-trackear + `.gitignore` +
   `.env.example`, o aceptarlo.
2. **Clave de cifrado**: el `.env` de `main` trae
   `API_KEY_ENCRYPTION_KEY=dev-encryption-key-…` (placeholder) mientras la
   máquina local usa la clave real de 64 hex (respaldada). Si producción usa
   el placeholder, `credentials.db` del EC2 cifrada con otra clave no
   desencriptaría — verificar qué clave usa el EC2 antes del plan 1.
3. **`AUDITABLE_NAMESPACES`** desapareció de `.env` y de `.env.template` en
   `main` — confirmar si el knob de `workflowIntrospect` se retiró a propósito.
4. **`model_registry.json`**: dos regeneraciones divergentes (local 15-dic con
   477 modelos vs `main` con 464). Respaldo conservado; decidir cuál es SSOT y
   cómo se regenera.
5. **Plan del nodo memory disponible**: `~/.opencode/plan/plan-memoria-tags-2026-12-22.md`
   (hardening de `tags` en Simple Memory tras el incidente del 18-dic en EC2;
   PR pequeño desde `main`, puede correr ya, debe aterrizar antes del vuelco).

## Adenda 2026-12-22 (cierre del plan 3)

- Suite del worktree: **4.216 passed, 8 skipped, 0 fallos**. Plan 3 cerrado
  (checkboxes marcados en `~/.opencode/plan/plan-3-sincronizacion-local.md`).
- **Secuencia acordada hasta el vuelco a Postgres** (para comunicar):
  1. Deploy + verificación de `main` en EC2 (planes 1-2; operación, no PR).
  2. PR de memoria (Simple Memory: `tags` + `vector` blindados por
     TypeDecorator + prohibición documentada del SQL directo contra
     memoria) — **decisiones de las preguntas abiertas tomadas por la
     operadora el 22-dic: ambas sí**; no requieren consulta a Daniel.
  3. PR de Postgres (núcleo: 30 archivos, +3.171/−527 post-merge; PG +
     Alembic + guardas Temporal). Bloqueo real: revisión/aprobación del
     equipo (Daniel idealmente, cualquiera vale).
  4. PRs chicos con el resto de la rama (skills, docs, introspect): no
     bloquean el vuelco.
  5. Carril B (provisionar PG gestionado, ensayos) → ventana de vuelco con
     rollback ensayado. Post-vuelco: SQLite congelado como foto; FTS5 y
     scripts operadores quedan en backlog sin urgencia.
