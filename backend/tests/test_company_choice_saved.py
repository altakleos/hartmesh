"""An administrator saves what everybody may do with the company's connection, and a synth's owner what the synth may."""

import asyncio
import json
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from support.provider_app import ADMINISTRATOR
from support.provider_app_company import BOTH_DATABASES
from support.provider_app_company import company as company
from support.provider_app_company import database as database
from test_agent_conversations import conversations
from test_agent_instances import create
from test_agent_instances import instances as instances
from test_synth_connection_routes import ALICE, BOB, application, ask

from app.connections import accounts
from app.connections.company_choice import set_company_choice
from app.connections.store import ConnectionRefusal
from app.gateway.refusals import refusal_handler
from deerflow.agent_instances import connections
from deerflow.agent_instances.contract import AgentConflict, Refusal
from deerflow.config import synth_start
from deerflow.mcp import service_catalog
from deerflow.mcp.service_catalog import GENERAL_CHOICES, ServiceActions
from deerflow.persistence.user.access import RoleLimitRow
from deerflow.persistence.user.model import UserRow

pytestmark = pytest.mark.asyncio
CRITICAL, ORDINARY = "water_beds", "count_leaves"
ACTIONS = ServiceActions(critical=(CRITICAL,), ordinary=(ORDINARY,), sorted="2026-12-02")


@pytest.fixture
def opened(monkeypatch):
    monkeypatch.setattr(synth_start, "SYNTH_START_READY", True)


@pytest.fixture
def closed(monkeypatch):
    monkeypatch.setattr(synth_start, "SYNTH_START_READY", False)


def offer(catalog, service_id, *, actions=ACTIONS):
    entry = catalog.entry(service_id)
    display = entry.display.model_copy(update={"choices": GENERAL_CHOICES if actions else None})
    catalog._valid[service_id] = catalog._offered[service_id] = entry.model_copy(update={"actions": actions, "display": display})


def sort_tools(here, actions=ACTIONS):
    offer(here.service.catalog, here.slug, actions=actions)
    here.service._offered[here.slug] = here.service._valid[here.slug] = here.service.catalog.entry(here.slug)


@pytest.fixture
def requests(monkeypatch):
    from app.gateway.routers import connections as router

    def make(here, person=ADMINISTRATOR, *, administrator=True):
        app = FastAPI()
        app.include_router(router.router)
        app.add_exception_handler(Refusal, refusal_handler)
        app.state.connection_service = here.service
        monkeypatch.setattr(router, "get_current_user_from_request", AsyncMock(return_value=SimpleNamespace(id=person)))
        monkeypatch.setattr(router, "is_admin_user", AsyncMock(return_value=administrator))
        client = TestClient(app)
        return lambda method, path, **options: asyncio.to_thread(client.request, method, path, **options)

    return make


# --- The company's ----------------------------------------------------------------


@BOTH_DATABASES
async def test_a_new_company_connection_begins_with_less_and_an_administrator_changes_it(company, database, requests, opened):
    here = company()
    sort_tools(here)
    path = f"/api/connections/{here.slug}/choice"
    send = requests(here)
    gone = await send("PUT", path, json={"choice": "with"})
    assert (gone.status_code, gone.json()["reason"]) == (404, "not-connected")

    assert await here.connect(ADMINISTRATOR, scope="company") == "connected"
    assert here.view(ADMINISTRATOR)["company"]["choice"] == "without"
    assert here.view(ADMINISTRATOR)["choices"] == GENERAL_CHOICES.model_dump(by_alias=True)
    answer = await send("PUT", path, json={"choice": "with"})
    assert (answer.status_code, answer.json()["choice"], answer.json()["state"]) == (200, "with", "connected")
    assert answer.headers["cache-control"] == "private, no-store"
    # Everybody signed in may know it, but not whose account it is.
    assert here.view("ana")["company"] == {"state": "connected", "choice": "with"}
    for body in ({}, {"choice": "Without"}, {"choice": None}, {"choice": "with", "force": True}):
        assert (await send("PUT", path, json=body)).status_code == 422

    # Signing in again keeps it, whatever a new connection would begin with; a new connection begins anew.
    assert await here.connect(ADMINISTRATOR, scope="company") == "reconnected"
    assert here.row().choice == "with"
    await here.disconnect(ADMINISTRATOR, scope="company")
    await here.connect(ADMINISTRATOR, scope="company")
    assert here.row().choice == "without"
    await here.connect("ana")
    assert here.row("ana").choice is None and "choice" not in here.view("ana")["personal"]


