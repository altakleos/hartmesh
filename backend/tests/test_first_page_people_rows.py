"""A synth somebody shared, and the row for setting the company up, on a new chat."""

from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, update
from test_agent_instances import ALICE, BOB, create, make_instances, operation

import deerflow.persistence.models  # noqa: F401 - every table an admission asks
from app.connections import accounts
from app.gateway import first_page
from app.gateway.auth_disabled import AUTH_SOURCE_SESSION
from app.gateway.routers import channel_connections
from app.gateway.routers import first_page as routes
from app.gateway.routers.features import TelegramFeature
from deerflow.persistence.agent_instances.model import AgentConversationRow, AgentInstanceGrantRow, AgentInstanceRow
from deerflow.persistence.base import Base
from deerflow.persistence.first_page import BEFORE, FirstPageRepository, FirstPageRow
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.run.sql import RunRepository
from deerflow.persistence.user.model import UserRow

pytestmark = pytest.mark.asyncio

instances = pytest_asyncio.fixture(name="instances", params=["sqlite", "postgres"])(make_instances)
TODAY = date(2026, 3, 2)
BEN = BOB.subject_id


@pytest_asyncio.fixture
async def here(instances, monkeypatch):
    service, _files, sessions, _catalog = instances
    async with sessions.kw["bind"].begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    async with sessions() as session, session.begin():
        session.add_all([UserRow(id=ALICE.subject_id, email="alice@example.test"), UserRow(id=BEN, email="bob@example.test")])
    monkeypatch.setattr(first_page, "_sessions", lambda: sessions)
    return service, sessions, FirstPageRepository(sessions)


async def shared(service, sessions, name, *, when=0):
    """A synth of Alice's, shared with Bob ``when`` hours after noon of the day before."""
    agent = await create(service, name=name, shared_with=BOB)
    async with sessions() as session, session.begin():
        await session.execute(update(AgentInstanceGrantRow).where(AgentInstanceGrantRow.instance_id == agent.id).values(shared_at=datetime(2026, 3, 1, 12, tzinfo=UTC) + timedelta(hours=when)))
    return agent


async def names(service, day=TODAY, person=BEN):
    return [row["name"] for row in await first_page.synth_rows(service, person, day)]


async def change(sessions, agent, **values):
    async with sessions() as session, session.begin():
        await session.execute(update(AgentInstanceRow).where(AgentInstanceRow.id == agent.id).values(**values))


async def test_nobody_has_a_row_without_a_shared_synth(here):
    service, _sessions, _store = here
    await create(service, sharing="private")

    assert await names(service) == []
    assert await names(service, person=ALICE.subject_id) == []
    assert await first_page.synth_rows(None, BEN, TODAY) == []


async def test_two_stand_at_most_the_one_shared_last_first(here):
    service, sessions, _store = here
    first = await shared(service, sessions, "Invoices", when=1)
    assert await first_page.synth_rows(service, BEN, TODAY) == [{"key": f"synth:{first.id}", "id": first.id, "name": "Invoices", "owner": ALICE.subject_id}]

    await shared(service, sessions, "Minutes", when=3)
    await shared(service, sessions, "Stock", when=2)

    assert await names(service) == ["Minutes", "Stock"]
    assert await names(service, person=ALICE.subject_id) == [], "the owner has no row for their own"


@pytest.mark.parametrize("gone", ["paused", "without an owner", "taken back", "not ready", "owner gone"])
async def test_a_synth_that_cannot_be_written_to_has_no_row(here, monkeypatch, gone):
    service, sessions, store = here
    agent = await shared(service, sessions, "Invoices")
    if gone == "paused":
        await change(sessions, agent, status="suspended")
    elif gone == "without an owner":
        await change(sessions, agent, owner_id=None, previous_owner_id=ALICE.subject_id, ownerless_since=datetime.now(UTC), ownerless_reason="seat-released")
    elif gone == "owner gone":

        async def departed(person, session=None):
            return person.subject_id == ALICE.subject_id

        monkeypatch.setattr(service.directory, "departed", departed)
    elif gone == "taken back":
        async with sessions() as session, session.begin():
            await session.execute(delete(AgentInstanceGrantRow))
    else:

        async def probe(instance_id=None):
            return type("State", (), {"execution": "unavailable"})

        service.execution_probe = probe

    assert await names(service) == []
    assert await store.rows(BEN) == {}


