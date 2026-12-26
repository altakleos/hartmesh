"""What a synth's page says of each service its job needs: for the reader, on this synth, as a code."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import update
from support.provider_app import ADMINISTRATOR, build, write_pack
from support.provider_app_company import BOTH_DATABASES
from support.provider_app_company import company as company
from support.provider_app_company import database as database
from test_compose_user_assignment import account_storage as account_storage
from test_compose_user_assignment import seated_accounts as seated_accounts
from test_synth_account_commands import world as world
from test_synth_personal_connection_routes import browser, installation, personal

from app.connections import needed_services
from app.connections.personal_grants import _list
from deerflow.config import app_config, synth_start
from deerflow.mcp.service_catalog import GENERAL_CHOICES, ServiceActions
from deerflow.persistence.agent_instances.model import AgentDefinitionRevisionRow, AgentInstanceRow
from deerflow.persistence.service_connections.model import ConnectionClientRow, ConnectionServiceRow, ProviderAppRow, ServiceConnectionRow, SynthConnectionGrantRow
from deerflow.persistence.spaces.model import SpaceRow

MEMBER, SYNTH, NOW = "ana", "b" * 32, datetime(2026, 12, 3, tzinfo=UTC)
ACTIONS = ServiceActions(critical=("water_beds",), ordinary=("count_leaves",), sorted="2026-12-02")
NO_PROVIDER = {"shared": None, "address": None}


def sort_tools(service, service_id):
    entry = service.catalog.entry(service_id)
    display = entry.display.model_copy(update={"choices": GENERAL_CHOICES})
    changed = entry.model_copy(update={"actions": ACTIONS, "display": display})
    for known in (service.catalog._valid, service.catalog._offered, service._valid, service._offered):
        known[service_id] = changed


@pytest.fixture
def place(company):
    """An installation with one synth; ``connect`` saves an account as a sign-in with the named app leaves it."""

    def make(**options):
        here = company("fern-mail", **options)
        engine = here.sessions.kw["bind"]
        for model in (SpaceRow, AgentDefinitionRevisionRow, AgentInstanceRow, SynthConnectionGrantRow):
            model.__table__.create(engine, checkfirst=True)
        with here.sessions.begin() as db:
            db.add(SpaceRow(id="a" * 32, backing_handle="c" * 32, name="Home", custody_kind="company", mode="native"))
            db.add(AgentDefinitionRevisionRow(revision="d" * 64, owner_id=MEMBER, config={}, soul=""))
            db.flush()
            made = dict.fromkeys(("created_at", "updated_at"), NOW)
            people = dict.fromkeys(("owner_id", "creator_id"), MEMBER)
            db.add(
                AgentInstanceRow(
                    id=SYNTH,
                    principal_id="agent:" + SYNTH,
                    creation_id="request",
                    name="Garden help",
                    definition_revision="d" * 64,
                    creation_request={},
                    home_id="a" * 32,
                    generation=1,
                    status="active",
                    sharing="private",
                    owner_set_how="created",
                    **people,
                    **made,
                )
            )
        return Place(here)

    return make


class Place:
    def __init__(self, here):
        self.here, self.service, self.sessions = here, here.service, here.sessions

    def connect(self, person, *, choice=None, **changes):
        """``choice``: also switched on for the synth, with it."""
        with self.sessions.begin() as db:
            row_id = personal(db, self.service, person, "fern-mail")
            row = db.get(ServiceConnectionRow, row_id)
            for name, value in ({"client_id": "fennel-app"} | changes).items():
                setattr(row, name, value)
            if choice:
                db.add(SynthConnectionGrantRow(agent_instance_id=SYNTH, connection_id=row_id, user_id=person, granted_at=NOW, choice=choice))

    def change(self, model, **values):
        with self.sessions.begin() as db:
            db.execute(update(model).values(**values))

    def switch(self, enabled):
        self.change(ConnectionServiceRow, enabled=enabled)

    def rows(self, person, *asked, sharing="private", on=True, service=None, synth=SYNTH):
        with self.sessions() as db:
            return needed_services._rows(db, service or self.service, person, SimpleNamespace(id=synth, sharing=sharing), asked or ("fern-mail",), person == ADMINISTRATOR, on)

    def says(self, person, **options):
        [row] = self.rows(person, **options)
        return row["state"] if row["reason"] is None else (row["state"], row["reason"])


# --- Nobody signed in yet ---------------------------------------------------------


@BOTH_DATABASES
def test_a_service_without_an_app_is_set_up_by_an_administrator(place):
    p = place(**NO_PROVIDER)
    assert (p.says(MEMBER), p.says(ADMINISTRATOR)) == ("ask-administrator", "set-up")
    # Switching it on alone would help nobody.
    p.switch(False)
    assert (p.says(MEMBER), p.says(ADMINISTRATOR)) == ("ask-administrator", "set-up")


@BOTH_DATABASES
@pytest.mark.parametrize(("options", "provider"), [({"own": True, **NO_PROVIDER}, False), ({}, True), ({"own": True}, False)])
def test_a_service_that_is_ready_waits_for_the_account(place, options, provider):
    p = place(**options)
    for person in (MEMBER, ADMINISTRATOR):
        [row] = p.rows(person)
        assert (row["state"], row["reason"], row["account_label"], row["choice"]) == ("not-connected", None, None, None)
        assert row["provider_app"] is provider and (row["name"], row["vendor"]) == ("Fern Mail", "Fennel")


@BOTH_DATABASES
def test_only_an_administrator_can_connect_a_service_that_is_off(place):
    p = place(own=True)
    p.switch(False)
    assert (p.says(MEMBER), p.says(ADMINISTRATOR)) == ("ask-administrator", "switched-off")
    p.connect(MEMBER, choice="with")
    p.connect(ADMINISTRATOR, choice="with")
    assert (p.says(MEMBER), p.says(ADMINISTRATOR)) == ("ask-administrator", "switched-off")
    assert p.rows(ADMINISTRATOR)[0]["account_label"] == "dora@example.com"


def test_what_the_question_before_connecting_needs_is_there(place):
    p = place()
    sort_tools(p.service, "fern-mail")
    words = GENERAL_CHOICES.model_dump(by_alias=True)
    [row] = p.rows(MEMBER)
    assert (row["state"], row["choice"], row["choices"], row["provider_app"]) == ("not-connected", None, words, True)
    p.switch(False)
    [row] = p.rows(ADMINISTRATOR)
    assert (row["state"], row["choice"], row["choices"], row["provider_app"]) == ("switched-off", None, words, True)


@BOTH_DATABASES
@pytest.mark.parametrize("word", ["stopped", "ended"])
def test_the_providers_app_takes_nobody_right_now(place, word):
    p = place()
    p.here.says(word)
    for person in (MEMBER, ADMINISTRATOR):
        assert p.says(person) == ("unavailable", "sign-in-stopped")


# --- The person's own account -----------------------------------------------------


@BOTH_DATABASES
@pytest.mark.parametrize("person", [MEMBER, ADMINISTRATOR])
def test_an_account_is_in_use_only_for_whom_and_where_it_is_switched_on(place, person):
    p = place(own=True)
    sort_tools(p.service, "fern-mail")
    p.connect("ben", choice="with")
    assert p.says(person) == "not-connected"
    p.connect(person)
    [row] = p.rows(person)
    assert (row["state"], row["choice"], row["account_label"]) == ("not-in-use", None, f"{person}@example.com")
    with p.sessions.begin() as db:
        row_id = p.here.row(person).id
        db.add(SynthConnectionGrantRow(agent_instance_id=SYNTH, connection_id=row_id, user_id=person, granted_at=NOW, choice="without"))
    [row] = p.rows(person)
    assert (row["state"], row["choice"]) == ("in-use", "without")
    [row] = p.rows(person, synth="e" * 32)
    assert (row["state"], row["choice"]) == ("not-in-use", None)


@BOTH_DATABASES
def test_an_account_that_works_stays_in_use_while_the_setup_is_faulty(place):
    p = place(own=True, **NO_PROVIDER)
    p.connect(MEMBER, choice="with")
    p.change(ConnectionClientRow, refused_at=NOW)
    assert p.says(MEMBER) == "in-use"
    p.change(ServiceConnectionRow, state="needs-reconnect", state_reason="renewal-refused")
    # The service is switched on, and was set up once: it is the setup that has to be seen to.
    assert p.says(MEMBER) == ("unavailable", "setup-needed")
    p.change(ServiceConnectionRow, owner_user_id=ADMINISTRATOR)
    assert p.says(ADMINISTRATOR) == ("set-up", "setup-needed")


@BOTH_DATABASES
def test_signing_in_again_is_offered_only_where_it_helps(place):
    p = place()
    p.connect(MEMBER, choice="with", client_origin="provider", state="needs-reconnect", state_reason="renewal-refused")
    assert p.says(MEMBER) == ("needs-reconnect", "service-moved")
    p.here.says("stopped")
    assert p.says(MEMBER) == ("unavailable", "sign-in-stopped")


@BOTH_DATABASES
def test_an_account_nobody_can_read_sends_only_a_member_to_an_administrator(place):
    p = place(own=True)
    for person in (MEMBER, ADMINISTRATOR):
        p.connect(person, choice="with")
    p.change(ServiceConnectionRow, access_token_enc="not readable")
    assert p.says(MEMBER) == ("unavailable", "secret-unreadable")
    assert p.says(ADMINISTRATOR) == ("needs-reconnect", "secret-unreadable")


@BOTH_DATABASES
def test_an_account_that_nothing_may_use_says_why(place):
    p = place()
    p.connect(MEMBER, choice="with", client_origin="provider", private_account=True)
    with p.sessions.begin() as db:
        db.add(ProviderAppRow(app="fennel", private_allowed=False))
    assert p.says(MEMBER) == ("unavailable", "private-not-allowed")
    p.here.says("ended")
    assert p.says(MEMBER) == ("unavailable", "app-unavailable")


@BOTH_DATABASES
@pytest.mark.parametrize("choice", ["without", "Without"])
def test_a_saved_choice_that_nothing_can_honour_is_not_in_use(place, choice):
    p = place(own=True)
    p.connect(MEMBER, choice=choice)
    assert p.says(MEMBER) == ("unavailable", "no-longer-offered")


# --- The installation -------------------------------------------------------------


@BOTH_DATABASES
def test_nothing_is_offered_where_synths_use_no_connections(place):
    p = place(own=True)
    p.connect(MEMBER, choice="with")
    p.connect("ben")
    p.switch(False)
    for person in (MEMBER, "ben", ADMINISTRATOR):
        assert p.says(person, on=False) == ("unavailable", "connections-off")


@BOTH_DATABASES
def test_an_installation_without_its_secret_or_address_offers_no_sign_in(place, tmp_path):
    p = place(own=True)
    p.connect(MEMBER, choice="with")
    pack = write_pack(tmp_path / "again", **NO_PROVIDER)
    hidden = build(pack, p.sessions, public=False)
    assert hidden.reason == "no-public-host"
    assert p.says(MEMBER, service=hidden) == "in-use"
    for person in ("ben", ADMINISTRATOR):
        assert p.says(person, service=hidden) == ("unavailable", "not-available")
    hidden.reason = "no-secret"
    for person in (MEMBER, "ben", ADMINISTRATOR):
        assert p.says(person, service=hidden) == ("unavailable", "not-available")


def test_what_nobody_can_sign_in_to_has_no_row_and_the_order_is_the_askers(place):
    p = place(own=True)
    asked = ("larch-notes", "hazel-pay", "fern-mail", "alder-forms", "no-such-service")
    assert [row["service_id"] for row in p.rows(MEMBER, *asked)] == ["larch-notes", "fern-mail"]


@BOTH_DATABASES
@pytest.mark.parametrize("sharing", ["private", "shared"])
def test_both_places_on_the_synths_page_tell_the_same(place, sharing, monkeypatch):
    """The list of the person's own connections stands under the needs, with the same accounts."""
    monkeypatch.setattr(synth_start, "SYNTH_START_READY", True)
    p = place()
    sort_tools(p.service, "fern-mail")
    p.connect(MEMBER, choice="without", client_origin="provider")
    known = {"connected": "in-use", "needs-reconnect": "needs-reconnect"}
    for change in ({}, {"private_account": True}, {"private_account": False, "state": "needs-reconnect", "state_reason": "renewal-refused"}):
        if change:
            p.change(ServiceConnectionRow, **change)
        with p.sessions() as db:
            [listed] = _list(db, p.service, MEMBER, SimpleNamespace(id=SYNTH, sharing=sharing))
        [row] = p.rows(MEMBER, sharing=sharing)
        assert row["state"] == known.get(listed["state"], "unavailable") and (row["state"] != "unavailable" or row["reason"] == listed["state"])
        for field in ("service_id", "name", "account_label", "choice", "choices", "limited", "limit_note", "picture", "glyph"):
            assert row[field] == listed[field], field


