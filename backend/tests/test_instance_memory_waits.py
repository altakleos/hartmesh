"""Using an instance's memory waits for no thread and no connection that it holds itself.

A small bakery: Alice owns the instance "Orders", which Bob works with too. The
person behind every request is looked up as the Gateway does it, in the accounts.
"""

import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace

import _storage_spaces_test_support
import httpx
import pytest
import pytest_asyncio
from _storage_spaces_test_support import operation
from sqlalchemy import event
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool
from test_agent_conversation_http import app_for
from test_agent_instance_memory import backend, setup_memory
from test_agent_instances import create, make_instances
from test_agent_instances import instances as instances

from app.gateway.auth.repositories.sqlite import SQLiteUserRepository
from app.gateway.storage_spaces import human_lookup
from deerflow.agent_instances import memory as instance_memory
from deerflow.agent_instances.contract import AgentDenied
from deerflow.agent_instances.memory import _bridge
from deerflow.config import app_config, memory_config
from deerflow.config.app_config import AppConfig
from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER
from deerflow.persistence.user.access import DisabledIdentityRow
from deerflow.persistence.user.model import UserRow
from deerflow.spaces.contract import InvalidPrincipal, PrincipalRef
from deerflow.utils import file_io

# Real accounts have such ids.
ALICE, BOB = PrincipalRef("human", "a11ce000-0000-4000-8000-000000000001"), PrincipalRef("human", "b0b00000-0000-4000-8000-000000000002")
PERMISSIONS = ["agents:read", "agents:write", "memory:read", "memory:write"]


async def installation(instances, tmp_path, monkeypatch):
    """Alice's instance, its memory, the real accounts of the two people and Alice's browser."""
    from app.gateway.routers import agent_instances as routes

    config = AppConfig.model_validate({"sandbox": {"use": "deerflow.sandbox.local:LocalSandboxProvider"}})
    monkeypatch.setattr(app_config, "_app_config", config)
    monkeypatch.setattr(app_config, "_app_config_is_custom", True)
    monkeypatch.setattr(memory_config, "_memory_config", config.memory)
    agents, authority, threads, sf, memory = await setup_memory(instances)
    agents.memory_service = memory
    async with sf() as session, session.begin():
        session.add_all([UserRow(id=ALICE.subject_id, email="alice@example.com"), UserRow(id=BOB.subject_id, email="bob@example.com")])
    human = human_lookup(SQLiteUserRepository(sf))
    monkeypatch.setattr(agents.directory, "human", human)
    monkeypatch.setattr(agents.files.registry._resolver, "_human", human)
    agent = await create(agents, actor=ALICE, name="Orders", shared_with=BOB)
    base = backend(tmp_path)
    monkeypatch.setattr(routes, "_get_host_memory_manager", lambda: base)
    app = app_for(agents, authority, threads, monkeypatch, actor=ALICE, permissions=PERMISSIONS)

    async def ask(method, path="", **options):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url="http://test", cookies={"access_token": "fixture"}) as client:
            return await client.request(method, f"/api/agent-instances/{agent.id}/memory{path}", **options)

    async def bobs_run():
        chat = await authority.create(actor=BOB, instance_id=agent.id, creation_id=operation())
        execution = await authority.execution(actor=BOB, thread_id=chat["thread_id"])
        return await memory.bind(actor=BOB, instance_id=agent.id, execution=execution)

    return SimpleNamespace(agents=agents, authority=authority, sf=sf, memory=memory, agent=agent, base=base, ask=ask, bobs_run=bobs_run, engine=sf.kw["bind"])


@pytest.fixture
def small_pools(monkeypatch):
    """Give the file pool, and the loop's default pool if asked, this many threads.

    What still waits when the test ends is cancelled, so that a deadlock fails its test and holds nothing after it.
    """
    made, loops = [], []

    def install(files, default=None):
        pool = ThreadPoolExecutor(files, thread_name_prefix="small-file-pool")
        made.append(pool)
        monkeypatch.setattr(file_io, "_FILE_IO_EXECUTOR", pool)
        if default is not None:
            pool = ThreadPoolExecutor(default, thread_name_prefix="small-default-pool")
            made.append(pool)
            loops.append(asyncio.get_running_loop())
            loops[-1].set_default_executor(pool)

    yield install
    for loop in loops:
        loop.set_default_executor(ThreadPoolExecutor())
    for pool in made:
        pool.shutdown(wait=False, cancel_futures=True)


