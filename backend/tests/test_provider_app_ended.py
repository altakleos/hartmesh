"""What everybody is told while the provider's app is stopped or ended, at every place a connection is met.

A stopped app refuses new sign-ins and disturbs no working connection. An ended
one is used by nobody, though no connection is deleted. Nobody is asked to
reconnect unless that helps, and an app that opens again needs no new sign-in.
"""

import asyncio
import json
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import sqlalchemy as sa
from langchain_core.messages import HumanMessage
from support.provider_app import SETTINGS
from support.provider_app_company import BOTH_DATABASES, as_person, own_app
from support.provider_app_company import company as company
from support.provider_app_company import database as database
from support.sign_in_service_stub import refusal
from test_agent_execution_runtime import execution

from app.connections.accounts import read_connections
from app.connections.app_choice import use_app
from app.connections.personal_grants import _list
from app.connections.probes import check
from app.connections.store import ConnectionRefusal
from deerflow.agent_instances import connection_tools, connections
from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY, ConnectionOrigin
from deerflow.agents.lead_agent.agent import _reconnect_prompt
from deerflow.mcp import service_connections
from deerflow.mcp.service_tools import get_service_connection_tools
from deerflow.persistence.agent_instances.model import AgentDefinitionRevisionRow, AgentInstanceRow
from deerflow.persistence.service_connections.model import ConnectionClientRow, ConnectionServiceRow, ServiceConnectionRow, SynthConnectionGrantRow
from deerflow.persistence.spaces.model import SpaceRow
from deerflow.runtime.journal import RunJournal
from deerflow.spaces.contract import PrincipalRef

pytestmark = pytest.mark.asyncio
RECONNECT = "needs reconnecting"


def _state(here, person, scope="personal"):
    return here.view(person)[scope]["state"]


def _asked(here):
    """Every request that left the installation."""
    return here.signer.calls() + here.vendor.calls()


async def _refused(here, person, *, scope="personal"):
    with pytest.raises(ConnectionRefusal) as refused:
        await here.begin(person, scope=scope)
    return refused.value


def _chat(person):
    """What an ordinary chat and a custom agent of this person start with."""
    with as_person(person):
        tools, _ = get_service_connection_tools(person, set())
        return {tool.name for tool in tools}, _reconnect_prompt(person)


@BOTH_DATABASES
async def test_an_ended_app_keeps_every_connection_and_nothing_uses_one(company, database):
    here = company()
    await here.connect("ana")
    await here.connect("dora", scope="company")
    mine, companys = await here.tool("ana"), await here.tool()
    before = [here.row("ana"), here.row()]
    here.end_access("ana")

    here.says("ended")
    asked = _asked(here)
    for refused in (await here.call("ana"), await here.use(mine, "ana"), await here.call(), await here.use(companys)):
        assert (refused.reason, refused.tool_artifact) == ("app-unavailable", None)
        assert "Fern Mail isn't available right now" in refused.guidance and "Do not tell the person to reconnect it" in refused.guidance
        assert RECONNECT not in refused.guidance
    assert await check(here.service, here.slug, "personal", "ana") == {"state": "app-unavailable", "tool_count": None, "problem": None}
    assert (_state(here, "ana"), _state(here, "dora", "company")) == ("app-unavailable", "app-unavailable")
    assert here.view("ana")["personal"]["state_reason"] == "app-unavailable"
    assert here.view("ana")["company"] == {"state": "app-unavailable"}
    listed = await asyncio.to_thread(read_connections, here.service, "ana", False)
    assert {item["service_id"]: item.get("sign_in_state") for item in listed["services"]} == {"fern-mail": "ended", "fern-calendar": "ended", "moss-crm": "open"}

    tools, prompt = await asyncio.to_thread(_chat, "ana")
    assert tools == set() and RECONNECT not in prompt
    assert "- Fern Mail (the company's)\n- Fern Mail (the person's own)" in prompt and "ask an administrator" in prompt
    assert _asked(here) == asked, "Nothing is sent."
    refused = await _refused(here, "ana")
    assert (refused.reason, refused.status) == ("sign-in-stopped", 409)

    # Only an administrator can do something, and is marked at each service that is on.
    assert here.service.feature("ana", False)["attention"] == 0
    assert here.service.feature("dora", True)["attention_services"] == ["Fern Calendar", "Fern Mail"]

    here.says("open")
    assert (_state(here, "ana"), here.view("ana")["sign_in_state"]) == ("connected", "open")
    assert await here.use(mine, "ana") is None and await here.use(companys) is None
    assert [(row.id, row.connected_at, row.state) for row in (here.row("ana"), here.row())] == [(row.id, row.connected_at, "connected") for row in before]
    tools, prompt = await asyncio.to_thread(_chat, "ana")
    assert {name.partition("_")[0] for name in tools} == {"fern-mail", "my"}
    assert prompt == "" and here.service.feature("dora", True)["attention"] == 0


