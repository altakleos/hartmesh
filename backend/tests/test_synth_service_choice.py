"""What a synth may do with a person's own account: everything, or only what the provider sorted as ordinary.

The service, its tools and the people here are invented. Whether a call went out
is read from what the test server received, never from what the synth was told.
"""

import ast
import asyncio
import logging
import time
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import select, update
from support.service_endpoint_stub import Grant
from test_compose_user_assignment import account_storage as account_storage
from test_compose_user_assignment import seated_accounts as seated_accounts
from test_service_connection_runtime import installation as installation
from test_synth_account_commands import world as world
from test_synth_personal_connection_routes import browser, personal
from test_synth_personal_connection_routes import installation as service_of
from test_synth_personal_connection_runtime import conversation as conversation

from app.connections.personal_grants import change_personal_grant
from app.connections.store import ConnectionRefusal
from app.gateway.auth.account_acts import OPERATOR
from deerflow.agent_instances import connection_tools
from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY
from deerflow.config import app_config, synth_start
from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER
from deerflow.mcp import service_connections, service_credentials
from deerflow.mcp.service_catalog import GENERAL_CHOICES, ServiceActions
from deerflow.mcp.service_connections import _build, stored_definitions
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.service_connections.model import ConnectionServiceRow, ServiceConnectionRow, SynthConnectionGrantRow
from deerflow.persistence.spaces.model import SpaceRow
from deerflow.persistence.user.access import HeldConnectionGrantRow
from deerflow.spaces.contract import PrincipalRef

BACKEND = Path(__file__).resolve().parents[1]
CRITICAL, ORDINARY, UNSORTED = "water_beds", "count_leaves", "ring_gong"
ACTIONS = ServiceActions(critical=(CRITICAL,), ordinary=(ORDINARY,), sorted="2026-12-02")
BOTH = pytest.mark.parametrize("installation", ["sqlite", "postgres"], indirect=True)


def offer(catalog, *, actions=ACTIONS, limit=None):
    """The service as the pack describes it now; ``limit`` is what ``tools`` allows in a shared synth."""
    entry = catalog.entry("sample-mail")
    tools = entry.tools.model_copy(update={"personal": None, "shared_synth": limit})
    display = entry.display.model_copy(update={"choices": GENERAL_CHOICES if actions else None})
    catalog._valid["sample-mail"] = catalog._offered["sample-mail"] = entry.model_copy(update={"actions": actions, "tools": tools, "display": display})


@pytest.fixture
def garden(conversation):
    conversation.env.stub.tools = (CRITICAL, ORDINARY, UNSORTED)
    offer(conversation.env.store.catalog)
    return conversation


def choose(c, choice, user="ana"):
    with c.env.store.transaction(write=True) as db:
        db.execute(update(SynthConnectionGrantRow).where(SynthConnectionGrantRow.user_id == user).values(choice=choice))


async def issued(c, bound=None):
    tools, inventory = await connection_tools.issue_connection_tools(bound or c.bound)
    return {tool.remote_name: tool for tool in tools}, inventory


async def call(tool):
    return await tool.ainvoke({"id": tool.remote_name, "name": tool.name, "args": {}, "type": "tool_call"})


def sent(c):
    return [body for body in c.env.stub.bodies("/mcp") if b'"tools/call"' in body]


# --- What the model is given ---------------------------------------------------


@pytest.mark.asyncio
@BOTH
@pytest.mark.parametrize("conversation", ["shared", "private"], indirect=True)
@pytest.mark.parametrize(
    ("choice", "limit", "given"),
    [
        ("with", None, {CRITICAL, ORDINARY, UNSORTED}),
        ("without", None, {ORDINARY}),
        ("without", (CRITICAL, UNSORTED), set()),
        (None, None, None),
        ("", None, None),
        ("Without", None, None),
    ],
)
async def test_the_model_is_given_exactly_what_the_choice_leaves(garden, request, choice, limit, given):
    shared = request.node.callspec.params["conversation"] == "shared"
    if limit and not shared:
        limit, given = None, {ORDINARY}
    offer(garden.env.store.catalog, limit=limit)
    choose(garden, choice)
    tools, inventory = await issued(garden)
    assert set(tools) == (given or set())
    assert inventory == [("my_sample-mail", given is not None)]


