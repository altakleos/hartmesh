"""What everybody may do with the company's connection, and what a synth's owner leaves of it: the stricter one holds.

The service, its tools and the people are invented. Whether a call went out is
read from what the test server received, never from what anybody was told.
"""

import ast
import asyncio
import json
import logging
import os
import time
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from support.service_endpoint_stub import Grant
from test_service_connection_runtime import installation as installation
from test_synth_personal_connection_runtime import conversation as conversation
from test_synth_service_choice import ACTIONS, BOTH, CRITICAL, ORDINARY, UNSORTED, call, choose, offer, sent
from test_synth_service_choice import garden as garden

from deerflow.agent_instances import connection_tools, connections
from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY, ConnectionOrigin
from deerflow.mcp import service_connections, service_credentials
from deerflow.mcp.service_connections import stored_definitions
from deerflow.mcp.service_tools import get_service_connection_tools
from deerflow.persistence.service_connections.model import ServiceConnectionRow
from deerflow.persistence.service_connections.sql import ServiceConnectionRepository
from deerflow.runtime.user_context import reset_current_user, set_current_user
from deerflow.spaces.contract import PrincipalRef

BACKEND = Path(__file__).resolve().parents[1]
EVERYTHING = {CRITICAL, ORDINARY, UNSORTED}
FROM_BEFORE = object()  # An entry of the file that names no choice.
OTHER = "e" * 32


def allow(c, choice):
    """What the administrator saves for the company."""
    with c.env.store.transaction(write=True) as db:
        db.get(ServiceConnectionRow, c.env.id).choice = choice


def file_of():
    return Path(os.environ["DEER_FLOW_EXTENSIONS_CONFIG_PATH"])


def lend(c, choice=FROM_BEFORE, *, synth=None, **more):
    """What the synth's owner saves. It is in the file with the connections by address."""
    raw = json.loads(file_of().read_text())
    entry = {"given_by": "ana", "given_at": "2026-12-01T09:00:00+00:00", **({} if choice is FROM_BEFORE else {"choice": choice}), **more}
    raw.setdefault("agentConnections", {}).setdefault("agents", {}).setdefault(synth or c.bound.instance.id, {})[connections.catalogue_binding(c.env.id)] = entry
    file_of().write_text(json.dumps(raw))


def take_back(c):
    raw = json.loads(file_of().read_text())
    raw["agentConnections"]["agents"][c.bound.instance.id].clear()
    file_of().write_text(json.dumps(raw))


async def issued(c, bound=None):
    """The company's tools a run of the synth is given."""
    tools, inventory = await connection_tools.issue_connection_tools(bound or c.bound)
    return {tool.remote_name: tool for tool in tools if tool.owner_user_id is None}, inventory


@pytest.fixture
def office(garden):
    """The company's connection, switched on for the synth. Ana and Ben have connected their own, too."""
    entry = garden.env.store.catalog.entry("sample-mail")
    garden.env.store.catalog._valid["sample-mail"] = garden.env.store.catalog._offered["sample-mail"] = entry.model_copy(update={"tools": entry.tools.model_copy(update={"company": None})})
    allow(garden, "with")
    lend(garden)
    return garden


# --- The stricter of the two ------------------------------------------------------


@pytest.mark.asyncio
@BOTH
@pytest.mark.parametrize("company", ["with", "without", None, "Without"])
@pytest.mark.parametrize("synth", [FROM_BEFORE, "with", "without", None, "wihtout", 3], ids=str)
async def test_what_a_synth_is_given_is_the_stricter_of_the_two(office, company, synth):
    allow(office, company)
    lend(office, synth)
    readable = company in ("with", "without") and synth in (FROM_BEFORE, "with", "without")
    all_of_it = company == "with" and synth in (FROM_BEFORE, "with")
    tools, inventory = await issued(office)
    assert set(tools) == (EVERYTHING if all_of_it else {ORDINARY} if readable else set())
    assert ("sample-mail", readable) in inventory


@pytest.mark.asyncio
@BOTH
@pytest.mark.parametrize("who", ["the company", "the owner"])
async def test_a_call_past_the_listing_reaches_nobody_and_giving_more_again_opens_it(office, who):
    save = allow if who == "the company" else lend
    tools, _ = await issued(office)
    save(office, "without")
    for name in (CRITICAL, UNSORTED):
        with pytest.raises(connection_tools.ConnectionRefused) as refused:
            await call(tools[name])
        assert refused.value.reason == "held-back"
        assert (office.events[-1]["scope"], office.events[-1]["outcome"], office.events[-1]["reason"]) == ("company", "refused", "held-back")
    assert sent(office) == []
    await call(tools[ORDINARY])
    save(office, "with")
    await call(tools[CRITICAL])
    assert len(sent(office)) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("who", ["the company", "the owner"])