@BOTH_DATABASES
async def test_a_stopped_app_is_noticed_only_by_who_wants_to_sign_in(company, database):
    here = company()
    await here.connect("ana")
    tool = await here.tool("ana")
    here.says("stopped")
    here.end_access("ana")
    assert await here.use(tool, "ana") is None, "It is renewed as well."
    assert await here.call("ana") is None
    assert (await check(here.service, here.slug, "personal", "ana"))["problem"] is None
    assert _state(here, "ana") == "connected"
    tools, prompt = await asyncio.to_thread(_chat, "ana")
    assert tools and prompt == ""
    assert [here.service.feature(person, person == "dora")["attention"] for person in ("ana", "dora")] == [0, 0]

    assert (here.view("ben")["status"], here.view("ben")["sign_in_state"]) == ("on", "stopped")
    # A chat does not offer to connect what cannot be connected.
    assert {entry.id for entry in here.service.suggestible_entries("ben")} == {"moss-crm"}
    before = here.row("ana")
    for person in ("ben", "ana"):
        refused = await _refused(here, person)
        assert (refused.reason, str(refused)) == ("sign-in-stopped", "Signing in to Fern Mail isn't available right now. Ask an administrator.")
    refused = await _refused(here, "dora", scope="company")
    assert str(refused).startswith("Signing in to Fern Mail isn't available right now. Ask your provider, or use your own Fennel app")
    assert here.row("ana").version == before.version

    here.says("open")
    assert await here.connect("ben") == "connected"


async def test_the_administrator_reads_the_providers_name_and_nobody_else(company):
    here = company()
    here.service.store.provider_name = "Birch Hosting"
    for person in ("ana", "dora"):
        await here.connect(person)
    here.says("ended")
    assert "Ask Birch Hosting" in (await here.call("dora")).guidance
    assert "Ask Birch Hosting" in str(await _refused(here, "dora"))
    assert "ask Birch Hosting" in (await asyncio.to_thread(_chat, "dora"))[1]
    told = [(await here.call("ana")).guidance, str(await _refused(here, "ana")), (await asyncio.to_thread(_chat, "ana"))[1], json.dumps(here.view("ana"))]
    assert not any("Birch" in text for text in told)


@pytest.mark.parametrize("word", ["stopped", "ended"])
async def test_the_companys_own_app_is_of_no_concern_to_the_service(company, word):
    here = company()
    await here.connect("ana")
    with here.sessions.begin() as session:
        session.add(own_app(here.service.catalog.entry(here.slug)))
    assert await here.connect("ben") == "connected" and here.row("ben").client_origin == "own"
    here.says(word)
    # New sign-ins use the own app, so nobody reads that they are stopped and nobody is marked.
    assert "sign_in_state" not in here.view("dora") and here.view("dora")["setup"]["state"] == "ready"
    assert here.service.feature("dora", True)["attention"] == 0
    here.end_access("ben")
    assert await here.call("ben") is None
    assert _state(here, "ana") == ("needs-reconnect" if word == "ended" else "connected")
    asked = here.signer.calls()
    assert await here.connect("ana") == "reconnected"
    assert here.row("ana").client_origin == "own" and here.signer.calls() == asked


