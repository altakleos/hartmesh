"""Who switches a company connection on for a synth, who sees the switches, and when a call is refused."""

import json
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace

import httpx
import pytest
from _storage_spaces_test_support import ALICE, BOB, operation
from langchain_core.messages import ToolMessage
from support.mcp_endpoint_stubs import EndpointStub
from test_agent_conversation_http import app_for
from test_agent_conversations import conversations, join
from test_agent_instances import create, owned_by, share
from test_agent_instances import instances as instances
from test_synth_connections import assemble
from test_synth_connections import personal_stores as personal_stores

from deerflow.agent_instances import connection_tools, connections
from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY, ConnectionOrigin
from deerflow.persistence.agent_instances.model import AgentInstanceGrantRow, AgentInstanceRow
from deerflow.runtime.journal import RunJournal


def application(agents, authority, threads, monkeypatch, actor):
    """One person's requests to the routes. The signed-in person is global to the test, so it is set again for each request."""
    from app.gateway.refusals import refusal_handler
    from deerflow.agent_instances.contract import Refusal

    def app():
        built = app_for(agents, authority, threads, monkeypatch, actor=actor)
        built.add_exception_handler(Refusal, refusal_handler)
        return built

    return app


async def ask(person, method, path, **options):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=person(), raise_app_exceptions=False), base_url="http://test", cookies={"access_token": "fixture"}) as client:
        return await client.request(method, path, **options)


@pytest.fixture
def company(tmp_path, monkeypatch):
    """One company connection that an administrator set up, and the key that lets synths use it."""
    file = tmp_path / "extensions.json"
    monkeypatch.setenv("DEER_FLOW_EXTENSIONS_CONFIG_PATH", str(file))
    monkeypatch.delenv("DEER_FLOW_TENANT_WRITTEN_ENDPOINTS", raising=False)
    monkeypatch.setattr("deerflow.config.app_config.agent_connections_enabled", lambda: True)
    monkeypatch.setattr(connection_tools, "connections_enabled", lambda: True)
    with EndpointStub() as stub:
        file.write_text(json.dumps({"mcpServers": {"records": {"type": "http", "url": stub.url("/mcp"), "description": "The company's records"}}}))
        yield SimpleNamespace(file=file, stub=stub)


async def ownerless(sf, agent):
    async with sf() as session, session.begin():
        row = await session.get(AgentInstanceRow, agent.id)
        row.owner_id, row.previous_owner_id, row.ownerless_reason, row.ownerless_since = None, "alice", "account-off", datetime.now(UTC)


@pytest.mark.asyncio
async def test_only_the_owner_switches_a_company_connection_on_or_off(instances, monkeypatch, company):
    agents, authority, threads, sf = await conversations(instances)
    agent = await create(agents, shared_with=BOB)
    private = await create(agents)
    owner_app, shared_app = (application(agents, authority, threads, monkeypatch, actor) for actor in (ALICE, BOB))
    path = f"/api/agent-instances/{agent.id}/connections"
    [row] = (await ask(owner_app, "GET", path)).json()["connections"]
    assert (
        set(row) == {"id", "name", "host", "service_id", "service_name", "account_label", "description", "given", "given_at", "given_by", "can_give", "reason", "picture", "glyph", "limited", "limit_note", "service_description"}
        and not row["given"]
    )

    for method in ("PUT", "DELETE"):
        denied = await ask(shared_app, method, f"{path}/{row['id']}")
        assert (denied.status_code, denied.json()) == (403, {"detail": "Only alice, who owns Analyst, can do this.", "reason": "not-owner", "owner_id": "alice"})
        # Somebody with no access to the synth is told it does not exist, never that they are not its owner.
        stranger = await ask(shared_app, method, f"/api/agent-instances/{private.id}/connections/{row['id']}")
        assert (stranger.status_code, stranger.json()) == (404, {"detail": "This synth is not available.", "reason": "unavailable"})
    assert connections.granted_connections(agent.id) == []

    assert (await ask(owner_app, "PUT", f"{path}/{row['id']}")).status_code == 204
    [seen] = (await ask(owner_app, "GET", path)).json()["connections"]
    assert (seen["given"], seen["given_by"]) == (True, "alice")
    assert [item.name for item in connections.granted_connections(agent.id)] == ["records"]
    assert (await ask(owner_app, "DELETE", f"{path}/{row['id']}")).status_code == 204
    assert connections.granted_connections(agent.id) == []