@pytest.mark.asyncio
async def test_each_person_and_each_synth_has_its_own_also_right_after_a_listing(garden):
    c, other = garden, "e" * 32
    with c.env.store.transaction(write=True) as db:
        first = db.get(AgentInstanceRow, c.bound.instance.id)
        values = {column.key: getattr(first, column.key) for column in AgentInstanceRow.__table__.columns}
        db.add(AgentInstanceRow(**{**values, "id": other, "principal_id": "agent:" + other, "creation_id": "another", "home_id": "f" * 32}))
        db.add(SpaceRow(id="f" * 32, backing_handle="9" * 32, name="Home", custody_kind="company", mode="native"))
        db.flush()
        db.add(SynthConnectionGrantRow(agent_instance_id=other, connection_id=c.ids["ana"], user_id="ana", granted_at=datetime.now(UTC), choice="with"))
        db.get(SynthConnectionGrantRow, (first.id, c.ids["ana"])).choice = "without"
    second = replace(c.bound, instance=replace(c.bound.instance, id=other, principal=PrincipalRef("nonhuman", "agent:" + other)))
    ben = replace(c.bound, requester=PrincipalRef("human", "ben"))
    for bounds in ((c.bound, second, ben), (ben, second, c.bound)):
        for bound in bounds:
            c.context[AGENT_EXECUTION_CONTEXT_KEY] = bound
            assert set((await issued(c, bound))[0]) == ({ORDINARY} if bound is c.bound else {CRITICAL, ORDINARY, UNSORTED})
        service_connections._cache.clear()


# --- A call the model makes anyway ------------------------------------------------


@pytest.mark.asyncio
@BOTH
async def test_a_call_past_the_listing_reaches_nobody(garden):
    tools, _ = await issued(garden)
    choose(garden, "without")
    for name in (CRITICAL, UNSORTED):
        with pytest.raises(connection_tools.ConnectionRefused) as refused:
            await call(tools[name])
        assert refused.value.reason == "held-back" and "reconnect" not in refused.value.guidance
        assert (garden.events[-1]["outcome"], garden.events[-1]["reason"]) == ("refused", "held-back")
    assert sent(garden) == []
    await call(tools[ORDINARY])
    assert len(sent(garden)) == 1
    choose(garden, "with")
    await call(tools[CRITICAL])
    assert len(sent(garden)) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("choice", [None, "Without"])
async def test_a_choice_nobody_can_read_lets_no_call_through(garden, choice):
    tools, _ = await issued(garden)
    choose(garden, choice)
    for tool in tools.values():
        with pytest.raises(connection_tools.ConnectionRefused) as refused:
            await call(tool)
        assert refused.value.reason == "choice-unreadable"
    assert sent(garden) == []


@pytest.mark.asyncio
async def test_a_tool_the_provider_does_not_offer_here_is_not_called_held_back(garden):
    tools, _ = await issued(garden)
    choose(garden, "without")
    offer(garden.env.store.catalog, limit=(ORDINARY, UNSORTED))
    reasons = []
    for name in (CRITICAL, UNSORTED):
        with pytest.raises(connection_tools.ConnectionRefused) as refused:
            await call(tools[name])
        reasons.append(refused.value.reason)
    assert reasons == ["tool-not-offered", "held-back"] and sent(garden) == []


@pytest.mark.asyncio
@BOTH
async def test_a_choice_saved_while_the_sign_in_is_renewed_counts(garden):
    c = garden
    tools, _ = await issued(c)
    with c.env.store.transaction(write=True) as db:
        row = db.get(ServiceConnectionRow, c.ids["ana"])
        row.refresh_token_enc = c.env.store.cipher.wrap(f"service-connection:{row.id}:refresh", "ana-refresh")
        row.access_expires_at = time.time()
    c.env.stub.authority.refresh["ana-refresh"] = Grant(c.env.stub.client_id, c.env.entry.resource)
    c.env.stub.renewal_delay = 0.3
    called = asyncio.create_task(call(tools[CRITICAL]))
    async with asyncio.timeout(8):
        while not c.env.stub.bodies("/token"):
            await asyncio.sleep(0.01)
    choose(c, "without")
    with pytest.raises(connection_tools.ConnectionRefused) as refused:
        await called
    assert refused.value.reason == "held-back" and sent(c) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("place", ["before the credentials are read", "after them"])
