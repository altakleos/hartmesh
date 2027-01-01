"""Question transport, admission, cancellation and service recovery."""

import asyncio
import json
import logging
import threading
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from pydantic import ValidationError

from deerflow.agents.memory.backends.deermem.deer_mem import DeerMem
from deerflow.agents.memory.backends.deermem.deermem.config import DeerMemConfig

SETTINGS = {"url": "http://local.invalid", "model": "atlas", "dimensions": 2}
SECRET = "private-header"


def settings(**values):
    return DeerMemConfig.from_backend_config({"embedding": SETTINGS | values}).embedding


@pytest.mark.parametrize("change", [{"max_active": False}, {"max_active": 0}, {"max_active": 9}, {"max_waiting": 1.0}, {"max_waiting": "1"}, {"max_waiting": -1}, {"max_waiting": 32}, {"max_active": 8, "max_waiting": 25}])
def test_limits_are_strict_and_bound_the_total(change):
    with pytest.raises(ValidationError):
        settings(**change)


def test_concurrency_does_not_change_the_vector_space():
    assert settings(max_active=1, max_waiting=0).model_id == settings().model_id


@pytest.mark.parametrize("overrides", [{}, {"max_active": 1}, {"max_active": 4}, {"max_waiting": 0}, {"max_waiting": 2}, {"max_active": 4, "max_waiting": 1}])
def test_capacity_is_shared_through_ranking(service, overrides):
    from contextlib import ExitStack

    from deerflow.agents.memory.backends.deermem.deermem.core import mixed

    embedding, calls, answers = service
    active, waiting = overrides.get("max_active", 3), overrides.get("max_waiting", 7)
    answers.extend(reply((0, [1, 2])) for _ in range(active + waiting + 1))
    config = DeerMemConfig(embedding=settings(**overrides))

    def lookup(i):
        with mixed.reading(config, str(i)) as (call, _):
            return call.result() if call else None

    with ThreadPoolExecutor(max_workers=waiting + 1) as pool:
        with ExitStack() as stack:
            for i in range(active):
                call, _ = stack.enter_context(mixed.reading(config, str(i)))
                assert call.result() == [[1, 2]]
            queued = [pool.submit(lookup, i + active) for i in range(waiting)]
            for _ in range(200):
                if embedding.capacity.snapshot()["waiting"] == waiting:
                    break
                threading.Event().wait(0.002)
            assert embedding.capacity.snapshot()["waiting"] == waiting
            assert pool.submit(lookup, 99).result(timeout=0.3) is None
            assert len(calls) == active
            assert embedding.client(config.embedding).items(["item"]).result() == [[1, 2]]
        assert all(f.result() == [[1, 2]] for f in queued)
    assert len(calls) == active + waiting + 1
    assert embedding.capacity.snapshot()["active"] == embedding.capacity.snapshot()["waiting"] == 0


@pytest.mark.parametrize("change", [{"url": "file:///bad"}, {"url": "https://a:b@x"}, {"url": "https://x?a=b"}, {"url": "https://x#test"}, {"dimensions": 0}, {"dimensions": True}, {"model": " "}, {"max_chars": 0}])
def test_invalid_settings_are_refused(change):
    with pytest.raises(ValidationError):
        settings(**change)


@pytest.mark.parametrize("key", list(SETTINGS))
def test_the_three_required_settings(key):
    with pytest.raises(ValidationError):
        DeerMemConfig.from_backend_config({"embedding": {k: v for k, v in SETTINGS.items() if k != key}})


def test_only_settings_affecting_the_numbers_identify_a_model():
    base = settings()
    assert base.model_id.startswith("atlas") and len(settings(model="x" * 246).model_id) <= 255
    assert base.model_id == settings(api_key=SECRET, url="https://new.invalid").model_id
    for changed in (settings(model="other"), settings(dimensions=3), settings(before_item="a"), settings(before_question="b"), settings(max_chars=13)):
        assert base.model_id != changed.model_id
    assert SECRET not in repr(settings(api_key=SECRET))


def test_errors_do_not_print_the_credentials():
    with pytest.raises(ValidationError) as error:
        DeerMemConfig.from_backend_config({"embedding": {"api_key": SECRET, "url": "http://user:other-secret@local.invalid"}})
    assert SECRET not in str(error.value) and "other-secret" not in str(error.value)


