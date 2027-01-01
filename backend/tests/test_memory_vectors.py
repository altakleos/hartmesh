"""An item can change or disappear while the service works on its text."""

import asyncio
import json
import logging
import threading
from contextlib import closing
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
import sqlalchemy as sa
from test_memory_item_rows import AGENT, BOT, PERSON, WITH, fact, statements, store
from test_memory_item_rows import db as db
from test_memory_item_rows import with_synths as with_synths

from deerflow.agents.memory import vectors
from deerflow.agents.memory.backends.deermem.deermem.config import EmbeddingConfig
from deerflow.agents.memory.backends.deermem.deermem.core.nearness import pack
from deerflow.agents.memory.database_pool import MemoryPool
from deerflow.config import app_config
from deerflow.config.memory_config import MemoryConfig
from deerflow.persistence import memory_items as items
from deerflow.persistence.memory_clearings import MemoryClearingPendingRow
from deerflow.persistence.memory_items import MemoryItemRow, MemoryItemVectorRow
from deerflow.persistence.user.model import UserRow

CONFIG = EmbeddingConfig(url="http://vector.invalid", model="shore", dimensions=2)
TEXT = "The boat has seven berths"


@pytest.fixture
def connection(db):
    with closing(MemoryPool(db.engine.url.render_as_string(hide_password=False))) as pool, pool.engine.connect() as conn:
        assert conn.engine.hide_parameters
        yield conn


@pytest.fixture
def service(monkeypatch):
    fake = SimpleNamespace(calls=[], respond=lambda texts: 200)

    async def answer(self, request):
        texts = json.loads(request.content)["input"]
        fake.calls.append(texts)
        status = fake.respond(texts)
        data = [{"index": i, "embedding": [1, len(t)]} for i, t in enumerate(texts)]
        return httpx.Response(status, stream=httpx.ByteStream(json.dumps({"data": data}).encode()))

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", answer)
    return fake


def put(db, memory, *facts):
    with db.sf.begin() as session:
        store(session, memory, *facts)


def ready(db, memory, config=CONFIG):
    with db.sf.begin() as session:
        row = items.lock(session, memory).row
        return (row.vectors_of, row.vectors_at) == (config.model_id, row.revision)


def saved(db):
    return {n: (v["model"], v["vector"]) for (n,), v in db.rows(MemoryItemVectorRow).items()}


def drain(worker, connection):
    for _ in range(20):
        if worker.step(connection) is None:
            return
    pytest.fail("The worker never became idle")


def test_one_round_per_batch_and_nothing_logged(connection, db, service, caplog):
    def respond(texts):
        assert not connection.in_transaction()
        return 200

    service.respond = respond
    for memory in (BOT, PERSON, AGENT, WITH):
        put(db, memory, fact(1, content=TEXT))
    worker = vectors.Worker(CONFIG)
    with caplog.at_level(logging.DEBUG, logger="sqlalchemy.engine.Engine"):
        drain(worker, connection)
    assert service.calls == [[TEXT]] * 4
    assert list(saved(db).values()) == [(CONFIG.model_id, pack([1, len(TEXT)]))] * 4
    assert all(ready(db, m) for m in (BOT, PERSON, AGENT, WITH))
    with statements(connection.engine) as asked:
        assert worker.step(connection) is None
    assert len(asked) == 2
    assert TEXT not in caplog.text and repr(pack([1, len(TEXT)])) not in caplog.text


def test_report_distinguishes_stored_rows_from_current_revisions(db, connection, service, monkeypatch):
    from deerflow.agents.memory.backends.deermem.deermem.core.admission import Capacity

    capacity = Capacity()
    monkeypatch.setattr(vectors.embedding, "capacity", capacity)
    worker = vectors.Worker(CONFIG)
    drain(worker, connection)
    before = capacity.snapshot().get("ready", 0)
    put(db, PERSON, fact(1))
    worker.step(connection)
    assert capacity.snapshot()["indexed"] == 1
    assert capacity.snapshot().get("ready", 0) == before
    drain(worker, connection)
    assert capacity.snapshot()["ready"] == before + 1
    assert ready(db, PERSON)