async def test_a_choice_saved_between_the_check_and_the_sending_counts(garden, monkeypatch, place):
    c = garden
    tools, _ = await issued(c)
    read, reads = service_credentials._read, []

    def held(definition, tool, user_id, **options):
        if tool is None:
            return read(definition, tool, user_id, **options)
        reads.append(tool)
        if place == "after them":
            access = read(definition, tool, user_id, **options)
            choose(c, "without")
            return access
        choose(c, "without")
        return read(definition, tool, user_id, **options)

    monkeypatch.setattr(service_credentials, "_read", held)
    with pytest.raises(connection_tools.ConnectionRefused) as refused:
        await call(tools[CRITICAL])
    assert reads == [CRITICAL] and sent(c) == []
    assert refused.value.reason == ("changed" if place == "after them" else "held-back")


# --- A choice that does not fit any more --------------------------------------------


@pytest.mark.asyncio
async def test_a_saved_without_gives_nothing_once_the_service_sorts_no_tools(garden, caplog):
    c = garden
    choose(c, "without")
    tools, _ = await issued(c)
    offer(c.env.store.catalog, actions=None)
    with caplog.at_level(logging.WARNING):
        with pytest.raises(connection_tools.ConnectionRefused) as refused:
            await call(tools[ORDINARY])
        assert refused.value.reason == "choice-without-lists" and refused.value.tool_artifact is None
        for _ in range(2):
            given, inventory = await issued(c)
            assert given == {} and inventory == [("my_sample-mail", False)]
    # The synth is told why, and nobody is sent to connect again.
    note = inventory.notes["my_sample-mail"]
    assert "isn't available right now" in note and "Do not tell the person to reconnect it" in note
    told = [record.getMessage() for record in caplog.records if "choice-without-lists" in record.getMessage()]
    assert len(told) == 1 and "sample-mail" in told[0] and "ana" not in told[0] and c.bound.instance.id not in told[0]
    assert sent(c) == []

    offer(c.env.store.catalog)
    assert set((await issued(c))[0]) == {ORDINARY}


@pytest.mark.asyncio
async def test_a_broken_choice_is_named_before_a_sign_in_that_would_not_help(garden):
    c = garden
    choose(c, "without")
    offer(c.env.store.catalog, actions=None)
    with c.env.store.transaction(write=True) as db:
        row = db.get(ServiceConnectionRow, c.ids["ana"])
        row.state, row.state_reason = "needs-reconnect", "token-refused"
    _, inventory = await issued(c)
    assert "Do not tell the person to reconnect it" in inventory.notes["my_sample-mail"]


@pytest.mark.asyncio
async def test_a_persons_own_chats_and_the_companys_connection_have_no_choice(garden):
    c = garden
    offer(c.env.store.catalog, limit=(ORDINARY,))
    before = {name: item.model_dump() for name, item in stored_definitions(owner_user_id="ana").items()}
    choose(c, "without")
    after = {name: item.model_dump() for name, item in stored_definitions(owner_user_id="ana").items()}
    assert after == before and after["my_sample-mail"]["service_connection"]["allowed_tools"] is None
    offer(c.env.store.catalog, actions=None, limit=(ORDINARY,))
    with c.env.store.transaction() as db:
        company = _build(c.env.store, db, db.get(ServiceConnectionRow, c.env.id))
    assert company.enabled


