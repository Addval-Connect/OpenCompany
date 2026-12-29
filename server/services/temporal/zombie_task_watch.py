"""Zombie-task watch: stale ``running`` team tasks surface to the operator.

Incident 2026-12-29: a wave-1 task sat ``running`` with ``progress: 0`` for
12.5 hours while its child workflow was stalled (an LLM-step payload above
Temporal's server-side limit retried silently; a worker pool had also lost
its pollers) — nothing surfaced it, and the consultant waiting on the mail
thread had no way to know.

The watch is the detection net, deliberately read-only: a periodic sweep per
ready namespace that alerts (log + WS broadcast) on tasks that are
``running``, have no ``completed_at`` and have been started longer than the
threshold ago. It never auto-cancels — deciding requires reading the real
durable state (the 27-dic precedent: a trigger notification said "Completed
Successfully" while the record said ``cancelled``), and cancellation is a
human call.

Runs as one background task in the backend process (not per-worker): the
sweep is a DB read over every namespace, and the alert reaches the operator
through the same WS broadcaster the console panel listens to.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from core.logging import get_logger

logger = get_logger(__name__)


def _settings_numbers() -> tuple[float, float]:
    """(interval_seconds, stale_hours) from Settings; 0 interval disables.

    Only real numbers configure the watch — a Settings double whose
    attribute is a mock coerces to ``int(mock) == 1`` silently, which would
    arm a 1-second/1-hour watch in every test with a Settings stub.
    """
    from core.config import Settings

    try:
        interval = Settings().temporal_zombie_task_interval_seconds
    except (TypeError, ValueError, AttributeError):
        interval = 0.0
    try:
        hours = Settings().temporal_zombie_task_stale_hours
    except (TypeError, ValueError, AttributeError):
        hours = 0.0

    def _real(value: Any, default: float) -> float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return 0.0
        return float(value)

    return _real(interval, 0.0), _real(hours, 0.0)


def _default_namespaces() -> List[str]:
    """Every namespace with a workflow DB: the global default + ready tenants."""
    namespaces = ["default"]
    try:
        from services.temporal.client_registry import registered_namespaces

        for ns in registered_namespaces():
            if ns not in namespaces:
                namespaces.append(ns)
    except Exception:  # noqa: BLE001 — registry not ready is not fatal
        pass
    return namespaces


class ZombieTaskWatch:
    """Periodic stale-``running``-task sweep across ready namespaces."""

    def __init__(self, *, interval_seconds: Optional[float] = None, stale_hours: Optional[float] = None):
        if interval_seconds is None or stale_hours is None:
            cfg_interval, cfg_hours = _settings_numbers()
            interval_seconds = cfg_interval if interval_seconds is None else interval_seconds
            stale_hours = cfg_hours if stale_hours is None else stale_hours
        self.interval_seconds = max(0.0, float(interval_seconds or 0.0))
        self.stale_hours = max(0.0, float(stale_hours or 0.0))
        self._task: Optional[asyncio.Task] = None
        # (namespace, task_id) -> True while it keeps alerting; forgotten as
        # soon as the task stops being stale, so a re-stalled task alerts
        # again. Keyed by namespace too: task ids are minted per namespace,
        # so a cross-namespace collision must not silence a real alert.
        self._alerted: Dict[tuple, bool] = {}
        # Pluggable alert sink (tests drain this); production also broadcasts.
        self._alerts_for_test: List[Dict[str, Any]] = []

    @property
    def is_running(self) -> bool:
        return self._task is not None and not self._task.done()

    async def start(self) -> None:
        if self.interval_seconds <= 0 or self.stale_hours <= 0:
            logger.info("[ZombieWatch] disabled (interval=0 or stale_hours=0)")
            return
        if self.is_running:
            logger.warning("[ZombieWatch] already running")
            return
        self._task = asyncio.create_task(self._loop(), name="zombie-task-watch")
        logger.info(
            f"[ZombieWatch] started (interval={self.interval_seconds:.0f}s, "
            f"stale_after={self.stale_hours:.1f}h, namespaces={_default_namespaces()})"
        )

    async def stop(self) -> None:
        task = self._task
        if task is None:
            return
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        except Exception:  # noqa: BLE001
            pass
        self._task = None
        logger.info("[ZombieWatch] stopped")

    async def _loop(self) -> None:
        while True:
            try:
                await asyncio.sleep(self.interval_seconds)
            except asyncio.CancelledError:
                raise
            try:
                await self.sweep()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — the loop must survive any sweep failure
                logger.warning(f"[ZombieWatch] sweep failed: {exc}")

    async def sweep(self) -> None:
        """One pass: query each namespace's stale running tasks and alert."""
        stale_cutoff = datetime.now(timezone.utc) - timedelta(hours=self.stale_hours)
        now_stale: set[str] = set()
        for namespace in _default_namespaces():
            for task in await self._stale_tasks(namespace, stale_cutoff):
                task_id = str(task.get("id") or "")
                if not task_id:
                    continue
                now_stale.add((namespace, task_id))
                if self._alerted.get((namespace, task_id)):
                    continue
                self._alerted[(namespace, task_id)] = True
                await self._alert(namespace, task)

        # Forget resolved tasks so a re-stalled one alerts again.
        for known in [k for k in self._alerted if k not in now_stale]:
            self._alerted.pop(known, None)

    async def _stale_tasks(self, namespace: str, stale_cutoff: datetime) -> List[Dict[str, Any]]:
        """Stale running rows from one namespace's DB; failures are warnings."""
        try:
            from core.container import container

            database = container._database_pool().get(namespace)
            return await database.get_stale_running_team_tasks(stale_cutoff)
        except Exception as exc:  # noqa: BLE001 — one namespace's DB is not the whole watch
            logger.warning(f"[ZombieWatch] query failed for namespace {namespace!r}: {exc}")
            return []

    async def _alert(self, namespace: str, task: Dict[str, Any]) -> None:
        """Log + WS broadcast the alert; a broadcast failure is not fatal."""
        alert = {
            "type": "zombie_task_alert",
            "namespace": namespace,
            "task_id": str(task.get("id") or ""),
            "title": str(task.get("title") or ""),
            "workflow_id": str(task.get("workflow_id") or ""),
            "child_workflow_id": str(task.get("child_workflow_id") or ""),
            "started_at": str(task.get("started_at") or ""),
            "progress": task.get("progress"),
        }
        logger.error(
            f"[ZombieWatch] task {alert['task_id']} in {namespace!r} is 'running' with no "
            f"completion since {alert['started_at']} — inspect before acting; this alert "
            "repeats nothing until the task resolves"
        )
        self._alerts_for_test.append(alert)
        try:
            from services.status_broadcaster import get_status_broadcaster

            await get_status_broadcaster().broadcast(alert, tenant_id=namespace)
        except Exception as exc:  # noqa: BLE001 — the log line is the durable alert
            logger.debug(f"[ZombieWatch] broadcast failed: {exc}")
