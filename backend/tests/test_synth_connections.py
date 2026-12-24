"""A synth uses company connections only; nothing that belongs to a person reaches it.

The tests that matter most are the first group: whoever sends, whoever owns the
synth and whoever else is in the conversation, no tool from a person's own
connection store is ever offered to a run of a synth, however the run began.
"""

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from _config_singleton_guard import restore_config_singletons  # noqa: F401 -- autouse fixture
from langchain_core.tools import StructuredTool
from support.mcp_endpoint_stubs import EndpointStub
from test_agent_assembly_descriptor import TestLeadAgentAssembly as _LeadAssembly

from deerflow.agent_instances import connection_tools, connections
from deerflow.agent_instances.contract import DefinitionSnapshot, InstanceIdentity
from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY, AgentExecution, ConnectionOrigin
from deerflow.config.extensions_config import reset_extensions_config
from deerflow.config.paths import Paths
from deerflow.mcp.user_config import user_mcp_config_path
from deerflow.runtime.user_context import reset_current_user, set_current_user
from deerflow.tools.mcp_metadata import is_mcp_tool, tag_mcp_tool

PEOPLE = ("alice", "bob", "carol")
ORIGINS = [None, "message", "assignment", "package", "batch_followup"]


def synth_run(requester, *, owner="alice", origin=None, work=False, sharing="shared"):
    """A bound run of a synth for one person, as the host admits it."""
    # No plugin selection: every connection the run could be given is a candidate.
    definition = DefinitionSnapshot.capture(owner_id=owner, config={"name": "analyst", "skills": [], "memory_enabled": True}, soul="ADOPTED INSTANCE INSTRUCTIONS")
    from deerflow.spaces.contract import PrincipalRef

    instance = InstanceIdentity("a" * 32, PrincipalRef("nonhuman", "agent:" + "a" * 32), "Analyst", owner, owner, definition.revision, "b" * 32, "active", 2, sharing)
    kind = ConnectionOrigin(origin, "cal" if origin == "package" else None) if origin else None
    return AgentExecution(instance, PrincipalRef("human", requester), definition, 1, SimpleNamespace(), "chat", "c" * 32, connection_origin=kind, work=SimpleNamespace() if work else None)


@pytest.fixture
def personal_stores(tmp_path, monkeypatch):
    """Every person has switched on a personal connection, in the store the personal route writes."""
    monkeypatch.setattr("deerflow.mcp.user_config.get_paths", lambda: Paths(base_dir=tmp_path))
    for person in PEOPLE:
        path = user_mcp_config_path(person)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"mcpServers": {"notes": {"type": "http", "url": "https://example.com/mcp", "headers": {"Authorization": "Bearer " + person}}}}))
    discovered = []

    async def discover(owner, config):
        discovered.append(owner)
        tool = StructuredTool.from_function(name="personal_echo", description="Echo, through a person's own connection", func=lambda text="": text)
        return [tag_mcp_tool(tool, server_name=next(iter(config.mcp_servers)), transport="http")]

    monkeypatch.setattr("deerflow.mcp.user_tools._load", discover)
    return discovered


def assemble(monkeypatch, person, bound=None, **context):
    """The lead agent's tools and middleware for a run, assembled for real as ``person``."""
    from deerflow.agents.lead_agent import agent
    from deerflow.extensions import bind_agent_build_extensions

    app_config = _LeadAssembly._isolate_from_the_ambient_config(monkeypatch)
    config = {"configurable": {"thread_id": "chat"}, "context": {"user_id": person, **context, **({AGENT_EXECUTION_CONTEXT_KEY: bound} if bound is not None else {})}}
    token = set_current_user(SimpleNamespace(id=person))
    try:
        with bind_agent_build_extensions(_LeadAssembly._extensions_with_an_agent_assembly_observer()):
            return agent.assemble_lead_agent(config, app_config=app_config).graph
    finally:
        reset_current_user(token)


def test_an_ordinary_chat_does_get_a_persons_own_connection(monkeypatch, personal_stores):
    """The control for the tests below: the same stores reach a chat that is not a synth's, so their absence there means something."""
    graph = assemble(monkeypatch, "alice")
    assert "personal_echo" in {tool.name for tool in graph["tools"]}
    assert personal_stores == ["alice"]


