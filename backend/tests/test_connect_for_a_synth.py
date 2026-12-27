"""A sign-in begun for a synth switches the new connection on for that synth, and for no other.

Who may use a synth is stood in for here, except in the tests at the end.
Every service is one of the repository's invented examples.
"""

import importlib
import os
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
import pytest_asyncio
import sqlalchemy as sa
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.engine import make_url
from support.provider_app_company import database as database
from support.service_endpoint_stub import ServiceEndpointStub
from test_compose_user_assignment import account_storage as account_storage
from test_compose_user_assignment import seated_accounts as seated_accounts
from test_connect_switches_on import _install
from test_service_sign_in import approve
from test_synth_account_commands import world as world
from test_synth_service_choice import ACTIONS, offer

from app.connections import sign_in
from app.connections import sign_in_routes as routes
from app.connections.store import ConnectionRefusal
from app.gateway import first_page
from deerflow.agent_instances.contract import AgentDenied, PrincipalRef
from deerflow.agent_instances.sharing import change_person
from deerflow.config import agents_api_config, app_config, synth_start
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.postgres_schema import dsn_with_search_path
from deerflow.persistence.service_connections.model import ConnectionServiceRow, ServiceConnectionRow, ServiceSignInRow, SynthConnectionGrantRow

pytestmark = pytest.mark.asyncio

SLUG = "sample-mail"
OWNER, SYNTH, SECOND = "manager", "a" * 32, "b" * 32


class Synths:
    """The one person and their two synths, as far as the return needs to know them."""

    async def get(self, *, actor, instance_id):
        if actor.subject_id != OWNER or instance_id not in (SYNTH, SECOND):
            raise AgentDenied("unavailable")
        return SimpleNamespace(id=instance_id, name="Gardener")


@pytest.fixture(autouse=True)
def opened(monkeypatch):
    monkeypatch.setattr(synth_start, "SYNTH_START_READY", True)
    monkeypatch.setattr(first_page, "FIRST_PAGE_READY", True)


def pytest_generate_tests(metafunc):
    if "database" in metafunc.fixturenames:
        metafunc.parametrize("database", ["sqlite", "postgres"], indirect=True)


@pytest.fixture
def here(tmp_path, monkeypatch, database):
    """A switched-on service and nobody signed in yet."""
    switched = []

    async def switch(agents, service, actor, instance_id, service_id, *, give, choice=None, allowed=None):
        await agents.get(actor=actor, instance_id=instance_id)
        switched.append((instance_id, actor.subject_id, choice))

    monkeypatch.setattr("app.connections.personal_grants.change_personal_grant", switch)
    with ServiceEndpointStub(SLUG) as provider:
        made = _install(SLUG, tmp_path, monkeypatch, provider, database)
        offer(made.service.catalog, actions=ACTIONS)
        with made.sessions.begin() as db:
            db.add(ConnectionServiceRow(service_id=SLUG, enabled=True, enabled_by=OWNER, enabled_at=datetime.now(UTC)))
        made.agents, made.switched = Synths(), switched
        yield made


async def begin(here, synth, *, admin=False, choice="with", user=None, switch_on=False):
    return await sign_in.start(
        here.service,
        here.slug,
        scope="personal",
        user=user or OWNER,
        administrator=admin,
        return_to="/workspace/chats/one",
        product="Company Assistant",
        synth=synth,
        choice=choice,
        switch_on=switch_on,
    )


async def come_back(here, url_or_parameters, *, admin=False, user=None):
    parameters = url_or_parameters if isinstance(url_or_parameters, dict) else await approve(url_or_parameters)
    await sign_in.callback(here.service, user=user or OWNER, administrator=admin, parameters=parameters, agents=here.agents)


async def told(here, *, user=None, admin=False, monkeypatch):
    """The line the person reads on return, as the route gives it."""
    person = user or OWNER

    async def caller(request):
        return person, admin

    monkeypatch.setattr(routes, "_caller", caller)
    app = FastAPI()
    app.state.connection_service = here.service
    app.state.agent_instances = here.agents
    app.include_router(routes.router, prefix="/api/connections")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        return (await client.get("/api/connections?returned=1")).json()["returned"]


@pytest.mark.parametrize("choice", ["with", "without"])
async def test_the_new_connection_is_switched_on_for_that_synth_and_no_other(here, choice, monkeypatch):
    await come_back(here, await begin(here, SYNTH, choice=choice))
    assert here.switched == [(SYNTH, OWNER, choice)]
    line = await told(here, monkeypatch=monkeypatch)
    assert (line["outcome"], line["switched_on"], line["synth"]) == ("connected", True, {"id": SYNTH, "name": "Gardener"})
    assert "synth_id" not in line
    assert await told(here, monkeypatch=monkeypatch) is None