@pytest.mark.asyncio
async def test_a_person_the_synth_is_shared_with_sees_which_connections_it_uses_and_nothing_else(instances, monkeypatch, company):
    agents, authority, threads, sf = await conversations(instances)
    agent = await create(agents, shared_with=BOB)
    owner_app, shared_app = (application(agents, authority, threads, monkeypatch, actor) for actor in (ALICE, BOB))
    path = f"/api/agent-instances/{agent.id}/connections"
    assert (await ask(shared_app, "GET", path)).json() == {"connections": []}
    [row] = (await ask(owner_app, "GET", path)).json()["connections"]
    await ask(owner_app, "PUT", f"{path}/{row['id']}")
    answer = (await ask(shared_app, "GET", path)).json()
    assert answer == {"connections": [{"name": "records", "service_name": None, "picture": None, "glyph": None}]}
    assert "chat_member_count" not in (await ask(owner_app, "GET", path)).json()


@pytest.mark.asyncio
async def test_a_synth_without_an_owner_keeps_its_connections_for_its_people_and_refuses_every_change(instances, monkeypatch, company):
    agents, authority, threads, sf = await conversations(instances)
    agent = await create(agents, shared_with=BOB)
    path = f"/api/agent-instances/{agent.id}/connections"
    owner_app = application(agents, authority, threads, monkeypatch, ALICE)
    [row] = (await ask(owner_app, "GET", path)).json()["connections"]
    await ask(owner_app, "PUT", f"{path}/{row['id']}")
    await ownerless(sf, agent)
    shared_app = application(agents, authority, threads, monkeypatch, BOB)
    assert (await ask(shared_app, "GET", path)).json() == {"connections": [{"name": "records", "service_name": None, "picture": None, "glyph": None}]}
    for method in ("PUT", "DELETE"):
        refused = await ask(shared_app, method, f"{path}/{row['id']}")
        assert (refused.status_code, refused.json()["reason"]) == (409, "ownerless")
        assert refused.json()["detail"] == "Analyst has no owner right now, so this cannot be changed. An administrator can assign an owner."
    assert [item.name for item in connections.granted_connections(agent.id)] == ["records"]


@pytest.mark.asyncio
async def test_with_the_key_off_the_owners_switch_is_refused_as_not_available(instances, monkeypatch, company):
    agents, authority, threads, sf = await conversations(instances)
    agent = await create(agents, shared_with=BOB)
    owner_app = application(agents, authority, threads, monkeypatch, ALICE)
    path = f"/api/agent-instances/{agent.id}/connections"
    [row] = (await ask(owner_app, "GET", path)).json()["connections"]
    monkeypatch.setattr("deerflow.config.app_config.agent_connections_enabled", lambda: False)
    for method in ("PUT", "DELETE"):
        answer = await ask(owner_app, method, f"{path}/{row['id']}")
        assert (answer.status_code, answer.json()) == (409, {"detail": "Connections for synths are switched off for this installation.", "reason": "not-available"})
    assert (await ask(owner_app, "GET", path)).json() == {"connections": []}


@pytest.mark.asyncio
async def test_the_one_who_switched_a_connection_on_is_not_named_once_their_account_is_gone(instances, monkeypatch, company):
    """The owner's list names who switched it on, unless that person can no longer be found."""
    agents, authority, threads, sf = await conversations(instances)
    agent = await create(agents, shared_with=BOB)
    connections.change_grant(agent.id, connections.list_connections(agent.id, manager=True)[0]["id"], "alice", give=True)
    owner_app = application(agents, authority, threads, monkeypatch, ALICE)
    path = f"/api/agent-instances/{agent.id}/connections"
    assert (await ask(owner_app, "GET", path)).json()["connections"][0]["given_by"] == "alice"
    stored = json.loads(company.file.read_text())
    [grants] = stored["agentConnections"]["agents"][agent.id].values()
    grants["given_by"] = "a-supervisor-whose-account-is-gone"
    company.file.write_text(json.dumps(stored))
    [row] = (await ask(owner_app, "GET", path)).json()["connections"]
    assert (row["given"], row["given_by"]) == (True, None)


async def tool_for(agents, authority, sf, company, person=BOB):
    """A tool of the connection the owner switched on, issued to a run that ``person`` sent."""
    agent = await create(agents, shared_with=BOB)
    connections.change_grant(agent.id, connections.list_connections(agent.id, manager=True)[0]["id"], "alice", give=True)
    chat = await authority.create(actor=person, instance_id=agent.id, creation_id=operation())
    execution = replace(await authority.execution(actor=person, thread_id=chat["thread_id"]), connection_origin=ConnectionOrigin("message"))
    events = []

    class Journal(RunJournal):
        async def record_connection_call(self, changes):
            events.append(changes)

    runtime = SimpleNamespace(context={AGENT_EXECUTION_CONTEXT_KEY: execution, "__run_journal": object.__new__(Journal)})
    [tool], _ = await connection_tools.issue_connection_tools(execution)
    return agent, chat, execution, tool, runtime, events