def test_nothing_is_sent_to_a_stored_connection_but_through_the_check():
    """Whoever opens the credentials or runs with them. A new place is entered here once it is known to check the choice."""
    found = {}
    for package in ("app", "packages/harness/deerflow"):
        for path in sorted((BACKEND / package).rglob("*.py")):
            source = path.read_text(encoding="utf-8")
            if not any(name in source for name in ("authorized_operation", "open_connection_secrets")):
                continue
            for function in ast.walk(ast.parse(source)):
                if isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
                    for node in ast.walk(function):
                        name = isinstance(node, ast.Call) and getattr(node.func, "attr", getattr(node.func, "id", None))
                        if name in ("authorized_operation", "open_connection_secrets"):
                            found.setdefault(name, set()).add(f"{path.name}:{function.name}")
    assert found == {
        # A synth's call; and two that only list the tools.
        "authorized_operation": {"service_connections.py:service_connection_interceptor", "service_connections.py:intercept", "service_connections.py:discover_service_connection", "service_connections.py:probe_connection"},
        # The check itself; and the cancelling of the sign-in at the vendor.
        "open_connection_secrets": {"service_credentials.py:_read", "accounts.py:cancellation_for"},
    }


# --- Saving it ----------------------------------------------------------------------


@pytest.fixture
def opened(monkeypatch):
    monkeypatch.setattr(synth_start, "SYNTH_START_READY", True)


async def switched(world, monkeypatch, sharing="shared", *, actions=ACTIONS):
    """A synth, and the owner's and a colleague's own connections to the service."""
    monkeypatch.setattr(app_config, "agent_connections_enabled", lambda: True)
    service = service_of(world)
    offer(service.catalog, actions=actions)
    agent = await world.synth(sharing, *([world.peer] if sharing == "shared" else []))
    async with world.sf.begin() as db:
        for who in (world.owner, world.peer):
            await db.run_sync(personal, service, who)
        db.add(ConnectionServiceRow(service_id="sample-mail", enabled=True, enabled_by="admin", enabled_at=datetime.now(UTC)))
    return service, agent, f"/api/agent-instances/{agent.id}/my-connections"


async def saved(world, user):
    async with world.sf() as db:
        return await db.scalar(select(SynthConnectionGrantRow.choice).where(SynthConnectionGrantRow.user_id == user))


@pytest.mark.asyncio
@pytest.mark.parametrize("actions", [ACTIONS, None], ids=["sorted", "unsorted"])
async def test_closed_everything_is_saved_as_with_and_no_answer_tells_of_it(world, monkeypatch, actions):
    monkeypatch.setattr(synth_start, "SYNTH_START_READY", False)
    service, _agent, path = await switched(world, monkeypatch, actions=None)
    async with browser(world, monkeypatch, world.owner, service) as http:
        assert (await http.put(path + "/sample-mail", json={"choice": "without"})).status_code == 204
        assert await saved(world, world.owner) == "with"
        offer(service.catalog, actions=actions)
        (row,) = (await http.get(path)).json()["connections"]
        assert (row["granted"], row["state"]) == (True, "connected") and not {"choice", "choices"} & row.keys()
        for method in ("GET", "PUT", "POST", "PATCH", "DELETE"):
            answers = [await http.request(method, f"{path}/sample-mail/{end}", json={"choice": "without"}) for end in ("choice", "nothing-here")]
            assert (answers[0].status_code, answers[0].text) == (answers[1].status_code, answers[1].text) and answers[0].status_code == 404
        assert await saved(world, world.owner) == "with"
        assert "/choice" not in str(http._transport.app.openapi()["paths"].keys())


@pytest.mark.asyncio
async def test_what_was_switched_on_before_the_opening_keeps_everything_until_its_person_says_otherwise(world, monkeypatch):
    monkeypatch.setattr(synth_start, "SYNTH_START_READY", False)
    service, _agent, path = await switched(world, monkeypatch, actions=None)
    async with browser(world, monkeypatch, world.owner, service) as http:
        assert (await http.put(path + "/sample-mail")).status_code == 204
        offer(service.catalog, actions=ACTIONS)
        monkeypatch.setattr(synth_start, "SYNTH_START_READY", True)
        (row,) = (await http.get(path)).json()["connections"]
        assert (row["granted"], row["choice"]) == (True, "with")
        assert (await http.put(path + "/sample-mail")).status_code == 204
        assert await saved(world, world.owner) == "with"
        assert (await http.put(path + "/sample-mail/choice", json={"choice": "without"})).status_code == 204
        assert await saved(world, world.owner) == "without"


