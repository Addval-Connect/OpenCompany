"""Contract tests for the Blue Process nodes.

``blueflowAction`` (workflow) and ``blueflowTool`` (AI agent tool) share
one call matrix — ``nodes/blueflow/_api.py`` — so these tests freeze both
surfaces and the boundary between them: the action node keeps its
``api_url`` override, the tool does NOT (an agent must not be able to
point the Bearer key at another host).

All external boundaries are mocked: the HTTP layer via ``respx`` (the
Connection facade speaks plain httpx) and the credential store via
``patched_container(auth_api_keys=...)``.
"""

from __future__ import annotations

import json
from datetime import date

import httpx
import pytest
import respx

from tests.nodes._mocks import patched_broadcaster, patched_container

pytestmark = pytest.mark.node_contract

BASE = "http://blueflow-stub/api/v1"
_KEYS = {"blueflow": "bf-test", "blueflow_api_url": "http://blueflow-stub"}


# ============================================================================
# blueflowAction — the workflow surface (refactored onto the shared matrix)
# ============================================================================


class TestBlueflowAction:
    @respx.mock
    async def test_list_records_hits_the_shared_matrix(self, harness):
        route = respx.get(f"{BASE}/records").mock(
            return_value=httpx.Response(200, json=[{"id": "r1"}])
        )

        with patched_container(auth_api_keys=_KEYS):
            result = await harness.execute(
                "blueflowAction",
                {"operation": "list_records", "api_url": "http://blueflow-stub"},
            )

        harness.assert_envelope(result, success=True)
        payload = result["result"]
        assert payload["ok"] is True
        assert payload["operation"] == "list_records"
        assert payload["status_code"] == 200
        assert payload["data"] == [{"id": "r1"}]
        assert route.calls.last.request.headers["authorization"] == "Bearer bf-test"

    @respx.mock
    async def test_blank_api_url_falls_back_to_the_stored_one(self, harness):
        """The params default is non-empty, so the stored URL only wins
        when the panel blanked the field — the exact fallback the tool
        relies on (it has no api_url field at all)."""
        route = respx.get(f"{BASE}/processes").mock(
            return_value=httpx.Response(200, json=[])
        )

        with patched_container(auth_api_keys=_KEYS):
            await harness.execute(
                "blueflowAction", {"operation": "list_processes", "api_url": ""}
            )

        assert route.called

    @respx.mock
    async def test_complete_node_posts_to_the_nested_path(self, harness):
        route = respx.post(f"{BASE}/records/r-9/nodes/n-3/complete").mock(
            return_value=httpx.Response(200, json={"ok": True})
        )

        with patched_container(auth_api_keys=_KEYS):
            await harness.execute(
                "blueflowAction",
                {
                    "operation": "complete_node",
                    "api_url": "http://blueflow-stub",
                    "record_id": "r-9",
                    "node_id": "n-3",
                    "body": {"comment": "Aprobado"},
                },
            )

        assert json.loads(route.calls.last.request.content) == {"comment": "Aprobado"}

    @respx.mock
    async def test_params_api_url_wins_over_the_stored_one(self, harness):
        route = respx.get("http://override-host/api/v1/processes").mock(
            return_value=httpx.Response(200, json=[])
        )

        with patched_container(auth_api_keys=_KEYS):
            await harness.execute(
                "blueflowAction",
                {"operation": "list_processes", "api_url": "http://override-host"},
            )

        assert route.called

    async def test_missing_record_id_is_a_user_error(self, harness):
        with patched_container(auth_api_keys=_KEYS):
            result = await harness.execute("blueflowAction", {"operation": "get_record"})

        harness.assert_envelope(result, success=False)
        assert "record_id" in result["error"].lower()

    @respx.mock
    async def test_http_error_surfaces_the_provider_message(self, harness):
        respx.get(f"{BASE}/records").mock(
            return_value=httpx.Response(401, json={"error": "bad key"})
        )

        with patched_container(auth_api_keys=_KEYS):
            result = await harness.execute(
                "blueflowAction",
                {"operation": "list_records", "api_url": "http://blueflow-stub"},
            )

        harness.assert_envelope(result, success=False)
        assert "401" in result["error"]
        assert "bad key" in result["error"]


