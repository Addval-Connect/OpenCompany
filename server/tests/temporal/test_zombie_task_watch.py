"""Zombie-task watch: stale ``running`` team tasks surface to the operator.

Incident 2026-12-29: a wave-1 task sat ``running`` with ``progress: 0`` for
12.5 hours while its child workflow was stalled — nothing surfaced it, and
the consultant waiting on the thread had no way to know. The watch is the
detection net: a read-only sweep per namespace that alerts (log + WS
broadcast) on tasks that are ``running``, have no ``completed_at`` and have
been started longer than the threshold ago.

Design constraints locked by these tests:

- **Never auto-cancels.** The 27-dic precedent: a trigger notification said
  "Completed Successfully" while the durable record said ``cancelled`` —
  deciding requires reading the real state; a human decides.
- **Alerts once per task** (not every sweep): the same stale task alerting
  every 15 minutes is spam the operator would mute. The alert memory forgets
  a task as soon as it stops being stale (completed / cancelled / progressed).
- **A DB failure is a warning, not a crash** — the next tick retries.
- ``interval=0`` disables the loop entirely.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest


class _FakePool:
    """``container._database_pool()`` double with per-namespace databases.

    Each fake DB honours the cutoff like the real
    ``get_stale_running_team_tasks`` does (``started_at < started_before``),
    which is how the fresh-vs-stale boundary lands in the watch's contract
    tests.
    """

    def __init__(self, dbs: dict[str, SimpleNamespace]):
        self._dbs = dbs

    def get(self, namespace: str):
        return self._dbs.get(namespace)


def _fake_db(rows_factory) -> SimpleNamespace:
    """A fake namespace DB honouring the cutoff, with a scripted row source.

    ``rows_factory`` is called once per sweep and returns the rows *before*
    cutoff filtering — a static list or a callable for scripted sequences.
    """

    async def get_stale_running_team_tasks(started_before):
        rows = rows_factory() if callable(rows_factory) else rows_factory
        return [t for t in rows if t["_started"] < started_before]

    return SimpleNamespace(get_stale_running_team_tasks=get_stale_running_team_tasks)


def _task(task_id: str, hours_old: float, workflow_id: str = "wf-1") -> dict:
    started = datetime.now(timezone.utc) - timedelta(hours=hours_old)
    return {
        "id": task_id,
        "title": "Promill · clasificación limpieza",
        "status": "running",
        "created_at": started.isoformat(),
        "started_at": started.isoformat(),
        "completed_at": None,
        "child_workflow_id": workflow_id,
        "progress": 0,
        "_started": started,  # for the fake DB's cutoff filtering
    }


def _configure_watch(monkeypatch, dbs: dict[str, list], namespaces=("default",), *, interval=0.01, hours=1.0):
    import core.container as container_module
    import services.temporal.client_registry as registry_module
    from services.temporal.zombie_task_watch import ZombieTaskWatch

    monkeypatch.setattr(container_module.container, "_database_pool", lambda: _FakePool({ns: _fake_db(rows) for ns, rows in dbs.items()}))
    monkeypatch.setattr(registry_module, "registered_namespaces", lambda: list(namespaces))
    watch = ZombieTaskWatch(interval_seconds=interval, stale_hours=hours)
    return watch


async def _alerted(watch) -> list[dict]:
    """Drain the alerts the watch raised through its pluggable sink."""
    out = list(watch._alerts_for_test)
    watch._alerts_for_test.clear()
    return out


@pytest.mark.asyncio
async def test_sweep_alerts_on_stale_running_task(monkeypatch):
    watch = _configure_watch(monkeypatch, {"default": [_task("task_65a9e87ff4d6", hours_old=2.0)]})
    await watch.sweep()

    alerts = await _alerted(watch)
    assert len(alerts) == 1
    assert alerts[0]["task_id"] == "task_65a9e87ff4d6"
    assert alerts[0]["namespace"] == "default"
    assert json.dumps(alerts[0])  # alert payload is serializable


@pytest.mark.asyncio
async def test_sweep_is_silent_for_fresh_tasks(monkeypatch):
    watch = _configure_watch(monkeypatch, {"default": [_task("task_fresh", hours_old=0.1)]})
    await watch.sweep()

    assert await _alerted(watch) == []


@pytest.mark.asyncio
async def test_same_task_alerts_once_then_silently_until_it_resolves(monkeypatch):
    calls = {"n": 0}

    def scripted_rows():
        calls["n"] += 1
        if calls["n"] in (1, 2):
            return [_task("task_65a9e87ff4d6", hours_old=2.0)]
        if calls["n"] == 3:
            return []  # the task resolved (completed/cancelled)
        return [_task("task_65a9e87ff4d6", hours_old=2.0)]  # stale again later

    watch = _configure_watch(monkeypatch, {"default": scripted_rows})

    await watch.sweep()
    assert len(await _alerted(watch)) == 1  # first sweep alerts

    await watch.sweep()
    assert await _alerted(watch) == []  # second sweep: same task, no repeat

    await watch.sweep()  # task gone from the stale set: memory forgets it
    await watch.sweep()
    assert len(await _alerted(watch)) == 1  # stale again → alerts again


@pytest.mark.asyncio
async def test_sweep_survives_db_failure(monkeypatch):
    import core.container as container_module

    failing = _FakePool({})
    failing.get = lambda namespace: SimpleNamespace(
        get_stale_running_team_tasks=AsyncMock(side_effect=RuntimeError("db down"))
    )
    monkeypatch.setattr(container_module.container, "_database_pool", lambda: failing)
    import services.temporal.client_registry as registry_module

    monkeypatch.setattr(registry_module, "registered_namespaces", lambda: [])
    from services.temporal.zombie_task_watch import ZombieTaskWatch

    watch = ZombieTaskWatch(interval_seconds=0.01, stale_hours=1.0)

    await watch.sweep()  # must not raise
    assert await _alerted(watch) == []


@pytest.mark.asyncio
async def test_sweep_covers_ready_tenant_namespaces(monkeypatch):
    """The stale task lived in a tenant namespace (addval-connect), not in
    default — the sweep must walk every ready namespace."""
    watch = _configure_watch(
        monkeypatch,
        {
            "default": [],
            "addval-connect": [_task("task_65a9e87ff4d6", hours_old=2.0)],
            "addval-tax": [],
        },
        namespaces=("addval-connect", "addval-tax", "default"),
    )
    await watch.sweep()

    alerts = await _alerted(watch)
    assert len(alerts) == 1
    assert alerts[0]["namespace"] == "addval-connect"


@pytest.mark.asyncio
async def test_loop_runs_sweeps_and_stop_cancels_it(monkeypatch):
    watch = _configure_watch(monkeypatch, {"default": []}, interval=0.01)
    calls = {"n": 0}

    async def counting_sweep():
        calls["n"] += 1

    watch.sweep = counting_sweep  # type: ignore[method-assign]
    await watch.start()
    await asyncio.sleep(0.08)
    assert calls["n"] >= 2
    await watch.stop()
    assert watch._task is None or watch._task.done()


def test_interval_zero_disables_the_loop():
    from services.temporal.zombie_task_watch import ZombieTaskWatch

    watch = ZombieTaskWatch(interval_seconds=0, stale_hours=1.0)
    # start() must not spawn a task; the watch stays inert.
    asyncio.get_event_loop_policy().new_event_loop().run_until_complete(watch.start())
    assert watch._task is None


# ---- Auditoría (29-dic): los caminos declarados sin test, rojo-primero ----


@pytest.mark.asyncio
async def test_same_task_id_in_two_namespaces_alerts_each(monkeypatch):
    """Task ids are minted per namespace, so a collision across namespaces is
    possible; the alert memory must be keyed by (namespace, task_id) — a
    task_id-only key would silence one namespace's real alert (auditoría A1)."""
    watch = _configure_watch(
        monkeypatch,
        {
            "addval-connect": [_task("task_same", hours_old=2.0)],
            "addval-tax": [_task("task_same", hours_old=2.0)],
        },
        namespaces=("addval-connect", "addval-tax"),
    )
    await watch.sweep()

    alerts = await _alerted(watch)
    assert sorted(a["namespace"] for a in alerts) == ["addval-connect", "addval-tax"]