async def test_a_sign_in_begun_elsewhere_switches_nothing_on_and_names_no_synth(here, monkeypatch):
    await come_back(here, await begin(here, None, choice=None))
    assert here.switched == []
    line = await told(here, monkeypatch=monkeypatch)
    assert line["outcome"] == "connected" and not {"synth", "switched_on", "synth_id"} & line.keys()


async def test_reconnecting_changes_no_switch(here, monkeypatch):
    await come_back(here, await begin(here, SYNTH))
    await told(here, monkeypatch=monkeypatch)
    await come_back(here, await begin(here, SECOND))
    assert here.switched == [(SYNTH, OWNER, "with")]
    line = await told(here, monkeypatch=monkeypatch)
    assert line["outcome"] == "reconnected" and "switched_on" not in line


async def test_a_cancelled_sign_in_switches_nothing_on(here, monkeypatch):
    url = await begin(here, SYNTH)
    state = parse_qs(urlsplit(url).query)["state"][0]
    await come_back(here, {"state": state, "error": "access_denied"})
    assert here.switched == []
    line = await told(here, monkeypatch=monkeypatch)
    assert line["outcome"] == "declined" and "switched_on" not in line
    # Every return of a sign-in that carried a synth says which.
    assert line["synth"] == {"id": SYNTH, "name": "Gardener"}


@pytest.mark.parametrize("whose", ["foreign", "unknown"])
async def test_a_synth_that_is_not_the_persons_is_connected_for_but_neither_switched_on_nor_named(here, whose, monkeypatch):
    synth, person = ("0" * 32, OWNER) if whose == "unknown" else (SYNTH, "other")
    await come_back(here, await begin(here, synth, user=person), user=person)
    assert here.switched == []
    with here.sessions() as db:
        assert db.scalars(sa.select(ServiceConnectionRow.owner_user_id)).all() == [person]
    line = await told(here, user=person, monkeypatch=monkeypatch)
    assert (line["outcome"], line["switched_on"], line["synth"]) == ("connected", False, None)


async def test_a_failure_while_switching_on_leaves_the_connection_and_says_so(here, monkeypatch):
    async def broken(*args, **kwargs):
        raise RuntimeError("no database")

    monkeypatch.setattr("app.connections.personal_grants.change_personal_grant", broken)
    await come_back(here, await begin(here, SYNTH))
    line = await told(here, monkeypatch=monkeypatch)
    assert (line["outcome"], line["switched_on"]) == ("connected", False)


def switched_off(here):
    with here.sessions.begin() as db:
        db.execute(sa.update(ConnectionServiceRow).values(enabled=False))


def switch(here):
    with here.sessions() as db:
        row = db.get(ConnectionServiceRow, SLUG)
        return row.enabled, row.enabled_by


async def test_an_administrators_sign_in_for_a_synth_switches_the_service_on_when_it_comes_about(here):
    switched_off(here)
    url = await begin(here, SYNTH, admin=True, switch_on=True)
    assert switch(here)[0] is False
    await come_back(here, url, admin=True)
    assert switch(here) == (True, OWNER)
    assert here.switched == [(SYNTH, OWNER, "with")]


async def test_a_cancelled_one_leaves_the_service_off(here):
    switched_off(here)
    state = parse_qs(urlsplit(await begin(here, SYNTH, admin=True, switch_on=True)).query)["state"][0]
    await come_back(here, {"state": state, "error": "access_denied"}, admin=True)
    assert switch(here)[0] is False


async def test_while_the_first_page_is_closed_no_sign_in_for_a_synth_switches_a_service_on(here, monkeypatch):
    monkeypatch.setattr(first_page, "FIRST_PAGE_READY", False)
    switched_off(here)
    with pytest.raises(sign_in.ConnectionRefusal) as refused:
        await begin(here, SYNTH, admin=True, switch_on=True)
    assert refused.value.reason == "service-off"


async def test_nobody_else_switches_a_service_on(here):
    switched_off(here)
    with pytest.raises(sign_in.ConnectionRefusal) as refused:
        await begin(here, SYNTH, switch_on=True)
    assert refused.value.reason == "service-off"


async def test_an_administrator_without_a_synth_still_switches_nothing_on(here):
    switched_off(here)
    with pytest.raises(sign_in.ConnectionRefusal):
        await begin(here, None, admin=True, choice=None, switch_on=True)