@pytest.mark.parametrize("url", ["http://user:other-secret@local.invalid", SETTINGS["url"]])
def test_backend_construction_keeps_invalid_settings_private(url):
    with pytest.raises(ValidationError) as error:
        DeerMem.from_config({"embedding": {"api_key": "red-key", "url": url, "model": "atlas"}}, mode="tool")
    message = str(error.value)
    assert "dimensions" in message
    assert "red-key" not in message and "other-secret" not in message


@pytest.mark.parametrize("name", ["before_question", "before_item"])
def test_a_prefix_must_leave_space_for_text(name):
    with pytest.raises(ValidationError):
        settings(max_chars=5, **{name: "lead:"})


def reply(*rows, status=200):
    body = json.dumps({"data": [{"index": i, "embedding": v} for i, v in rows]}).encode()
    return httpx.Response(status, stream=httpx.ByteStream(body))


@pytest.fixture
def service(monkeypatch):
    from deerflow.agents.memory.backends.deermem.deermem.core import embedding

    calls = []
    answers = []

    async def send(self, request):
        calls.append(request)
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, httpx.Response) else await answer()

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    embedding.client.cache_clear()
    yield embedding, calls, answers
    embedding.client.cache_clear()


@pytest.mark.parametrize("action", ["cancel", "replace", "disable", "resize", "expire"])
def test_queued_read_rechecks_its_original_destination_and_budget(service, monkeypatch, action):
    from deerflow.agents.memory.backends.deermem.deermem.core import mixed
    from deerflow.agents.memory.read_lifetime import current, reading

    embedding, calls, answers = service
    initial = settings(max_active=1, max_waiting=1)
    installed = initial
    config = DeerMemConfig(embedding_settings=lambda: installed, embedding_lifetime=current)
    answers.append(reply((0, [1, 2])))
    now = 10
    monkeypatch.setattr(embedding, "monotonic", lambda: now)

    def lookup():
        with reading() as signal:
            signals.append(signal)
            with mixed.reading(config, "queued") as (call, _):
                return mixed.ready(call)

    signals = []
    with ThreadPoolExecutor(1) as pool:
        with mixed.reading(config, "first") as (call, _):
            assert call.result()
            queued = pool.submit(lookup)
            for _ in range(200):
                if embedding.capacity.snapshot()["waiting"]:
                    break
                threading.Event().wait(0.002)
            assert embedding.capacity.snapshot()["waiting"] == 1
            if action == "cancel":
                signals[0].cancel()
                assert queued.result(timeout=0.3) is None
            elif action == "replace":
                installed = settings(url="http://another.invalid")
            elif action == "resize":
                installed = settings(max_active=2)
            elif action == "disable":
                installed = None
            else:
                now += 1.1
        assert queued.result() is None
    assert len(calls) == 1
    assert embedding.capacity.snapshot()["waiting"] == 0


def test_replacement_during_encoding_discards_the_old_answer(service):
    from deerflow.agents.memory.backends.deermem.deermem.core import mixed

    embedding, calls, answers = service
    installed = settings()
    config = DeerMemConfig(embedding_settings=lambda: installed)

    async def replace():
        nonlocal installed
        installed = settings(url="http://new.invalid")
        return reply((0, [1, 2]))

    answers.append(replace)
    with mixed.reading(config, "old") as (call, _):
        assert mixed.ready(call) is None
    assert len(calls) == 1 and calls[0].url.host == "local.invalid"


def test_service_replaced_during_transport_setup(service, monkeypatch):
    from deerflow.agents.memory.backends.deermem.deermem.core import mixed

    _, calls, answers = service
    installed = settings()
    config = DeerMemConfig(embedding_settings=lambda: installed)
    answers.append(reply((0, [1, 2])))
    original = httpx.AsyncHTTPTransport.__aenter__

    async def change(self):
        nonlocal installed
        installed = None
        return await original(self)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "__aenter__", change)
    with mixed.reading(config, "old") as (call, _):
        assert mixed.ready(call) is None
    assert not calls


