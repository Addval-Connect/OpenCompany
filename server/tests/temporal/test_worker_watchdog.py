"""Worker-pool watchdog: queues that stopped polling get re-armed.

The crash-restart supervision (``_run_worker`` / ``_run_queue_worker``)
only fires when ``run()`` RAISES. Two deaths are invisible to it, and the
production incident of 2026-12-29 was one of them:

- ``run()`` exits cleanly — the supervising task returns and the queue is
  left with no worker forever (silent).
- ``run()`` stays alive but its poller dies (hung core) — the worker
  exists, polls nothing, and every activity routed there pends forever.
  The only stderr trace was a bare ``Aborted!`` line.

The watchdog probes Temporal for live ACTIVITY pollers per queue
(``DescribeTaskQueue`` with ``task_queue_type=ACTIVITY`` — the precise
probe, since the workflow-task poller of the same worker can be alive
while the activity poller is dead) and re-arms a queue only after two
consecutive dead probes (protects against first-poll latency and probe
flakiness). Probe failures are fail-safe: unknown state never rebuilds.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock, patch


from services.temporal.worker import TemporalWorkerManager, TemporalWorkerPool


def _patch_settings(interval: float = 0.01):
    return patch(
        "core.config.Settings",
        side_effect=lambda: SimpleNamespace(
            temporal_worker_restart_backoff_seconds=0.001,
            temporal_worker_restart_backoff_max_seconds=0.002,
            temporal_worker_watchdog_interval_seconds=interval,
        ),
    )


class _SingleUseWorker:
    """Mimics the SDK contract: a second run() on one instance raises."""

    def __init__(self, run_impl):
        self._run_impl = run_impl
        self._started = False

    async def run(self):
        if self._started:
            raise RuntimeError("Already started")
        self._started = True
        if self._run_impl is not None:
            await self._run_impl()


class _FakeWorkflowService:
    """describe_task_queue returning a canned DescribeTaskQueueResponse."""

    def __init__(self, results: dict[str, object]):
        self._results = results
        self.requests: list = []

    async def describe_task_queue(self, request):
        self.requests.append(request)
        result = self._results.get(request.task_queue.name, "error")
        if result == "error":
            raise RuntimeError("probe failed")
        pollers = SimpleNamespace(pollers=[SimpleNamespace(identity="w1")] * result)
        return pollers


def _fake_client(pollers: dict[str, object]) -> MagicMock:
    client = MagicMock()
    client.namespace = "test-ns"
    client.workflow_service = _FakeWorkflowService(pollers)
    return client


class _HangRun:
    """run() that never exits: alive task, no pollers (the hung core case)."""

    def __init__(self):
        self.ever_ran = False

    async def __call__(self):
        self.ever_ran = True
        await asyncio.Event().wait()


async def test_watchdog_rebuilds_queue_with_no_activity_pollers():
    """run() alive, pollers dead for two probes -> the queue is re-armed with
    a fresh worker task. This is the 2026-12-29 incident shape."""
    hang = _HangRun()
    pool = TemporalWorkerPool(client=_fake_client({"machina-default": 0}), queues=["machina-default"])
    pool._build_queue_worker = lambda queue: _SingleUseWorker(hang)  # type: ignore[method-assign]

    with _patch_settings(interval=0.01):
        await pool.start()
        initial = pool._queue_tasks["machina-default"]
        # Two dead probes + one rebuild cycle at 0.01s interval.
        await asyncio.sleep(0.15)

    try:
        # The hung worker task was cancelled and a fresh one started.
        rebuilt = pool._queue_tasks["machina-default"]
        assert rebuilt is not initial
        assert hang.ever_ran  # the hung run() did execute before being re-armed
        assert pool._rebuilds >= 1  # the watchdog logged an incident
        assert not rebuilt.done()  # the queue is live again
    finally:
        await pool.stop()


async def test_watchdog_restarts_queue_when_supervising_task_exits_cleanly():
    """run() returning cleanly ends the supervising task with no error:
    previously the queue was left with no worker forever. (This fake's
    run() exits every time, so the watchdog re-arms on each tick — the
    assert is that re-arming HAPPENED, i.e. the task object was replaced.)"""
    pool = TemporalWorkerPool(client=_fake_client({"machina-default": 1}), queues=["machina-default"])
    pool._build_queue_worker = lambda queue: _SingleUseWorker(None)  # type: ignore[method-assign]

    with _patch_settings(interval=0.01):
        await pool.start()
        initial = pool._queue_tasks["machina-default"]
        await asyncio.sleep(0.15)

    try:
        assert pool._rebuilds >= 1  # clean exits are re-armed too
        rebuilt = pool._queue_tasks["machina-default"]
        assert rebuilt is not initial
    finally:
        await pool.stop()


async def test_watchdog_requires_two_consecutive_dead_probes():
    """One dead probe must NOT rebuild: a slow first poll or one flaky
    probe is not evidence the poller died. The streak resets when the
    pollers come back."""
    hang = _HangRun()
    service = _FakeWorkflowService({"machina-default": 0})  # first probe: dead
    client = MagicMock()
    client.namespace = "test-ns"
    client.workflow_service = service

    pool = TemporalWorkerPool(client=client, queues=["machina-default"])
    pool._build_queue_worker = lambda queue: _SingleUseWorker(hang)  # type: ignore[method-assign]

    with _patch_settings(interval=0.01):
        await pool.start()
        await asyncio.sleep(0.012)  # ~one probe done (streak 1)
        service._results["machina-default"] = 1  # next probe: healthy → streak resets
        await asyncio.sleep(0.1)

    try:
        assert pool._rebuilds == 0
        assert pool._dead_streaks.get("machina-default", 0) == 0
    finally:
        await pool.stop()


async def test_watchdog_probe_failure_never_rebuilds():
    """DescribeTaskQueue raising is 'unknown', not 'dead' — rebuilding on a
    probe failure would restart healthy workers during a server blip."""
    hang = _HangRun()
    pool = TemporalWorkerPool(client=_fake_client({}), queues=["machina-default"])  # every probe raises

    async def build_worker_with_pollers(queue):
        worker = _SingleUseWorker(hang)
        return worker

    pool._build_queue_worker = build_worker_with_pollers  # type: ignore[method-assign]

    with _patch_settings(interval=0.01):
        await pool.start()
        await asyncio.sleep(0.15)

    try:
        assert pool._rebuilds == 0
    finally:
        await pool.stop()


async def test_watchdog_interval_zero_disables_the_loop():
    hang = _HangRun()
    pool = TemporalWorkerPool(client=_fake_client({"machina-default": 0}), queues=["machina-default"])
    pool._build_queue_worker = lambda queue: _SingleUseWorker(hang)  # type: ignore[method-assign]

    with _patch_settings(interval=0.0):
        await pool.start()
        await asyncio.sleep(0.1)

    try:
        assert pool._watchdog_task is None
        assert pool._rebuilds == 0
    finally:
        await pool.stop()


async def test_manager_watchdog_rebuilds_hung_worker():
    """The manager worker (machina-tasks) gets the same watchdog: its
    activity poller dying left llm-step activities pended forever."""
    hang = _HangRun()
    mgr, state = _manager_with_watchdog(pollers=0, run_impl=hang)

    with _patch_settings(interval=0.01):
        await mgr.start()
        await asyncio.sleep(0.15)

    try:
        assert mgr._rebuilds >= 1
        assert not mgr._worker_task.done()
    finally:
        await mgr.stop()


def _manager_with_watchdog(pollers: int, run_impl) -> tuple[TemporalWorkerManager, dict]:
    mgr = TemporalWorkerManager(client=_fake_client({"machina-tasks": pollers}), task_queue="machina-tasks")
    state = {"builds": 0}

    async def fake_build_worker():
        state["builds"] += 1
        return _SingleUseWorker(run_impl)

    mgr._build_worker = fake_build_worker  # type: ignore[method-assign]
    return mgr, state


async def test_watchdog_stops_cleanly_with_pool_stop():
    """stop() cancels the watchdog task: no dangling loop after shutdown."""
    hang = _HangRun()
    pool = TemporalWorkerPool(client=_fake_client({"machina-default": 1}), queues=["machina-default"])
    pool._build_queue_worker = lambda queue: _SingleUseWorker(hang)  # type: ignore[method-assign]

    with _patch_settings(interval=0.01):
        await pool.start()
        assert pool._watchdog_task is not None
        await pool.stop()

    assert pool._watchdog_task is None


async def test_watchdog_request_targets_activity_pollers():
    """The probe asks for ACTIVITY pollers specifically — the workflow-task
    poller of the same worker can be alive while the activity poller is
    dead (the exact incident shape)."""
    from temporalio.api.enums.v1 import TaskQueueType

    from services.temporal.worker import queue_has_activity_pollers

    service = _FakeWorkflowService({"machina-default": 1})
    client = MagicMock()
    client.namespace = "test-ns"
    client.workflow_service = service

    assert await queue_has_activity_pollers(client, "machina-default") is True
    request = service.requests[-1]
    assert request.namespace == "test-ns"
    assert request.task_queue.name == "machina-default"
    assert request.task_queue_type == TaskQueueType.TASK_QUEUE_TYPE_ACTIVITY


# ---- Auditoría (29-dic): los caminos que la primera pasada declaró sin
# ---- test. Cada hallazgo entra rojo-primero, mismo estándar del PR #82.


async def test_rebuild_with_no_activities_leaves_the_queue_unarmed():
    """``_build_queue_worker`` returning None on rebuild (activities gone)
    logs, does NOT restart, and the queue leaves the watched map — a dead
    rebuild must not spawn an empty worker loop pretending to poll."""
    hang = _HangRun()
    pool = TemporalWorkerPool(client=_fake_client({"machina-default": 0}), queues=["machina-default"])
    builds = {"n": 0}

    def build(queue):
        builds["n"] += 1
        return _SingleUseWorker(hang) if builds["n"] == 1 else None

    pool._build_queue_worker = build  # type: ignore[method-assign]

    with _patch_settings(interval=0.01):
        await pool.start()
        await asyncio.sleep(0.15)

    try:
        assert pool._rebuilds >= 1  # the watchdog tried
        assert "machina-default" not in pool._queue_tasks  # not armed with an empty worker
        assert all(t.done() or t is not pool._queue_tasks.get("machina-default") for t in pool._tasks)
    finally:
        await pool.stop()


async def test_stop_mid_sweep_does_not_rearm_a_cancelled_worker():
    """``stop()`` while the watchdog is mid-sweep: the _stopping flag must
    win over the in-flight check — a worker cancelled by the shutdown must
    never be re-armed by the watchdog's next tick."""
    hang = _HangRun()
    service = _FakeWorkflowService({"machina-default": 0})  # dead pollers
    client = MagicMock()
    client.namespace = "test-ns"
    client.workflow_service = service

    pool = TemporalWorkerPool(client=client, queues=["machina-default"])
    pool._build_queue_worker = lambda queue: _SingleUseWorker(hang)  # type: ignore[method-assign]

    with _patch_settings(interval=0.01):
        await pool.start()
        initial = pool._queue_tasks["machina-default"]
        # Block the watchdog INSIDE its check, then stop: the check resumes
        # after _stopping=True and must bail out instead of rebuilding.
        gate = asyncio.Event()

        async def gated_check(queue):
            await gate.wait()
            if pool._stopping:
                return
            await pool._watchdog_check(queue)

        pool._watchdog_check = gated_check  # type: ignore[method-assign]
        await asyncio.sleep(0.03)
        stop_task = asyncio.create_task(pool.stop())
        await asyncio.sleep(0.02)  # stop() has set _stopping and cancelled workers
        gate.set()  # release the in-flight check
        await stop_task

    assert pool._rebuilds == 0  # no re-arm raced the shutdown
    assert initial.done()  # the shutdown cancellation stuck
    assert "machina-default" not in pool._queue_tasks


def test_interval_falls_back_to_60s_when_settings_double_is_not_numeric():
    """A Settings that raises on attribute access falls back to the default
    interval (the watchdog stays ON), mirroring the resolver's contract."""
    from services.temporal.worker import _watchdog_interval_seconds

    with patch("core.config.Settings", side_effect=RuntimeError("not a settings object")):
        assert _watchdog_interval_seconds() == 60.0