async def test_an_administrator_who_is_one_no_longer_brings_nothing_about(here, monkeypatch):
    switched_off(here)
    url = await begin(here, SYNTH, admin=True, switch_on=True)
    await come_back(here, url, admin=False)
    assert switch(here)[0] is False and here.switched == []
    with here.sessions() as db:
        assert db.scalars(sa.select(ServiceConnectionRow.id)).all() == []
        assert db.scalars(sa.select(ServiceSignInRow.outcome)).all() == ["not-administrator"]


async def test_a_service_switched_off_while_the_question_was_open_is_not_switched_on_unasked(here):
    # The question was about a service that was on, so it did not say that anything gets switched on.
    switched_off(here)
    with pytest.raises(sign_in.ConnectionRefusal) as refused:
        await begin(here, SYNTH, admin=True)
    assert refused.value.reason == "service-off"
    assert switch(here)[0] is False
    with here.sessions() as db:
        assert db.scalars(sa.select(ServiceSignInRow.state_hash)).all() == []


async def test_a_role_ended_while_the_service_is_on_by_now_stops_nothing(here, monkeypatch):
    switched_off(here)
    url = await begin(here, SYNTH, admin=True, switch_on=True)
    with here.sessions.begin() as db:
        db.execute(sa.update(ConnectionServiceRow).values(enabled=True, enabled_by="another", enabled_at=datetime.now(UTC)))
    await come_back(here, url, admin=False)
    assert switch(here) == (True, "another")
    assert here.switched == [(SYNTH, OWNER, "with")]
    line = await told(here, monkeypatch=monkeypatch)
    assert (line["outcome"], line["switched_on"]) == ("connected", True)


async def test_a_read_before_the_switch_is_decided_takes_no_line(here, monkeypatch):
    between = []

    async def slow(*args, **kwargs):
        between.append(await told(here, monkeypatch=monkeypatch))

    monkeypatch.setattr("app.connections.personal_grants.change_personal_grant", slow)
    await come_back(here, await begin(here, SYNTH))
    assert between == [None]
    line = await told(here, monkeypatch=monkeypatch)
    assert (line["outcome"], line["switched_on"]) == ("connected", True)


async def test_a_switch_that_was_never_decided_is_not_claimed_either_way(here, monkeypatch):
    async def nothing(*args, **kwargs):
        """As where the process ended between the connection and the switch."""

    monkeypatch.setattr(sign_in, "_switch_on_for", nothing)
    await come_back(here, await begin(here, SYNTH))
    assert await told(here, monkeypatch=monkeypatch) is None
    with here.sessions.begin() as db:
        db.execute(sa.update(ServiceSignInRow).values(outcome_at=datetime.now(UTC) - timedelta(minutes=2)))
    line = await told(here, monkeypatch=monkeypatch)
    assert line["outcome"] == "connected" and line["synth"] and "switched_on" not in line


async def post(here, body, monkeypatch, *, opened=True):
    monkeypatch.setattr(synth_start, "SYNTH_START_READY", opened)
    seen = []

    async def start(service, service_id, **arguments):
        seen.append(arguments)
        return "https://example.test/authorize"

    async def caller(request):
        return OWNER, False

    monkeypatch.setattr(routes, "start", start)
    monkeypatch.setattr(routes, "_caller", caller)
    monkeypatch.setattr(routes, "get_config", lambda: None)
    monkeypatch.setattr(routes, "get_product", lambda _config: SimpleNamespace(name="Company Assistant"))
    app = FastAPI()
    app.state.connection_service = here.service
    app.include_router(routes.router, prefix="/api/connections")
    monkeypatch.setattr(here.service, "reason", None)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        status = (await client.post(f"/api/connections/{SLUG}/sign-in", json=body)).status_code
    return status, seen


async def test_the_route_takes_a_synth_and_a_choice_for_a_persons_own_account(here, monkeypatch):
    body = {"scope": "personal", "synth": SYNTH, "choice": "without"}
    status, seen = await post(here, body, monkeypatch)
    assert status == 200 and (seen[0]["synth"], seen[0]["choice"]) == (SYNTH, "without")


@pytest.mark.parametrize(
    "body",
    [
        {"scope": "company", "synth": "a" * 32},
        {"scope": "personal", "synth": None},
        {"scope": "personal", "synth": "a" * 33},
        {"scope": "personal", "synth": "a\u0000"},
        {"scope": "personal", "choice": "with"},
    ],
)
async def test_the_route_refuses_what_carries_no_meaning(here, body, monkeypatch):
    assert await post(here, body, monkeypatch) == (422, [])


