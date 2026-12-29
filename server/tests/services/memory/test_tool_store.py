"""Durability/security contracts for the explicit Simple Memory tool."""

from __future__ import annotations

import importlib.util
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from services.memory.tool_store import (
    MemoryNotFoundError,
    MemoryScope,
    MemoryToolStore,
    MemoryVersionConflictError,
)


@pytest.fixture
async def memory_database():
    # Root conftest stubs core.database for fast unit tests. Load the real
    # implementation privately, matching test_runtime_mutations.py.
    module_name = f"tests._real_memory_tool_database_{uuid.uuid4().hex}"
    spec = importlib.util.spec_from_file_location(
        module_name,
        Path(__file__).resolve().parents[3] / "core" / "database.py",
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)

    db_path = Path.cwd() / f".memory-tool-{uuid.uuid4().hex}.db"
    database = module.Database(
        SimpleNamespace(
            database_url=f"sqlite+aiosqlite:///{db_path.as_posix()}",
            database_echo=False,
            database_pool_size=5,
            database_max_overflow=5,
        )
    )
    await database.startup()
    try:
        yield database
    finally:
        await database.shutdown()
        sys.modules.pop(module_name, None)
        for candidate in (
            db_path,
            Path(f"{db_path}-wal"),
            Path(f"{db_path}-shm"),
        ):
            candidate.unlink(missing_ok=True)


async def test_namespace_isolation_and_durable_idempotency(memory_database):
    store = MemoryToolStore(memory_database)
    scope_a = MemoryScope("owner", "workflow", "memory-a")
    scope_b = MemoryScope("owner", "workflow", "memory-b")

    first = await store.remember(
        scope_a,
        content="Production database is in Mumbai",
        tags=["infra"],
        operation_id="tool-call-1",
    )
    replay = await store.remember(
        scope_a,
        content="This retry must not be inserted",
        operation_id="tool-call-1",
    )

    assert first["receipt"]["applied"] is True
    assert replay["receipt"]["applied"] is False
    assert replay["memory"]["id"] == first["memory"]["id"]
    assert (await store.list(scope_a))["count"] == 1
    assert (await store.list(scope_b))["count"] == 0


async def test_lexical_recall_survives_embedding_failure(memory_database):
    async def broken_embedder(_content: str):
        raise RuntimeError("embedding provider unavailable")

    store = MemoryToolStore(memory_database, embedder=broken_embedder)
    scope = MemoryScope("owner", "workflow", "memory")
    remembered = await store.remember(
        scope,
        content="Customer prefers quarterly PDF invoices",
        category="preference",
        tags=["billing"],
        operation_id="remember-invoice",
    )

    assert remembered["memory"]["indexing_state"] == "embedding_failed"
    recalled = await store.recall(
        scope,
        query="quarterly invoices",
        categories=["preference"],
        tags=["billing"],
    )
    assert recalled["count"] == 1
    assert recalled["items"][0]["id"] == remembered["memory"]["id"]
    assert recalled["retrieval"] in {"fts", "sql"}


async def test_optimistic_update_and_forget(memory_database):
    store = MemoryToolStore(memory_database)
    scope = MemoryScope("owner", "workflow", "memory")
    created = await store.remember(
        scope,
        content="Release is Tuesday",
        operation_id="remember-release",
    )
    memory_id = created["memory"]["id"]

    updated = await store.update(
        scope,
        memory_id=memory_id,
        expected_version=1,
        patch={"content": "Release is Wednesday", "tags": ["release"]},
        operation_id="update-release",
    )
    assert updated["memory"]["version"] == 2
    assert updated["memory"]["content"] == "Release is Wednesday"

    with pytest.raises(MemoryVersionConflictError):
        await store.update(
            scope,
            memory_id=memory_id,
            expected_version=1,
            patch={"content": "stale"},
            operation_id="stale-update",
        )

    await store.forget(
        scope,
        memory_id=memory_id,
        expected_version=2,
        operation_id="forget-release",
    )
    with pytest.raises(MemoryNotFoundError):
        await store.get(scope, memory_id)