async def test_the_owner_is_named_as_the_screens_name_them(here, monkeypatch):
    service, sessions, _store = here
    await shared(service, sessions, "Invoices")

    async def named(user_id, *, fallback):
        return "Alice Sample" if user_id == ALICE.subject_id else fallback

    monkeypatch.setattr(first_page, "person_name", named)

    assert [row["owner"] for row in await first_page.synth_rows(service, BEN, TODAY)] == ["Alice Sample"]


async def talk(sessions, agent, *, run_by=None, kind="run"):
    thread = operation()
    async with sessions() as session, session.begin():
        session.add(AgentConversationRow(thread_id=thread, instance_id=agent.id, requester_id=BEN, creation_id=operation(), kind="conversation"))
        if run_by:
            session.add(RunRow(run_id=operation(), thread_id=thread, user_id=run_by, operation_kind=kind))
    return thread


async def test_writing_to_it_takes_the_row_away_for_good(here):
    service, sessions, store = here
    agent = await shared(service, sessions, "Invoices")
    await talk(sessions, agent)
    await talk(sessions, agent, run_by=ALICE.subject_id)
    await talk(sessions, agent, run_by=BEN, kind="compaction")
    assert await names(service) == ["Invoices"], "opening it, or another's message, is not writing"

    await talk(sessions, agent, run_by=BEN)
    assert await names(service) == []
    async with sessions() as session, session.begin():
        await session.execute(delete(RunRow))
    assert await names(service) == [], "it stays used when the conversation goes"
    assert (await store.rows(BEN))[f"synth:{agent.id}"].used_at


async def admit(sessions, thread, person, **options):
    """A message admitted as the Gateway admits one."""
    runs = RunRepository(sessions, on_run_admitted=first_page.note_admitted)
    run = operation()
    await runs.create_thread_operation_atomic(run, thread_id=thread, owner_worker_id="here", lease_expires_at=None, user_id=person, **options)
    await runs.update_status(run, "success")


@pytest.mark.parametrize("state", ["read at once", "paused before the next read"])
async def test_an_admitted_message_takes_the_row_away_before_new_chat_is_read(here, monkeypatch, state):
    service, sessions, store = here
    monkeypatch.setattr(first_page, "FIRST_PAGE_READY", True)
    agent = await shared(service, sessions, "Invoices")
    thread = await talk(sessions, agent)

    await admit(sessions, thread, BEN)

    assert (await store.rows(BEN))[f"synth:{agent.id}"].used_at
    async with sessions() as session, session.begin():
        await session.execute(delete(RunRow))
        await session.execute(delete(AgentConversationRow))
    assert await names(service) == []


@pytest.mark.parametrize("sent", ["while closed", "by the owner", "as a reservation", "to the assistant"])
async def test_nothing_else_is_stored_at_admission(here, monkeypatch, sent):
    service, sessions, store = here
    monkeypatch.setattr(first_page, "FIRST_PAGE_READY", sent != "while closed")
    agent = await shared(service, sessions, "Invoices")
    thread = operation() if sent == "to the assistant" else await talk(sessions, agent)

    await admit(sessions, thread, ALICE.subject_id if sent == "by the owner" else BEN, **({"operation_kind": "compaction"} if sent == "as a reservation" else {}))

    assert await store.rows(BEN) == {} and await store.rows(ALICE.subject_id) == {}


async def test_a_message_and_a_counted_day_keep_one_row(here, monkeypatch):
    service, sessions, store = here
    monkeypatch.setattr(first_page, "FIRST_PAGE_READY", True)
    agent = await shared(service, sessions, "Invoices")
    await store.seen(BEN, TODAY, [f"synth:{agent.id}"])
    thread = await talk(sessions, agent)

    await admit(sessions, thread, BEN)
    first = (await store.rows(BEN))[f"synth:{agent.id}"]
    await admit(sessions, thread, BEN)

    assert first.days == (TODAY.isoformat(),) and first.used_at
    assert (await store.rows(BEN))[f"synth:{agent.id}"].used_at == first.used_at


