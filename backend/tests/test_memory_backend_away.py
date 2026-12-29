"""A memory backend that cannot be built costs no reply, and reading answers as after a failed read."""

import gc
import json
import logging
import threading
import weakref
from types import SimpleNamespace

import httpx
import pytest
from _agent_e2e_helpers import FakeToolCallingModel
from _mem0_standin import Mem0StandIn
from _router_auth_helpers import make_authed_test_app
from fastapi.testclient import TestClient
from langchain.agents import create_agent
from langchain_core.messages import AIMessage, HumanMessage
from sqlalchemy.exc import SQLAlchemyError
from test_agent_conversation_http import app_for
from test_agent_instance_memory import setup_memory
from test_agent_instances import ALICE, create
from test_agent_instances import instances as instances

from app.gateway.routers import memory as memory_routes
from deerflow.agents import memory
from deerflow.agents.lead_agent.prompt import _get_memory_context
from deerflow.agents.memory import MemoryReadError, get_memory_manager, reset_memory_manager, tools
from deerflow.agents.memory import manager as manager_module
from deerflow.agents.memory.backends.mem0.client import Mem0Client, Mem0ResponseError
from deerflow.agents.middlewares.memory_middleware import MemoryMiddleware
from deerflow.config.memory_config import MemoryConfig, get_memory_config, set_memory_config

SAID = "The shop opens at nine."
REPLY = "Noted."
UNBUILT = "The memory backend could not be built, so no memory is used now (Mem0ResponseError)"


@pytest.fixture
def mem0(monkeypatch: pytest.MonkeyPatch):
    service = Mem0StandIn().install(monkeypatch)
    before = get_memory_config()
    set_memory_config(MemoryConfig(manager_class="mem0", backend_config={"startup_policy": "fail_fast"}))
    reset_memory_manager()
    yield service
    reset_memory_manager()
    set_memory_config(before)


def clock(monkeypatch) -> list[float]:
    """The time the factory sees, which only the test moves."""
    now = [1000.0]
    monkeypatch.setattr(manager_module, "time", SimpleNamespace(monotonic=lambda: now[0]))
    return now


def fail_to_build(times: int = 1):
    for _ in range(times):
        with pytest.raises(Mem0ResponseError):
            get_memory_manager()


def agent():
    model = FakeToolCallingModel(responses=[AIMessage(content=REPLY)])
    return create_agent(model=model, tools=[], middleware=[MemoryMiddleware()])


def asked():
    return {"messages": [HumanMessage(content=SAID)]}


def assert_logged_without_content(caplog: pytest.LogCaptureFixture) -> None:
    said = [record for record in caplog.records if record.name.startswith("deerflow.agents.memory") and record.levelno >= logging.WARNING]
    assert [(record.getMessage(), record.exc_info) for record in said] == [(UNBUILT, None)]
    for private in (SAID, REPLY, "stand-in-key"):
        assert private not in caplog.text


@pytest.mark.asyncio
async def test_the_reply_stands_when_the_backend_cannot_be_built(mem0, caplog):
    mem0.down = True
    with caplog.at_level(logging.WARNING):
        state = await agent().ainvoke(asked(), context={"thread_id": "t1"})
    assert state["messages"][-1].content == REPLY
    assert_logged_without_content(caplog)


def test_the_reply_stands_without_an_event_loop(mem0, caplog):
    mem0.down = True
    with caplog.at_level(logging.WARNING):
        state = agent().invoke(asked(), context={"thread_id": "t1"})
    assert state["messages"][-1].content == REPLY
    assert_logged_without_content(caplog)


def test_reading_answers_503_until_the_backend_can_be_built(mem0, monkeypatch):
    now = clock(monkeypatch)
    mem0.down = True
    app = make_authed_test_app()
    app.include_router(memory_routes.router)
    with TestClient(app) as client:
        response = client.get("/api/memory")
        assert response.status_code == 503
        assert response.json() == {"detail": "The memory could not be read. Try again later."}
        mem0.down = False
        now[0] += 31
        assert client.get("/api/memory").status_code == 200


def test_the_memory_context_is_left_out_and_the_log_names_the_class_alone(mem0, caplog):
    mem0.down = True
    with caplog.at_level(logging.WARNING):
        assert _get_memory_context(user_id="alice") == ""
    assert [(record.getMessage(), record.exc_info) for record in caplog.records if record.levelno >= logging.WARNING] == [(UNBUILT, None)]


def test_building_it_still_fails_at_start(mem0):
    mem0.down = True
    with pytest.raises(Exception, match="500"):
        get_memory_manager()


@pytest.mark.asyncio
@pytest.mark.parametrize("how", ["invoke", "ainvoke"])
async def test_an_error_of_a_built_backend_is_not_hidden(mem0, monkeypatch, how):
    get_memory_manager()

    def broken():
        raise LookupError("broken")

    monkeypatch.setattr(memory, "get_memory_manager", broken)
    with pytest.raises(LookupError):
        if how == "ainvoke":
            await agent().ainvoke(asked(), context={"thread_id": "t1"})
        else:
            agent().invoke(asked(), context={"thread_id": "t1"})
    app = make_authed_test_app()
    app.include_router(memory_routes.router)
    with TestClient(app, raise_server_exceptions=False) as client:
        assert client.get("/api/memory").status_code == 500


class CountedLock:
    """The factory's lock, which says when *callers* have come to it."""

    def __init__(self, callers: int) -> None:
        self.lock, self.callers, self.came = threading.Lock(), callers, []
        self.all_came = threading.Event()

    def __enter__(self):
        self.came.append(1)
        if len(self.came) == self.callers:
            self.all_came.set()
        self.lock.acquire()

    def __exit__(self, *_):
        self.lock.release()