@pytest.mark.parametrize("lost", ["ended", "gone"])
async def test_signing_in_again_helps_where_the_company_has_its_own_app(company, synth, lost):
    """The connection was made with the provider's app; a new sign-in goes through the company's."""
    here = company()
    await here.connect("ana")
    await here.connect("dora", scope="company")
    here_synth = synth(here)
    tools, _ = await here_synth.issue()
    with here.sessions.begin() as session:
        session.add(own_app(here.service.catalog.entry(here.slug)))
    if lost == "ended":
        here.says("ended")
    else:
        here = company(shared=None)
    asked = _asked(here)
    refused = await here.call("ana")
    assert (refused.reason, refused.ask_admin) == ("needs-reconnect", False) and "Reconnect it in" in refused.guidance
    refused = await here.call()
    assert refused.reason == "needs-reconnect" and "An administrator can reconnect it" in refused.guidance
    assert (await check(here.service, here.slug, "personal", "ana")) == {"state": "needs-reconnect", "tool_count": None, "problem": None}
    assert (_state(here, "ana"), here.view("ana")["personal"]["state_reason"]) == ("needs-reconnect", "client-replaced")
    assert _state(here, "dora", "company") == "needs-reconnect"
    assert here.service.feature("ana", False)["attention_services"] == ["Fern Mail"]
    assert here.service.status()["by_state"]["needs_reconnect"] == 2
    prompt = (await asyncio.to_thread(_chat, "ana"))[1]
    assert "- Fern Mail (the company's)\n- Fern Mail (the person's own)" in prompt and RECONNECT in prompt and "isn't available" not in prompt
    if lost == "ended":
        for tool in tools:
            refused, _ = await here_synth.call(tool)
            assert refused.reason == "needs-reconnect" and RECONNECT in refused.guidance
        again, names = await here_synth.issue()
        assert again == [] and names == [("fern-mail", False), ("my_fern-mail", False)]
        assert all(RECONNECT in item["note"] for item in _inventory(names).values())
    assert _asked(here) == asked and here.row("ana").state == "connected", "Nothing is sent or stored."
    assert await here.connect("ana") == "reconnected" and await here.call("ana") is None