def test_cancelling_probe_allows_one_successor_only_after_transport_exit(service, monkeypatch):
    embedding, calls, answers = service
    sender = embedding.client(settings())
    sender._retry_at = 0.0
    queued = []
    monkeypatch.setattr(embedding._workers, "submit", lambda send, texts, size: queued.append((send, texts)))
    first = sender.questions(["abandon"])
    first.cancel()
    assert sender._retry_at == 0.0
    other = sender.questions(["early"])
    assert len(queued) == 1
    send, texts = queued.pop()
    send(texts)
    assert other.result() is None
    answers.append(reply((0, [1, 2])))
    check = sender.questions(["retry"])
    send, texts = queued.pop()
    send(texts)
    assert check.result() == [[1, 2]]
    assert len(calls) == 1 and sender._retry_at is None


@pytest.mark.parametrize("shutdown", [True, False])
def test_expired_probe_keeps_its_place_until_transport_leaves(service, monkeypatch, shutdown):
    embedding, calls, answers = service
    sender = embedding.client(settings())
    now = 100
    monkeypatch.setattr(embedding, "monotonic", lambda: now)
    sender._retry_at = 0.0
    queued = []

    def submit(send, texts, size):
        if shutdown:
            raise RuntimeError
        queued.append((send, texts))

    monkeypatch.setattr(embedding._workers, "submit", submit)
    first = sender.questions(["probe"])
    now += 2
    assert first.result() is None
    now += 31
    if not shutdown:
        assert sender.questions(["early"])._answer.done()
        assert len(queued) == 1
        send, texts = queued.pop()
        send(texts)
    shutdown = False
    answers.append(reply((0, [1, 2])))
    check = sender.questions(["fresh"])
    send, texts = queued.pop()
    send(texts)
    assert check.result() == [[1, 2]]
    assert len(calls) == 1 and sender._retry_at is None


def test_no_call_without_settings(service):
    embedding, calls, _ = service
    assert embedding.client(DeerMemConfig().embedding) is None and calls == []


def test_concurrent_first_readers_share_one_client(service, monkeypatch):
    embedding, _, _ = service
    original = embedding.Client
    readers = threading.Barrier(4)
    constructing = threading.Event()

    def construct(config):
        if constructing.is_set():
            return original(config)
        constructing.set()
        # Release the GIL during construction so the other callers can enter.
        threading.Event().wait(0.1)
        return original(config)

    def read(config):
        readers.wait(3)
        return embedding.client(config)

    monkeypatch.setattr(embedding, "Client", construct)
    with ThreadPoolExecutor(4) as pool:
        clients = list(pool.map(read, [settings() for _ in range(4)]))
    assert len(set(clients)) == 1


def test_warm_up_uses_question_prefix_and_its_own_deadline_and_never_changes_backoff(service, monkeypatch):
    embedding, calls, answers = service
    sender = embedding.client(settings(before_question="query:"))
    now = 100
    monkeypatch.setattr(embedding, "monotonic", lambda: now)

    async def slow():
        nonlocal now
        now += 3.1
        return reply((0, [1, 2]))

    answers.extend([slow, reply((0, [1, 2])), reply(status=503), reply((0, [3, 4]))])
    assert sender.warm_up().result() is None
    assert json.loads(calls[0].content)["input"] == ["query:warm up"]
    assert sender.questions(["a"]).result() == [[1, 2]]
    assert sender.questions(["b"]).result() is None
    assert sender.warm_up().result() == [[3, 4]]
    assert sender.questions(["c"]).result() is None
    assert len(calls) == 4


@pytest.mark.parametrize("suffix", ["", "/v1/", "/v1/embeddings"])
def test_one_call_in_input_order_and_only_the_beginning(service, suffix, caplog):
    embedding, calls, answers = service
    caplog.set_level(logging.DEBUG)
    config = settings(url=SETTINGS["url"] + suffix, api_key=SECRET, before_question="q:", before_item="i:", max_chars=6)
    sender = embedding.client(config)
    answers.extend([reply((1, [-2, 0]), (0, [0.875, 0])), reply((0, [1, 1]))])
    assert sender.questions(["private-text", "桃"]).result() == [[0.875, 0], [-2, 0]]
    assert sender.items(["lemons"]).result() == [[1, 1]]
    first, second = calls
    assert first.method == "POST" and str(first.url) == "http://local.invalid/v1/embeddings"
    assert first.headers["authorization"] == "Bearer " + SECRET
    assert json.loads(first.content) == {"model": "atlas", "input": ["q:priv", "q:桃"], "encoding_format": "float"}
    assert json.loads(second.content)["input"] == ["i:lemo"]
    assert all(word not in caplog.text for word in (SECRET, "priv", "0.875"))


