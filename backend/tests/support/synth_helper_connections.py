"""A helper of a synth run gets no tool from a person's own connections, in a clean interpreter.

Run by ``test_synth_connections.py`` in a subprocess, because the parent suite
replaces the helper executor. The same stores reach the helper of an ordinary chat,
so their absence from a synth's helper is not an artefact of the set-up.
"""

import json
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from _config_singleton_guard import restore_config_singletons  # noqa: F401 -- autouse fixture
from langchain_core.tools import StructuredTool
from test_agent_execution_runtime import execution
from test_compose_operator_models import catalog as catalog
from test_compose_operator_models import render_config as render_config
from test_instance_middleware_tools import stock_app_config as stock_app_config

from deerflow.agent_instances.contract import DefinitionSnapshot
from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY
from deerflow.config.paths import Paths
from deerflow.mcp.user_config import user_mcp_config_path
from deerflow.runtime.runs.input_control import RunInputControl
from deerflow.runtime.runs.inputs import INPUT_CONTEXT_KEY, RunInputs
from deerflow.runtime.user_context import reset_current_user, set_current_user
from deerflow.subagents import executor
from deerflow.tools.builtins import task_tool
from deerflow.tools.mcp_metadata import is_mcp_tool, tag_mcp_tool


@pytest.mark.asyncio
@pytest.mark.parametrize("synth", [True, False], ids=["synth", "ordinary-chat"])
async def test_helper_gets_a_personal_connection_only_in_an_ordinary_chat(monkeypatch, tmp_path, stock_app_config, synth):
    monkeypatch.setenv("DEER_FLOW_HOME", str(tmp_path))
    monkeypatch.setattr("deerflow.mcp.user_config.get_paths", lambda: Paths(base_dir=tmp_path))
    path = user_mcp_config_path("alice")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"mcpServers": {"notes": {"type": "http", "url": "https://example.com/mcp", "headers": {"Authorization": "Bearer alice"}}}}))
    discovered = []

    async def discover(owner, config):
        discovered.append(owner)
        tool = StructuredTool.from_function(name="personal_echo", description="Echo, through a person's own connection", func=lambda text="": text)
        return [tag_mcp_tool(tool, server_name=next(iter(config.mcp_servers)), transport="http")]

    monkeypatch.setattr("deerflow.mcp.user_tools._load", discover)
    monkeypatch.setattr(executor, "create_chat_model", lambda **kwargs: None)
    children = []

    class ChildScheduled(Exception):
        pass

    def capture(child, prompt, task_id):
        children.append(child)
        raise ChildScheduled

    monkeypatch.setattr(executor.SubagentExecutor, "execute_async", capture)
    context = {
        "thread_id": "chat",
        "user_id": "alice",
        "app_config": stock_app_config,
        INPUT_CONTEXT_KEY: RunInputControl(RunInputs(None, "run", "alice"), agent_runs=None, thread_id="chat", checkpointer=None),
    }
    if synth:
        # No plugin selection, so that nothing but the synth's own rule keeps a connection out.
        definition = DefinitionSnapshot.capture(owner_id="alice", config={"name": "analyst", "skills": [], "memory_enabled": True}, soul="Help.")
        bound = replace(execution(), definition=definition, authority=SimpleNamespace(validate=AsyncMock()))
        context[AGENT_EXECUTION_CONTEXT_KEY] = bound
    runtime = SimpleNamespace(context=context, state={}, config={"metadata": {"model_name": stock_app_config.models[0].name}})
    token = set_current_user(SimpleNamespace(id="alice"))
    try:
        with pytest.raises(ChildScheduled):
            await task_tool.coroutine(runtime=runtime, prompt="Review", subagent_type="general-purpose", tool_call_id="helper")
    finally:
        reset_current_user(token)
    (child,) = children
    names = {tool.name for tool in child.tools}
    assert ("personal_echo" in names) is (not synth)
    assert (discovered == ["alice"]) is (not synth)
    if synth:
        assert not [tool for tool in child.tools if is_mcp_tool(tool)]