def test_a_new_save_precedes_an_import_and_a_restart_keeps_finished_work(db, connection, service):
    worker = vectors.Worker(CONFIG)
    put(db, PERSON, fact(1))
    drain(worker, connection)
    put(db, BOT, *[fact(i) for i in range(30)])
    assert worker.step(connection) is not None
    assert len(service.calls[-1]) == 16 and not ready(db, BOT)
    put(db, PERSON, fact(2, content=TEXT))
    worker = vectors.Worker(CONFIG)
    worker.step(connection)
    assert service.calls[-1] == [TEXT]
    drain(worker, connection)
    assert list(map(len, service.calls)) == [1, 16, 1, 14]
    assert ready(db, BOT)
    changed = EmbeddingConfig(url=CONFIG.url, model="coast", dimensions=2)
    worker = vectors.Worker(changed)
    drain(worker, connection)
    assert sum(map(len, service.calls)) == 64
    assert ready(db, BOT, changed) and ready(db, PERSON, changed)
    assert {m for m, v in saved(db).values()} == {changed.model_id}


@pytest.mark.parametrize("operation", ["change", "clear", "account", "other", "back"])
def test_a_late_vector_belongs_only_to_the_same_item_and_text(db, connection, service, operation):
    put(db, PERSON, fact(1, content=TEXT))

    def change(texts):
        assert texts == [TEXT]
        if operation in ("change", "back"):
            put(db, PERSON, fact(1, content="Repaired"))
            if operation == "back":
                put(db, PERSON, fact(1, content=TEXT))
        else:
            with db.sf.begin() as session:
                items.clear_person(session, PERSON.user_id)
                if operation == "account":
                    session.add(UserRow(id=PERSON.user_id, email="gone@example.com", released_at=sa.func.now()))
                if operation == "other":
                    store(session, items.of_person("bob"), fact(1, content=TEXT))
        return 200

    service.respond = change
    vectors.Worker(CONFIG).step(connection)
    assert len(saved(db)) == int(operation == "back")


@pytest.mark.parametrize("status", [400, 413, 422])
def test_a_refusal_is_checked_alone_and_the_other_texts_can_still_be_found(db, connection, service, status):
    put(db, PERSON, fact(1, content=TEXT), fact(2))
    service.respond = lambda texts: status if TEXT in texts else 200
    drain(vectors.Worker(CONFIG), connection)
    assert service.calls == [[TEXT, fact(2)["content"]], [TEXT], [fact(2)["content"]]]
    assert [v for _, v in saved(db).values()].count(b"") == 1
    assert ready(db, PERSON)


@pytest.mark.parametrize("status", [401, 403, 404, 429, 500])
def test_a_service_failure_leaves_work_for_later(db, connection, service, status):
    put(db, PERSON, fact(1, content=TEXT))
    service.respond = lambda _: status
    with pytest.raises(vectors.Unavailable):
        vectors.Worker(CONFIG).step(connection)
    assert not saved(db) and not ready(db, PERSON) and service.calls == [[TEXT]]


@pytest.mark.asyncio
@pytest.mark.parametrize("options", [{"backend_config": {}}, {"manager_class": "mem0"}, {"enabled": False}, {"backend_config": {"storage_class": "custom.Store"}}])
async def test_nothing_runs_for_other_backends_or_without_settings(options, service):
    settings = {"backend_config": {"embedding": CONFIG}} | options
    async with vectors.background(MemoryConfig(**settings), SimpleNamespace(backend="sqlite")) as worker:
        assert worker is None
    assert service.calls == []


def test_no_text_sent_after_expiry_deletion_or_while_a_change_is_pending(db, connection, service):
    put(db, PERSON, fact(1))
    put(db, AGENT, fact(2))
    gone = items.of_person("bob")
    put(db, gone, fact(3))
    with db.sf.begin() as session:
        now = datetime.now(UTC)
        session.execute(sa.update(MemoryItemRow).where(items.where(PERSON)).values(expires_at=now))
        session.add(UserRow(id=gone.user_id, email="gone@example.com", released_at=now))
        session.add(MemoryClearingPendingRow(token="pending", user_id=AGENT.user_id, agent_name=AGENT.agent_name, started_at=now, renews=True))
    drain(vectors.Worker(CONFIG), connection)
    assert not service.calls