async def test_the_route_takes_the_wish_to_switch_on_with_a_synth(here, monkeypatch):
    # The body is chosen as the routes are made, so they are made again with the gate open.
    importlib.reload(routes)
    try:
        status, seen = await post(here, {"scope": "personal", "synth": SYNTH, "switch_on": True}, monkeypatch)
        assert status == 200 and (seen[0]["synth"], seen[0]["switch_on"]) == (SYNTH, True)
    finally:
        monkeypatch.undo()
        importlib.reload(routes)


async def test_closed_a_synth_is_an_unknown_field(here, monkeypatch):
    assert await post(here, {"scope": "personal", "synth": SYNTH}, monkeypatch, opened=False) == (422, [])


@pytest_asyncio.fixture
async def real(world, monkeypatch, tmp_path):
    """The same service beside the person's real synths."""
    monkeypatch.setattr(app_config, "agent_connections_enabled", lambda: True)
    monkeypatch.setattr(agents_api_config, "_agents_api_config", agents_api_config.AgentsApiConfig(enabled=True))
    bind = world.sf.kw["bind"]
    if bind.dialect.name == "sqlite":
        url = bind.url.set(drivername="sqlite")
    else:
        async with world.sf() as session:
            schema = await session.scalar(sa.text("select current_schema()"))
        url = make_url(dsn_with_search_path(os.environ["TEST_POSTGRES_URI"], schema)).set(drivername="postgresql+psycopg")
    engine = sa.create_engine(url)
    with ServiceEndpointStub(SLUG) as provider:
        made = _install(SLUG, tmp_path, monkeypatch, provider, engine)
        offer(made.service.catalog, actions=ACTIONS)
        with made.sessions.begin() as db:
            db.add(ConnectionServiceRow(service_id=SLUG, enabled=True, enabled_by=OWNER, enabled_at=datetime.now(UTC)))
        made.world, made.agents = world, world.service
        yield made
    engine.dispose()


async def test_the_switch_of_that_synth_is_on_and_of_no_other(real, monkeypatch):
    owner = real.world.owner
    synth, other = await real.world.synth("private"), await real.world.synth("private")
    await come_back(real, await begin(real, synth.id, choice="without", user=owner), user=owner)
    with real.sessions() as db:
        rows = db.execute(sa.select(SynthConnectionGrantRow.agent_instance_id, SynthConnectionGrantRow.user_id, SynthConnectionGrantRow.choice))
        assert [tuple(row) for row in rows] == [(synth.id, owner, "without")] and other.id != synth.id
    line = await told(real, user=owner, monkeypatch=monkeypatch)
    assert (line["switched_on"], line["synth"]) == (True, {"id": synth.id, "name": synth.name})


async def test_somebody_elses_private_synth_gets_no_switch_and_no_name(real, monkeypatch):
    synth = await real.world.synth("private")
    peer = real.world.peer
    await come_back(real, await begin(real, synth.id, user=peer), user=peer)
    with real.sessions() as db:
        assert db.scalars(sa.select(SynthConnectionGrantRow.user_id)).all() == []
        assert db.scalars(sa.select(ServiceConnectionRow.owner_user_id)).all() == [peer]
    line = await told(real, user=peer, monkeypatch=monkeypatch)
    assert (line["outcome"], line["switched_on"], line["synth"]) == ("connected", False, None)


@pytest.mark.parametrize("meanwhile", ["nothing", "deleted", "no-longer-shared"])
async def test_a_sign_in_ending_after_the_synth_is_out_of_reach_grants_it_nothing(real, meanwhile, monkeypatch):
    owner, peer = real.world.owner, real.world.peer
    synth = await real.world.synth("shared", peer)
    url = await begin(real, synth.id, user=peer)
    if meanwhile == "deleted":
        async with real.world.sf() as session, session.begin():
            (await session.get(AgentInstanceRow, synth.id)).status = "deleted"
    elif meanwhile == "no-longer-shared":
        await change_person(real.agents, actor=PrincipalRef("human", owner), instance_id=synth.id, user_id=peer, share=False)
    await come_back(real, url, user=peer)
    with real.sessions() as db:
        assert db.scalars(sa.select(ServiceConnectionRow.owner_user_id)).all() == [peer]
    line = await told(real, user=peer, monkeypatch=monkeypatch)
    if meanwhile == "nothing":
        # The control: with nothing changed meanwhile, this return grants the synth the service.
        assert given(real) == ["with"] and line["switched_on"] is True
    else:
        assert given(real) == []
        assert (line["outcome"], line["switched_on"], line["synth"]) == ("connected", False, None)