@BOTH_DATABASES
async def test_only_an_administrator_changes_the_companys_choice(company, database, requests, opened):
    here = company()
    sort_tools(here)
    await here.connect(ADMINISTRATOR, scope="company")
    path = f"/api/connections/{here.slug}/choice"
    refused = await requests(here, "ana", administrator=False)("PUT", path, json={"choice": "with"})
    assert (refused.status_code, refused.json()["reason"]) == (403, "not-administrator")
    # The role is read again with the write, so one that ended while the request waited saves nothing.
    refused = await requests(here, "ana")("PUT", path, json={"choice": "with"})
    assert (refused.status_code, refused.json()["reason"]) == (403, "not-administrator")
    assert here.row().choice == "without"


async def test_a_request_with_a_token_changes_nothing(company, opened, monkeypatch):
    from starlette.requests import Request

    from app.gateway.auth_disabled import AUTH_SOURCE_SESSION
    from app.gateway.routers import connections as router

    here = company()
    request = Request({"type": "http", "headers": [], "app": SimpleNamespace(state=SimpleNamespace(connection_service=here.service)), "state": {"auth_source": AUTH_SOURCE_SESSION + "-not"}})
    with pytest.raises(router.HTTPException) as refused:
        await router.choose_for_company(here.slug, router.CompanyChoice(choice="with"), request)
    assert refused.value.status_code == 401


async def test_a_service_without_sorted_tools_gives_everything_and_has_nothing_to_choose(company, requests, opened):
    here = company()
    await here.connect(ADMINISTRATOR, scope="company")
    assert here.row().choice == "with"
    for person in (ADMINISTRATOR, "ana"):
        view = here.view(person)
        assert view["choices"] is None and not {"choice", "losing"} & view["company"].keys()
    refused = await requests(here)("PUT", f"/api/connections/{here.slug}/choice", json={"choice": "without"})
    assert (refused.status_code, refused.json()["reason"]) == (409, "no-choice")
    # What was given stays given when the tools are sorted later.
    sort_tools(here)
    await here.connect(ADMINISTRATOR, scope="company")
    assert here.row().choice == "with"


@pytest.mark.parametrize("actions", [ACTIONS, None], ids=["sorted", "unsorted"])
async def test_closed_no_answer_tells_of_it_and_the_address_is_unknown(company, requests, closed, actions):
    here = company()
    await here.connect(ADMINISTRATOR, scope="company")
    assert here.row().choice == "with"
    sort_tools(here, actions)
    for person in (ADMINISTRATOR, "ana"):
        view = here.view(person)
        assert "choices" not in view and "choice" not in view["company"]
    send = requests(here)
    for method in ("GET", "PUT", "POST", "DELETE"):
        answers = [await send(method, f"/api/connections/{here.slug}/{end}", json={"choice": "without"}) for end in ("choice", "nothing-here")]
        assert (answers[0].status_code, answers[0].text) == (answers[1].status_code, answers[1].text) and answers[0].status_code == 404
    assert here.row().choice == "with"


@pytest.mark.parametrize(("choice", "actions"), [("without", None), (None, ACTIONS), ("wihtout", ACTIONS)])
async def test_a_choice_that_cannot_be_applied_reads_as_not_available_and_can_be_left(company, opened, choice, actions):
    here = company()
    sort_tools(here, actions)
    await here.connect(ADMINISTRATOR, scope="company")
    here.change(choice=choice)
    view = here.view(ADMINISTRATOR)["company"]
    assert (view["state"], view["choice"]) == ("no-longer-offered", choice if choice == "without" else None)
    assert here.view("ana")["company"] is None
    assert here.service.feature(ADMINISTRATOR, True)["attention"] == 0
    if actions:
        set_company_choice(here.service, here.slug, "with", ADMINISTRATOR)
        assert here.view(ADMINISTRATOR)["company"]["state"] == "connected"
    await here.disconnect(ADMINISTRATOR, scope="company")
    assert here.row() is None


@BOTH_DATABASES
async def test_two_administrators_at_once_leave_one_of_the_two_choices(company, database, opened):
    here = company()
    sort_tools(here)
    with here.sessions.begin() as db:
        db.query(RoleLimitRow).delete()
        db.get(UserRow, "ana").system_role = "admin"
    await here.connect(ADMINISTRATOR, scope="company")
    for _ in range(5):
        start = threading.Barrier(2)

        def save(choice, actor):
            start.wait(5)
            return set_company_choice(here.service, here.slug, choice, actor)["choice"]

        await asyncio.gather(asyncio.to_thread(save, "with", ADMINISTRATOR), asyncio.to_thread(save, "without", "ana"))
        assert here.row().choice in ("with", "without")