@pytest.mark.parametrize("broken", ["nothing", "the access", "the own app"])
@pytest.mark.parametrize("word", ["open", "stopped", "ended", "gone"])
@pytest.mark.parametrize("chosen", ["own", "provider"])
async def test_every_entry_follows_what_the_administrator_chose(company, chosen, word, broken):
    """The company has both apps. ana connected with the provider's and ben with the company's own."""
    here = company()
    await here.connect("ana")
    with here.sessions.begin() as session:
        session.add(own_app(here.service.catalog.entry(here.slug)))
    await here.connect("ben")
    await use_app(here.service, here.key, chosen, "dora")
    if word == "gone":
        authority, here = here.vendor.authority, company(shared=None)
        here.vendor.authority.__dict__.update(authority.__dict__)
    elif word != "open":
        here.says(word)
    if broken == "the access":
        here.change("ana", state="needs-reconnect", state_reason="renewal-refused")
        here.signer.answer["refresh_token"] = refusal(400, "invalid_grant")
    elif broken == "the own app":
        with here.sessions.begin() as session:
            session.get(ConnectionClientRow, here.key).refused_at = datetime.now(UTC)

    own_in_use = chosen == "own" or word == "gone"
    can_sign_in = broken != "the own app" if own_in_use else word == "open"
    if word in ("open", "stopped"):
        state = "needs-reconnect" if broken == "the access" else "connected"
    else:
        state = "needs-reconnect" if own_in_use else "app-unavailable"
    refused = await here.call("ana")
    assert (refused.reason if refused else "connected") == state
    if state == "needs-reconnect":
        assert refused.ask_admin is not can_sign_in and ("Reconnect it in" in refused.guidance) is can_sign_in
    assert _state(here, "ana") == state
    assert here.service.feature("ana", False)["attention"] == (state == "needs-reconnect" and can_sign_in)
    assert here.service.feature("dora", True)["attention"] == (2 if (own_in_use and broken == "the own app") or (not own_in_use and word == "ended") else 0)

    # Only the provider can help where nobody signs in with its app; the company can repair its own.
    waits = state != "connected" and not own_in_use and word != "open"
    needing, (waiting, *_) = service_connections.needing_reconnect("ana"), service_connections.connections_not_available("ana")
    assert needing == ([("Fern Mail", "personal", not can_sign_in)] if state == "needs-reconnect" and not waits else [])
    assert waiting == ([("Fern Mail", "personal", broken == "the access")] if waits else [])
    if state == "app-unavailable":
        assert ("works again without a new sign-in" in refused.guidance) is (broken != "the access")
        assert ("needs a new sign-in once Fern Mail is available again" in refused.guidance) is (broken == "the access")
    tools, prompt = await asyncio.to_thread(_chat, "ana")
    assert bool(tools) is (state == "connected") and (prompt == "") is (state == "connected")
    assert (await check(here.service, here.slug, "personal", "ana"))["state"] == state

    # The company's own connection goes on in every case, and its app is asked for a new one only if it is in use.
    assert _state(here, "ben") == "connected" and await here.call("ben") is None
    if can_sign_in:
        assert await here.connect("ana") == "reconnected" and here.row("ana").client_origin == ("own" if own_in_use else "provider")
        here.signer.answer.clear()
        assert await here.call("ana") is None
    else:
        assert (await _refused(here, "ana")).reason == ("setup-needed" if own_in_use else "sign-in-stopped")


@pytest.mark.parametrize("word", ["stopped", "ended"])
async def test_with_every_service_off_the_company_can_set_up_an_app_itself(company, word):
    here = company()
    with here.sessions.begin() as session:
        for service_id in ("fern-mail", "fern-calendar"):
            session.get(ConnectionServiceRow, service_id).enabled = False
    assert here.view("dora")["setup"]["state"] == "ready"
    here.says(word)
    assert here.view("dora")["setup"]["state"] == "needed" and "sign_in_state" not in here.view("dora")
    assert here.service.feature("dora", True)["attention"] == 0
    # One of the client's services is on: the provider's app is the one that will come back.
    shown = here.service.set_enabled("fern-calendar", True, "dora")
    assert (shown["status"], shown["setup"]["state"], shown["sign_in_state"]) == ("on", "ready", word)
    assert (here.view("dora")["setup"]["state"], here.view("dora")["sign_in_state"]) == ("ready", word)


async def test_a_refused_access_that_nobody_can_repair_now_marks_no_member(company):
    here = company()
    await here.connect("ana")
    here.end_access("ana")
    here.signer.answer["refresh_token"] = refusal(400, "invalid_grant")
    assert (await here.call("ana")).reason == "needs-reconnect"
    assert here.service.feature("ana", False)["attention"] == 1
    here.says("stopped")
    refused = await here.call("ana")
    assert (refused.reason, refused.ask_admin) == ("needs-reconnect", True)
    assert "signing in to Fern Mail isn't available right now. Ask an administrator" in refused.guidance and "Reconnect it in" not in refused.guidance
    assert here.service.feature("ana", False)["attention"] == 0
    here.says("ended")
    assert _state(here, "ana") == "app-unavailable" and service_connections.needing_reconnect("ana") == []
    here.says("open")
    assert _state(here, "ana") == "needs-reconnect" and here.service.feature("ana", False)["attention"] == 1


