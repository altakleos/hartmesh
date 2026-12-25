"""Two things at once with the provider's app: people, administrators, renewals and processes of the Gateway."""

import asyncio
import time
from multiprocessing import get_context
from threading import Event
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import sessionmaker
from support.provider_app import SETTINGS, build
from support.provider_app_company import BOTH_DATABASES, Company, open_database, own_app
from support.provider_app_company import company as company
from support.provider_app_company import database as database
from support.service_endpoint_stub import route_service_stubs
from support.sign_in_service_stub import UNAVAILABLE, until

from deerflow.mcp import service_connections, service_credentials
from deerflow.persistence.service_connections.model import ServiceConnectionRow
from deerflow.persistence.service_connections.sql import ServiceConnectionRepository

pytestmark = [pytest.mark.asyncio, BOTH_DATABASES]


@pytest.mark.parametrize("answer", ["fresh tokens", "a refusal"])
async def test_the_late_answer_to_a_renewal_does_not_touch_a_new_sign_in(company, database, answer):
    here = company()
    here.signer.rotates = True
    await here.connect("ana")
    tool = await here.tool("ana")
    here.end_access("ana")
    if answer == "a refusal":
        here.signer.maker = "refuses the person"
    with here.signer.holding("refresh_token") as renewal:
        renewing = asyncio.create_task(here.use(tool, "ana"))
        await until(renewal.reached.is_set)
        here.signer.maker = "works"
        assert await here.connect("ana") == "reconnected"
        new = here.tokens("ana")
    assert await renewing is None, "The call goes on with the new access."
    row = here.row("ana")
    assert here.tokens("ana") == new
    assert (row.state, row.client_origin, row.refresh_lease_owner) == ("connected", "provider", None)
    here.end_access("ana")
    assert await here.call("ana") is None


async def test_a_renewal_under_way_does_not_bring_back_a_disconnected_account(company, database):
    here = company()
    await here.connect("ana")
    tool = await here.tool("ana")
    here.end_access("ana")
    with here.signer.holding("refresh_token") as renewal:
        renewing = asyncio.create_task(here.use(tool, "ana"))
        await until(renewal.reached.is_set)
        assert await here.disconnect("ana") is None
    assert (await renewing).reason == "removed" and here.row("ana") is None


async def test_calls_at_once_renew_once(company, database):
    here = company()
    here.signer.rotates = True
    await here.connect("ana")
    tool = await here.tool("ana")
    here.end_access("ana")
    here.signer.slow["refresh_token"] = 0.3
    assert await asyncio.gather(*(here.use(tool, "ana") for _ in range(4))) == [None] * 4
    assert len(here.signer.requests_to("/fennel/token")) == 2


@pytest.mark.parametrize("what", ["calls", "discoveries"])
async def test_everybody_goes_on_with_access_that_counts_while_the_sign_in_service_hangs(company, database, monkeypatch, what):
    here = company()
    monkeypatch.setattr(service_connections, "_CACHE_SECONDS", 0)
    await here.connect("ana")
    tool = await here.tool("ana")
    # The real times, five times as fast.
    monkeypatch.setattr(service_credentials, "REFRESH_SECONDS", 2)
    monkeypatch.setattr(service_credentials, "LEASE_WAIT_SECONDS", 2.4)
    monkeypatch.setattr(service_connections, "DISCOVERY_SECONDS", 4)
    here.change("ana", access_expires_at=time.time() + 58)
    here.signer.slow["refresh_token"] = 30
    if what == "calls":
        assert await asyncio.gather(*(here.use(tool, "ana") for _ in range(3))) == [None] * 3
    else:
        assert [found.name for found in await asyncio.gather(*(here.tool("ana") for _ in range(3)))] == [tool.name] * 3


async def test_a_new_sign_in_without_an_end_counts_after_a_renewal_that_failed(company, database):
    here = company()
    await here.connect("ana")
    tool = await here.tool("ana")
    here.change("ana", access_expires_at=time.time() + 40)
    here.signer.answer["refresh_token"] = UNAVAILABLE
    with here.signer.holding("refresh_token") as renewal:
        calling = asyncio.create_task(here.use(tool, "ana"))
        await until(renewal.reached.is_set)
        here.signer.expires_in = None
        assert await here.connect("ana") == "reconnected" and here.row("ana").access_expires_at is None
    assert await calling is None