async def every_route(host):
    """Each route of the memory once; every one answers within the limit."""

    async def answer(method, path="", expected=200, **options):
        response = await asyncio.wait_for(host.ask(method, path, **options), 15)
        assert response.status_code == expected, response.text
        return response.json() if response.content else None

    assert (await answer("GET"))["facts"] == []
    made = (await answer("POST", "/facts", 201, json={"content": "The rye loaves are for Friday"}))["fact_id"]
    changed = await answer("PATCH", f"/facts/{made}", json={"content": "The rye loaves are for Saturday"})
    assert [fact["content"] for fact in changed["facts"]] == ["The rye loaves are for Saturday"]
    exported = await answer("GET", "/export")
    assert (await answer("DELETE", f"/facts/{made}"))["facts"] == []
    assert len((await answer("POST", "/import", json={"document": exported}))["facts"]) == 1
    await answer("DELETE", "/profile", 204)
    assert len((await answer("GET"))["facts"]) == 1
    assert (await answer("DELETE"))["facts"] == []


# ── Threads ───────────────────────────────────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize("default", [None, 1])
async def test_every_memory_route_answers_with_a_single_thread_in_the_pools(instances, tmp_path, monkeypatch, small_pools, default):
    host = await installation(instances, tmp_path, monkeypatch)
    small_pools(1, default)
    await every_route(host)


@pytest_asyncio.fixture(params=["never kept", "always replaced"])
async def postgres_by_name(tmp_path, request, monkeypatch):
    """``instances`` on PostgreSQL at a host name, where each use of the database opens a connection of its own."""
    kept = {"poolclass": NullPool} if request.param == "never kept" else {"pool_recycle": 0}

    def engine(url, **options):
        url = make_url(url)
        # An address needs no lookup of its name, and a lookup is what takes a thread of the default pool.
        return create_async_engine(url.set(host="localhost") if url.host in ("127.0.0.1", "::1") else url, **options, **kept)

    monkeypatch.setattr(_storage_spaces_test_support, "create_async_engine", engine)
    async for made in make_instances(tmp_path, SimpleNamespace(param="postgres"), monkeypatch):
        yield made


@pytest.mark.asyncio
async def test_a_memory_route_leaves_the_default_pool_to_the_connection_it_needs(postgres_by_name, tmp_path, monkeypatch, small_pools):
    host = await installation(postgres_by_name, tmp_path, monkeypatch)
    small_pools(1, 1)
    await every_route(host)


@pytest.mark.asyncio
async def test_many_reads_at_once_all_answer_and_other_file_work_runs_meanwhile(instances, tmp_path, monkeypatch, small_pools):
    host = await installation(instances, tmp_path, monkeypatch)
    small_pools(4, 1)
    reads = [asyncio.create_task(host.ask("GET")) for _ in range(40)]
    other = 0
    async with asyncio.timeout(60):
        while not all(read.done() for read in reads):
            assert await file_io.run_file_io(lambda: "her files") == "her files"
            assert await asyncio.to_thread(lambda: "her files") == "her files"
            other += 1
            await asyncio.sleep(0.01)
    assert other and [read.result().status_code for read in reads] == [200] * 40


@pytest.mark.asyncio
@pytest.mark.parametrize("instances", ["sqlite"], indirect=True)
@pytest.mark.parametrize("moment", ["while it runs", "before its thread"])
async def test_a_change_is_completed_when_the_request_is_cancelled(instances, tmp_path, monkeypatch, moment):
    host = await installation(instances, tmp_path, monkeypatch)
    pool = ThreadPoolExecutor(1)
    monkeypatch.setattr(instance_memory, "_MEMORY_CALLS", pool)
    entered, release, queued = threading.Event(), threading.Event(), asyncio.Event()
    if moment == "before its thread":
        pool.submit(release.wait, 20)
        original = instance_memory.run_memory_call

        async def noticed(*args, **kwargs):
            queued.set()
            return await original(*args, **kwargs)

        monkeypatch.setattr("app.gateway.routers.agent_instances.run_memory_call", noticed)
    else:
        create_fact = type(host.base).create_fact

        def held(*args, **kwargs):
            entered.set()
            assert release.wait(20)
            return create_fact(*args, **kwargs)

        monkeypatch.setattr(type(host.base), "create_fact", held)
    request = asyncio.create_task(host.ask("POST", "/facts", json={"content": "Sunday is baking day"}))
    try:
        await asyncio.wait_for(queued.wait() if moment == "before its thread" else asyncio.to_thread(entered.wait, 10), 15)
        await asyncio.sleep(0.05)
        request.cancel()
        await asyncio.sleep(0.05)
        assert not request.done()
    finally:
        release.set()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(request, 15)
    assert [fact["content"] for fact in (await host.ask("GET")).json()["facts"]] == ["Sunday is baking day"]