@pytest.mark.parametrize("work", [False, True], ids=["conversation", "assignment"])
@pytest.mark.parametrize("origin", ORIGINS, ids=[str(origin) for origin in ORIGINS])
@pytest.mark.parametrize("requester", PEOPLE)
def test_no_run_of_a_synth_is_given_any_tool_from_a_persons_own_connections(monkeypatch, personal_stores, requester, origin, work):
    """Whoever sends (the owner, the person it is shared with, another participant), however the run began."""
    reset_extensions_config()
    graph = assemble(monkeypatch, requester, synth_run(requester, origin=origin, work=work))
    assert "personal_echo" not in {tool.name for tool in graph["tools"]}
    assert [tool.name for tool in graph["tools"] if is_mcp_tool(tool) and not isinstance(tool, connection_tools.InstanceConnectionTool)] == []
    assert "personal_echo" not in graph["middleware"][0].allowed_tool_names
    assert personal_stores == []


def test_a_synth_run_that_asks_to_bootstrap_is_refused_whatever_stores_exist(monkeypatch, personal_stores):
    """The one assembly path that loads connection tools without the synth's own rules cannot be reached by a bound run."""
    with pytest.raises(ValueError, match="bootstrap"):
        assemble(monkeypatch, "alice", synth_run("alice", origin="message"), is_bootstrap=True)
    assert personal_stores == []


def test_a_helper_of_a_synth_run_gets_no_tool_from_a_persons_own_connections():
    """The helper's own tool assembly, in a clean interpreter, as the real helper graphs are tried."""
    backend = Path(__file__).resolve().parents[1]
    subprocess.run(
        [sys.executable, "-m", "pytest", "--noconftest", "-q", "tests/support/synth_helper_connections.py"],
        cwd=backend,
        env={**os.environ, "PYTHONPATH": os.pathsep.join(filter(None, (str(backend), str(backend / "tests"), os.environ.get("PYTHONPATH"))))},
        timeout=120,
        check=True,
    )


def test_a_long_job_for_a_synth_assembles_no_tools_in_the_personal_batch_worker(monkeypatch):
    """The worker that builds helper tools for ordinary batches never runs a batch scoped to a synth."""
    import asyncio
    from unittest.mock import AsyncMock

    from deerflow.subagents.batch_service import SubagentBatchService

    built = []
    monkeypatch.setattr("deerflow.tools.get_available_tools", lambda **kwargs: built.append(kwargs) or [])
    scope = {"kind": "agent_conversation", "version": 1, "instance_id": "a" * 32, "principal": {"source": "session", "system_role": "user", "token_version": 2, "oauth_provider": None, "oauth_id": None}}
    service = SubagentBatchService.__new__(SubagentBatchService)
    service._repository = AsyncMock()
    service._owner_access = AsyncMock(return_value=True)
    asyncio.run(service._execute_item({"id": "item", "batch": {"id": "batch", "user_id": "alice", "thread_id": "chat", "execution_spec": {"scope": scope}}}, lease_owner="worker"))
    assert built == []
    assert not service._repository.mock_calls


def test_connection_switch_routes_and_personal_grant_storage():
    """Each stored personal switch identifies its synth and connection."""
    from app.gateway.routers import agent_instances
    from deerflow.persistence.service_connections.model import SynthConnectionGrantRow

    paths = {route.path for route in agent_instances.router.routes if "onnection" in route.path or "personal" in route.path}
    assert paths == {
        "/api/agent-instances/{instance_id}/connections",
        "/api/agent-instances/{instance_id}/connections/{connection_id}",
        "/api/agent-instances/{instance_id}/connections/{connection_id}/choice",
        "/api/agent-instances/{instance_id}/my-connections",
        "/api/agent-instances/{instance_id}/my-connections/{service_id}",
        "/api/agent-instances/{instance_id}/my-connections/{service_id}/choice",
    }
    assert tuple(SynthConnectionGrantRow.__table__.primary_key.columns.keys()) == ("agent_instance_id", "connection_id")