async def test_a_choice_nobody_can_read_lets_no_call_through(office, who):
    tools, _ = await issued(office)
    (allow if who == "the company" else lend)(office, "Without")
    for tool in tools.values():
        with pytest.raises(connection_tools.ConnectionRefused) as refused:
            await call(tool)
        assert refused.value.reason == "choice-unreadable" and refused.value.tool_artifact is None
    assert sent(office) == []


@pytest.mark.asyncio
@BOTH
@pytest.mark.parametrize("who", ["the company", "the owner"])
async def test_a_choice_saved_while_the_sign_in_is_renewed_counts(office, who):
    c = office
    tools, _ = await issued(c)
    with c.env.store.transaction(write=True) as db:
        db.get(ServiceConnectionRow, c.env.id).access_expires_at = time.time()
    c.env.stub.authority.refresh["refresh-seed"] = Grant(c.env.stub.client_id, c.env.entry.resource)
    c.env.stub.renewal_delay = 0.3
    before = len(c.env.stub.bodies("/token"))
    called = asyncio.create_task(call(tools[CRITICAL]))
    async with asyncio.timeout(8):
        while len(c.env.stub.bodies("/token")) == before:
            await asyncio.sleep(0.01)
    (allow if who == "the company" else lend)(c, "without")
    with pytest.raises(connection_tools.ConnectionRefused) as refused:
        await called
    assert refused.value.reason == "held-back" and sent(c) == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("saves", "reason"),
    [
        (((allow, "without"),), "held-back"),
        (((lend, "without"),), "held-back"),
        (((allow, "without"), (lend, "with")), "held-back"),
        (((lend, "with"), (allow, "without")), "held-back"),
        (((lend, "without"), (allow, "with")), "held-back"),
        (((lend, "wihtout"),), "choice-unreadable"),
        (((take_back, None),), "not-given"),
    ],
)
async def test_what_is_saved_before_the_last_check_counts_whatever_the_order(office, monkeypatch, saves, reason):
    """The check before the sending is the last one: the choices are read there again, not taken from the list of tools."""
    tools, _ = await issued(office)
    read, reads = service_credentials._read, []

    def held(definition, tool, user_id, **options):
        if tool is not None:
            reads.append(tool)
            for save, choice in saves:
                save(office, *(() if choice is None else (choice,)))
        return read(definition, tool, user_id, **options)

    monkeypatch.setattr(service_credentials, "_read", held)
    with pytest.raises(connection_tools.ConnectionRefused) as refused:
        await call(tools[CRITICAL])
    assert reads == [CRITICAL] and refused.value.reason == reason and sent(office) == []


@pytest.mark.asyncio
async def test_a_call_whose_synth_is_not_known_still_has_the_limit_it_was_listed_with(office, monkeypatch):
    """Should the synth ever get lost on the way, its owner's choice does not."""
    tools, _ = await issued(office)
    lend(office, "without")
    (definition,) = [item.server for item in connections.granted_connections(office.bound.instance.id)]
    with pytest.raises(service_connections.ServiceConnectionUnavailable) as refused:
        service_credentials._read(definition, CRITICAL, "ana")
    assert refused.value.reason == "held-back"
    assert service_credentials._read(definition, ORDINARY, "ana")


@pytest.mark.asyncio
async def test_two_synths_have_their_own_limit_also_right_after_a_listing(office):
    second = replace(office.bound, instance=replace(office.bound.instance, id=OTHER, principal=PrincipalRef("nonhuman", "agent:" + OTHER)))
    lend(office, "without")
    lend(office, "with", synth=OTHER)
    for bounds in ((office.bound, second), (second, office.bound)):
        for bound in bounds:
            office.context[AGENT_EXECUTION_CONTEXT_KEY] = bound
            assert set((await issued(office, bound))[0]) == ({ORDINARY} if bound is office.bound else EVERYTHING)
        service_connections._cache.clear()


@pytest.mark.asyncio
async def test_synths_with_the_same_limit_share_one_list_of_tools(office):
    """The list is kept by its limit, not by the synth: a company with many synths does not ask the service for each."""
    second = replace(office.bound, instance=replace(office.bound.instance, id=OTHER, principal=PrincipalRef("nonhuman", "agent:" + OTHER)))
    allow(office, "without")
    lend(office, "without")
    lend(office, "with", synth=OTHER)
    await issued(office)
    kept = dict(service_connections._cache)
    tools, inventory = await issued(office, second)
    assert set(tools) == {ORDINARY} and ("sample-mail", True) in inventory
    assert service_connections._cache.keys() == kept.keys()