@pytest.mark.asyncio
async def test_a_switch_starts_without_and_keeps_what_is_chosen_until_it_is_off(world, monkeypatch, opened):
    service, agent, path = await switched(world, monkeypatch)
    async with browser(world, monkeypatch, world.owner, service) as http:

        async def row():
            return (await http.get(path)).json()["connections"][0]

        async def choice(value):
            return await http.put(path + "/sample-mail/choice", json={"choice": value})

        assert ((await row())["choice"], (await row())["choices"]) == (None, GENERAL_CHOICES.model_dump(by_alias=True))
        off = await choice("with")
        assert (off.status_code, off.json()["reason"]) == (409, "not-switched-on")
        assert f"Sample Mail is switched off for {agent.name}. Switch it on first." in off.text
        assert await saved(world, world.owner) is None and (await row())["granted"] is False

        assert (await http.put(path + "/sample-mail")).status_code == 204
        assert (await row())["choice"] == "without"
        since = (await row())["granted_at"]
        assert (await choice("with")).status_code == 204
        assert (await http.put(path + "/sample-mail")).status_code == 204
        assert ((await row())["choice"], (await row())["granted_at"]) == ("with", since)
        for wrong in ("", "Without", None):
            assert (await choice(wrong)).status_code == 422
        assert (await http.put(path + "/sample-mail/choice", json={"choice": "without", "force": True})).status_code == 422

        assert (await http.delete(path + "/sample-mail")).status_code == 204
        assert (await http.put(path + "/sample-mail")).status_code == 204
        assert (await row())["choice"] == "without"


@pytest.mark.asyncio
async def test_a_service_without_sorted_tools_offers_no_choice(world, monkeypatch, opened):
    service, _agent, path = await switched(world, monkeypatch, actions=None)
    async with browser(world, monkeypatch, world.owner, service) as http:
        assert (await http.put(path + "/sample-mail")).status_code == 204
        (row,) = (await http.get(path)).json()["connections"]
        assert row["granted"] and not {"choice", "choices"} & row.keys()
        refused = await http.put(path + "/sample-mail/choice", json={"choice": "without"})
        assert (refused.status_code, refused.json()["reason"]) == (409, "no-choice")
        assert "There is nothing to choose for Sample Mail right now." in refused.text
        # What the person gave stays theirs when the provider sorts the tools later.
        offer(service.catalog)
        assert (await http.put(path + "/sample-mail")).status_code == 204
        assert (await http.get(path)).json()["connections"][0]["choice"] == "with"


@pytest.mark.asyncio
async def test_a_choice_named_when_switching_on_replaces_the_saved_one(world, monkeypatch, opened):
    service, agent, _path = await switched(world, monkeypatch)
    person = PrincipalRef("human", world.owner)
    for named, then in (("with", "with"), (None, "with"), ("without", "without"), (None, "without")):
        await change_personal_grant(world.service, service, person, agent.id, "sample-mail", give=True, choice=named)
        assert await saved(world, world.owner) == then


@pytest.mark.asyncio
@pytest.mark.parametrize("before", [None, "with", "without"])
async def test_less_is_not_given_once_the_provider_took_its_lists_back(world, monkeypatch, opened, before):
    """What the person then reads after signing in is tested in ``test_connect_for_a_synth``."""
    service, agent, _path = await switched(world, monkeypatch)
    person = PrincipalRef("human", world.owner)
    if before:
        await change_personal_grant(world.service, service, person, agent.id, "sample-mail", give=True, choice=before)
    offer(service.catalog, actions=None)
    with pytest.raises(ConnectionRefusal) as refused:
        await change_personal_grant(world.service, service, person, agent.id, "sample-mail", give=True, choice="without")
    assert (refused.value.status, refused.value.reason) == (409, "no-choice")
    assert refused.value.detail == "There is nothing to choose for Sample Mail right now."
    # Off stays off, and what was saved is as it was.
    async with world.sf() as db:
        assert (await db.scalars(select(SynthConnectionGrantRow.choice))).all() == ([before] if before else [])