async def test_expiry_pagination_and_reset_clear(memory_database):
    store = MemoryToolStore(memory_database)
    scope = MemoryScope("owner", "workflow", "memory")
    await store.remember(
        scope,
        content="already expired",
        expires_at=datetime.now(timezone.utc) - timedelta(seconds=1),
        operation_id="expired",
    )
    for index in range(3):
        await store.remember(
            scope,
            content=f"active-{index}",
            operation_id=f"active-{index}",
        )

    first_page = await store.list(scope, limit=2)
    second_page = await store.list(scope, limit=2, cursor=first_page["next_cursor"])
    assert first_page["count"] == 2
    assert second_page["count"] == 1
    assert all(item["content"] != "already expired" for item in [*first_page["items"], *second_page["items"]])

    cleared = await store.clear_namespace(scope, operation_id="workflow-reset")
    assert cleared["cleared"] == 4
    assert (await store.list(scope))["count"] == 0


# --- tags out-of-band write tolerance (incident 2026-12-18) ---


async def _raw_insert_item(memory_database, scope, *, item_id: str, tags: str) -> None:
    """Write a row the way operator sessions do: straight SQL, no API."""
    from sqlalchemy import text

    await MemoryToolStore(memory_database).ensure_schema()
    engine = getattr(memory_database, "engine", None) or getattr(getattr(memory_database, "active_db", lambda: None)(), "engine", None)
    assert engine is not None, "test fixture database exposes no engine"
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO agent_memory_items "
                "(id, namespace_id, content, tags, version, created_at, updated_at) "
                "VALUES (:id, :ns, 'raw write', :tags, 1, CURRENT_TIMESTAMP, "
                "CURRENT_TIMESTAMP)"
            ),
            {"id": item_id, "ns": scope.namespace_id, "tags": tags},
        )


async def test_plain_text_tags_load_normalized_not_crash(memory_database, monkeypatch):
    """Behavior + failure semantics: plain-text tags (SQL direct write) must
    surface as a single normalized tag with a warning — never a crash, never
    an invisible item. Regression for the exact BPO case of 2026-12-18."""
    import services.memory.tool_store as tool_store_module

    warnings_seen: list[str] = []

    class _WarningRecorder:
        def warning(self, event: str, *args: Any, **kwargs: Any) -> None:
            warnings_seen.append(event)

    monkeypatch.setattr(tool_store_module, "logger", _WarningRecorder())

    store = MemoryToolStore(memory_database)
    scope = MemoryScope("owner", "workflow", "ns-raw")
    await _raw_insert_item(memory_database, scope, item_id="bpo-item", tags="bpo credenciales odoo")
    await _raw_insert_item(memory_database, scope, item_id="empty-item", tags="")
    await _raw_insert_item(memory_database, scope, item_id="json-item", tags='["valid", "json"]')

    listed = await store.list(scope)
    recalled = await store.recall(scope, query="bpo")
    fetched = await store.get(scope, "bpo-item")

    by_id = {item["id"]: item for item in listed["items"]}
    assert set(by_id) == {"bpo-item", "empty-item", "json-item"}
    assert by_id["bpo-item"]["tags"] == ["bpo credenciales odoo"]
    assert by_id["empty-item"]["tags"] == []
    assert by_id["json-item"]["tags"] == ["valid", "json"]
    # recall() must also FIND the out-of-band row (FTS never indexed it —
    # the lexical union added for the 18-dic incident covers that gap).
    bpo_recalled = [item for item in recalled["items"] if item["id"] == "bpo-item"]
    assert bpo_recalled, "recall() must surface out-of-band rows via lexical union"
    assert bpo_recalled[0]["tags"] == ["bpo credenciales odoo"]
    assert fetched["memory"]["tags"] == ["bpo credenciales odoo"]
    assert any("plain text" in message for message in warnings_seen)


async def test_valid_json_tags_load_without_warning(memory_database):
    """Failure semantics: clean rows stay clean — no warning, data intact."""
    store = MemoryToolStore(memory_database)
    scope = MemoryScope("owner", "workflow", "ns-raw")
    await _raw_insert_item(memory_database, scope, item_id="clean-item", tags='["credenciales"]')

    fetched = await store.get(scope, "clean-item")

    assert fetched["memory"]["tags"] == ["credenciales"]


async def test_remember_coerces_string_tags(memory_database):
    """Belt-and-suspenders: callers that bypass Pydantic with a bare string
    get the same normalization as raw SQL writes."""
    store = MemoryToolStore(memory_database)
    scope = MemoryScope("owner", "workflow", "memory-str")

    result = await store.remember(scope, content="string tags", tags="infra", operation_id="str-1")

    assert result["memory"]["tags"] == ["infra"]
    fetched = await store.get(scope, result["memory"]["id"])
    assert fetched["memory"]["tags"] == ["infra"]