# --- Every way to call ---------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("who", ["the company", "the owner"])
@pytest.mark.parametrize("origin", ["message", "assignment", "package", "batch_followup"])
async def test_a_synth_is_held_back_however_its_run_began(office, who, origin):
    kind = ConnectionOrigin(origin, "notes" if origin == "package" else None)
    bound = replace(office.bound, connection_origin=kind, work=SimpleNamespace() if origin == "assignment" else None)
    office.context[AGENT_EXECUTION_CONTEXT_KEY] = bound
    tools, _ = await issued(office, bound)
    assert set(tools) == EVERYTHING
    (allow if who == "the company" else lend)(office, "without")
    with pytest.raises(connection_tools.ConnectionRefused) as refused:
        await call(tools[CRITICAL])
    assert refused.value.reason == "held-back" and office.events[-1]["origin"] == origin and sent(office) == []
    assert set((await issued(office, bound))[0]) == {ORDINARY}


@pytest.mark.asyncio
async def test_a_name_the_synth_was_not_given_is_one_refused_step(office):
    allow(office, "without")
    _, inventory = await issued(office)
    for name in (CRITICAL, UNSORTED, "arrived_a_minute_ago"):
        tool = inventory.unissued("sample-mail_" + name)
        with pytest.raises(connection_tools.ConnectionRefused) as refused:
            await tool.ainvoke({"id": name, "name": tool.name, "args": {}, "type": "tool_call"})
        assert refused.value.reason == "held-back"
    assert sent(office) == []
    allow(office, "with")
    assert (await issued(office))[1].unissued("sample-mail_" + CRITICAL) is None


@pytest.fixture
def as_ana():
    token = set_current_user(SimpleNamespace(id="ana"))
    yield
    reset_current_user(token)


@pytest.mark.asyncio
@BOTH
async def test_without_a_synth_everybody_has_the_companys_choice_and_their_own_account_stays_whole(office, as_ana):
    """Chats, agents a person made, their helpers, chat apps and large jobs read their tools here."""

    async def given():
        tools, _ = await asyncio.to_thread(get_service_connection_tools, "ana", set())
        return {tool.name: tool for tool in tools}

    before = await given()
    assert {name for name in before if name.startswith("sample-mail_")} == {"sample-mail_" + name for name in EVERYTHING}
    allow(office, "without")
    choose(office, "without")
    lend(office, "without")
    for name in (CRITICAL, UNSORTED):
        with pytest.raises(service_connections.ServiceConnectionUnavailable) as refused:
            await before["sample-mail_" + name].ainvoke({})
        assert refused.value.reason == "held-back"
    assert sent(office) == []
    assert set(await given()) == {"sample-mail_" + ORDINARY, *("my_sample-mail_" + name for name in EVERYTHING)}
    # What a synth's owner keeps from the synth is not kept from the chats.
    allow(office, "with")
    assert set(await given()) == before.keys()


def test_every_list_of_stored_connections_comes_from_where_the_choice_is_read():
    """Whoever builds a definition or reads the stored ones. A new place is entered here once it is known to pass the choice on."""
    found = {}
    for package in ("app", "packages/harness/deerflow"):
        for path in sorted((BACKEND / package).rglob("*.py")):
            source = path.read_text(encoding="utf-8")
            if "stored_definitions" not in source and "StoredConnectionDefinition" not in source:
                continue
            for function in ast.walk(ast.parse(source)):
                if isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
                    for node in ast.walk(function):
                        name = isinstance(node, ast.Call) and getattr(node.func, "attr", getattr(node.func, "id", None))
                        if name in ("stored_definitions", "StoredConnectionDefinition"):
                            found.setdefault(name, set()).add(f"{path.name}:{function.name}")
    assert found == {
        # Chats and all they start; and the synths, whose owner's choice comes with it.
        "stored_definitions": {"service_tools.py:get_service_connection_tools", "connections.py:_stored_company_definitions"},
        # The reader of the row; and the check of a key that is not saved yet, which only lists.
        "StoredConnectionDefinition": {"service_connections.py:_build", "service_connections.py:probe_service_key"},
    }