@pytest.mark.parametrize(
    "response",
    [
        reply(),
        reply((0, [1, 2]), (0, [1, 2])),
        reply((0, [1, 2]), (1, [2, 3])),
        reply((-1, [1, 2])),
        reply((False, [1, 2])),
        reply((0, [0, 0])),
        reply((0, [1])),
        reply((0, [0, True])),
        reply((0, [0, "2"])),
        reply((0, [0, float("nan")])),
        reply((0, [0, float("inf")])),
        httpx.Response(200, stream=httpx.ByteStream(b"bad reply")),
        httpx.ConnectError("private-text"),
        httpx.ReadTimeout("private-text"),
        httpx.Response(307, headers={"Location": "https://away.invalid"}),
        reply(status=401),
        reply(status=429),
        reply(status=503),
    ],
)
def test_bad_answer_pauses_questions_without_disclosing_anything(service, response, caplog):
    embedding, calls, answers = service
    sender = embedding.client(settings())
    answers.append(response)
    assert sender.questions(["private-text"]).result() is None
    assert embedding.client(settings()).questions(["next"]).result() is None
    assert len(calls) == 1 and "authorization" not in calls[0].headers
    assert len([r for r in caplog.records if r.name == embedding.__name__]) == 1 and all(word not in caplog.text for word in ("private-text", "bad reply", "local.invalid"))


def test_item_refusal_reports_the_status_and_does_not_stop_other_items(service):
    embedding, calls, answers = service
    sender = embedding.client(settings())
    answers.extend([reply(status=422), reply((0, [1, 2]))])
    call = sender.items(["too long"])
    assert call.result() is None and call.status_code == 422
    assert sender.items(["short"]).result() == [[1, 2]]


def test_same_number_of_rows_but_one_index_returned_twice(service):
    embedding, _, answers = service
    answers.append(reply((0, [1, 2]), (0, [3, 4])))
    assert embedding.client(settings()).questions(["a", "b"]).result() is None


def test_the_learning_step_and_items_can_take_longer_than_a_reply(service, monkeypatch):
    embedding, calls, answers = service
    now = 100
    monkeypatch.setattr(embedding, "monotonic", lambda: now)

    async def later():
        nonlocal now
        now += 29
        return reply((0, [1, 2]))

    answers.extend([later, later, later])
    sender = embedding.client(settings())
    assert sender.questions(["a"], within=30).result() == [[1, 2]]
    assert sender.items(["b"]).result() == [[1, 2]]
    assert sender.questions(["c"]).result() is None
    answers.append(reply((0, [3, 4])))
    assert sender.questions(["d"]).result() == [[3, 4]]
    assert len(calls) == 4


def test_one_late_question_uses_words_then_mixed_ranking_resumes_immediately(service, monkeypatch):
    from deerflow.agents.memory.backends.deermem.deermem.core import mixed, nearness

    embedding, calls, answers = service
    now = 100
    monkeypatch.setattr(embedding, "monotonic", lambda: now)
    sender = embedding.client(settings())
    vectors = [("word", nearness.pack([0, 1])), ("meaning", nearness.pack([1, 0]))]

    async def late():
        nonlocal now
        now += 1.1
        return reply((0, [1, 0]))

    answers.extend([late, reply((0, [1, 0])), reply((0, [1, 0]))])
    first = sender.questions(["first"])
    assert mixed.order(first, vectors, ["word"], 1) is None
    assert now == 101.1
    assert mixed.order(sender.questions(["second"]), vectors, ["word"], 1) == ["meaning"]
    now += 30
    assert mixed.order(sender.questions(["third"]), vectors, ["word"], 1) == ["meaning"]
    assert first.result() is None and len(calls) == 3