# ============================================================================
# blueflowTool — the agent surface
# ============================================================================


class TestBlueflowTool:
    @respx.mock
    async def test_dispatch_uses_the_credential_stored_url(self, harness):
        route = respx.get(f"{BASE}/records").mock(
            return_value=httpx.Response(200, json=[{"id": "r1"}])
        )

        with patched_container(auth_api_keys=_KEYS):
            result = await harness.execute("blueflowTool", {"operation": "list_records"})

        harness.assert_envelope(result, success=True)
        payload = result["result"]
        assert payload["operation"] == "list_records"
        assert payload["data"] == [{"id": "r1"}]
        assert route.calls.last.request.headers["authorization"] == "Bearer bf-test"

    @respx.mock
    async def test_create_record_sends_the_v1_wire_contract(self, harness):
        """v1 exige processId/name/startDate (y startDate por defecto es
        hoy); fields no existe en la creación."""
        route = respx.post(f"{BASE}/records").mock(
            return_value=httpx.Response(201, json={"_id": "r-1"})
        )

        with patched_container(auth_api_keys=_KEYS):
            await harness.execute(
                "blueflowTool",
                {
                    "operation": "create_record",
                    "process_id": "p-1",
                    "record_name": "Expediente 7",
                    "start_date": "2026-12-14",
                },
            )

        assert json.loads(route.calls.last.request.content) == {
            "processId": "p-1",
            "name": "Expediente 7",
            "startDate": "2026-12-14",
        }

    @respx.mock
    async def test_create_record_defaults_start_date_to_today(self, harness):
        route = respx.post(f"{BASE}/records").mock(
            return_value=httpx.Response(201, json={"_id": "r-1"})
        )

        with patched_container(auth_api_keys=_KEYS):
            await harness.execute(
                "blueflowTool",
                {"operation": "create_record", "process_id": "p-1", "record_name": "x"},
            )

        body = json.loads(route.calls.last.request.content)
        assert body["startDate"] == date.today().isoformat()

    async def test_create_record_requires_process_id(self, harness):
        with patched_container(auth_api_keys=_KEYS):
            result = await harness.execute(
                "blueflowTool", {"operation": "create_record", "record_name": "x"}
            )

        harness.assert_envelope(result, success=False)
        assert "process_id" in result["error"].lower()

    async def test_reject_node_requires_a_comment(self, harness):
        with patched_container(auth_api_keys=_KEYS):
            result = await harness.execute(
                "blueflowTool",
                {"operation": "reject_node", "record_id": "r-1", "node_id": "n-1"},
            )

        harness.assert_envelope(result, success=False)
        assert "comment" in result["error"].lower()

    @respx.mock
    async def test_comment_node_sends_the_flat_comment(self, harness):
        route = respx.post(f"{BASE}/records/r-1/nodes/n-1/comment").mock(
            return_value=httpx.Response(200, json={})
        )

        with patched_container(auth_api_keys=_KEYS):
            await harness.execute(
                "blueflowTool",
                {
                    "operation": "comment_node",
                    "record_id": "r-1",
                    "node_id": "n-1",
                    "comment": "revisado",
                },
            )

        assert json.loads(route.calls.last.request.content) == {"comment": "revisado"}

    def test_the_agent_cannot_retarget_the_api(self):
        """No ``api_url`` field on the tool params — the base URL only
        comes from the stored credential, so a prompt-injected agent
        cannot point the Bearer key at another host."""
        from nodes.blueflow.blueflow_tool import BlueflowToolParams

        assert "api_url" not in BlueflowToolParams.model_fields

    @respx.mock
    async def test_missing_credential_is_a_user_error(self, harness):
        with patched_container(auth_api_keys={}):
            result = await harness.execute("blueflowTool", {"operation": "list_records"})

        harness.assert_envelope(result, success=False)
        assert "api key" in result["error"].lower()

    def test_unknown_operation_is_rejected_by_the_shared_matrix(self):
        """The tool's operation Literal and the matrix must stay in sync —
        this exercises the table's own guard directly."""
        import asyncio

        from nodes.blueflow import _api

        async def call():
            await _api.perform(None, BASE, "no_such_op")

        with pytest.raises(Exception) as exc_info:
            asyncio.run(call())

        assert "Operación desconocida" in str(exc_info.value)

    def test_tool_operation_literal_tracks_the_shared_matrix(self):
        """The drift-trap guard: the tool's Literal must enumerate exactly
        the shared matrix — an op added to ``OPERATIONS`` without updating
        the Literal (or vice versa) fails here instead of being silently
        unreachable from agents."""
        import typing

        from nodes.blueflow import _api
        from nodes.blueflow.blueflow_tool import BlueflowToolOperation

        assert tuple(sorted(typing.get_args(BlueflowToolOperation))) == (
            _api.api_operations()
        )

    async def test_two_missing_ids_use_the_original_phrasing(self, harness):
        """complete_node sin ids -> 'record_id y node_id son requeridos'
        (el formato del dispatch original, no una lista con comas)."""
        with patched_container(auth_api_keys=_KEYS):
            result = await harness.execute(
                "blueflowAction", {"operation": "complete_node"}
            )

        harness.assert_envelope(result, success=False)
        assert "record_id y node_id son requeridos" in result["error"]