async def test_a_chat_sends_nobody_to_a_sign_in_that_is_refused(company):
    here = company()
    here.service.store.provider_name = "Birch Hosting"
    await here.connect("ana")
    await here.connect("dora", scope="company")
    tool = await here.tool()
    here.end_access("ana")
    here.end_access()
    here.signer.answer["refresh_token"] = refusal(400, "invalid_grant")
    assert [(await here.call(person)).reason for person in ("ana", None)] == ["needs-reconnect"] * 2
    open_prompt = (await asyncio.to_thread(_chat, "ana"))[1]
    assert RECONNECT in open_prompt and "- Fern Mail (the company's)\n- Fern Mail (the person's own)" in open_prompt

    here.says("stopped")
    for person, whom in (("ana", "an administrator"), ("dora", "Birch Hosting")):
        prompt = (await asyncio.to_thread(_chat, person))[1]
        assert RECONNECT not in prompt and "can reconnect it" not in prompt and f"can ask {whom}" in prompt
        assert "- Fern Mail (the company's; needs a new sign-in once it is available again)" in prompt
        refused = await here.use(tool, person)
        assert refused.reason == "needs-reconnect" and f"signing in to Fern Mail isn't available right now. Ask {whom}." in refused.guidance
    assert "- Fern Mail (the person's own; needs a new sign-in once it is available again)" in (await asyncio.to_thread(_chat, "ana"))[1]

    here.says("open")
    assert (await asyncio.to_thread(_chat, "ana"))[1] == open_prompt


@BOTH_DATABASES
@pytest.mark.parametrize("gone", ["app", "ID"])
async def test_an_app_the_pack_or_the_settings_no_longer_have_is_not_available_until_it_is_back(company, database, gone):
    here = company()
    await here.connect("ana")
    definition = {"app": {"shared": None}, "ID": {"settings": {name: value for name, value in SETTINGS.items() if not name.endswith("_ID")}}}[gone]
    without = company(**definition)
    asked = _asked(without)
    assert _state(without, "ana") == "app-unavailable"
    assert (await without.call("ana")).reason == "app-unavailable"
    assert (await check(without.service, without.slug, "personal", "ana"))["state"] == "app-unavailable"
    assert _asked(without) == asked and without.service.feature("ana", False)["attention"] == 0
    # An administrator, who has no connection, is marked where people have lost theirs.
    assert without.service.feature("dora", True)["attention_services"] == ["Fern Mail"]
    tools, prompt = await asyncio.to_thread(_chat, "ana")
    assert tools == set() and "- Fern Mail (the person's own)" in prompt
    # A sign-in needs an app of the company's own meanwhile.
    assert (await _refused(without, "ben")).reason == "setup-needed"

    back = company()
    back.vendor.authority.access.update(here.vendor.authority.access)
    assert _state(back, "ana") == "connected" and await back.call("ana") is None


async def test_the_operator_sees_which_connections_are_not_available(company):
    here = company()
    await here.connect("ana")
    await here.connect("dora", scope="company")
    assert "app_unavailable" not in here.service.status()["by_state"]
    here.says("ended")
    status = here.service.status()
    assert (status["by_state"]["app_unavailable"], status["by_state"]["needs_reconnect"], status["by_state"]["connected"]) == (2, 0, 0)
    assert {(item["service_id"], item["scope"], item["state_reason"], item["service_state"]) for item in status["attention"]} == {("fern-mail", "personal", "app-unavailable", "on"), ("fern-mail", "company", "app-unavailable", "on")}
    [mail] = [item for item in here.service.services()["services"] if item["service_id"] == "fern-mail"]
    assert mail["connections"] == {"company": 1, "personal": 1, "needs_reconnect": 0}