def test_a_retry_does_not_resend_a_deleted_item(db, connection, service):
    put(db, PERSON, fact(1, content=TEXT))

    def refuse(texts):
        with db.sf.begin() as session:
            items.clear_person(session, PERSON.user_id)
        return 422

    service.respond = refuse
    drain(vectors.Worker(CONFIG), connection)
    assert service.calls == [[TEXT]] and not saved(db)


def test_a_retry_does_not_resend_an_expired_item(db, connection, service, monkeypatch):
    put(db, PERSON, fact(1, content=TEXT))
    now = datetime.now(UTC)
    with db.sf.begin() as session:
        session.execute(sa.update(MemoryItemRow).values(expires_at=now + timedelta(hours=1)))

    def refuse(texts):
        monkeypatch.setattr(items, "_now", lambda: now + timedelta(days=1))
        return 422

    service.respond = refuse
    drain(vectors.Worker(CONFIG), connection)
    assert service.calls == [[TEXT]] and not saved(db)


def test_an_empty_pass_can_only_finish_if_there_is_nothing_left(db, connection, service):
    put(db, PERSON, fact(1, content=TEXT))
    worker = vectors.Worker(CONFIG)
    with connection.begin():
        due = vectors._due(connection, worker.model)
        # An import can make an item temporarily unavailable between the
        # choice of this memory and the check for unfinished work.
        vectors._store(connection, due, worker.model, {})
    assert not ready(db, PERSON)
    drain(worker, connection)
    assert ready(db, PERSON)


def test_failure_to_open_the_database_never_logs_the_address(monkeypatch, caplog):
    worker = vectors.Worker(CONFIG)

    def unavailable(url):
        raise ValueError(url)

    monkeypatch.setattr(vectors, "MemoryPool", unavailable)
    monkeypatch.setattr(worker.stop, "wait", lambda seconds: worker.close())
    worker.run("private-address")
    assert "private-address" not in caplog.text and "paused" in caplog.text


def test_only_commits_wake_the_worker(db):
    changed = []
    with items.on_save(lambda: changed.append(True)):
        with db.sf() as session:
            store(session, PERSON, fact(1))
            assert not changed
            session.rollback()
            assert not changed
        put(db, PERSON, fact(2))
        assert changed == [True]
    put(db, PERSON, fact(3))
    assert changed == [True]


def configuration(db):
    return MemoryConfig(backend_config={"embedding": CONFIG}), SimpleNamespace(backend="postgres" if db.dialect == "postgresql" else "sqlite", app_sync_sqlalchemy_url=db.engine.url.render_as_string(hide_password=False))


@pytest.mark.asyncio
async def test_startup_exercises_the_configured_question_path_once(db, monkeypatch, caplog):
    _, database = configuration(db)
    calls = []

    async def respond(self, request):
        calls.append((str(request.url), json.loads(request.content)["input"]))
        return httpx.Response(200, stream=httpx.ByteStream(b'{"data":[{"index":0,"embedding":[1,2]}]}'))

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", respond)
    for host in ("cove.invalid", "port.invalid"):
        settings = CONFIG.model_copy(update={"url": f"http://{host}/v1", "before_question": "query: "})
        memory = MemoryConfig(backend_config={"embedding": settings})
        async with vectors.background(memory, database) as worker:
            assert worker.client is vectors.embedding.client(settings)
            assert calls == [(f"http://{host}/v1/embeddings", ["query: warm up"])]
            assert not saved(db)
        calls.clear()
        assert host not in caplog.text and "query: warm up" not in caplog.text


@pytest.mark.asyncio
async def test_stalled_startup_is_bounded_and_leaves_the_next_question_available(db, monkeypatch):
    ended = threading.Event()
    calls = []

    async def pending(self, request):
        calls.append(json.loads(request.content)["input"])
        if len(calls) == 1:
            try:
                await asyncio.Event().wait()
            finally:
                ended.set()
        return httpx.Response(200, stream=httpx.ByteStream(b'{"data":[{"index":0,"embedding":[1,2]}]}'))

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", pending)
    async with asyncio.timeout(6), vectors.background(*configuration(db)) as worker:
        assert await asyncio.to_thread(ended.wait, 1)
        assert await worker.client.questions(["tide"]).wait() == [[1, 2]]
    assert calls == [["warm up"], ["tide"]]