# --- The route --------------------------------------------------------------------


@pytest.fixture
def opened(monkeypatch):
    monkeypatch.setattr(synth_start, "SYNTH_START_READY", True)
    monkeypatch.setattr(app_config, "agent_connections_enabled", lambda: True)


def path(agent, *services):
    return f"/api/agent-instances/{agent}/needed-services?" + "&".join("service=" + service for service in services)


@pytest.mark.asyncio
async def test_closed_the_address_is_as_unknown_as_any_other(world, monkeypatch):
    monkeypatch.setattr(synth_start, "SYNTH_START_READY", False)
    agent = await world.synth("private")
    async with browser(world, monkeypatch, world.owner, installation(world)) as http:
        answer = await http.get(path(agent.id, "sample-mail"))
        other = await http.get(f"/api/agent-instances/{agent.id}/no-such-address")
        assert (answer.status_code, answer.json()) == (other.status_code, other.json()) and answer.status_code == 404


@pytest.mark.asyncio
async def test_a_synth_the_reader_may_not_use_answers_as_one_that_is_not_there(world, monkeypatch, opened):
    agent = await world.synth("private")
    async with browser(world, monkeypatch, world.peer, installation(world)) as http:
        answers = [await http.get(path(ident, "sample-mail")) for ident in (agent.id, "0" * 32, "no%00such")]
    assert [answer.status_code for answer in answers] == [404] * 3 and answers[0].json() == answers[1].json() == answers[2].json()
    assert answers[0].json()["reason"] == "unavailable"


