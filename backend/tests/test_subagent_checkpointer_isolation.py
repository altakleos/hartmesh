"""Regression test: subagent _create_agent() must isolate from parent run checkpointer.

When a parent run carries a synchronous checkpointer (e.g. SqliteSaver via
DeerFlowClient), the subagent's ``agent.astream()`` inherits it through
``copy_context()`` + ``ensure_config()``. Without ``checkpointer=False``
at compile time, LangGraph's resolution prioritizes the inherited value
and calls the sync checkpointer's async methods, raising NotImplementedError.

The default subagent is a one-shot delegation and remains checkpoint-disabled.
Opt-in Gateway history replaces the inherited saver with a loop-owned peer;
that separate path is covered by test_subagent_checkpoint_persistence.py.
"""

import asyncio
import sys
from types import ModuleType
from unittest.mock import MagicMock

import pytest
from test_subagent_executor import _setup_executor_classes as _setup_executor_classes


class TestSubagentCheckpointerIsolation:
    """Verify _create_agent() passes checkpointer=False without an opted-in scope."""

    def test_create_agent_receives_checkpointer_false(
        self,
        _setup_executor_classes,
        monkeypatch: pytest.MonkeyPatch,
    ):
        """Assert checkpointer=False is passed by default to create_agent()."""
        SubagentConfig = _setup_executor_classes["SubagentConfig"]
        SubagentExecutor = _setup_executor_classes["SubagentExecutor"]
        executor_module = sys.modules[SubagentExecutor.__module__]

        captured_kwargs: dict = {}

        def fake_create_agent(**kwargs):
            captured_kwargs.update(kwargs)
            agent = MagicMock()
            agent.checkpointer = False
            return agent

        def fake_build_subagent_runtime_middlewares(**kwargs):
            return []

        monkeypatch.setattr(executor_module, "create_agent", fake_create_agent)
        mw_module = ModuleType("deerflow.agents.middlewares.tool_error_handling_middleware")
        mw_module.build_subagent_runtime_middlewares = fake_build_subagent_runtime_middlewares
        monkeypatch.setitem(
            sys.modules,
            "deerflow.agents.middlewares.tool_error_handling_middleware",
            mw_module,
        )

        executor = SubagentExecutor(
            config=SubagentConfig(
                name="test",
                description="test",
                system_prompt="You are a test agent.",
            ),
            tools=[],
        )

        # Simulate lazy model_name resolution
        def fake_create_chat_model(**kwargs):
            return MagicMock()

        executor._base_tools = []

        monkeypatch.setattr(executor_module, "create_chat_model", fake_create_chat_model)
        monkeypatch.setattr(executor_module, "subagent_model_choice", lambda config, parent, app_config=None: ("test-model", None))

        result = asyncio.run(executor._create_agent())

        assert captured_kwargs.get("checkpointer") is False, f"Expected checkpointer=False in create_agent() kwargs, got: {captured_kwargs.get('checkpointer')!r}"
        assert result.checkpointer is False