# ── Database connections ──────────────────────────────────────────────────


@asynccontextmanager
async def most_connections(engine):
    """How many connections of the pool were out at once, as ``.peak``."""
    count = SimpleNamespace(out=0, peak=0)

    def checkout(*_):
        count.out += 1
        count.peak = max(count.peak, count.out)

    def checkin(*_):
        count.out -= 1

    event.listen(engine.sync_engine, "checkout", checkout)
    event.listen(engine.sync_engine, "checkin", checkin)
    try:
        yield count
    finally:
        event.remove(engine.sync_engine, "checkout", checkout)
        event.remove(engine.sync_engine, "checkin", checkin)


@pytest.mark.asyncio
@pytest.mark.parametrize("use", ["the owner's route", "a run for somebody else"])
async def test_the_check_of_a_memory_asks_for_no_second_connection(instances, tmp_path, monkeypatch, use):
    host = await installation(instances, tmp_path, monkeypatch)
    storage = await host.bobs_run()
    async with most_connections(host.engine) as connections:
        if use == "the owner's route":
            assert (await host.ask("GET")).status_code == 200
        else:
            assert (await asyncio.to_thread(storage.load, storage.scope.agent_name))["facts"] == []
    assert connections.peak == 1


@pytest_asyncio.fixture
async def one_connection(tmp_path, monkeypatch):
    """``instances`` on PostgreSQL, with room for a single connection."""

    def engine(url, **options):
        # The first engine only makes and drops the schema.
        return create_async_engine(url, **options, pool_size=1, max_overflow=0, pool_timeout=3)

    monkeypatch.setattr(_storage_spaces_test_support, "create_async_engine", engine)
    async for made in make_instances(tmp_path, SimpleNamespace(param="postgres"), monkeypatch):
        yield made


@pytest.mark.asyncio
async def test_a_memory_is_read_with_a_single_database_connection(one_connection, tmp_path, monkeypatch):
    host = await installation(one_connection, tmp_path, monkeypatch)
    answers = await asyncio.wait_for(asyncio.gather(*(host.ask("GET") for _ in range(5))), 30)
    assert [answer.status_code for answer in answers] == [200] * 5
    storage = await host.bobs_run()
    assert (await asyncio.wait_for(asyncio.to_thread(storage.load, storage.scope.agent_name), 15))["facts"] == []


async def turn_off(host, person):
    async with host.sf() as session, session.begin():
        session.add(DisabledIdentityRow(issuer=LOCAL_ACCOUNT_ISSUER, subject=person, disabled_at=datetime.now(UTC)))


async def bound(host, use):
    """The memory as somebody holds it who was let in a moment ago, and whose account is turned off next."""
    if use == "the owner's route":
        return await host.memory.bind(actor=ALICE, instance_id=host.agent.id, management_write=True), ALICE.subject_id
    return await host.bobs_run(), (ALICE if use == "a run, its owner gone" else BOB).subject_id


USES = ["the owner's route", "a run, its owner gone", "a run, its person gone"]


@pytest.mark.asyncio
@pytest.mark.parametrize("use", USES)
async def test_an_account_turned_off_after_the_binding_ends_the_use_of_the_memory(instances, tmp_path, monkeypatch, use):
    host = await installation(instances, tmp_path, monkeypatch)
    storage, person = await bound(host, use)
    await asyncio.to_thread(storage.load, storage.scope.agent_name)
    await turn_off(host, person)
    # Of the person the storage registry asks first, and of the owner of a run's instance too.
    with pytest.raises((AgentDenied, InvalidPrincipal)):
        await asyncio.to_thread(storage.load, storage.scope.agent_name)


@asynccontextmanager
async def after_the_registrys_own_checks(host, monkeypatch, then):
    """Do ``then`` once the storage registry has let the person pass, inside the transaction of the memory's check."""
    registry = host.agents.files.registry
    admitted = registry.admitted

    @asynccontextmanager
    async def passed(**options):
        async with admitted(**options) as held:
            await then()
            yield held

    with monkeypatch.context() as patched:
        patched.setattr(registry, "admitted", passed)
        yield