# --- A choice that does not fit any more ------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("who", ["the company", "the owner"])
async def test_a_saved_without_gives_nothing_while_the_service_sorts_no_tools(office, caplog, as_ana, who):
    (allow if who == "the company" else lend)(office, "without")
    tools, _ = await issued(office)
    offer(office.env.store.catalog, actions=None)
    with caplog.at_level(logging.WARNING):
        with pytest.raises(connection_tools.ConnectionRefused) as refused:
            await call(tools[ORDINARY])
        assert refused.value.reason == "choice-without-lists" and refused.value.tool_artifact is None
        for _ in range(2):
            given, inventory = await issued(office)
            assert given == {} and ("sample-mail", False) in inventory
    note = inventory.notes["sample-mail"]
    assert "isn't available right now" in note and "Do not tell the person to reconnect it" in note
    told = [record.getMessage() for record in caplog.records if "choice-without-lists" in record.getMessage()]
    assert len(told) == 1 and "sample-mail" in told[0] and office.bound.instance.id not in told[0]
    assert sent(office) == []

    # A chat is told nothing about signing in again, and has the tools unless the company's choice is the broken one.
    names = {tool.name for tool in get_service_connection_tools("ana", set())[0]}
    assert ("sample-mail_" + CRITICAL in names) == (who == "the owner")
    assert service_connections.needing_reconnect("ana") == []
    kept = service_connections.connections_not_available("ana")[0]
    assert kept == ([("Sample Mail", "company", False)] if who == "the company" else [])

    offer(office.env.store.catalog)
    assert set((await issued(office))[0]) == {ORDINARY}


@pytest.mark.asyncio
async def test_the_check_of_a_connection_reads_the_whole_list_and_does_not_repair_a_choice(office):
    allow(office, "without")
    assert (await service_connections.probe_connection(office.env.id))["tool_count"] == 3
    allow(office, "Without")
    with pytest.raises(service_connections.ServiceConnectionUnavailable) as refused:
        await service_connections.probe_connection(office.env.id)
    assert refused.value.reason == "no-longer-offered"
    with office.env.store.transaction() as db:
        row = db.get(ServiceConnectionRow, office.env.id)
        assert (row.choice, row.state) == ("Without", "connected")


# --- The entry in the file --------------------------------------------------------------


@pytest.mark.asyncio
async def test_an_entry_with_any_other_field_is_not_given_as_before(office):
    lend(office, "with", since="yesterday")
    assert (await issued(office))[0] == {}
    assert connections.granted_connections(office.bound.instance.id) == []
    assert connections.catalogue_recipients(json.loads(file_of().read_text()), office.env.id) == set()


def test_a_connection_by_address_has_no_choice(tmp_path, monkeypatch):
    file = tmp_path / "extensions.json"
    monkeypatch.setenv("DEER_FLOW_EXTENSIONS_CONFIG_PATH", str(file))
    file.write_text(json.dumps({"mcpServers": {"records": {"type": "http", "url": "https://records.example.com"}}}))
    [row] = connections.list_connections("employee", manager=True)
    connections.change_grant("employee", row["id"], "ana", give=True)
    raw = json.loads(file.read_text())
    [entry] = raw["agentConnections"]["agents"]["employee"].values()
    assert entry.keys() == {"given_by", "given_at"}
    entry["choice"] = "with"
    file.write_text(json.dumps(raw))
    assert connections.granted_connections("employee") == []


# --- Saving the connection ----------------------------------------------------------------


def _saved(c, *, first_choice, service_id="sample-mail", scope="company"):
    with c.env.store.transaction(write=True) as db:
        row_id, _ = ServiceConnectionRepository(db).save_connection(
            service_id=service_id,
            scope=scope,
            owner_user_id=None if scope == "company" else "ana",
            method="key",
            client_id=None,
            connected_by="ana",
            connected_at=datetime.now(UTC),
            account_label=None,
            scopes_granted=[],
            access_expires_at=None,
            first_choice=first_choice,
            wrap_for_id=lambda _: ("sealed", None),
        )
        db.flush()
        return db.get(ServiceConnectionRow, row_id).choice


@BOTH
def test_connecting_again_keeps_the_choice_and_only_a_new_connection_gets_the_first(office):
    allow(office, "without")
    assert _saved(office, first_choice="with") == "without"
    allow(office, None)
    assert _saved(office, first_choice="with") is None
    assert _saved(office, first_choice="without", service_id="sample-crm") == "without"
    assert _saved(office, first_choice=None, scope="personal", service_id="sample-crm") is None
    with pytest.raises(ValueError):
        _saved(office, first_choice=None, service_id="sample-board")


@pytest.mark.parametrize(("actions", "first"), [(ACTIONS, "without"), (None, "with")], ids=["sorted", "unsorted"])
def test_a_first_choice_follows_whether_the_tools_are_sorted(office, actions, first):
    offer(office.env.store.catalog, actions=actions)
    assert service_connections.first_choice(office.env.store.catalog.entry("sample-mail")) == first


def test_the_companys_definition_is_as_before_while_everything_is_allowed(office):
    offer(office.env.store.catalog, actions=None)
    with_choice = stored_definitions()["sample-mail"].model_dump()
    assert "offered_tools" not in with_choice["service_connection"] and with_choice["enabled"]