async def test_where_no_synth_can_run_it_is_asked_once(here):
    service, sessions, _store = here
    for name in ("Invoices", "Minutes", "Stock"):
        await shared(service, sessions, name)
    asked = []

    async def probe(instance_id=None):
        asked.append(instance_id)
        return SimpleNamespace(execution="unavailable")

    service.execution_probe = probe

    assert await names(service) == [] and asked == [None]


async def test_only_so_many_synths_are_asked_about_one_by_one(here, monkeypatch):
    service, sessions, _store = here
    monkeypatch.setattr(first_page, "SYNTHS_ASKED", 2)
    for when in range(3):
        await shared(service, sessions, f"Synth {when}", when=when)
    asked = []

    async def probe(instance_id=None):
        asked.append(instance_id)
        return SimpleNamespace(execution="ready" if instance_id is None else "unavailable")

    service.execution_probe = probe

    assert await names(service) == [] and len(asked) == 3


async def test_the_row_stands_for_three_days(here):
    service, sessions, store = here
    agent = await shared(service, sessions, "Invoices")
    for passed in range(3):
        await store.seen(BEN, TODAY + timedelta(days=passed), [f"synth:{agent.id}"])

    assert await names(service, TODAY + timedelta(days=2)) == ["Invoices"]
    assert await names(service, TODAY + timedelta(days=3)) == []


async def test_what_was_shared_before_the_upgrade_has_no_row_for_those_who_were_here(here):
    service, sessions, _store = here
    await shared(service, sessions, "Old", when=-2)
    await shared(service, sessions, "New", when=2)
    assert await names(service) == ["New", "Old"]

    async with sessions() as session, session.begin():
        session.add(FirstPageRow(user_id=BEN, key=BEFORE, days=[], used_at=datetime(2026, 3, 1, 12, tzinfo=UTC)))

    assert await names(service) == ["New"]


async def test_a_day_is_counted_only_for_a_synth_that_is_theirs(here):
    service, sessions, store = here
    agent = await shared(service, sessions, "Invoices")
    other = await create(service, name="Private", sharing="private")

    assert await first_page.seen_synths(BEN, [f"synth:{agent.id}", f"synth:{other.id}", "synth:made-up"]) == {f"synth:{agent.id}"}


async def company(person="admin", day=TODAY, *, services=(), people=1, apps=()):
    async def connected():
        return list(services)

    async def counted():
        return people

    async def switched_on():
        return list(apps)

    return await first_page.company_row(person, day, connected=connected, people=counted, apps=switched_on)


@pytest_asyncio.fixture
async def administrators(here):
    _service, sessions, store = here
    async with sessions() as session, session.begin():
        session.add_all([UserRow(id="admin", email="admin@example.test", system_role="admin"), UserRow(id="other", email="other@example.test", system_role="admin")])
    return store


@pytest.mark.parametrize(
    "state",
    [
        {"services": [], "people": 1, "apps": []},
        {"services": ["Sample Mail"], "people": 1, "apps": []},
        {"services": [], "people": 3, "apps": []},
        {"services": [], "people": 1, "apps": ["Slack"]},
        {"services": ["Sample Mail", "Sample Pay"], "people": 4, "apps": ["Slack", "Discord"]},
    ],
)
async def test_the_company_row_says_what_is_done(administrators, state):
    assert await company(**state) == {"key": "company", **state}


async def test_a_fact_that_cannot_be_read_is_left_out(administrators):
    async def fails():
        raise RuntimeError("no answer")

    async def one():
        return 1

    assert await first_page.company_row("admin", TODAY, connected=fails, people=one, apps=fails) == {"key": "company", "services": None, "people": 1, "apps": None}


async def test_putting_the_page_away_is_for_one_administrator(administrators):
    await administrators.put_away("admin")

    assert await company() is None
    assert await company("other") is not None

    await administrators.bring_back("admin")
    assert await company() is not None


