"""A question can be sent ahead while the caller searches the words."""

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
    with ThreadPoolExecutor(4) as workers:
        monkeypatch.setattr(embedding, "_workers", workers)
        yield embedding, calls, answers
    embedding.client.cache_clear()


def test_no_call_without_settings(service):
    embedding, calls, _ = service
    assert embedding.client(DeerMemConfig().embedding) is None and calls == []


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
    assert sender.questions(["d"]).result() is None
    now += 30
    answers.append(reply((0, [3, 4])))
    assert sender.questions(["e"]).result() == [[3, 4]]
    assert len(calls) == 4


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
        assert await sender.questions(["c"]).wait() is None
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
        assert sender.questions(["b"]).result() is None
        assert len(calls) == 1
    finally:
        release.set()


def test_a_full_pool_does_not_queue_more_texts(service, monkeypatch):
    embedding, calls, answers = service
    sender = embedding.client(settings())
    monkeypatch.setattr(embedding, "_slots", threading.BoundedSemaphore(1))
    started, release = threading.Event(), threading.Event()

    async def busy():
        started.set()
        release.wait(5)
        return reply((0, [1, 3]))

    answers.append(busy)
    first = sender.items(["a"])
    try:
        assert started.wait(3)
        assert sender.questions(["b"]).result() is None
    finally:
        release.set()
    assert first.result() == [[1, 3]]
    assert len(calls) == 1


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