@pytest.mark.parametrize("own", [False, True])
async def test_a_call_that_is_stopped_keeps_the_new_renewal_token(company, database, monkeypatch, own):
    """The old one is of no use any more, so what the service answered is saved before anybody else may renew."""
    here = company(own=own)
    here.signer.rotates = here.vendor.rotate_refresh = True
    await here.connect("ana")
    tool = await here.tool("ana")
    here.end_access("ana")
    before, saving, go_on, finish = here.tokens("ana"), Event(), Event(), service_credentials._finish

    def slowly(*args):
        saving.set()
        assert go_on.wait(20)
        return finish(*args)

    monkeypatch.setattr(service_credentials, "_finish", slowly)
    calling = asyncio.create_task(here.use(tool, "ana"))
    assert await asyncio.to_thread(saving.wait, 10)
    calling.cancel()
    go_on.set()
    with pytest.raises(asyncio.CancelledError):
        await calling
    assert here.tokens("ana")[1] != before[1]
    assert await here.call("ana") is None and here.row("ana").state == "connected"


async def test_two_people_and_the_company_come_back_at_the_same_moment(company, database):
    here = company()
    people = [("ana", "personal"), ("ben", "personal"), ("dora", "company")]
    backs = [await here.browse(await here.begin(person, scope=scope)) for person, scope in people]
    here.signer.slow["authorization_code"] = 0.2
    await asyncio.gather(*(here.come_back(person, back) for (person, _), back in zip(people, backs, strict=True)))
    assert [(await here.outcome(person))["outcome"] for person, _ in people] == ["connected"] * 3
    assert len({here.tokens(owner) for owner in ("ana", "ben", None)}) == 3
    assert [await here.call(owner) for owner in ("ana", "ben", None)] == [None] * 3


async def test_a_sign_in_ends_with_the_app_it_began_with_when_the_own_one_is_saved_meanwhile(company, database):
    here = company()
    back = await here.browse(await here.begin("ana"))
    with here.sessions.begin() as session:
        session.add(own_app(here.service.catalog.entry(here.slug)))
    await here.come_back("ana", back)
    assert (await here.outcome("ana"))["outcome"] == "connected"
    assert here.row("ana").client_origin == "provider" and await here.call("ana") is None
    # The next sign-in is the own app's, and both kinds stand side by side.
    assert await here.connect("ben") == "connected" and here.row("ben").client_origin == "own"
    for person in ("ana", "ben"):
        here.end_access(person)
        assert await here.call(person) is None
    assert [form["grant_type"] for form in here.signer.requests_to("/fennel/token")] == ["authorization_code", "refresh_token"]


async def test_a_sign_in_is_saved_only_when_nobody_decides_about_the_client(company, database):
    """Whoever changes something for a client holds it, also while it has no row. Then one comes first."""
    here = company()
    back = await here.browse(await here.begin("ana"))
    # Its first step reads and marks the pending sign-in; the change begins while the service answers.
    with here.signer.holding("authorization_code") as exchange, here.sessions.begin() as session:
        ending = asyncio.create_task(here.come_back("ana", back))
        await until(exchange.reached.is_set)
        if session.get_bind().dialect.name == "sqlite":
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
        ServiceConnectionRepository(session).hold_client(here.key)
        exchange.go_on.set()
        finished, _ = await asyncio.wait((ending,), timeout=1.5)
        assert not finished and here.row("ana") is None
    await ending
    assert (await here.outcome("ana"))["outcome"] == "connected"