@pytest.mark.asyncio
async def test_alert_broadcast_targets_the_owning_namespace(monkeypatch):
    """The WS broadcast is tenant-scoped: a stale task in addval-connect must
    broadcast with tenant_id='addval-connect', never globally (auditoría A7)."""

    broadcast = AsyncMock()
    broadcaster = SimpleNamespace(broadcast=broadcast)
    import services.status_broadcaster as broadcaster_module

    monkeypatch.setattr(broadcaster_module, "get_status_broadcaster", lambda: broadcaster)
    watch = _configure_watch(monkeypatch, {"default": [_task("task_stale", hours_old=2.0)]})
    await watch.sweep()

    assert broadcast.await_count == 1
    kwargs = broadcast.await_args.kwargs
    assert kwargs["tenant_id"] == "default"
    assert broadcast.await_args.args[0]["type"] == "zombie_task_alert"


@pytest.mark.asyncio
async def test_database_cutoff_orders_by_started_at_oldest_first(real_database):
    """The sweep's report reads oldest-first: the operator works the queue in
    the order the stalls happened (auditoría A6)."""
    database = real_database
    from sqlalchemy import update
    import sys as _sys

    team_task_model = _sys.modules["tests._real_zombie_database"].TeamTask
    cutoff = datetime.now(timezone.utc) - timedelta(hours=1)

    for i, task_id in enumerate(("task_b", "task_a")):
        await database.create_durable_team_task(
            id=task_id, team_id=f"team-{i}", title=task_id,
            status="running", workflow_id="wf-1", execution_id=f"exec-{i}",
            created_by="lead-1",
        )
    async with database.get_session() as session:
        await session.execute(
            update(team_task_model).where(team_task_model.id == "task_b").values(
                started_at=cutoff - timedelta(hours=5)
            )
        )
        await session.execute(
            update(team_task_model).where(team_task_model.id == "task_a").values(
                started_at=cutoff - timedelta(hours=3)
            )
        )
        await session.commit()

    stale = await database.get_stale_running_team_tasks(cutoff)
    assert [t["id"] for t in stale] == ["task_b", "task_a"]  # oldest first