async def test_each_administrator_puts_the_page_away_on_all_their_devices_and_on_nobody_elses(administrators, monkeypatch):
    async def is_admin(request):
        return True

    async def person(request):
        return SimpleNamespace(id=request.headers["X-Signed-In"])

    async def nothing(*_):
        return []

    async def people():
        return 2

    async def agents(request):
        return None

    monkeypatch.setattr(first_page, "FIRST_PAGE_READY", True)
    monkeypatch.setattr(first_page, "page", nothing)
    monkeypatch.setattr(routes, "is_admin_user", is_admin)
    monkeypatch.setattr(routes, "get_current_user_from_request", person)
    monkeypatch.setattr(routes, "_agents", agents)
    monkeypatch.setattr(routes, "_company_facts", lambda request, owner, config: {"connected": nothing, "people": people, "apps": nothing})
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[routes.get_config] = lambda: None

    @app.middleware("http")
    async def session(request, call_next):
        request.state.auth_source = AUTH_SOURCE_SESSION
        return await call_next(request)

    def device(name):
        return AsyncClient(transport=ASGITransport(app=app), base_url="http://test", headers={"X-Signed-In": name, "X-Expected-User-Id": name})

    async def shown(client):
        """Whether the page counts as put away, and whether a new chat has its row."""
        page = await client.get("/api/first-page/company")
        chat = await client.get("/api/first-page", params={"day": datetime.now(UTC).date().isoformat()})
        return page.json()["away"], chat.json()["company"] is not None

    async with device("admin") as desk, device("admin") as phone, device("other") as others:
        assert (await desk.put("/api/first-page/company/away")).status_code == 204
        assert [await shown(client) for client in (desk, phone, others)] == [(True, False), (True, False), (False, True)]

        # Both away: one brings theirs back on the other device, and the other's stays away.
        assert (await others.put("/api/first-page/company/away")).status_code == 204
        assert (await phone.delete("/api/first-page/company/away")).status_code == 204
        assert [await shown(client) for client in (desk, phone, others)] == [(False, True), (False, True), (True, False)]


async def test_the_company_row_stands_for_three_days(administrators):
    for passed in range(3):
        await administrators.seen("admin", TODAY + timedelta(days=passed), ["company"])

    assert await company(day=TODAY + timedelta(days=2)) is not None
    assert await company(day=TODAY + timedelta(days=3)) is None


@pytest.mark.parametrize("administrator", [True, False], ids=["administrator", "colleague"])
async def test_only_an_administrators_answer_holds_anything_of_the_company(administrators, monkeypatch, administrator):
    asked = []

    async def is_admin(request):
        return administrator

    def facts(request, owner, config):
        async def read(value):
            asked.append(value)
            return value

        return {"connected": lambda: read(["Sample Mail"]), "people": lambda: read(2), "apps": lambda: read([])}

    async def agents(request):
        return None

    async def person(request):
        return SimpleNamespace(id="admin")

    async def rows(config, owner, day):
        return []

    monkeypatch.setattr(first_page, "FIRST_PAGE_READY", True)
    monkeypatch.setattr(first_page, "page", rows)
    monkeypatch.setattr(routes, "is_admin_user", is_admin)
    monkeypatch.setattr(routes, "_company_facts", facts)
    monkeypatch.setattr(routes, "_agents", agents)
    monkeypatch.setattr(routes, "get_current_user_from_request", person)
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[routes.get_config] = lambda: None

    @app.middleware("http")
    async def session(request, call_next):
        request.state.auth_source = AUTH_SOURCE_SESSION
        return await call_next(request)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test", headers={"X-Expected-User-Id": "admin"}) as client:
        answer = (await client.get("/api/first-page", params={"day": datetime.now(UTC).date().isoformat()})).json()

    company = {"key": "company", "services": ["Sample Mail"], "people": 2, "apps": []}
    assert answer == {"rows": [], "synths": [], "company": company if administrator else None}
    assert bool(asked) is administrator