def given(here):
    with here.sessions() as db:
        return db.scalars(sa.select(SynthConnectionGrantRow.choice)).all()


async def connected_but_not_switched_on(real, person, monkeypatch):
    assert given(real) == []
    with real.sessions() as db:
        assert db.scalars(sa.select(ServiceConnectionRow.owner_user_id)).all() == [person]
    line = await told(real, user=person, monkeypatch=monkeypatch)
    assert (line["outcome"], line["switched_on"]) == ("connected", False)


def holding(monkeypatch, *answers):
    """What the person's role allows, one answer for each time it is asked; the last one stays."""
    left = list(answers)

    async def permissions(user, **_):
        return left.pop(0) if len(left) > 1 else left[0]

    monkeypatch.setattr("app.connections.personal_grants.resolve_route_permissions", permissions, raising=False)
    return left


BOTH, READ = ["agents:read", "agents:write"], ["agents:read"]


@pytest.mark.parametrize("answers", [[READ], [BOTH, READ]], ids=["before", "while the switch is made"])
async def test_a_role_that_may_not_switch_on_brings_no_switch_by_signing_in(real, answers, monkeypatch):
    left = holding(monkeypatch, *answers)
    owner = real.world.owner
    synth = await real.world.synth("private")
    await come_back(real, await begin(real, synth.id, user=owner), user=owner)
    assert left == [READ]
    await connected_but_not_switched_on(real, owner, monkeypatch)


async def test_without_the_agents_api_signing_in_switches_nothing_on(real, monkeypatch):
    owner = real.world.owner
    synth = await real.world.synth("private")
    url = await begin(real, synth.id, user=owner)
    monkeypatch.setattr(agents_api_config, "_agents_api_config", agents_api_config.AgentsApiConfig(enabled=False))
    await come_back(real, url, user=owner)
    await connected_but_not_switched_on(real, owner, monkeypatch)


async def test_less_that_can_no_longer_be_given_as_less_is_not_given(real, monkeypatch):
    owner = real.world.owner
    synth = await real.world.synth("private")
    url = await begin(real, synth.id, choice="without", user=owner)
    # The lists are gone by the time the person comes back: nothing is held back any more.
    offer(real.service.catalog, actions=None)
    await come_back(real, url, user=owner)
    await connected_but_not_switched_on(real, owner, monkeypatch)


@pytest.mark.parametrize("held, allowed", [(BOTH, True), (READ, False), (["agents:write"], False), ([], False)])
async def test_the_return_asks_what_the_switch_s_route_asks(held, allowed, monkeypatch):
    from app.connections import personal_grants

    monkeypatch.setattr(agents_api_config, "_agents_api_config", agents_api_config.AgentsApiConfig(enabled=True))
    assert await personal_grants.may_switch(held) is allowed


@pytest.mark.parametrize("give", [True, False], ids=["on", "off"])
async def test_the_switch_s_route_asks_nothing_beyond_its_own_permissions(give, monkeypatch):
    from app.connections import personal_grants
    from app.gateway.routers import agent_instances as instances

    asked = []

    async def change(*args, **kwargs):
        asked.append(sorted(kwargs))

    async def nothing(request):
        return None

    monkeypatch.setattr(personal_grants, "change_personal_grant", change)
    monkeypatch.setattr(instances, "_service", nothing)
    monkeypatch.setattr(instances, "_actor", nothing)
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))
    await instances._my_connection(request, SYNTH, SLUG, give=give)
    assert asked == [["give"]]


@pytest.mark.parametrize("allowed", [True, False], ids=["may", "may not"])
async def test_a_rule_is_asked_about_switching_on_only_and_after_the_connection(real, allowed):
    from app.connections import personal_grants

    async def rule(_session):
        return allowed

    owner = real.world.owner
    synth = await real.world.synth("private")

    async def change(give):
        try:
            await personal_grants.change_personal_grant(real.agents, real.service, PrincipalRef("human", owner), synth.id, SLUG, give=give, allowed=rule)
        except ConnectionRefusal as refusal:
            return refusal.status, refusal.reason
        return 204

    assert await change(True) == (404, "not-connected")
    assert await change(False) == 204
    await come_back(real, await begin(real, None, user=owner), user=owner)
    assert await change(True) == (204 if allowed else (403, "not-allowed"))
    assert await change(False) == 204
    assert given(real) == []