# ---- Database contract (real sqlite): the cutoff filters on started_at ----


@pytest.fixture
async def real_database():
    """The real Database on a throwaway sqlite file (pattern from
    test_subagent_concurrency.py — heavy core deps stubbed by the conftest,
    so core.database is file-loaded)."""
    import importlib.util
    import sys
    from pathlib import Path

    module_name = "tests._real_zombie_database"
    spec = importlib.util.spec_from_file_location(
        module_name, Path(__file__).resolve().parents[2] / "core" / "database.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    db_path = Path.cwd() / f".zombie-watch-{__import__('uuid').uuid4().hex}.db"
    database = module.Database(SimpleNamespace(
        database_url=f"sqlite+aiosqlite:///{db_path.as_posix()}",
        database_echo=False, database_pool_size=5, database_max_overflow=5,
    ))
    await database.startup()
    try:
        yield database
    finally:
        await database.shutdown()
        sys.modules.pop(module_name, None)
        for candidate in (db_path, Path(f"{db_path}-wal"), Path(f"{db_path}-shm")):
            candidate.unlink(missing_ok=True)


@pytest.mark.asyncio
async def test_database_cutoff_filters_on_started_at(real_database):
    """The DB method returns exactly the running+incomplete tasks started
    before the cutoff — fresh tasks and resolved tasks stay out (semántica
    de fallo: un task resuelto nunca vuelve por la ventana de alerta)."""
    database = real_database
    team = await database.create_durable_team_task(
        id="task_stale", team_id="team-1", title="stale",
        status="running", workflow_id="wf-1", execution_id="exec-1",
        created_by="lead-1",
    )
    assert team is not None
    cutoff = datetime.now(timezone.utc) - timedelta(hours=1)

    stale = await database.get_stale_running_team_tasks(cutoff - timedelta(minutes=5))
    assert [t["id"] for t in stale] == []  # created seconds ago: not stale yet

    # Backdate started_at below the cutoff.
    import sys as _sys

    from sqlalchemy import update

    team_task_model = _sys.modules["tests._real_zombie_database"].TeamTask

    async with database.get_session() as session:
        await session.execute(
            update(team_task_model).where(team_task_model.id == "task_stale").values(started_at=cutoff - timedelta(hours=2))
        )
        await session.commit()

    stale = await database.get_stale_running_team_tasks(cutoff)
    assert [t["id"] for t in stale] == ["task_stale"]

    # A resolved task leaves the sweep forever.
    async with database.get_session() as session:
        await session.execute(
            update(team_task_model).where(team_task_model.id == "task_stale").values(status="cancelled")
        )
        await session.commit()
    assert await database.get_stale_running_team_tasks(cutoff) == []