@pytest.mark.asyncio
async def test_a_save_wakes_the_worker_and_shutdown_interrupts_a_slow_service(db, monkeypatch):
    idle, asked, ended = threading.Event(), threading.Event(), threading.Event()
    original = vectors.Worker.step

    def step(self, connection):
        result = original(self, connection)
        if result is None:
            idle.set()
        return result

    async def pending(self, request):
        if json.loads(request.content)["input"] == ["warm up"]:
            return httpx.Response(200, stream=httpx.ByteStream(b'{"data":[{"index":0,"embedding":[1,2]}]}'))
        asked.set()
        try:
            await asyncio.sleep(10)
        finally:
            ended.set()

    monkeypatch.setattr(vectors.Worker, "step", step)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", pending)
    async with vectors.background(*configuration(db)):
        assert await asyncio.to_thread(idle.wait, 6)
        await asyncio.to_thread(put, db, PERSON, fact(1))
        assert await asyncio.to_thread(asked.wait, 6)
        await asyncio.to_thread(put, db, PERSON, fact(2))
    assert await asyncio.to_thread(ended.wait, 2)
    assert not await asyncio.to_thread(saved, db)


@pytest.mark.asyncio
@pytest.mark.parametrize("removed", [True, False])
async def test_a_reload_cancels_the_old_destination_and_restarts_with_current_settings(db, monkeypatch, removed):
    memory, database = configuration(db)
    for name in vars(app_config):
        if name.startswith("_app_config"):
            monkeypatch.setattr(app_config, name, getattr(app_config, name))
    app_config.set_app_config(SimpleNamespace(memory=memory))
    asked, ended = threading.Event(), threading.Event()
    second, stopped = threading.Event(), threading.Event()
    sent = []

    async def pending(self, request):
        if json.loads(request.content)["input"] == ["warm up"]:
            return httpx.Response(200, stream=httpx.ByteStream(b'{"data":[{"index":0,"embedding":[1,2]}]}'))
        sent.append((request.url.host, json.loads(request.content)["input"]))
        (asked if request.url.host == "vector.invalid" else second).set()
        try:
            await asyncio.sleep(30)
        finally:
            (ended if request.url.host == "vector.invalid" else stopped).set()

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", pending)
    async with vectors.background(memory, database) as first:
        await asyncio.to_thread(put, db, PERSON, fact(1, content=TEXT))
        assert await asyncio.to_thread(asked.wait, 6)
        if removed:
            app_config.set_app_config(SimpleNamespace(memory=MemoryConfig()))
            assert first.stop.is_set()
            assert await asyncio.to_thread(ended.wait, 3)
        await asyncio.to_thread(put, db, PERSON, fact(1, content="Repaired"))
        changed = CONFIG.model_copy(update={"url": "http://dock.invalid"})
        app_config.set_app_config(SimpleNamespace(memory=MemoryConfig(backend_config={"embedding": changed})))
        assert first.stop.is_set()
        assert await asyncio.to_thread(ended.wait, 3)
        assert await asyncio.to_thread(second.wait, 6)
        assert sent == [("vector.invalid", [TEXT]), ("dock.invalid", ["Repaired"])]
    assert await asyncio.to_thread(stopped.wait, 3)
    assert not await asyncio.to_thread(saved, db)


@pytest.mark.asyncio
async def test_the_worker_leaves_with_the_gateway_on_startup_failure():
    watching = set(app_config._memory_watchers)
    with pytest.raises(ValueError, match="startup failed"):
        async with vectors.background(MemoryConfig(), SimpleNamespace(backend="sqlite")):
            raise ValueError("startup failed")
    assert app_config._memory_watchers == watching


def test_delays_double_to_ten_minutes_and_a_save_cannot_shortcut_them(monkeypatch, caplog):
    worker = vectors.Worker(CONFIG)
    waits = []
    monkeypatch.setattr(worker.stop, "wait", waits.append)
    for _ in range(7):
        worker.wake.set()
        worker._pause()
    assert waits == [30, 60, 120, 240, 480, 600, 600]
    assert caplog.text.count("Updating memory vectors is paused") == 1