@pytest.mark.parametrize("outcome", ["ready", "error", "late", "changed", "cancel", "expired", "full"])
def test_readers_during_a_probe_keep_their_own_deadline_and_ranking(service, monkeypatch, outcome):
    from contextlib import ExitStack

    from deerflow.agents.memory.backends.deermem.deermem.core import mixed, nearness

    embedding, calls, _ = service
    now = 100.0
    monkeypatch.setattr(embedding, "monotonic", lambda: now)
    current = settings(max_active=3, max_waiting=0)
    config = DeerMemConfig(embedding_settings=lambda: current)
    sender = embedding.client(current)
    started, release = threading.Event(), threading.Event()
    directions = {"lights": [1, 0], "seeds": [0, 1]}

    async def send(self, request):
        nonlocal now
        name = json.loads(request.content)["input"][0]
        calls.append(name)
        if name == "slow":
            now += 1.1
        if name == "check":
            started.set()
            assert release.wait(4)
            if outcome == "error":
                return reply(status=503)
        return reply((0, directions.get(name, [-1, -1])))

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    assert sender.questions(["slow"]).result() is None
    assert now == 101.1
    with ExitStack() as stack:
        probe, first, second = [stack.enter_context(mixed.reading(config, name))[0] for name in ("check", "lights", "seeds")]
        try:
            assert started.wait(2)
            assert stack.enter_context(mixed.reading(config, "excess")) == (None, None)
            assert sender.questions(["extra"]).result() is None
            assert calls == ["slow", "check"]
            if outcome == "changed":
                current = settings(url="http://next.invalid")
            if outcome == "cancel":
                first.cancel()
            if outcome == "expired":
                first._deadline = now + 0.05
            if outcome == "full":
                monkeypatch.setattr(embedding.capacity, "reserve", lambda *_: False)
            now = 102.2 if outcome == "late" else 101.2
        finally:
            release.set()
        # Discard even the probe's own response after an operator replacement.
        failed = outcome in ("error", "late", "changed")
        assert probe.result() == (None if failed else [[-1, -1]])
        for name, call, expected in (("lights", first, "stage"), ("seeds", second, "soil")):
            rows = [(name, nearness.pack([-1, -1])), (expected, nearness.pack(directions[name]))]
            keys = mixed.order(call, rows, [name], 1) or [name]
            sent = outcome == "ready" or (outcome in ("cancel", "expired") and call is second)
            assert keys == [expected if sent else name]
            assert calls.count(name) == int(sent)
            assert call._deadline <= 102.1
        assert calls.count("check") == 1
        assert sender._retry_at == (0 if outcome == "changed" else now + 30 if failed else None)


@pytest.mark.parametrize("replace", [False, True])
def test_resumed_readers_recheck_admission_at_dispatch(service, monkeypatch, replace):
    from contextlib import contextmanager

    from deerflow.agents.memory.backends.deermem.deermem.core import mixed

    embedding, calls, answers = service
    queued, admissions = [], []
    now = 100
    monkeypatch.setattr(embedding, "monotonic", lambda: now)
    monkeypatch.setattr(embedding._workers, "submit", lambda send, texts, size: queued.append((send, texts)))
    current = settings(max_active=3)
    sender = embedding.client(current)

    @contextmanager
    def publishing():
        yield
        if checking:
            admissions.append(first._generation)

    def read(name):
        with mixed.reading(config, name) as (call, _):
            return call

    def dispatch():
        send, texts = queued.pop(0)
        send(texts)

    checking = False
    config = DeerMemConfig(embedding_settings=lambda: current, embedding_submission=publishing)
    answers.extend([reply(status=503), reply((0, [1, 2])), reply(status=503)])
    initial = read("first")
    dispatch()
    assert initial.result() is None
    now += 30
    probe = read("probe")
    assert sender.questions([])._answer.done()
    assert sender.questions(["late"], within=0)._answer.done()
    abandoned = read("cancel")
    elapsed = sender.questions(["elapsed"], within=0.05)
    abandoned.cancel()
    now += 0.1
    assert elapsed.result() is None
    first, second = read("one"), read("two")
    assert len(queued) == 1
    dispatch()
    assert probe.result() == [[1, 2]] and len(queued) == 2
    checking = True
    generation = sender._generation
    if replace:
        current = None
    dispatch()
    assert admissions == [None if replace else generation]
    assert sender._retry_at == (None if replace else now + 30)
    dispatch()
    assert first.result() is None and second.result() is None
    assert len(calls) == (2 if replace else 3) and not queued