# ============================================================================
# BlueflowCredential — the save path behind the credentials modal
# ============================================================================


class TestBlueflowCredentialValidate:
    """``handle_validate_api_key`` dispatches here with the raw request
    dict — and the generic panel sends ONLY the key, never the secondary
    ``blueflow_api_url`` field (it saves through its own row). The URL
    resolution must therefore fall back to the STORED value before the
    localhost default, or every validate from a server where Blueflow is
    not on localhost:3000 fails the probe and nothing is saved.
    """

    @respx.mock
    async def test_validate_falls_back_to_the_stored_url(self):
        from nodes.blueflow.blueflow_action import BlueflowCredential

        route = respx.get("http://stored-host/api/v1/processes").mock(
            return_value=httpx.Response(200, json=[])
        )

        with patched_container(
            auth_api_keys={"blueflow": "bf-key", "blueflow_api_url": "http://stored-host"}
        ), patched_broadcaster():
            # Import inside the patch so `container` is the mock validate
            # resolves against — the real singleton would be captured otherwise.
            from core.container import container

            result = await BlueflowCredential.validate({"api_key": "bf-key"})

        assert result["valid"] is True
        assert route.called
        assert route.calls.last.request.headers["authorization"] == "Bearer bf-key"
        # Both rows persisted: the key and the URL that made it work.
        store = container.auth_service.return_value.store_api_key
        providers = [c.kwargs.get("provider") for c in store.await_args_list]
        assert providers == ["blueflow", "blueflow_api_url"]

    @respx.mock
    async def test_request_url_wins_over_the_stored_one(self):
        from nodes.blueflow.blueflow_action import BlueflowCredential

        route = respx.get("http://request-host/api/v1/processes").mock(
            return_value=httpx.Response(200, json=[])
        )

        with patched_container(
            auth_api_keys={"blueflow": "bf-key", "blueflow_api_url": "http://stored-host"}
        ), patched_broadcaster():
            result = await BlueflowCredential.validate(
                {"api_key": "bf-key", "blueflow_api_url": "http://request-host"}
            )

        assert result["valid"] is True
        assert route.called

    @respx.mock
    async def test_default_localhost_when_nothing_is_stored(self):
        from nodes.blueflow.blueflow_action import BlueflowCredential

        route = respx.get("http://localhost:3000/api/v1/processes").mock(
            return_value=httpx.Response(200, json=[])
        )

        with patched_container(auth_api_keys={"blueflow": "bf-key"}), patched_broadcaster():
            result = await BlueflowCredential.validate({"api_key": "bf-key"})

        assert result["valid"] is True
        assert route.called

    async def test_missing_key_fast_fails_without_probe(self):
        from nodes.blueflow.blueflow_action import BlueflowCredential

        with patched_container(auth_api_keys={}), patched_broadcaster():
            result = await BlueflowCredential.validate({})

        assert result["success"] is False
        assert "api_key required" in result["error"]