async def test_a_switched_off_service_and_one_that_is_gone_come_before_the_app(company):
    here = company()
    await here.connect("ana")
    tool = await here.tool("ana")
    here.says("ended")
    with here.sessions.begin() as session:
        session.get(ConnectionServiceRow, here.slug).enabled = False
    assert _state(here, "ana") == "switched-off"
    assert (await here.use(tool, "ana")).reason == "switched-off"
    assert (await here.call("ana")).reason == "switched-off"
    assert (await asyncio.to_thread(_chat, "ana"))[1] == ""


# A synth


@pytest.fixture
def synth(monkeypatch, tmp_path):
    """``synth(here, kind)`` is ana's synth, with the company's Fern Mail and her own switched on for it."""
    file = tmp_path / "extensions.json"
    file.write_text('{"mcpServers":{}}', encoding="utf-8")
    monkeypatch.setenv("DEER_FLOW_EXTENSIONS_CONFIG_PATH", str(file))
    monkeypatch.setattr(connection_tools, "connections_enabled", lambda: True)

    def store(here, bound):
        now = datetime.now(UTC)
        with here.sessions.begin() as session:
            for row in (SpaceRow, AgentDefinitionRevisionRow, AgentInstanceRow, SynthConnectionGrantRow):
                row.__table__.create(session.connection(), checkfirst=True)
            session.add(SpaceRow(id="a" * 32, backing_handle="c" * 32, name="Home", custody_kind="company", mode="native"))
            session.add(AgentDefinitionRevisionRow(revision="d" * 64, owner_id="ana", config={}, soul=""))
            session.flush()
            session.add(
                AgentInstanceRow(
                    id=bound.instance.id,
                    principal_id=bound.instance.principal.subject_id,
                    owner_id="ana",
                    creator_id="ana",
                    creation_id="request",
                    name="Research",
                    definition_revision="d" * 64,
                    creation_request={},
                    home_id="a" * 32,
                    generation=1,
                    status="active",
                    sharing="private",
                    owner_set_how="created",
                    created_at=now,
                    updated_at=now,
                )
            )
            session.flush()
            session.add(SynthConnectionGrantRow(agent_instance_id=bound.instance.id, connection_id=here.row("ana").id, user_id="ana", granted_at=now, choice="with"))

    def make(here, kind="message", *, stored=False):
        """``stored``: the synth and ana's switch are in the database already."""
        bound = replace(execution(), connection_origin=ConnectionOrigin(kind), requester=PrincipalRef("human", "ana"))
        monkeypatch.setattr(type(bound), "validate", AsyncMock())
        if not stored:
            store(here, bound)
        [listed] = connections.list_connections(bound.instance.id, manager=True)
        connections.change_grant(bound.instance.id, listed["id"], "ana", give=True)
        events = []

        class Journal(RunJournal):
            async def record_connection_call(self, changes):
                events.append(changes)

        monkeypatch.setattr(connection_tools, "_execution_context", lambda: {AGENT_EXECUTION_CONTEXT_KEY: bound, "__run_journal": object.__new__(Journal)})

        async def call(tool):
            events.clear()
            try:
                await tool.ainvoke({"id": "call", "name": tool.name, "args": {}, "type": "tool_call"})
            except connection_tools.ConnectionRefused as refused:
                return refused, events[-1]
            return None, events[-1]

        return SimpleNamespace(bound=bound, call=call, issue=lambda: connection_tools.issue_connection_tools(bound))

    return make


def _inventory(names):
    """The data about its connections that the model of a synth reads."""
    seen = connection_tools.ConnectionInventoryMiddleware(names).wrap_model_call(SimpleNamespace(messages=[HumanMessage("Hello")], override=lambda **changes: SimpleNamespace(**changes)), lambda request: request)
    return {item["name"]: item for item in json.loads(seen.messages[0].content.partition(": ")[2])}