def test_resuming_and_new_searches_leave_an_indexing_slot(service, monkeypatch):
    from deerflow.agents.memory.backends.deermem.deermem.core import mixed

    embedding, calls, answers = service
    queued = []
    monkeypatch.setattr(embedding._workers, "submit", lambda send, texts, size: queued.append((send, texts)))
    monkeypatch.setattr(embedding, "RETRY_SECONDS", 0)
    config = DeerMemConfig(embedding=settings(max_active=3, max_waiting=0))
    sender = embedding.client(config.embedding)
    answers.extend([reply(status=503), *(reply((0, [1, 2])) for _ in range(5))])

    def read(name):
        with mixed.reading(config, name) as (call, _):
            return call

    def dispatch():
        send, texts = queued.pop(0)
        send(texts)

    initial = read("first")
    dispatch()
    assert initial.result() is None
    probe, first, second = map(read, ("probe", "one", "two"))
    dispatch()
    third, fourth = read("three"), read("four")
    item = sender.items(["save"])
    while queued:
        dispatch()
    assert item.result() == [[1, 2]]
    assert all(call.result() == [[1, 2]] for call in (probe, first, second, third))
    assert fourth is None and len(calls) == 6


@pytest.mark.asyncio
async def test_expired_async_wait_never_blocks_the_event_loop(service, monkeypatch):
    embedding, _, _ = service
    monkeypatch.setattr(embedding, "monotonic", lambda: 100)
    call = embedding.Call(embedding.client(settings()), 100.01, True)
    result = call._answer.result

    def ready(*args, **kwargs):
        assert call._answer.done()
        return result(*args, **kwargs)

    monkeypatch.setattr(call._answer, "result", ready)
    assert await call.wait() is None


@pytest.mark.parametrize("active", [1, 2, 3, 4, 8])
def test_persistent_timeouts_allow_one_probe_then_pause_and_retry_after_failed_probe(service, monkeypatch, active):
    embedding, calls, answers = service
    now = 100
    monkeypatch.setattr(embedding, "monotonic", lambda: now)
    sender = embedding.client(settings(max_active=active))
    started, release = threading.Event(), threading.Event()

    async def timeout():
        nonlocal now
        now += 1.1
        return reply((0, [1, 0]))

    async def probe():
        started.set()
        assert release.wait(4)
        return await timeout()

    answers.extend([timeout, probe, reply((0, [1, 2])), reply(status=503), reply((0, [1, 0]))])
    assert sender.questions(["first"]).result() is None
    retry = sender.questions(["retry"])
    try:
        assert started.wait(2)
        readers = [sender.questions(["busy"]) for _ in range(20)]
        assert sum(not r._answer.done() for r in readers) == active - 1
        assert len(calls) == 2
    finally:
        release.set()
    assert retry.result() is None
    assert all(r.result() is None for r in readers)
    assert len(calls) == 2 and now == pytest.approx(102.2)
    assert sender.items(["item"]).result() == [[1, 2]]
    for count in (3, 4):
        now += 29
        assert sender.questions(["early"]).result() is None
        assert len(calls) == count
        now += 1
        result = sender.questions(["probe"]).result()
        assert result == (None if count == 3 else [[1, 0]])
    assert len(calls) == 5


@pytest.mark.parametrize("pause", [0, 30])
def test_failure_from_before_recovery_cannot_pause_a_healthy_client(service, monkeypatch, pause):
    embedding, calls, answers = service
    now = 100
    monkeypatch.setattr(embedding, "monotonic", lambda: now)
    monkeypatch.setattr(embedding, "RETRY_SECONDS", pause)
    sender = embedding.client(settings())
    started, release = threading.Event(), threading.Event()

    async def stale():
        started.set()
        assert release.wait(4)
        return reply(status=503)

    answers.extend([stale, reply(status=503), reply((0, [1, 0])), reply((0, [0, 1]))])
    first = sender.questions(["old"])
    try:
        assert started.wait(2)
        assert sender.questions(["outage"]).result() is None
        now += pause
        assert sender.questions(["recovery"]).result() == [[1, 0]]
        monkeypatch.setattr(embedding, "RETRY_SECONDS", 30)
    finally:
        release.set()
    assert first.result() is None
    assert sender.questions(["healthy"]).result() == [[0, 1]]
    assert len(calls) == 4


def test_deadline_expiring_in_the_queue_does_not_send_stale_text_or_block_recovery(service, monkeypatch):
    embedding, calls, answers = service
    now = 100
    monkeypatch.setattr(embedding, "monotonic", lambda: now)
    sender = embedding.client(settings())
    queued = []
    with monkeypatch.context() as patch:
        patch.setattr(embedding._workers, "submit", lambda send, texts, size: queued.append((send, texts)))
        first = sender.questions(["queued"])
    now += 1.1
    send, texts = queued.pop()
    send(texts)
    assert first.result() is None and not calls
    answers.append(reply((0, [1, 2])))
    assert sender.questions(["next"]).result() == [[1, 2]]
    assert len(calls) == 1


