"""Blue Process — Agent Tool (telegramTool shape).

One node exposing the Blue Process v1 API to an AI Agent. The agent
picks an ``operation``; everything routes through one
``@Operation("dispatch")`` backed by the shared call matrix in
``../_api.py`` — the same matrix ``blueflowAction`` uses, so the two
surfaces cannot drift.

Differences from the workflow Action node, all on purpose:
  - Flat, LLM-schema-safe params: ids and texts are plain strings
    defaulting to "" (blank tolerated at dispatch), ``fields`` is the
    only object.
  - **No ``api_url`` param.** The base URL comes from the credential's
    stored ``blueflow_api_url`` (or the default), never from the agent —
    a prompt-injected agent must not be able to point the Bearer key at
    another host.
  - ``create_record`` builds its body from flat ``record_name`` /
    ``fields``; node operations take a flat ``comment``.

Operations (mirrors /api/v1/*):
    list_processes  GET    /processes
    get_process     GET    /processes/:id
    list_records    GET    /records
    create_record   POST   /records
    get_record      GET    /records/:id
    get_record_nodes GET   /records/:id/nodes
    complete_node   POST   /records/:id/nodes/:nodeId/complete
    reject_node     POST   /records/:id/nodes/:nodeId/reject
    comment_node    POST   /records/:id/nodes/:nodeId/comment
    list_webhooks   GET    /webhooks
    register_webhook POST  /webhooks
    delete_webhook  DELETE /webhooks/:id
    test_webhook    POST   /webhooks/:id/test
"""
from __future__ import annotations

from datetime import date
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from services.plugin import (
    ActionNode,
    NodeContext,
    NodeUserError,
    Operation,
    TaskQueue,
)

from .._api import perform, resolve_base
from ..blueflow_action import BlueflowCredential


BlueflowToolOperation = Literal[
    "list_processes",
    "get_process",
    "list_records",
    "create_record",
    "get_record",
    "get_record_nodes",
    "complete_node",
    "reject_node",
    "comment_node",
    "list_webhooks",
    "register_webhook",
    "delete_webhook",
    "test_webhook",
]


class BlueflowToolParams(BaseModel):
    """Flat (LLM-schema-safe) parameters — one matrix, one optional field
    per operation. Blank strings are tolerated at the dispatch body."""

    operation: BlueflowToolOperation = Field(
        default="list_records",
        description="Blue Process v1 operation to run",
    )
    process_id: str = Field(
        default="",
        description="Process id (get_process; create_record assigns the new record to it)",
    )
    record_id: str = Field(
        default="",
        description="Record id (get_record, get_record_nodes, complete_node, reject_node, comment_node)",
    )
    node_id: str = Field(
        default="",
        description="Record node id (complete_node, reject_node, comment_node)",
    )
    webhook_id: str = Field(
        default="",
        description="Webhook id (delete_webhook, test_webhook)",
    )
    record_name: str = Field(
        default="",
        description="Name for the new record (create_record)",
    )
    start_date: str = Field(
        default="",
        description="Start date for the new record, ISO yyyy-mm-dd (create_record; defaults to today)",
    )
    comment: str = Field(
        default="",
        description="Comment text (complete_node, comment_node; REQUIRED for reject_node)",
    )
    webhook_url: str = Field(
        default="",
        description="Callback URL to register (register_webhook)",
    )
    events: List[str] = Field(
        default_factory=list,
        description="Event names the webhook subscribes to, e.g. [\"record.created\"] (register_webhook)",
    )

    model_config = ConfigDict(extra="ignore")


class BlueflowToolOutput(BaseModel):
    """Operation result — one shape for every operation."""

    operation: Optional[str] = None
    ok: Optional[bool] = None
    status_code: Optional[int] = None
    data: Any = None

    model_config = ConfigDict(extra="allow")


class BlueflowToolNode(ActionNode):
    type = "blueflowTool"
    display_name = "Blueflow — Tool de Agente"
    subtitle = "API v1 para agentes"
    group = ("tool", "ai")
    description = (
        "Blue Process v1 operations for AI agents: list processes and "
        "records, create records, complete/reject/comment record nodes, "
        "and manage webhooks. The API URL comes from the stored "
        "credential — the agent cannot retarget it."
    )
    credentials = (BlueflowCredential,)
    handles = (
        {"name": "input-main", "kind": "input", "position": "left", "label": "Input", "role": "main"},
        {"name": "output-main", "kind": "output", "position": "right", "label": "Output", "role": "main"},
    )
    annotations = {"destructive": False, "readonly": False, "open_world": True}
    task_queue = TaskQueue.REST_API
    usable_as_tool = True
    # The LLM-facing tool name — the snake_case form of the node type,
    # matching the skill's ``allowed-tools`` token (blueflow-tool-skill).
    tool_name = "blueflow_tool"

    Params = BlueflowToolParams
    Output = BlueflowToolOutput

    @Operation("dispatch")
    async def dispatch(self, ctx: NodeContext, params: BlueflowToolParams) -> BlueflowToolOutput:
        try:
            secrets = await BlueflowCredential.resolve()
        except PermissionError as exc:
            raise NodeUserError(str(exc)) from exc

        base = resolve_base(stored_url=str(secrets.get("blueflow_api_url") or ""))
        body = self._build_body(params)

        try:
            async with ctx.connection(BlueflowCredential.id) as conn:
                result = await perform(
                    conn,
                    base,
                    params.operation,
                    process_id=params.process_id,
                    record_id=params.record_id,
                    node_id=params.node_id,
                    webhook_id=params.webhook_id,
                    body=body,
                )
        except NodeUserError:
            raise
        except Exception as exc:  # noqa: BLE001 — transport failures surface as user errors
            raise NodeUserError(f"Error al llamar a Blue Process: {exc}") from exc

        return BlueflowToolOutput(**result)

    @staticmethod
    def _build_body(params: BlueflowToolParams) -> Optional[Dict[str, Any]]:
        """Body for the POST operations, built from the flat fields.

        Matches the v1 wire contract exactly: create_record needs
        ``processId``/``name``/``startDate`` (the API ignores extra keys);
        reject_node demands a comment; complete and comment take an
        optional/required comment respectively.
        """
        op = params.operation
        if op == "create_record":
            if not params.process_id.strip():
                raise NodeUserError("process_id es requerido para create_record")
            start_date = params.start_date.strip() or date.today().isoformat()
            return {
                "processId": params.process_id.strip(),
                "name": params.record_name,
                "startDate": start_date,
            }
        if op == "reject_node":
            if not params.comment.strip():
                raise NodeUserError("comment es requerido para reject_node")
            return {"comment": params.comment}
        if op in ("complete_node", "comment_node"):
            if op == "comment_node" and not params.comment.strip():
                raise NodeUserError("comment es requerido para comment_node")
            return {"comment": params.comment} if params.comment else {}
        if op == "register_webhook":
            if not params.webhook_url.strip():
                raise NodeUserError("webhook_url es requerido para register_webhook")
            return {"url": params.webhook_url.strip(), "events": params.events or []}
        return None


__all__ = ["BlueflowToolNode", "BlueflowToolParams", "BlueflowToolOutput", "BlueflowCredential"]
