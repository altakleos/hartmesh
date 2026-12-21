"""Editing unrelated agent fields may preserve a stale choice but cannot introduce one."""

from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

import yaml
from test_custom_agent import agent_client  # noqa: F401 - fixture
from test_update_agent_tool import _runtime, _seed_agent, _user_agent_dir, patched_paths  # noqa: F401 - fixture

from deerflow.tools.builtins.update_agent_tool import update_agent


@contextmanager
def _offered(*names: str):
    """The agents route and tool see only *names* as offered."""
    import app.gateway.routers.agents as agents_router

    look_up = lambda name: SimpleNamespace(name=name) if name in names else None  # noqa: E731
    config = SimpleNamespace(get_model_config=look_up, get_row_config=look_up)
    with patch.object(agents_router, "get_app_config", lambda: config), patch("deerflow.tools.builtins.update_agent_tool.get_app_config", return_value=config):
        yield


def _saved_with_off_model(client) -> None:
    assert client.post("/api/agents", json={"name": "reviewer", "soul": "Reviews.", "model": "deepseek-v3"}).status_code == 201


def test_agent_update_resending_off_model_accepted(agent_client):  # noqa: F811
    _saved_with_off_model(agent_client)
    with _offered("small"):
        answer = agent_client.put("/api/agents/reviewer", json={"model": "deepseek-v3", "description": "Reviews code."})
    assert answer.status_code == 200, answer.text
    assert answer.json()["model"] == "deepseek-v3"


def test_agent_description_change_keeps_off_model(agent_client):  # noqa: F811
    _saved_with_off_model(agent_client)
    with _offered("small"):
        answer = agent_client.put("/api/agents/reviewer", json={"description": "Reviews code."})
    assert answer.status_code == 200, answer.text
    assert answer.json()["model"] == "deepseek-v3"
    assert answer.json()["description"] == "Reviews code."


def test_agent_update_new_off_model_refused_naming_no_file(agent_client):  # noqa: F811
    _saved_with_off_model(agent_client)
    with _offered("small"):
        answer = agent_client.put("/api/agents/reviewer", json={"model": "retired-model"})
        created = agent_client.post("/api/agents", json={"name": "writer", "soul": "Writes.", "model": "retired-model"})
    for refused in (answer, created):
        assert refused.status_code == 422
        detail = refused.json()["detail"]
        assert "Unknown model 'retired-model'" in detail
        assert ".yaml" not in detail and "models:" not in detail
    assert agent_client.get("/api/agents/reviewer").json()["model"] == "deepseek-v3"


def test_managed_subagent_keeps_stored_off_model_and_refuses_a_new_one():
    import pytest
    from fastapi import HTTPException

    from app.gateway.routers.subagents import _validate_model

    config = SimpleNamespace(get_row_config=lambda name: None)
    _validate_model("deepseek-v3", config, "deepseek-v3")
    _validate_model("inherit", config, "deepseek-v3")
    with pytest.raises(HTTPException) as refused:
        _validate_model("retired-model", config, "deepseek-v3")
    assert refused.value.status_code == 422 and ".yaml" not in refused.value.detail


def test_update_agent_tool_keeps_stored_off_model_and_refuses_a_new_one(tmp_path, patched_paths):  # noqa: F811
    _seed_agent(tmp_path)
    config_path = _user_agent_dir(tmp_path) / "config.yaml"
    stored = yaml.safe_load(config_path.read_text())
    config_path.write_text(yaml.safe_dump({**stored, "model": "deepseek-v3"}))
    with _offered("small"):
        kept = update_agent.func(runtime=_runtime(), model="deepseek-v3", description="new desc")
        refused = update_agent.func(runtime=_runtime(), model="retired-model")
    assert kept.update["messages"][0].status != "error", kept.update["messages"][0].content
    assert yaml.safe_load(config_path.read_text())["model"] == "deepseek-v3"
    message = refused.update["messages"][0]
    assert message.status == "error" and "Unknown model 'retired-model'" in message.content
    assert ".yaml" not in message.content