@BOTH_DATABASES
async def test_saving_never_brings_a_disconnected_connection_back(company, database, opened, monkeypatch, tmp_path):
    here = company()
    sort_tools(here)
    file = tmp_path / "extensions.json"
    file.write_text("{}")
    monkeypatch.setenv("DEER_FLOW_EXTENSIONS_CONFIG_PATH", str(file))
    for _ in range(5):
        await here.connect(ADMINISTRATOR, scope="company")
        start = threading.Barrier(2)

        def save():
            start.wait(5)
            try:
                return set_company_choice(here.service, here.slug, "with", ADMINISTRATOR)
            except ConnectionRefusal as refused:
                assert refused.reason == "not-connected"

        def remove():
            start.wait(5)
            accounts._remove(here.service, here.slug, "company", ADMINISTRATOR, True)

        await asyncio.gather(asyncio.to_thread(save), asyncio.to_thread(remove))
        assert here.row() is None


# --- The owner's --------------------------------------------------------------------


@pytest.fixture
def lent(company, tmp_path, monkeypatch, opened):
    """The company's connection, as the synths of one owner see it."""

    async def make(actions=ACTIONS):
        here = company()
        sort_tools(here, actions)
        await here.connect(ADMINISTRATOR, scope="company")
        file = tmp_path / "extensions.json"
        file.write_text("{}")
        monkeypatch.setenv("DEER_FLOW_EXTENSIONS_CONFIG_PATH", str(file))
        monkeypatch.setattr("deerflow.config.app_config.agent_connections_enabled", lambda: True)
        monkeypatch.setattr(service_catalog, "_current", here.service.catalog)
        here.file = file
        return here

    return make


def entry_of(here, synth):
    entries = json.loads(here.file.read_text()).get("agentConnections", {}).get("agents", {}).get(synth, {})
    return entries.get(connections.catalogue_binding(here.row().id))


async def test_a_synths_row_speaks_of_a_choice_only_where_there_is_one_or_one_still_limits(lent, instances, monkeypatch):
    here = await lent()
    agents, authority, threads, _sf = await conversations(instances)
    agent = await create(agents)
    path = f"/api/agent-instances/{agent.id}/connections"
    owner = application(agents, authority, threads, monkeypatch, ALICE)
    words = {"choice", "company_choice", "choices"}

    async def row():
        return (await ask(owner, "GET", path)).json()["connections"][0]

    first = await row()
    assert (await ask(owner, "PUT", f"{path}/{first['id']}")).status_code == 204
    sort_tools(here, None)
    # Both were left at less: the reader still learns why nothing is given.
    assert words <= (await row()).keys()
    here.change(choice="with")
    assert (await row())["choice"] == "without"
    assert (await ask(owner, "DELETE", f"{path}/{first['id']}")).status_code == 204
    assert not words & (await row()).keys()
    assert (await ask(owner, "PUT", f"{path}/{first['id']}")).status_code == 204
    assert entry_of(here, agent.id)["choice"] == "with" and not words & (await row()).keys()


async def test_the_owner_chooses_for_the_synth_and_everybody_with_it_reads_the_choice(lent, instances, monkeypatch):
    here = await lent()
    agents, authority, threads, _sf = await conversations(instances)
    agent, private = await create(agents, shared_with=BOB), await create(agents)
    owner, other = (application(agents, authority, threads, monkeypatch, actor) for actor in (ALICE, BOB))
    path = f"/api/agent-instances/{agent.id}/connections"

    async def row(person=owner):
        return (await ask(person, "GET", path)).json()["connections"][0]

    first = await row()
    assert (first["choice"], first["company_choice"], first["choices"]) == (None, "without", GENERAL_CHOICES.model_dump(by_alias=True))
    at = f"{path}/{first['id']}"

    async def choose(choice, person=owner, address=None):
        answer = await ask(person, "PUT", (address or at) + "/choice", json={"choice": choice})
        return answer.status_code, answer.content and answer.json()

    off = await choose("without")
    assert off == (409, {"detail": f"{here.service.catalog.entry(here.slug).name} is switched off for {agent.name}. Switch it on first.", "reason": "not-switched-on"})
    assert entry_of(here, agent.id) is None

    assert (await ask(owner, "PUT", at)).status_code == 204
    assert entry_of(here, agent.id)["choice"] == "without" and (await row())["choice"] == "without"
    assert await choose("with") == (409, {"detail": "Not with the company's account. An administrator can change that.", "reason": "company-choice"})
    assert entry_of(here, agent.id)["choice"] == "without"

    set_company_choice(here.service, here.slug, "with", ADMINISTRATOR)
    since = entry_of(here, agent.id)["given_at"]
    assert (await choose("with"))[0] == 204
    assert entry_of(here, agent.id) == {"given_by": "alice", "given_at": since, "choice": "with"}
    # Given again it stays as it is, and the company's choice changes nothing in it.
    set_company_choice(here.service, here.slug, "without", ADMINISTRATOR)
    assert (await ask(owner, "PUT", at)).status_code == 204
    assert entry_of(here, agent.id)["choice"] == "with"

    seen = await row(other)
    assert (seen["choice"], seen["company_choice"]) == ("with", "without") and not {"account_label", "given_by", "id"} & seen.keys()
    assert (await choose("without", other))[1]["reason"] == "not-owner"
    assert (await choose("without", other, f"/api/agent-instances/{private.id}/connections/{first['id']}"))[1]["reason"] == "unavailable"
    for wrong in ("", "Without", None):
        assert (await choose(wrong))[0] == 422

    assert (await ask(owner, "DELETE", at)).status_code == 204
    assert (await ask(owner, "PUT", at)).status_code == 204
    assert entry_of(here, agent.id)["choice"] == "without"