async def test_the_companys_facts_are_what_the_pages_for_setting_up_show(here, monkeypatch):
    _service, sessions, _store = here
    async with sessions() as session, session.begin():
        await session.execute(update(UserRow).where(UserRow.id == BEN).values(released_at=datetime.now(UTC)))
    services = [
        {"name": "Sample Mail", "company": {"state": "connected"}},
        {"name": "Sample Pay", "company": {"state": "refused"}},
        {"name": "Sample Files", "company": None},
    ]

    def read_connections(service, user, administrator):
        assert (user, administrator) == ("admin", True)
        return {"services": services}

    async def providers(request):
        app = channel_connections.ChannelProviderResponse
        of = dict(provider="sample", connectable=True, personal_binding_enabled=True, auth_mode="code", connection_status="not_connected")
        return SimpleNamespace(
            providers=[
                app(display_name="On", enabled=True, configured=True, switched_on=True, **of),
                app(display_name="Off", enabled=True, configured=True, switched_on=False, **of),
                app(display_name="Set up", enabled=True, configured=True, **of),
                app(display_name="Not set up", enabled=True, configured=False, **of),
            ]
        )

    monkeypatch.setattr(accounts, "read_connections", read_connections)
    monkeypatch.setattr(channel_connections, "get_channel_providers", providers)
    monkeypatch.setattr(routes, "telegram_feature", lambda app, config: None)
    monkeypatch.setattr(routes, "get_session_factory", lambda: sessions)
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(connection_service=SimpleNamespace(store=SimpleNamespace(sessions=sessions)))))

    facts = routes._company_facts(request, "admin", None)

    assert await facts["connected"]() == ["Sample Mail"]
    assert await facts["people"]() == 1, "a released account holds no seat"
    assert await facts["apps"]() == ["On", "Set up"]


@pytest.mark.parametrize("bots", ["ready", "switched off", "not set up", "none"])
async def test_telegrams_own_switch_counts(here, monkeypatch, bots):
    async def providers(request):
        return SimpleNamespace(providers=[])

    features = {
        "ready": TelegramFeature(enabled=True, bots="ready"),
        "switched off": TelegramFeature(enabled=True, bots="unavailable", reason="off"),
        "not set up": TelegramFeature(enabled=False, bots="unavailable"),
        "none": None,
    }
    monkeypatch.setattr(channel_connections, "get_channel_providers", providers)
    monkeypatch.setattr(routes, "telegram_feature", lambda app, config: features[bots])
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))

    assert await routes._company_facts(request, "admin", None)["apps"]() == (["Telegram"] if bots == "ready" else [])


async def test_services_are_unknown_where_they_are_not_stored(here, monkeypatch):
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(connection_service=None)))

    assert await routes._company_facts(request, "admin", None)["connected"]() is None

    request.app.state.connection_service = SimpleNamespace(store=SimpleNamespace(sessions=None))
    assert await routes._company_facts(request, "admin", None)["connected"]() is None


@pytest.mark.parametrize("administrator", [True, False], ids=["administrator", "colleague"])
async def test_the_page_for_setting_up_is_an_administrators(administrators, monkeypatch, administrator):
    async def is_admin(request):
        return administrator

    async def person(request):
        return SimpleNamespace(id="admin")

    async def people():
        return 3

    monkeypatch.setattr(first_page, "FIRST_PAGE_READY", True)
    monkeypatch.setattr(routes, "is_admin_user", is_admin)
    monkeypatch.setattr(routes, "get_current_user_from_request", person)
    monkeypatch.setattr(routes, "_company_facts", lambda request, owner, config: {"people": people})
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[routes.get_config] = lambda: None

    @app.middleware("http")
    async def session(request, call_next):
        request.state.auth_source = AUTH_SOURCE_SESSION
        return await call_next(request)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test", headers={"X-Expected-User-Id": "admin"}) as client:
        before = await client.get("/api/first-page/company")
        await administrators.put_away("admin")
        after = await client.get("/api/first-page/company")

    if administrator:
        assert (before.json(), after.json()) == ({"away": False, "people": 3}, {"away": True, "people": 3})
    else:
        assert (before.status_code, after.status_code) == (403, 403)
