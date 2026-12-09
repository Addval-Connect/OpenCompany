# Odoo JSON-RPC (`odooJsonRpc`)

| Field | Value |
|------|-------|
| **Category** | tool / ai |
| **Backend handler** | [`server/nodes/tool/odoo_jsonrpc/__init__.py`](../../../server/nodes/tool/odoo_jsonrpc/__init__.py) — `OdooJsonRpcNode` (ToolNode); dispatched via `BaseNode.execute()` + the `@Operation("query")` method |
| **Tests** | [`server/tests/nodes/test_odoo_jsonrpc_tool_args.py`](../../../server/tests/nodes/test_odoo_jsonrpc_tool_args.py) |
| **Skill (if any)** | `server/skills/odoo_impl/` y `server/skills/odoo_migracion/` (el nodo es la única vía de lectura/escritura Odoo de esos flujos) |
| **Dual-purpose tool** | yes — tool name `odoo_jsonrpc` (output handle only, no input handle; `tool_schema_locked = True`) |

## Purpose

Llama al ORM de Odoo por JSON-RPC (`https://<host>/jsonrpc`, servicio `object`) desde un workflow o desde un AI Agent como herramienta. El operador configura UNA instancia en el panel (host, db, username, api_key); el modelo solo elige la llamada de negocio (modelo + método + dominio/ids/values) y opcionalmente pasa un override de conexión completo por llamada. Es el nodo con el que los flujos de migración Odoo (ArmandoOdoo, ArmandoMigrador) leen y escriben en las instancias de los clientes.

## Inputs (handles)

| Handle | Connection type | Required | Purpose |
|--------|-----------------|----------|---------|
| — | — | — | No tiene handle de entrada: el nodo es solo-herramienta (`ui_hints.isToolPanel`, `hideRunButton`); su llamada la hace el agente conectado al handle `output-tool` |

## Parameters

| Name | Type | Default | Required | displayOptions.show | Description |
|------|------|---------|----------|---------------------|-------------|
| `host` | string | `""` | yes (panel) | - | Hostname Odoo SIN esquema ni path; el nodo llama `https://<host>/jsonrpc` |
| `db` | string | `""` | yes (panel) | - | Nombre de la base Odoo |
| `username` | string | `""` | yes (panel) | - | Login Odoo (usualmente el email de la cuenta) |
| `api_key` | string | `""` | yes (panel) | - | API key / contraseña para el login JSON-RPC (`secret`) |
| `timeout` | int | `60` | no | - | Timeout HTTP en segundos (1-600); se aplica también a las llamadas con override |

Schema del tool input (lo que ve el modelo, `extra="forbid"`): `model` (requerido), `method` (Literal: `search_read` / `read` / `search` / `search_count` / `create` / `write` / `unlink` / `fields_get` / `load` / `call`), `method_name`, `domain`, `fields`, `ids`, `values`, `limit` (≤1000), `offset`, `order`, `args`, `kwargs` — más el override opcional `host`/`db`/`username`/`api_key`.

## Outputs (handles)

| Handle | Shape | Description |
|--------|-------|-------------|
| `output-tool` | object | Envelope `{ok, model, method, result, error}` hacia el agente (role: tools) |

### Output payload (TypeScript shape)

```ts
{
  ok: boolean;
  model?: string;
  method?: string;
  result?: unknown;          // filas / ids / conteo / fields_get, según method
  error?: Record<string, unknown>;  // presente solo con ok=false
}
```

## Logic Flow

```mermaid
flowchart TD
  A[Model elige model+method+args] --> B{¿Override de conexión?}
  B -- completo (host+db+user+key) --> C[Usar override]
  B -- ausente --> D[Usar config persistida del nodo]
  B -- parcial --> X[NodeUserError: override atómico]
  C --> E[https://host/jsonrpc — login uid]
  D --> E
  E --> F[service=object: method con args construidos]
  F -- HTTP/transport error --> X2[NodeUserError con host en el mensaje]
  F -- JSON-RPC error --> X3[NodeUserError: Odoo error: msg]
  F -- ok --> G[Return {ok: true, result}]
```

## Decision Logic

- **Override atómico**: los 4 campos de conexión (`host`,`db`,`username`,`api_key`) vienen todos o ninguno — un override parcial es `NodeUserError` antes de conectar. Un host hallucinado nunca puede emparejarse con las credenciales persistidas de otra instancia.
- **`timeout`**: siempre del panel (knob operativo, no identidad de instancia).
- **`load` vs `create`**: para filas con external id, `load` es idempotente (re-ejecutar actualiza) y registra el xmlid en `ir.model.data`; `create` no registra xmlid y escribirlo a mano falla con duplicate-key en la segunda corrida. Para `load`, `fields` es el header del import (primera entrada `'id'`, columnas relacionales `<field>/id`) y `values` son filas de strings (todo string, incluidos números y `'1'`/`'0'`).
- **`method='call'`**: método arbitrario Odoo via `method_name` + `args`/`kwargs` posicionales; los helpers ORM (`search_read`, etc.) ignoran `args`.
- **Error paths**: transporte/HTTP no-200/respuesta no-JSON/error JSON-RPC → todos `NodeUserError` con el host o el mensaje de Odoo en el texto (falla visible del operador, sin reintentos).

## Side Effects

- **Database writes**: en la instancia Odoo destino (`create`/`write`/`unlink`/`load`); tracking de uso en el backend vía el envelope de ToolNode
- **Broadcasts**: estándar del executor de nodos
- **External API calls**: `POST https://<host>/jsonrpc` (login + llamada ORM por cada ejecución)
- **File I/O**: ninguna
- **Subprocess**: ninguno

## External Dependencies

- **Credentials**: las del panel del nodo (`api_key` marcada secreta) o las del override por llamada; no usa el modal de credenciales
- **Services**: instancia Odoo accesible por HTTPS (JSON-RPC 2.0, servicios `common`/`db`/`object`)
- **Python packages**: `httpx`
- **Environment variables**: ninguna

## Edge cases & known limits

- El host va por el mismo sanitizado que el del panel (esquema/path fuera, un solo hostname) — pegar una URL completa en el campo funciona.
- `limit` máximo 1000 por llamada; paginar con `offset`.
- Un override parcial (p. ej. host sin api_key) se rechaza antes de conectar.
- Una llamada SIN override usa la config persistida tal cual — el candado cubre solo las llamadas con override (2026-12: la extensión del cerrojo a llamadas sin override vive en la rama `feat/odoo-jsonrpc-instance-gate`, no fusionada).
- `call` con métodos custom es responsabilidad del modelo: los args posicionales pasan tal cual.

## Related

- **Skills using this as a tool**: `server/skills/odoo_impl/*` (núcleo operador); los flujos de migración Odoo (canal de consulta para Analista/Transformador/Auditor, escritura solo CARGA) llegan con el PR de `postgres-migration`
- **Other nodes that consume this output**: cualquier agente con `output-tool` → `input-tools`
- **Architecture docs**: [docs-internal/node-logic-flows/README.md](./README.md)