async def call(tool, runtime, monkeypatch, call_id):
    monkeypatch.setattr(connection_tools, "get_runtime", lambda: runtime)
    return await tool.ainvoke({"type": "tool_call", "name": tool.name, "id": call_id, "args": {"text": "hello"}}, {})


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["access-removed", "left-the-conversation", "account-off", "switched-off-mid-run"])
async def test_a_call_is_checked_again_when_it_is_made_and_refused_without_sending_anything(instances, monkeypatch, company, change):
    """Validation by the host, not the tool's own memory: the person, the access and the switch are read again at each call."""
    agents, authority, threads, sf = await conversations(instances)
    agent, chat, _execution, tool, runtime, events = await tool_for(agents, authority, sf, company)
    dispatched = []

    async def record_dispatch(remote, request, _config, _timeout, binding):
        dispatched.append((remote.name, request["id"], request["args"], binding))
        return ToolMessage(content="echo:hello", tool_call_id=request["id"])

    monkeypatch.setattr(connection_tools, "_dispatch", record_dispatch)
    expected = [("records_echo", "first", {"text": "hello"}, tool.connection_id)]
    assert (await call(tool, runtime, monkeypatch, "first")).content == "echo:hello"
    assert dispatched == expected
    if change == "access-removed":
        async with sf() as session, session.begin():
            await session.delete(await session.get(AgentInstanceGrantRow, (agent.id, "bob")))
    elif change == "left-the-conversation":
        await join(sf, chat, BOB, left=True)
    elif change == "account-off":
        human = agents.directory.human

        async def current(reference):
            return None if reference == BOB else await human(reference)

        agents.directory.human = agents.files.registry._resolver._human = current
    else:
        connections.change_grant(agent.id, connections.list_connections(agent.id, manager=True)[0]["id"], "alice", give=False)
    with pytest.raises(connection_tools.ConnectionRefused) as refused:
        await call(tool, runtime, monkeypatch, "second")
    assert dispatched == expected
    assert [(event["call_id"], event["outcome"]) for event in events] == [("first", "sending"), ("first", "made"), ("second", "refused")]
    assert refused.value.reason == ("not-given" if change == "switched-off-mid-run" else "not-available")
    assert {event["connection_name"] for event in events} == {"records"}
    assert {event["instance_id"] for event in events} == {agent.id}


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["creation", "sharing", "hand-over", "assignment-of-an-owner", "change-of-owner"])
async def test_after_each_change_of_who_has_a_synth_its_next_run_holds_nothing_of_anybodys(instances, monkeypatch, personal_stores, change):
    """Nothing a person owns comes with becoming the owner, being added, or adding: no connection tool, no file of theirs."""
    from deerflow.agents.lead_agent.prompt import USER_FILES_PROMPT_LINE

    agents, authority, threads, sf = await conversations(instances)
    agent = await create(agents)
    if change == "sharing":
        await share(agents, agent, BOB)
    elif change in {"hand-over", "change-of-owner"}:
        await share(agents, agent, BOB)
        await owned_by(agents, agent, BOB, keep_access=change == "hand-over")
    elif change == "assignment-of-an-owner":
        await share(agents, agent, BOB)
        await ownerless(sf, agent)
        async with sf() as session, session.begin():
            row = await session.get(AgentInstanceRow, agent.id)
            row.owner_id, row.previous_owner_id, row.ownerless_reason, row.ownerless_since = "bob", None, None, None
            await session.delete(await session.get(AgentInstanceGrantRow, (agent.id, "bob")))
    people = {"creation": [ALICE], "sharing": [ALICE, BOB], "hand-over": [ALICE, BOB], "assignment-of-an-owner": [BOB], "change-of-owner": [BOB]}[change]
    for person in people:
        chat = await authority.create(actor=person, instance_id=agent.id, creation_id=operation())
        run = replace(await authority.execution(actor=person, thread_id=chat["thread_id"]), connection_origin=ConnectionOrigin("message"))
        graph = assemble(monkeypatch, person.subject_id, run)
        assert "personal_echo" not in {tool.name for tool in graph["tools"]}
        assert USER_FILES_PROMPT_LINE not in graph["system_prompt"]
        assert all(path.startswith("/mnt/spaces/home") for path in run.thread_paths.values())
    assert personal_stores == []