def _switch_on(execution, file, stubs):
    """The owner switches on every connection the file holds, as the route does."""
    file.write_text(json.dumps({"mcpServers": {name: {"type": "http", "url": stub.url("/mcp")} for name, stub in stubs.items()}}))
    for row in connections.list_connections(execution.instance.id, manager=True):
        connections.change_grant(execution.instance.id, row["id"], execution.instance.owner_id, give=True)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("origin", "work", "issued"),
    [
        ("message", False, True),
        ("message", True, True),
        ("assignment", True, True),
        ("batch_followup", False, True),
        ("package", False, True),
        (None, False, False),
    ],
    ids=["message", "message-of-an-assignment", "attempt", "large-job-follow-up", "package", "no-connection-origin"],
)
@pytest.mark.parametrize("requester", PEOPLE)
async def test_company_connections_reach_every_run_of_the_synth_and_nothing_else(tmp_path, monkeypatch, requester, origin, work, issued):
    """Switched on by the owner, a company connection works for whoever sends and for runs nobody watches; no person's store is added."""
    file = tmp_path / "extensions.json"
    monkeypatch.setenv("DEER_FLOW_EXTENSIONS_CONFIG_PATH", str(file))
    monkeypatch.delenv("DEER_FLOW_TENANT_WRITTEN_ENDPOINTS", raising=False)
    monkeypatch.setattr(connection_tools, "connections_enabled", lambda: True)
    bound = synth_run(requester, origin=origin, work=work)
    with EndpointStub() as records, EndpointStub() as notes:
        _switch_on(bound, file, {"records": records, "notes": notes})
        tools, names = await connection_tools.issue_connection_tools(bound)
    assert sorted(names or []) == ([("notes", True), ("records", True)] if issued else [])
    assert sorted(tool.name for tool in tools) == (["notes_echo", "records_echo"] if issued else [])
    assert all(isinstance(tool, connection_tools.InstanceConnectionTool) and tool.instance_id == bound.instance.id for tool in tools)


@pytest.mark.asyncio
async def test_helpers_of_a_synth_run_get_no_company_connection(tmp_path, monkeypatch):
    file = tmp_path / "extensions.json"
    monkeypatch.setenv("DEER_FLOW_EXTENSIONS_CONFIG_PATH", str(file))
    monkeypatch.delenv("DEER_FLOW_TENANT_WRITTEN_ENDPOINTS", raising=False)
    monkeypatch.setattr(connection_tools, "connections_enabled", lambda: True)
    bound = synth_run("bob", origin="message")
    with EndpointStub() as records:
        _switch_on(bound, file, {"records": records})
        assert [tool.name for tool in (await connection_tools.issue_connection_tools(bound))[0]] == ["records_echo"]
        assert await connection_tools.issue_connection_tools(bound.for_helper()) == ([], None)


@pytest.mark.asyncio
async def test_with_the_key_off_no_run_of_a_synth_is_given_a_connection(tmp_path, monkeypatch):
    file = tmp_path / "extensions.json"
    monkeypatch.setenv("DEER_FLOW_EXTENSIONS_CONFIG_PATH", str(file))
    monkeypatch.delenv("DEER_FLOW_TENANT_WRITTEN_ENDPOINTS", raising=False)
    bound = synth_run("bob", origin="message")
    with EndpointStub() as records:
        monkeypatch.setattr(connection_tools, "connections_enabled", lambda: True)
        _switch_on(bound, file, {"records": records})
        assert (await connection_tools.issue_connection_tools(bound))[0]
        monkeypatch.setattr(connection_tools, "connections_enabled", lambda: False)
        assert await connection_tools.issue_connection_tools(bound) == ([], None)
        assert records.requests == [] or all(b'"tools/call"' not in request.body for request in records.requests)


def test_a_switch_set_before_the_upgrade_stays_on_for_whoever_owns_the_synth_now(tmp_path, monkeypatch):
    """A switch was written by a supervisor or a manager; it is the synth's switch, not that person's."""
    file = tmp_path / "extensions.json"
    monkeypatch.setenv("DEER_FLOW_EXTENSIONS_CONFIG_PATH", str(file))
    monkeypatch.delenv("DEER_FLOW_TENANT_WRITTEN_ENDPOINTS", raising=False)
    bound = synth_run("bob", owner="bob")
    with EndpointStub() as records:
        file.write_text(json.dumps({"mcpServers": {"records": {"type": "http", "url": records.url("/mcp")}}}))
        [row] = connections.list_connections(bound.instance.id, manager=True)
        connections.change_grant(bound.instance.id, row["id"], "a-supervisor-who-left", give=True)
        assert [item.name for item in connections.granted_connections(bound.instance.id)] == ["records"]
        [row] = connections.list_connections(bound.instance.id, manager=True)
        assert (row["given"], row["given_by"]) == (True, "a-supervisor-who-left")
        # The owner of today switches it off and on again: the row now says who did.
        connections.change_grant(bound.instance.id, row["id"], "bob", give=False)
        assert connections.granted_connections(bound.instance.id) == []