def test_response_is_bounded_even_without_a_length(service, monkeypatch):
    embedding, _, answers = service
    assert embedding.MAX_BYTES == 16 * 1024 * 1024
    monkeypatch.setattr(embedding, "MAX_BYTES", 20)
    answers.append(reply((0, [1, 2])))
    assert embedding.client(settings()).questions(["hello"]).result() is None


@pytest.mark.asyncio
async def test_one_probe_after_the_pause_and_recovery(service, monkeypatch, caplog):
    embedding, calls, answers = service
    sender = embedding.client(settings())
    caplog.set_level(logging.INFO, logger=embedding.__name__)
    assert embedding.RETRY_SECONDS == 30
    monkeypatch.setattr(embedding, "RETRY_SECONDS", 0)
    started, release = threading.Event(), threading.Event()

    async def delayed():
        started.set()
        assert release.wait(4)
        return reply((0, [1, 3]))

    answers.extend([reply(status=500), delayed, reply((0, [5, 6]))])
    assert await sender.questions(["a"]).wait() is None
    probe = sender.questions(["b"])
    try:
        assert await asyncio.to_thread(started.wait, 2)
        assert await sender.questions(["c"], within=0.05).wait() is None
        abandoned = sender.questions(["abandoned"])
        task = asyncio.create_task(abandoned.wait())
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert abandoned.result() is None and len(calls) == 2
    finally:
        release.set()
    assert await probe.wait() == [[1, 3]]
    assert await sender.questions(["d"]).wait() == [[5, 6]]
    assert len(calls) == 3 and len([r for r in caplog.records if r.name == embedding.__name__]) == 2


@pytest.mark.parametrize("on_loop", [True, False])
def test_budget_begins_before_the_caller_waits(service, on_loop, monkeypatch):
    embedding, calls, answers = service
    sender = embedding.client(settings())
    started, release = threading.Event(), threading.Event()

    async def stalled():
        started.set()
        release.wait(4)
        return reply((0, [1, 3]))

    answers.append(stalled)
    try:
        monkeypatch.setattr(embedding, "monotonic", lambda: 100)
        call = sender.questions(["a"])
        assert started.wait(3)
        monkeypatch.setattr(embedding, "monotonic", lambda: 101.01)
        assert (asyncio.run(call.wait()) if on_loop else call.result()) is None
        answers.append(reply((0, [2, 4])))
        assert sender.questions(["b"]).result() == [[2, 4]]
        assert len(calls) == 2
    finally:
        release.set()
    assert call.result() is None


def test_a_full_pool_does_not_queue_more_texts(service):
    embedding, calls, answers = service
    config = settings(max_active=1)
    sender = embedding.client(config)
    started, release = threading.Barrier(config.transport_slots + 1), threading.Event()

    async def busy():
        started.wait(5)
        release.wait(5)
        return reply((0, [1, 3]))

    answers.extend([busy] * config.transport_slots)
    occupied = [sender.items(["a"]) for _ in range(config.transport_slots)]
    try:
        started.wait(5)
        assert sender.questions(["b"]).result() is None
    finally:
        release.set()
    assert all(call.result() == [[1, 3]] for call in occupied)
    assert len(calls) == config.transport_slots


def test_a_timely_answer_can_be_read_after_the_words_finish(service, monkeypatch):
    embedding, _, answers = service
    answers.append(reply((0, [1, 3])))
    monkeypatch.setattr(embedding, "monotonic", lambda: 100)
    call = embedding.client(settings()).questions(["a"])
    assert call.result() == [[1, 3]]
    monkeypatch.setattr(embedding, "monotonic", lambda: 105)
    assert call.result() == [[1, 3]]


def test_shutdown_can_interrupt_an_item_request(service):
    embedding, _, answers = service
    started, stopped = threading.Event(), threading.Event()

    async def pending():
        started.set()
        try:
            await asyncio.sleep(5)
        finally:
            stopped.set()

    answers.append(pending)
    call = embedding.client(settings()).items(["a"])
    assert started.wait(3)
    call.cancel()
    assert call.result() is None
    assert stopped.wait(2)