@pytest.mark.asyncio
@pytest.mark.parametrize("use", USES)
async def test_the_memory_makes_its_own_check_of_the_person_and_of_the_owner(instances, tmp_path, monkeypatch, use):
    host = await installation(instances, tmp_path, monkeypatch)
    storage, person = await bound(host, use)
    human, asked = host.agents.directory.human, []

    def answering(original):
        async def answer(reference, *args, **options):
            asked.append(reference.subject_id)
            if original is human.departed:
                return reference.subject_id == person
            return None if reference.subject_id == person else await original(reference, *args, **options)

        return answer

    changed = answering(human)
    changed.in_session, changed.departed = answering(human.in_session), answering(human.departed)

    async def refuse_from_now_on():
        monkeypatch.setattr(host.agents.directory, "human", changed)

    async with after_the_registrys_own_checks(host, monkeypatch, refuse_from_now_on):
        with pytest.raises(AgentDenied, match="owner of this instance" if use == "a run, its owner gone" else "current human identity"):
            await asyncio.to_thread(storage.load, storage.scope.agent_name)
    assert person in asked


@pytest.mark.asyncio
@pytest.mark.parametrize("instances", ["postgres"], indirect=True)
@pytest.mark.parametrize("use", USES)
async def test_an_account_turned_off_while_the_check_runs_is_seen_by_it(instances, tmp_path, monkeypatch, use):
    """The check reads the accounts as they are at that moment, not as they were when its transaction began."""
    host = await installation(instances, tmp_path, monkeypatch)
    storage, person = await bound(host, use)
    async with after_the_registrys_own_checks(host, monkeypatch, lambda: turn_off(host, person)):
        with pytest.raises(AgentDenied):
            await asyncio.to_thread(storage.load, storage.scope.agent_name)


# ── The five waits refuse file-pool threads ───────────────────────


async def refused_in_the_file_pool(call):
    with pytest.raises(file_io.FileWorkerCannotWait):
        await asyncio.wait_for(file_io.run_file_io(call), 5)


def test_the_refusal_is_no_ordinary_one():
    from deerflow.agent_instances.connection_tools import ConnectionRefused

    assert issubclass(file_io.FileWorkerCannotWait, RuntimeError)
    assert not issubclass(file_io.FileWorkerCannotWait, (AgentDenied, ConnectionRefused, ValueError, OSError))


@pytest.mark.asyncio
@pytest.mark.parametrize("loop", ["the host's", "none"])
async def test_the_bridge_of_a_memory_refuses_a_thread_of_the_file_pool_and_closes_the_work(loop):
    ran = []

    async def work():
        ran.append(True)
        return "answer"

    coroutine, host = work(), asyncio.get_running_loop() if loop == "the host's" else None
    await refused_in_the_file_pool(lambda: _bridge(host, coroutine))
    assert coroutine.cr_frame is None and not ran
    if host is not None:
        assert await asyncio.to_thread(_bridge, host, work()) == "answer"


@pytest.mark.asyncio
@pytest.mark.parametrize("instances", ["sqlite"], indirect=True)
async def test_a_run_waits_for_its_host_on_any_thread_but_one_of_the_file_pool(instances, tmp_path, monkeypatch):
    from dataclasses import replace

    from deerflow.agent_instances.presentation import _observed_metadata

    host = await installation(instances, tmp_path, monkeypatch)
    execution = (await host.bobs_run()).scope.execution
    assert await asyncio.to_thread(execution.validate_sync) is None
    assert await asyncio.to_thread(execution.owner_now_sync) == ALICE.subject_id
    # Also where each would have answered or refused in another way.
    for run in (execution, replace(execution, owner_loop=None)):
        await refused_in_the_file_pool(run.validate_sync)
        await refused_in_the_file_pool(run.owner_now_sync)
        await refused_in_the_file_pool(lambda run=run: _observed_metadata(run, "note.txt", "uploads"))
    with pytest.raises(ValueError):
        await asyncio.to_thread(_observed_metadata, execution, "note.txt", "uploads")


@pytest.mark.asyncio
async def test_a_connections_tool_called_without_await_refuses_a_thread_of_the_file_pool():
    from deerflow.agent_instances.connection_tools import InstanceConnectionTool

    tool = InstanceConnectionTool(name="ovens_list", description="", args_schema={}, instance_id="a" * 32, connection_id="ovens", connection_name="ovens", remote_name="list")
    await refused_in_the_file_pool(lambda: tool.invoke({}))