@pytest.mark.parametrize("database", ["sqlite"], indirect=True)
async def test_a_synth_says_what_it_cannot_use_and_loses_nothing(company, database, synth):
    here = company()
    await here.connect("ana")
    await here.connect("dora", scope="company")
    here_synth = synth(here)
    tools, names = await here_synth.issue()
    assert names == [("fern-mail", True), ("my_fern-mail", True)]
    ordinary = _inventory(names)
    assert ordinary["fern-mail"] == {"name": "fern-mail", "status": "available"}
    mine, companys = (next(tool for tool in tools if bool(tool.owner_user_id) is personal) for personal in (True, False))

    here.says("ended")
    asked = _asked(here)
    # The tools it has already.
    for tool in (mine, companys):
        refused, event = await here_synth.call(tool)
        assert (refused.reason, refused.tool_artifact) == ("app-unavailable", None)
        assert "Fern Mail isn't available right now" in refused.guidance and RECONNECT not in refused.guidance
        assert (event["outcome"], event["reason"], event["service_name"]) == ("refused", "app-unavailable", "Fern Mail")
    connection_tools.verify_connection_inventory(here_synth.bound, [companys], [])

    # The next run: both are named, with the reason.
    again, names = await here_synth.issue()
    assert again == [] and names == [("fern-mail", False), ("my_fern-mail", False)] and names.personal_names == ["my_fern-mail"]
    told = _inventory(names)
    for name in ("fern-mail", "my_fern-mail"):
        assert told[name]["status"] == "not answering"
        assert "Fern Mail isn't available right now" in told[name]["note"] and RECONNECT not in told[name]["note"]
    assert "its note" in connection_tools.personal_connection_guidance(names, "Test", again)
    assert _asked(here) == asked

    # Its settings: the switches are there, and can be moved.
    [listed] = connections.list_connections(here_synth.bound.instance.id, manager=True)
    assert (listed["given"], listed["can_give"], listed["reason"]) == (True, True, "app-unavailable")
    connections.change_grant(here_synth.bound.instance.id, listed["id"], "ana", give=False)
    assert (await here_synth.issue())[1] == [("my_fern-mail", False)], "Only what is switched on is named."
    connections.change_grant(here_synth.bound.instance.id, listed["id"], "ana", give=True)
    with here.sessions() as session:
        [grant] = _list(session, here.service, "ana", SimpleNamespace(id=here_synth.bound.instance.id, sharing="private"))
    assert (grant["state"], grant["granted"]) == ("app-unavailable", True)

    here.says("open")
    for tool in (mine, companys):
        assert (await here_synth.call(tool))[0] is None
    assert (await here_synth.issue())[1] == [("fern-mail", True), ("my_fern-mail", True)]


@pytest.mark.parametrize("word", ["stopped", "ended", "nothing"])
async def test_a_synth_that_works_alone_keeps_the_reason_with_its_run(company, synth, word):
    here = company()
    await here.connect("ana")
    await here.connect("dora", scope="company")
    alone = synth(here, "assignment")
    [tool], _ = await alone.issue()
    here.end_access()
    if word == "nothing":
        here.signer.lost = {"refresh_token"}
    else:
        here.says(word)
    refused, event = await alone.call(tool)
    expected = {"stopped": None, "ended": "app-unavailable", "nothing": "sign-in-unreachable"}[word]
    assert (refused and refused.reason, event["reason"], event["outcome"]) == (expected, expected, "refused" if expected else "made")
    assert here.row().state == "connected"


async def test_nothing_is_stored_about_a_word_at_any_connection(company):
    """All of it is worked out when it is read, so that an open app needs no repair."""
    here = company()
    await here.connect("ana")

    def stored():
        with here.sessions() as session:
            return [{name: value for name, value in row.items() if name != "last_ok_at"} for row in session.execute(sa.select(ServiceConnectionRow.__table__)).mappings()]

    before = stored()
    for word in ("stopped", "ended"):
        here.says(word)
        await here.call("ana")
        for person in ("ana", "dora"):
            here.view(person)
        await check(here.service, here.slug, "personal", "ana")
    assert stored() == before