async def test_the_end_of_a_sign_in_takes_the_person_then_the_client_then_the_connection(company, database):
    """Whoever takes them in this order never waits for somebody who waits for them."""
    if database.dialect.name == "sqlite":
        pytest.skip("SQLite has one writer at a time.")
    here = company()
    await here.connect("ana")
    back = await here.browse(await here.begin("ana"))

    def free(key):
        with here.sessions.begin() as session:
            return session.scalar(sa.text("SELECT pg_try_advisory_xact_lock(hashtext(:key))"), {"key": key})

    async def come_back():
        """Up to the answer of the service, so that whatever is held from now on is held at the end."""
        with here.signer.holding("authorization_code") as exchange:
            ending = asyncio.create_task(here.come_back("ana", back))
            await until(exchange.reached.is_set)
        return ending

    with here.sessions.begin() as session:
        session.execute(sa.select(ServiceConnectionRow.id).with_for_update()).all()
        ending = await come_back()
        await until(lambda: not free("agent-personal:ana") and not free("connection-client:fennel"))
        finished, _ = await asyncio.wait((ending,), timeout=0.5)
        assert not finished, "It waits for the connection, and holds the person and the client already."
        assert [free(key) for key in ("agent-personal:ana", "connection-client:fennel", "agent-personal:ben", "connection-client:moss")] == [False, False, True, True]
    await ending
    assert (await here.outcome("ana"))["outcome"] == "reconnected"

    # Kept from the client, it does not hold the connection.
    back = await here.browse(await here.begin("ana"))
    with here.sessions.begin() as session:
        ServiceConnectionRepository(session).hold_client(here.key)
        ending = await come_back()
        await until(lambda: not free("agent-personal:ana"))
        finished, _ = await asyncio.wait((ending,), timeout=0.5)
        assert not finished and not free("agent-personal:ana")
        assert len(session.execute(sa.select(ServiceConnectionRow.id).with_for_update(nowait=True)).all()) == 1
    await ending


def _process(url, pack, routes, slug, gate, result, back):
    """Another Gateway process on the same database."""
    engine = open_database(url)
    try:
        with pytest.MonkeyPatch.context() as monkeypatch:
            route_service_stubs(monkeypatch, *(SimpleNamespace(host=host, port=port) for host, port in routes))
            sessions = sessionmaker(engine, expire_on_commit=False)
            service = build(pack, sessions, settings=SETTINGS)
            service_connections.set_connection_store(service.store)
            here = Company(service, sessions, slug, None, None, None)
            gate.wait(timeout=60)
            if back:
                asyncio.run(here.come_back("ana", back))
                result.put(None)
            else:
                refused = asyncio.run(here.call("ana"))
                result.put(refused and refused.reason)
    finally:
        engine.dispose()


async def _two_processes(here, database, back=None):
    context = get_context("spawn")
    gate, result = context.Barrier(2), context.Queue()
    url = database.url.render_as_string(hide_password=False)
    routes = [("sign-in.example.test", here.signer.port), ("fern-mail.example.test", here.vendor.port)]
    workers = [context.Process(target=_process, args=(url, here.service.catalog.report.source, routes, here.slug, gate, result, back)) for _ in range(2)]
    try:
        for worker in workers:
            worker.start()
        for worker in workers:
            await asyncio.to_thread(worker.join, 75)
            assert worker.exitcode == 0
        return [result.get(timeout=3) for _ in workers]
    finally:
        for worker in workers:
            if worker.is_alive():
                worker.terminate()
                worker.join(5)
        result.close()


async def test_two_processes_renew_once_and_both_use_it(company, database):
    here = company()
    here.signer.rotates = True
    await here.connect("ana")
    here.end_access("ana")
    here.signer.slow["refresh_token"] = 0.5
    assert await _two_processes(here, database) == [None, None]
    assert [form["grant_type"] for form in here.signer.requests_to("/fennel/token")] == ["authorization_code", "refresh_token"]
    assert here.row("ana").version == 2


async def test_two_processes_given_the_same_code_exchange_it_once(company, database):
    here = company()
    back = await here.browse(await here.begin("ana"))
    here.signer.slow["authorization_code"] = 0.3
    await _two_processes(here, database, back)
    assert len(here.signer.requests_to("/fennel/token")) == 1
    assert (await here.outcome("ana"))["outcome"] == "connected" and here.row("ana").version == 1