def test_a_connection_the_pool_has_discarded_cannot_reconnect_and_store(db, connection, service):
    put(db, PERSON, fact(1))

    def lose_owner(texts):
        connection.invalidate()
        return 200

    service.respond = lose_owner
    with pytest.raises(ConnectionError):
        vectors.Worker(CONFIG).step(connection)
    assert connection.invalidated and not saved(db)


def test_an_interrupted_model_change_and_a_switch_back(db, connection, service):
    put(db, PERSON, *[fact(i) for i in range(20)])
    first = vectors.Worker(CONFIG)
    drain(first, connection)
    old = saved(db)
    new = EmbeddingConfig(url=CONFIG.url, model=CONFIG.model, before_item="row:", dimensions=2)
    vectors.Worker(new).step(connection)
    assert not ready(db, PERSON) and not ready(db, PERSON, new)
    assert sum(m == new.model_id for m, _ in saved(db).values()) == 16
    drain(first, connection)
    assert ready(db, PERSON) and saved(db) == old


def test_an_edit_during_the_last_check_keeps_the_memory_due(db, connection, service, monkeypatch):
    put(db, PERSON, fact(1))
    worker = vectors.Worker(CONFIG)
    worker.step(connection)
    actual = vectors._store

    def interrupt(connection, due, model, made):
        assert not made
        put(db, PERSON, fact(2))
        actual(connection, due, model, made)

    with monkeypatch.context() as patch:
        patch.setattr(vectors, "_store", interrupt)
        worker.step(connection)
    assert not ready(db, PERSON)
    drain(worker, connection)
    assert ready(db, PERSON) and service.calls == [[fact(1)["content"]], [fact(2)["content"]]]


def test_a_concurrent_use_survives_a_vector_write(db, connection, service):
    put(db, PERSON, fact(1))
    at = datetime.now(UTC)

    def use(texts):
        with db.sf.begin() as session:
            assert items.count_use(session, PERSON, ["fact_1"], at=at, always=True) == 1
        return 200

    service.respond = use
    drain(vectors.Worker(CONFIG), connection)
    assert len(saved(db)) == 1
    assert list(db.rows().values())[0]["used_at"] == at


def test_only_one_postgres_worker_can_write_and_a_disconnect_loses_its_turn(db, service, monkeypatch):
    if db.dialect != "postgresql":
        pytest.skip("PostgreSQL advisory locks")
    put(db, PERSON, fact(1))
    first = vectors.Worker(CONFIG)
    second = vectors.Worker(CONFIG)
    url = configuration(db)[1].app_sync_sqlalchemy_url
    started, release, disconnected = threading.Event(), threading.Event(), threading.Event()
    pid = []
    step = first.step

    def record(connection):
        with connection.begin():
            pid.append(connection.scalar(sa.text("SELECT pg_backend_pid()")))
        return step(connection)

    monkeypatch.setattr(first, "step", record)

    def blocked(texts):
        started.set()
        assert release.wait(10)
        return 200

    service.respond = blocked

    def stop():
        disconnected.set()
        first.close()

    monkeypatch.setattr(first, "_pause", stop)
    thread = threading.Thread(target=first.run, args=(url,))
    thread.start()
    try:
        assert started.wait(7)
        waiting = []

        def wait(seconds):
            waiting.append(seconds)
            second.close()

        with monkeypatch.context() as patch:
            patch.setattr(second.stop, "wait", wait)
            second.run(url)
        assert waiting == [60] and len(service.calls) == 1
        with db.sf() as session:
            assert session.scalar(sa.text("SELECT state FROM pg_stat_activity WHERE pid=:pid"), {"pid": pid[0]}) == "idle"
            assert session.scalar(sa.text("SELECT pg_terminate_backend(:pid)"), {"pid": pid[0]})
        release.set()
        assert disconnected.wait(5)
        assert not saved(db)
        successor = vectors.Worker(CONFIG)

        def take_over(connection):
            drain(successor, connection)
            successor.close()

        monkeypatch.setattr(successor, "_work", take_over)
        monkeypatch.setattr(successor.stop, "wait", lambda seconds: pytest.fail("The successor did not acquire the lock"))
        successor.run(url)
        assert len(saved(db)) == 1 and len(service.calls) == 2
    finally:
        release.set()
        first.close()
        thread.join(5)
    assert not thread.is_alive()
