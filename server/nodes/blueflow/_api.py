"""Single source of truth for the Blue Process v1 API call matrix.

``blueflowAction`` (workflow) and ``blueflowTool`` (AI agent tool) both
route through this table — the lesson ``telegram/_send.py`` recorded
after its two dispatch copies drifted: adding an endpoint is one entry
here, not a branch in two files.

Each entry carries the HTTP method, the path template (formatted with
the ids the caller supplies) and which ids the operation requires. The
response shaping (ok / status_code / data, NodeUserError on >= 400)
also lives here so both surfaces report failures identically.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from services.plugin import NodeUserError

DEFAULT_API_URL = "http://localhost:3000"

# operation -> method / path template / required ids.
OPERATIONS: Dict[str, Dict[str, Any]] = {
    "list_processes": {"method": "GET", "path": "/processes"},
    "get_process": {
        "method": "GET",
        "path": "/processes/{process_id}",
        "requires": ("process_id",),
    },
    "list_records": {"method": "GET", "path": "/records"},
    "create_record": {"method": "POST", "path": "/records"},
    "get_record": {
        "method": "GET",
        "path": "/records/{record_id}",
        "requires": ("record_id",),
    },
    "get_record_nodes": {
        "method": "GET",
        "path": "/records/{record_id}/nodes",
        "requires": ("record_id",),
    },
    "complete_node": {
        "method": "POST",
        "path": "/records/{record_id}/nodes/{node_id}/complete",
        "requires": ("record_id", "node_id"),
    },
    "reject_node": {
        "method": "POST",
        "path": "/records/{record_id}/nodes/{node_id}/reject",
        "requires": ("record_id", "node_id"),
    },
    "comment_node": {
        "method": "POST",
        "path": "/records/{record_id}/nodes/{node_id}/comment",
        "requires": ("record_id", "node_id"),
    },
    "list_webhooks": {"method": "GET", "path": "/webhooks"},
    "register_webhook": {"method": "POST", "path": "/webhooks"},
    "delete_webhook": {
        "method": "DELETE",
        "path": "/webhooks/{webhook_id}",
        "requires": ("webhook_id",),
    },
    "test_webhook": {
        "method": "POST",
        "path": "/webhooks/{webhook_id}/test",
        "requires": ("webhook_id",),
    },
}


def api_operations() -> tuple:
    """Sorted operation names from the matrix — the parity anchor the
    tool's ``operation`` Literal is tested against (an op added here
    without updating the Literal fails ``test_blueflow.py`` instead of
    being silently unreachable from agents)."""
    return tuple(sorted(OPERATIONS))


def resolve_base(api_url: str = "", stored_url: str = "") -> str:
    """Base URL for API calls: ``params.api_url`` wins, then the URL saved
    in Credentials, then the default. Always suffixed with ``/api/v1``."""
    url = (api_url or stored_url or DEFAULT_API_URL).rstrip("/")
    return f"{url}/api/v1"


def _human_list(items: list) -> str:
    """``['record_id']`` -> ``record_id``; two ids join with ' y ' — the
    phrasing the original per-op guards used."""
    return items[0] if len(items) == 1 else " y ".join(items)


async def perform(
    conn: Any,
    base_url: str,
    operation: str,
    *,
    process_id: str = "",
    record_id: str = "",
    node_id: str = "",
    webhook_id: str = "",
    body: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """One authed call against Blue Process v1.

    Raises ``NodeUserError`` for an unknown operation, a missing required
    id, or an HTTP >= 400 response (surfacing the provider's own message).
    Returns the shaped ``{ok, operation, status_code, data}`` payload.
    """
    spec = OPERATIONS.get(operation)
    if spec is None:
        raise NodeUserError(f"Operación desconocida: {operation}")

    values = {
        "process_id": process_id or "",
        "record_id": record_id or "",
        "node_id": node_id or "",
        "webhook_id": webhook_id or "",
    }
    missing = [name for name in spec.get("requires", ()) if not values[name]]
    if missing:
        verb = "es requerido" if len(missing) == 1 else "son requeridos"
        raise NodeUserError(
            f"{_human_list(missing)} {verb} para {operation}"
        )

    url = f"{base_url}{spec['path'].format(**values)}"
    method = spec["method"]
    if method == "GET":
        r = await conn.get(url)
    elif method == "DELETE":
        r = await conn.delete(url)
    else:  # POST — parity with the original dispatch: json body, {} default
        r = await conn.post(url, json=body if body is not None else {})

    ok = r.status_code < 400
    try:
        data = r.json()
    except Exception:  # noqa: BLE001 — non-JSON bodies degrade to text
        data = r.text or None

    if not ok:
        msg = (
            (data.get("error") or data.get("message") or str(data))
            if isinstance(data, dict)
            else str(data)
        )
        raise NodeUserError(
            f"Blue Process respondió HTTP {r.status_code}: {msg}"
        )

    return {"ok": True, "operation": operation, "status_code": r.status_code, "data": data}