async def test_the_owner_may_name_the_choice_while_switching_on(lent, instances, monkeypatch):
    here = await lent()
    agents, authority, threads, _sf = await conversations(instances)
    agent = await create(agents, shared_with=BOB)
    owner, other = (application(agents, authority, threads, monkeypatch, actor) for actor in (ALICE, BOB))
    path = f"/api/agent-instances/{agent.id}/connections"
    at = f"{path}/{(await ask(owner, 'GET', path)).json()['connections'][0]['id']}"

    refused = await ask(owner, "PUT", at, json={"choice": "with"})
    assert (refused.status_code, refused.json()["reason"]) == (409, "company-choice") and entry_of(here, agent.id) is None
    set_company_choice(here.service, here.slug, "with", ADMINISTRATOR)
    for wrong in ({"choice": "Without"}, {"choice": None}, {"choice": "with", "more": 1}):
        assert (await ask(owner, "PUT", at, json=wrong)).status_code == 422
    assert (await ask(other, "PUT", at, json={"choice": "with"})).json()["reason"] == "not-owner" and entry_of(here, agent.id) is None

    assert (await ask(owner, "PUT", at, json={"choice": "with"})).status_code == 204
    assert entry_of(here, agent.id)["choice"] == "with"
    assert (await ask(owner, "PUT", at, json={"choice": "without"})).status_code == 204
    assert (await ask(owner, "PUT", at)).status_code == 204
    assert entry_of(here, agent.id)["choice"] == "without"


@pytest.mark.parametrize("choice", ["wihtout", None, 3])
async def test_a_wrong_choice_in_the_file_can_be_switched_off_or_chosen_anew(lent, choice):
    here = await lent()

    def listed():
        return connections.list_connections("employee", manager=True)[0]

    for repair in (True, False):
        connections.change_grant("employee", listed()["id"], "ana", give=True)
        raw = json.loads(here.file.read_text())
        [entry] = raw["agentConnections"]["agents"]["employee"].values()
        entry["choice"] = choice
        here.file.write_text(json.dumps(raw))
        row = listed()
        assert (row["given"], row["reason"], row["choice"]) == (True, "no-longer-offered", None)
        assert connections.list_connections("employee", manager=False) == []
        if repair:
            connections.choose_for_grant("employee", row["id"], "without", synth_name="Helper")
        else:
            connections.change_grant("employee", row["id"], "ana", give=False)
        assert (listed()["given"], listed()["reason"], listed()["choice"]) == (repair, None, "without" if repair else None)


async def test_a_choice_named_with_the_switch_replaces_the_saved_one(lent):
    here = await lent()
    set_company_choice(here.service, here.slug, "with", ADMINISTRATOR)
    [row] = connections.list_connections("employee", manager=True)
    for named, then in (("with", "with"), (None, "with"), ("without", "without"), (None, "without")):
        connections.change_grant("employee", row["id"], "ana", give=True, choice=named)
        assert entry_of(here, "employee")["choice"] == then
    set_company_choice(here.service, here.slug, "without", ADMINISTRATOR)
    with pytest.raises(AgentConflict) as refused:
        connections.change_grant("another", row["id"], "ana", give=True, choice="with")
    assert refused.value.reason == "company-choice" and entry_of(here, "another") is None

    # The provider took the lists back while the owner was choosing: what was chosen does not turn into everything.
    here.change(choice="with")
    sort_tools(here, None)
    connections.change_grant("another", row["id"], "ana", give=True, choice="without")
    assert entry_of(here, "another")["choice"] == "without"


