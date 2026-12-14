"""LIVE tests for the Blue Process nodes against a deployed instance.

Hit with an explicit API key + URL via env:
    BLUEFLOW_API_KEY=... BLUEFLOW_API_URL=https://... uv run pytest -m live tests/nodes/test_blueflow_live.py -v

Read tests run wherever ``BLUEFLOW_API_URL`` points.

The record-lifecycle class performs WRITES (create / comment / complete)
wherever ``BLUEFLOW_API_URL`` points — there is no local-vs-production
distinction the tests can make, so writes additionally require an explicit
opt-in env flag:

    BLUEFLOW_WRITE=1 uv run pytest -m live tests/nodes/test_blueflow_live.py -v

Without that flag the lifecycle class skips. Creating a record may notify
the assigned users, and v1 has no delete — run it deliberately.
"""

from __future__ import annotations

import os

import pytest

from tests.nodes._mocks import patched_container

pytestmark = [pytest.mark.node_contract, pytest.mark.live]

_BASE = os.environ.get("BLUEFLOW_API_URL", "")
_KEY = os.environ.get("BLUEFLOW_API_KEY", "")
_WRITE_OPT_IN = os.environ.get("BLUEFLOW_WRITE", "") == "1"

requires_creds = pytest.mark.skipif(
    not (_BASE and _KEY),
    reason="BLUEFLOW_API_URL / BLUEFLOW_API_KEY not set",
)
requires_write_opt_in = pytest.mark.skipif(
    not (_BASE and _KEY and _WRITE_OPT_IN),
    reason="writes need BLUEFLOW_API_URL/KEY plus BLUEFLOW_WRITE=1 — "
    "they run wherever BLUEFLOW_API_URL points",
)


def _container():
    return patched_container(
        auth_api_keys={"blueflow": _KEY, "blueflow_api_url": _BASE}
    )


@requires_creds
class TestBlueflowLive:
    async def test_probe_matches_the_credential_validate_flow(self, harness):
        """The exact call BlueflowCredential._probe makes, with the URL
        resolved like production resolves it: blank params.api_url -> the
        stored credential URL. (The params default points at localhost —
        the stored URL only wins when the field comes blank.)"""
        with _container():
            result = await harness.execute(
                "blueflowAction", {"operation": "list_processes", "api_url": ""}
            )
        harness.assert_envelope(result, success=True)
        payload = result["result"]
        assert payload["ok"] is True
        assert payload["status_code"] == 200
        processes = payload["data"]
        assert isinstance(processes, list)
        names = [p.get("name") for p in processes]
        print(f"\n[live] {len(processes)} proceso(s): {names}")

    async def test_list_processes_and_records_via_the_tool(self, harness):
        """The agent surface, live: the URL comes from the stored
        credential (the tool has no api_url field), and the shaped output
        carries the real data."""
        with _container():
            result = await harness.execute("blueflowTool", {"operation": "list_processes"})
            harness.assert_envelope(result, success=True)
            assert result["result"]["ok"] is True
            processes = result["result"]["data"]
            assert isinstance(processes, list) and processes, "no processes on the instance"
            process_id = processes[0]["_id"]
            print(f"\n[live/tool] proceso: {processes[0].get('name')}")

            detail = await harness.execute(
                "blueflowTool", {"operation": "get_process", "process_id": process_id}
            )
            harness.assert_envelope(detail, success=True)
            assert detail["result"]["data"].get("_id") == process_id

            records = await harness.execute("blueflowTool", {"operation": "list_records"})
            harness.assert_envelope(records, success=True)
        rlist = records["result"]["data"]
        print(f"[live/tool] {len(rlist)} record(s) en la instancia")
        if not isinstance(rlist, list) or not rlist:
            pytest.skip("instance has no records — node-level read paths verified")
        record_id = rlist[0]["_id"]

        with _container():
            nodes = await harness.execute(
                "blueflowTool", {"operation": "get_record_nodes", "record_id": record_id}
            )
        harness.assert_envelope(nodes, success=True)
        rnodes = nodes["result"]["data"]
        print(f"[live/tool] record {record_id}: {len(rnodes)} nodo(s)")

    async def test_action_and_tool_agree_on_the_same_response(self, harness):
        """Both surfaces route through _api.py — same call, same shape."""
        with _container():
            a = await harness.execute(
                "blueflowAction", {"operation": "list_processes", "api_url": _BASE}
            )
            t = await harness.execute("blueflowTool", {"operation": "list_processes"})
        harness.assert_envelope(a, success=True)
        harness.assert_envelope(t, success=True)
        assert a["result"]["data"] == t["result"]["data"]
        assert a["result"]["status_code"] == t["result"]["status_code"] == 200


@requires_write_opt_in
class TestBlueflowLiveRecordLifecycle:
    """WRITE path — double-gated: ``-m live`` AND ``BLUEFLOW_WRITE=1``.

    Creates a clearly-labelled test record, comments and completes its
    first active node, and verifies the state change end to end. Writes
    land wherever ``BLUEFLOW_API_URL`` points — on production they show
    up in the org and may notify assigned users. v1 has no delete: the
    record stays behind and should be removed from the Blueflow UI.
    """

    async def test_create_comment_complete_lifecycle(self, harness):
        with _container():
            procs = await harness.execute("blueflowTool", {"operation": "list_processes"})
            harness.assert_envelope(procs, success=True)
            processes = procs["result"]["data"]
            process_id = processes[0]["_id"]
            print(f"\n[live] proceso: {processes[0].get('name')}")

            created = await harness.execute(
                "blueflowTool",
                {
                    "operation": "create_record",
                    "process_id": process_id,
                    "record_name": "TEST E2E OpenCompany — eliminar",
                },
            )
            harness.assert_envelope(created, success=True)
            record_id = created["result"]["data"].get("recordId")
            print(f"[live] record creado: {record_id}")
            assert record_id

            record = await harness.execute(
                "blueflowTool", {"operation": "get_record", "record_id": record_id}
            )
            harness.assert_envelope(record, success=True)
            active = record["result"]["data"].get("activeNodes") or []
            print(f"[live] nodos activos: {[n.get('name') for n in active]}")
            assert active, "el record no tiene nodos activos"
            node_id = active[0]["_id"]

            commented = await harness.execute(
                "blueflowTool",
                {
                    "operation": "comment_node",
                    "record_id": record_id,
                    "node_id": node_id,
                    "comment": "Comentario de prueba E2E OpenCompany",
                },
            )
            harness.assert_envelope(commented, success=True)
            assert commented["result"]["data"].get("ok") is True
            print(f"[live] comentario enviado al nodo {node_id}")

            completed = await harness.execute(
                "blueflowTool",
                {
                    "operation": "complete_node",
                    "record_id": record_id,
                    "node_id": node_id,
                    "comment": "Completado por la prueba E2E de OpenCompany",
                },
            )
            harness.assert_envelope(completed, success=True)
            data = completed["result"]["data"]
            print(
                f"[live] nodo completado: status={data.get('nodeStatus')}, "
                f"record={data.get('recordStatus')}, "
                f"activados={len(data.get('activatedNodes') or [])}"
            )
            assert data.get("nodeStatus") == "completed"

            after = await harness.execute(
                "blueflowTool", {"operation": "get_record", "record_id": record_id}
            )
            harness.assert_envelope(after, success=True)
            done_ids = [n["_id"] for n in after["result"]["data"].get("completedNodes") or []]
            print(f"[live] completedNodes tras el ciclo: {len(done_ids)}")
            assert node_id in done_ids
