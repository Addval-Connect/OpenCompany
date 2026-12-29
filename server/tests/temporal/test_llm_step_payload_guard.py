"""Payload guard on the single LLM step (``agent.execute_llm_step``).

Incident 2026-12-29: one LLM-step upload hit Temporal's server-side payload
error limit (10.6 MB vs 2 MB) and the step retried 16 times in a silent loop
— ``unlimited`` retries with no descriptive error. The guard converts every
oversize mode into a terminal, descriptive failure at the exact moment it is
known:

- INPUT side: the serialized request payload (messages + tools + system
  message) is measured before the model call; a transcript that somehow grew
  past the guard fails fast instead of scheduling an upload Temporal will
  reject.
- RESULT side: the serialized step result is measured before returning. The
  cap (``bound_tool_output``) bounds tool RESULTS in the conversation, but
  nothing bounded the model's own emitted tool-call arguments — one giant
  ``content`` argument was the incident's shape.

Either side exceeding the guard raises ``ApplicationError(type="PayloadGuardExceeded")``
with ``non_retryable=True``: a retry re-plays the same oversized turn, so
retrying is the bug. The type is in ``NON_RETRYABLE_ERROR_TYPES`` and in the
AgentWorkflow's safe list, so its message reaches the operator verbatim.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from temporalio.exceptions import ApplicationError


def _configure_guard(monkeypatch, threshold: int):
    """Configure the guard through a real Settings value.

    The conftest stubs ``core.config.Settings`` with a MagicMock, whose
    numeric coercion resolves to ``1`` — the resolver treats a non-numeric
    Settings value as "off", so these tests install a genuine value.
    """
    import core.config as config_module

    monkeypatch.setattr(
        config_module,
        "Settings",
        lambda: SimpleNamespace(temporal_llm_step_payload_guard_bytes=threshold),
    )
    return threshold


def _configure_container(monkeypatch):
    """Stub the credential/db lookups the step does before the model call."""
    import core.container as container_module

    auth = SimpleNamespace(get_api_key=AsyncMock(return_value="secret"))
    database = SimpleNamespace(get_node_parameters=AsyncMock(return_value={}))
    monkeypatch.setattr(container_module.container, "auth_service", lambda: auth)
    monkeypatch.setattr(container_module.container, "database", lambda: database)


def _wire_user_message(content: str):
    from services.llm.protocol import Message, message_to_wire

    return message_to_wire(Message(role="user", content=content))


def _wire_tool_definition():
    return {
        "name": "write_todos",
        "description": "Write a todo list",
        "parameters": {"type": "object", "properties": {}, "required": []},
    }


@pytest.mark.asyncio
async def test_result_side_guard_raises_descriptive_error(monkeypatch):
    """A model-emitted tool call whose arguments blow past the guard fails
    the step with a terminal, descriptive error — not a silent retry loop."""
    import core.container as container_module
    import services.agent_runtime as runtime_module
    import services.temporal.agent_activities as activity_module
    from services.llm.protocol import LLMResponse, ToolCall, Usage

    _configure_guard(monkeypatch, 1024)
    monkeypatch.setattr(activity_module.activity, "heartbeat", MagicMock())
    _configure_container(monkeypatch)
    monkeypatch.setattr(container_module.container, "chat_unifier", lambda: object())

    giant_arguments = "x" * 4096  # 4 KB of args vs a 1 KB guard
    call = ToolCall.from_raw(
        id="call-1",
        name="write_todos",
        arguments='{"content": "' + giant_arguments + '"}',
    )
    run_step = AsyncMock(
        return_value=LLMResponse(tool_calls=[call], usage=Usage(input_tokens=5, output_tokens=2))
    )
    monkeypatch.setattr(runtime_module, "run_native_llm_step", run_step)

    from services.temporal.agent_activities import execute_llm_step

    with pytest.raises(ApplicationError) as raised:
        await execute_llm_step(
            {
                "provider": "openai",
                "model": "test-model",
                "messages": [_wire_user_message("go")],
                "tools": [_wire_tool_definition()],
                "temperature": 0,
                "max_tokens": 100,
            }
        )

    error = raised.value
    assert error.type == "PayloadGuardExceeded"
    assert error.non_retryable is True
    # The message is descriptive: names the side, the size and the limit.
    assert "result" in str(error.message)
    assert "4096" in str(error.message) or "4," in str(error.message) or "4 " in str(error.message)


@pytest.mark.asyncio
async def test_input_side_guard_fails_before_the_model_call(monkeypatch):
    """A transcript that grew past the guard is detected before the model
    call — the LLM provider is never billed for an upload Temporal would
    reject."""
    import core.container as container_module
    import services.agent_runtime as runtime_module
    import services.temporal.agent_activities as activity_module

    _configure_guard(monkeypatch, 1024)
    monkeypatch.setattr(activity_module.activity, "heartbeat", MagicMock())
    _configure_container(monkeypatch)
    monkeypatch.setattr(container_module.container, "chat_unifier", lambda: object())

    run_step = AsyncMock()
    monkeypatch.setattr(runtime_module, "run_native_llm_step", run_step)

    from services.temporal.agent_activities import execute_llm_step

    with pytest.raises(ApplicationError) as raised:
        await execute_llm_step(
            {
                "provider": "openai",
                "model": "test-model",
                "messages": [_wire_user_message("x" * 4096)],
                "tools": [_wire_tool_definition()],
                "temperature": 0,
                "max_tokens": 100,
            }
        )

    error = raised.value
    assert error.type == "PayloadGuardExceeded"
    assert error.non_retryable is True
    assert "input" in str(error.message)
    run_step.assert_not_awaited()


@pytest.mark.asyncio
async def test_guard_passes_small_payloads_unchanged(monkeypatch):
    """The guard is a no-op for normal sizes: result keys and shape are
    untouched (contract with the workflow's step handling)."""
    import core.container as container_module
    import services.agent_runtime as runtime_module
    import services.temporal.agent_activities as activity_module
    from services.llm.protocol import LLMResponse, Message, Usage, message_to_wire

    _configure_guard(monkeypatch, 1024 * 1024)
    monkeypatch.setattr(activity_module.activity, "heartbeat", MagicMock())
    _configure_container(monkeypatch)
    monkeypatch.setattr(container_module.container, "chat_unifier", lambda: object())

    run_step = AsyncMock(
        return_value=LLMResponse(
            content="done",
            usage=Usage(input_tokens=5, output_tokens=2),
        )
    )
    monkeypatch.setattr(runtime_module, "run_native_llm_step", run_step)

    from services.temporal.agent_activities import execute_llm_step

    result = await execute_llm_step(
        {
            "provider": "openai",
            "model": "test-model",
            "messages": [message_to_wire(Message(role="user", content="go"))],
            "temperature": 0,
            "max_tokens": 100,
        }
    )

    assert result["kind"] == "final"
    assert result["content"] == "done"
    assert run_step.await_count == 1


@pytest.mark.asyncio
async def test_guard_threshold_comes_from_settings(monkeypatch):
    """A tiny threshold fires on a small payload: the knob is read from
    Settings at call time, not a module constant."""
    import core.container as container_module
    import services.agent_runtime as runtime_module
    import services.temporal.agent_activities as activity_module
    from services.llm.protocol import LLMResponse, Usage

    _configure_guard(monkeypatch, 64)
    monkeypatch.setattr(activity_module.activity, "heartbeat", MagicMock())
    _configure_container(monkeypatch)
    monkeypatch.setattr(container_module.container, "chat_unifier", lambda: object())

    run_step = AsyncMock(
        return_value=LLMResponse(content="ok", usage=Usage(input_tokens=1, output_tokens=1))
    )
    monkeypatch.setattr(runtime_module, "run_native_llm_step", run_step)

    from services.temporal.agent_activities import execute_llm_step

    with pytest.raises(ApplicationError) as raised:
        await execute_llm_step(
            {
                "provider": "openai",
                "model": "test-model",
                "messages": [_wire_user_message("x" * 200)],
                "temperature": 0,
                "max_tokens": 100,
            }
        )

    assert raised.value.type == "PayloadGuardExceeded"


def test_guard_type_is_non_retryable_everywhere():
    """``PayloadGuardExceeded`` is terminal for every activity policy: the
    type sits in NON_RETRYABLE_ERROR_TYPES so no retry policy spins on it."""
    from services.temporal._retry_policies import (
        DEFAULT_ACTIVITY_RETRY,
        LLM_STEP_RETRY,
        NON_RETRYABLE_ERROR_TYPES,
    )

    assert "PayloadGuardExceeded" in NON_RETRYABLE_ERROR_TYPES
    assert "PayloadGuardExceeded" in LLM_STEP_RETRY.non_retryable_error_types
    assert "PayloadGuardExceeded" in DEFAULT_ACTIVITY_RETRY.non_retryable_error_types