@pytest.mark.asyncio
async def test_each_reader_is_told_of_their_own_account_and_whether_they_can_act(world, monkeypatch, opened):
    from app.gateway import deps

    service = installation(world)
    service.reason = None  # As with a public address.
    agent = await world.synth("shared", world.peer)
    async with world.sf.begin() as db:
        await db.run_sync(personal, service, world.owner)
        db.add(ConnectionServiceRow(service_id="sample-mail", enabled=True, enabled_by="admin", enabled_at=NOW))
    async with browser(world, monkeypatch, world.owner, service) as http:
        assert (await http.put(f"/api/agent-instances/{agent.id}/my-connections/sample-mail")).status_code == 204
        [mail, board] = (await http.get(path(agent.id, "sample-mail", "sample-board"))).json()["services"]
        assert (mail["state"], mail["account_label"]) == ("in-use", f"{world.owner}@example.com")
        assert mail["limited"] and mail["limit_note"] == service.catalog.entry("sample-mail").display.limit_notes["shared_synth"].model_dump()
        assert board["state"] == "ask-administrator"
    async with browser(world, monkeypatch, world.peer, service) as http:
        [mail] = (await http.get(path(agent.id, "sample-mail"))).json()["services"]
        assert mail["account_label"] is None and mail["state"] == "ask-administrator"
        monkeypatch.setattr(deps, "is_admin_user", AsyncMock(return_value=True))
        [board] = (await http.get(path(agent.id, "sample-board"))).json()["services"]
        assert board["state"] == "set-up"
        monkeypatch.setattr(app_config, "agent_connections_enabled", lambda: False)
        [board] = (await http.get(path(agent.id, "sample-board"))).json()["services"]
        assert (board["state"], board["reason"]) == ("unavailable", "connections-off")


@pytest.mark.asyncio
async def test_it_asks_for_one_to_four_services_and_an_installation_without_any_has_no_row(world, monkeypatch, opened):
    agent = await world.synth("private")
    async with browser(world, monkeypatch, world.owner, installation(world)) as http:
        for services in ((), ("sample-mail",) * 5):
            assert (await http.get(path(agent.id, *services))).status_code == 422
        rows = (await http.get(path(agent.id, "sample-mail", "sample-mail"))).json()["services"]
        assert [row["service_id"] for row in rows] == ["sample-mail"]
    async with browser(world, monkeypatch, world.owner) as http:
        assert (await http.get(path(agent.id, "sample-mail"))).json() == {"services": []}
