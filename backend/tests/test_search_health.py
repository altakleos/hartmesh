import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import pytest_asyncio
from test_web_search_keys import store as store

from app.gateway.provider_keys.search_health import Health, Target
from deerflow.community.search_runtime import SearchResult
from deerflow.persistence.company_models import CompanyModelCheck, SearchHealth

OK = SearchResult("ok")
LIMIT = SearchResult("limit", 429, "limit_reached")
REFUSED = SearchResult("refused", 401, "key_refused")
OFFLINE = SearchResult("no_answer")
BUSY = SearchResult("busy")
START = datetime(2026, 4, 1, tzinfo=UTC)


class Fixture:
    def __init__(self):
        self.now = START
        self.calls = 0
        self.result = OK
        self.gate = asyncio.Event()
        self.gate.set()

    async def check(self):
        self.calls += 1
        await self.gate.wait()
        return self.result

    async def start(self, store):
        monitor = Health(store, SimpleNamespace(model_policy={}), clock=lambda: self.now)
        await monitor.load([self.target, self.builtin])
        return monitor


@pytest_asyncio.fixture
async def service(store):
    async with store.kw["bind"].begin() as connection:
        await connection.run_sync(SearchHealth.__table__.create)
        await connection.run_sync(CompanyModelCheck.__table__.create)
    s = Fixture()
    s.target = Target("company:cloud", "key-version-1", s.check)
    s.builtin = Target("builtin", "local", s.check)
    s.health = await s.start(store)
    return s


@pytest.mark.asyncio
async def test_confirmation_uses_matching_sign_and_single_flight(service):
    s = service
    s.result = REFUSED
    await s.health.observe(s.target, LIMIT)
    await s.health.drain()
    assert s.health.get(s.target) is None
    s.result = LIMIT
    s.gate.clear()
    await asyncio.gather(*(s.health.observe(s.target, LIMIT) for _ in range(20)))
    s.gate.set()
    await s.health.drain()
    assert s.calls == 2
    state = s.health.get(s.target)
    assert (state.kind, state.since, state.wait) == ("at_limit", START, 10)


@pytest.mark.asyncio
async def test_due_check_doubles_to_cap_across_restarts_and_manual_failure_does_not_delay(service, store):
    s = service
    s.result = LIMIT
    await s.health.observe(s.target, LIMIT)
    await s.health.drain()
    health = await s.start(store)
    before = health.get(s.target)
    s.now += timedelta(minutes=5)
    await health.manual(s.target)
    assert health.get(s.target) == before
    for expected in [20, 40, 60, 60]:
        s.now = health.get(s.target).due - timedelta(seconds=1)
        health.due(s.target)
        await health.drain()
        count = s.calls
        s.now += timedelta(seconds=1)
        health.due(s.target)
        await health.drain()
        assert s.calls == count + 1
        assert health.get(s.target).wait == expected
        assert health.get(s.target).since == START
    s.result = OK
    await health.manual(s.target)
    assert (await s.start(store)).get(s.target) is None


@pytest.mark.asyncio
async def test_no_state_from_an_unsigned_refusal_or_waiting_for_capacity(service):
    s = service
    for outcome in [SearchResult("refused", 401), SearchResult("limit", 429), BUSY, OK]:
        await s.health.observe(s.target, outcome)
    await s.health.observe(s.builtin, BUSY)
    await s.health.drain()
    assert s.calls == 0
    assert s.health.get(s.target) is None
    assert s.health.get(s.builtin) is None


@pytest.mark.asyncio
async def test_replacing_key_makes_pending_result_obsolete(service, store):
    s = service
    s.gate.clear()
    s.result = REFUSED
    await s.health.observe(s.target, REFUSED)
    await asyncio.sleep(0)
    previous = s.target
    s.target = Target("company:cloud", "key-version-2", s.check)
    await s.health.load([s.target, s.builtin])
    s.gate.set()
    await s.health.drain()
    assert s.health.get(previous) is None
    assert (await s.start(store)).get(s.target) is None


@pytest.mark.asyncio
async def test_builtin_is_only_marked_after_a_failed_probe(service):
    s = service
    s.result = OK
    await s.health.observe(s.builtin, OFFLINE)
    await s.health.drain()
    assert s.health.get(s.builtin) is None
    s.result = SearchResult("server")
    await s.health.observe(s.builtin, SearchResult("refused", 403))
    await s.health.drain()
    state = s.health.get(s.builtin)
    assert state.kind == "not_answering"
    assert state.wait == 2
    await s.health.observe(s.builtin, OK)
    await s.health.drain()
    assert s.health.get(s.builtin) == state
    s.now = state.due
    s.result = BUSY
    s.health.due(s.builtin)
    await s.health.drain()
    assert s.health.get(s.builtin) == state
    s.result = OK
    s.health.due(s.builtin)
    await s.health.drain()
    assert s.health.get(s.builtin) is None


@pytest.mark.asyncio
async def test_manual_check_drops_a_retired_target_while_waiting_for_capacity(service, monkeypatch):
    from app.gateway.provider_keys import company

    async def reserve(*args):
        await service.health.load([service.builtin])

    monkeypatch.setattr(company, "reserve_check", reserve)
    with pytest.raises(company.Conflict, match="changed"):
        await service.health.manual(service.target)
    assert service.calls == 0