def test_callers_at_once_wait_for_one_attempt(mem0, monkeypatch):
    lock = CountedLock(5)
    monkeypatch.setattr(manager_module, "_manager_lock", lock)
    asked_service = []

    def slow_and_down(client):
        asked_service.append(1)
        assert lock.all_came.wait(timeout=10)
        raise Mem0ResponseError("no answer")

    monkeypatch.setattr(Mem0Client, "ping", slow_and_down)
    failed = []

    def one():
        try:
            get_memory_manager()
        except Mem0ResponseError as error:
            failed.append(error)

    threads = [threading.Thread(target=one) for _ in range(5)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)
    assert len(failed) == 5 and len(asked_service) == 1


def test_a_failed_build_is_tried_again_after_30_seconds(mem0, monkeypatch):
    now = clock(monkeypatch)
    mem0.down = True
    fail_to_build(3)
    mem0.down = False
    now[0] += 29
    fail_to_build()
    assert len(mem0.calls) == 1
    now[0] += 2
    assert get_memory_manager() is get_memory_manager()
    assert len(mem0.calls) == 2


def test_changed_settings_are_tried_at_once(mem0):
    mem0.down = True
    fail_to_build()
    mem0.down = False
    set_memory_config(MemoryConfig(manager_class="mem0", backend_config={"startup_policy": "fail_fast", "timeout_seconds": 3}))
    get_memory_manager()


def test_a_reset_forgets_the_failed_build(mem0):
    mem0.down = True
    fail_to_build()
    mem0.down = False
    reset_memory_manager()
    get_memory_manager()


@pytest.mark.asyncio
async def test_a_synths_memory_answers_503_while_the_backend_cannot_be_built(mem0, instances, monkeypatch):
    agents, authority, threads, _sf, _memory = await setup_memory(instances)
    synth = await create(agents)
    mem0.down = True
    app = app_for(agents, authority, threads, monkeypatch, actor=ALICE, permissions=["agents:read", "agents:write", "memory:read", "memory:write"])
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test", cookies={"access_token": "fixture"}) as client:
        base = f"/api/agent-instances/{synth.id}/memory"
        for path in (base, f"{base}/export"):
            response = await client.get(path)
            assert (response.status_code, response.json()) == (503, {"detail": "The memory could not be read. Try again later."})
        cleared = await client.delete(base)
        assert (cleared.status_code, cleared.json()) == (500, {"detail": "Failed to clear memory data."})


@pytest.mark.parametrize(
    ("tool", "given"),
    [
        (tools.memory_search_tool, {"query": SAID}),
        (tools.memory_get_tool, {"fact_id": "f1"}),
        (tools.memory_add_tool, {"content": SAID}),
        (tools.memory_update_tool, {"fact_id": "f1", "content": SAID}),
        (tools.memory_delete_tool, {"fact_id": "f1"}),
    ],
    ids=lambda value: getattr(value, "name", ""),
)
def test_a_memory_tool_gives_the_fixed_text_while_the_backend_cannot_be_built(mem0, caplog, tool, given):
    mem0.down = True
    runtime = SimpleNamespace(context={"user_id": "alice"}, tool_call_id="c1", state={})
    with caplog.at_level(logging.WARNING):
        answer = tool.func(runtime=runtime, **given)
    assert json.loads(answer) == {"error": "The memory could not be read."}
    said = [record for record in caplog.records if record.levelno >= logging.WARNING]
    assert said[0].getMessage() == UNBUILT
    assert [record.exc_info for record in said] == [None] * len(said)
    assert "500" not in caplog.text and SAID not in caplog.text


@pytest.mark.parametrize("error", [OSError("disk"), SQLAlchemyError("database"), MemoryReadError("record")], ids=lambda error: type(error).__name__)
def test_an_error_that_can_end_a_run_is_not_kept(mem0, monkeypatch, error):
    ping = Mem0Client.ping
    failures = [error]

    def once(client):
        if failures:
            raise failures.pop()
        ping(client)

    monkeypatch.setattr(Mem0Client, "ping", once)
    with pytest.raises(type(error)):
        get_memory_manager()
    assert get_memory_manager() is get_memory_manager()


class Held:
    """What a caller has at hand while it asks for the memory."""


def test_a_kept_failure_holds_nothing_of_a_caller_and_is_new_for_each(mem0):
    mem0.down = True
    raised = []

    def caller():
        held = Held()
        try:
            try:
                raise KeyError(held)
            except KeyError:
                get_memory_manager()
        except Mem0ResponseError as error:
            raised.append(error)
        return weakref.ref(held)

    caller()  # The one that tries.
    later_callers = [caller(), caller()]
    assert raised[1] is not raised[2]
    raised.clear()
    gc.collect()
    assert [ref() for ref in later_callers] == [None, None]


def test_a_search_that_fails_in_a_built_backend_gives_the_fixed_text(mem0):
    set_memory_config(MemoryConfig(manager_class="mem0", backend_config={"failure_policy": {"read": "fail_closed"}}))
    reset_memory_manager()
    get_memory_manager()
    mem0.down = True
    runtime = SimpleNamespace(context={"user_id": "alice"}, tool_call_id="c1", state={})
    answer = tools.memory_search_tool.func(runtime=runtime, query=SAID)
    assert json.loads(answer) == {"error": "The memory could not be read."}