async def test_closed_a_named_choice_is_not_written(lent, monkeypatch):
    here = await lent()
    set_company_choice(here.service, here.slug, "with", ADMINISTRATOR)
    monkeypatch.setattr(synth_start, "SYNTH_START_READY", False)
    [row] = connections.list_connections("employee", manager=True)
    for _ in range(2):
        connections.change_grant("employee", row["id"], "ana", give=True, choice="without")
        assert entry_of(here, "employee").keys() == {"given_by", "given_at"}


async def test_a_choice_named_for_a_connection_by_address_is_refused(tmp_path, monkeypatch, opened):
    file = tmp_path / "extensions.json"
    file.write_text(json.dumps({"mcpServers": {"records": {"type": "http", "url": "https://records.example.com"}}}))
    monkeypatch.setenv("DEER_FLOW_EXTENSIONS_CONFIG_PATH", str(file))
    before = file.read_text()
    [row] = connections.list_connections("employee", manager=True)
    with pytest.raises(AgentConflict) as refused:
        connections.change_grant("employee", row["id"], "ana", give=True, choice="without")
    assert refused.value.reason == "no-choice" and file.read_text() == before


async def test_nothing_to_choose_without_sorted_tools_and_a_switch_never_begins_with_more_than_the_company_leaves(lent):
    here = await lent(None)
    [row] = connections.list_connections("employee", manager=True)
    assert not {"choice", "company_choice", "choices"} & row.keys()
    connections.change_grant("employee", row["id"], "ana", give=True)
    assert entry_of(here, "employee")["choice"] == "with"
    with pytest.raises(AgentConflict) as refused:
        connections.choose_for_grant("employee", row["id"], "without", synth_name="Helper")
    assert refused.value.reason == "no-choice" and str(refused.value) == f"There is nothing to choose for {here.service.catalog.entry(here.slug).name} right now."
    here.change(choice="without")
    connections.change_grant("another", row["id"], "ana", give=True)
    assert entry_of(here, "another")["choice"] == "without"


@pytest.mark.parametrize(("actions", "chosen", "begins"), [(ACTIONS, "with", "without"), (ACTIONS, "without", "without"), (None, "with", "with"), (None, "without", "without")])
async def test_a_new_switch_begins_with_everything_only_where_nothing_is_sorted_and_the_company_allows_it(lent, actions, chosen, begins):
    here = await lent(actions)
    here.change(choice=chosen)
    [row] = connections.list_connections("employee", manager=True)
    connections.change_grant("employee", row["id"], "ana", give=True)
    assert entry_of(here, "employee")["choice"] == begins


async def test_a_connection_that_is_gone_is_not_chosen_for(lent, monkeypatch):
    here = await lent()
    [row] = connections.list_connections("employee", manager=True)
    connections.change_grant("employee", row["id"], "ana", give=True)
    accounts._remove(here.service, here.slug, "company", ADMINISTRATOR, True)
    with pytest.raises(AgentConflict) as refused:
        connections.choose_for_grant("employee", row["id"], "without", synth_name="Helper")
    assert refused.value.reason == "removed"
    assert json.loads(here.file.read_text())["agentConnections"]["agents"]["employee"] == {}


async def test_closed_the_owners_switch_and_its_address_are_as_before(lent, instances, monkeypatch):
    here = await lent()
    monkeypatch.setattr(synth_start, "SYNTH_START_READY", False)
    agents, authority, threads, _sf = await conversations(instances)
    agent = await create(agents)
    owner = application(agents, authority, threads, monkeypatch, ALICE)
    path = f"/api/agent-instances/{agent.id}/connections"
    [row] = (await ask(owner, "GET", path)).json()["connections"]
    assert not {"choice", "company_choice", "choices"} & row.keys()
    # A body meant nothing to this address, and still does not.
    assert (await ask(owner, "PUT", f"{path}/{row['id']}", json={"choice": "wrong"})).status_code == 204
    assert entry_of(here, agent.id).keys() == {"given_by", "given_at"}
    answers = [await ask(owner, "PUT", f"{path}/{row['id']}/{end}", json={"choice": "without"}) for end in ("choice", "nothing-here")]
    assert (answers[0].status_code, answers[0].text) == (answers[1].status_code, answers[1].text) and answers[0].status_code == 404