@pytest.mark.asyncio
@pytest.mark.parametrize(("choice", "actions"), [("without", None), (None, ACTIONS), ("wihtout", ACTIONS)])
async def test_a_row_that_gives_nothing_says_so_and_can_be_switched_off(world, monkeypatch, opened, choice, actions):
    service, _agent, path = await switched(world, monkeypatch)
    async with browser(world, monkeypatch, world.owner, service) as http:
        await http.put(path + "/sample-mail")
        async with world.sf.begin() as db:
            await db.execute(update(SynthConnectionGrantRow).values(choice=choice))
        offer(service.catalog, actions=actions)
        (row,) = (await http.get(path)).json()["connections"]
        assert (row["granted"], row["state"]) == (True, "no-longer-offered")
        assert row["choice"] == (choice if choice == "without" else None)
        assert (await http.delete(path + "/sample-mail")).status_code == 204
        (row,) = (await http.get(path)).json()["connections"]
        assert (row["granted"], row["state"]) == (False, "connected")


@pytest.mark.asyncio
async def test_only_the_person_reads_and_changes_their_choice(world, monkeypatch, opened):
    service, agent, path = await switched(world, monkeypatch)
    async with browser(world, monkeypatch, world.owner, service) as http:
        await http.put(path + "/sample-mail")
        await http.put(path + "/sample-mail/choice", json={"choice": "with"})
    async with browser(world, monkeypatch, world.peer, service) as http:
        assert (await http.get(path)).json()["connections"][0]["choice"] is None
        assert (await http.put(path + "/sample-mail/choice", json={"choice": "without"})).json()["reason"] == "not-switched-on"
        assert await saved(world, world.owner) == "with"
        others = [(await http.get(f"/api/agent-instances{end}")).text for end in ("", f"/{agent.id}", f"/{agent.id}/connections", f"/{agent.id}/sharing", f"/{agent.id}/definition")]
        assert not [text for text in others if '"choice' in text]
    async with world.sf.begin() as db:
        await db.execute(update(AgentInstanceRow).where(AgentInstanceRow.id == agent.id).values(sharing="private"))
    private = await world.synth("private")
    async with browser(world, monkeypatch, world.peer, service) as http:
        answer = await http.put(f"/api/agent-instances/{private.id}/my-connections/sample-mail/choice", json={"choice": "with"})
        assert (answer.status_code, answer.json()["reason"]) == (404, "unavailable")


@pytest.mark.asyncio
async def test_signing_in_again_keeps_the_choice_and_connecting_anew_does_not(world, monkeypatch, opened):
    from app.connections.accounts import _remove

    service, _agent, path = await switched(world, monkeypatch)
    async with browser(world, monkeypatch, world.owner, service) as http:
        await http.put(path + "/sample-mail")
        await http.put(path + "/sample-mail/choice", json={"choice": "with"})
        async with world.sf.begin() as db:
            await db.run_sync(personal, service, world.owner)
        assert await saved(world, world.owner) == "with"
        async with world.sf() as db:
            await db.run_sync(lambda _: _remove(service, "sample-mail", "personal", world.owner, False))
        async with world.sf.begin() as db:
            await db.run_sync(personal, service, world.owner)
        assert await saved(world, world.owner) is None
        await http.put(path + "/sample-mail")
        assert await saved(world, world.owner) == "without"


@pytest.mark.asyncio
@pytest.mark.parametrize("choice", ["without", "with", None])
async def test_the_choice_waits_with_a_connection_while_the_account_is_off(world, monkeypatch, opened, choice):
    service, _agent, path = await switched(world, monkeypatch, "private")
    async with browser(world, monkeypatch, world.owner, service) as http:
        await http.put(path + "/sample-mail")
    async with world.sf.begin() as db:
        await db.execute(update(SynthConnectionGrantRow).values(choice=choice))
    await world.repo.disable_identity(LOCAL_ACCOUNT_ISSUER, world.owner, actor=OPERATOR)
    async with world.sf() as db:
        assert list(await db.scalars(select(SynthConnectionGrantRow))) == []
        assert list(await db.scalars(select(HeldConnectionGrantRow.choice))) == [choice]
    await world.command.run("enable", account_id=world.owner, restore_held=True)
    async with world.sf() as db:
        assert list(await db.scalars(select(SynthConnectionGrantRow.choice))) == [choice]
