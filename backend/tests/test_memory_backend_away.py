"""A memory backend that cannot be built costs no reply, and reading answers as after a failed read."""

import logging

import pytest
from _agent_e2e_helpers import FakeToolCallingModel
from _mem0_standin import Mem0StandIn
from _router_auth_helpers import make_authed_test_app
from fastapi.testclient import TestClient
from langchain.agents import create_agent
from langchain_core.messages import AIMessage, HumanMessage

from app.gateway.routers import memory as memory_routes
from deerflow.agents import memory
from deerflow.agents.lead_agent.prompt import _get_memory_context
from deerflow.agents.memory import get_memory_manager, reset_memory_manager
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


def test_reading_answers_503_until_the_backend_can_be_built(mem0):
    mem0.down = True
    app = make_authed_test_app()
    app.include_router(memory_routes.router)
    with TestClient(app) as client:
        response = client.get("/api/memory")
        assert response.status_code == 503
        assert response.json() == {"detail": "The memory could not be read. Try again later."}
        mem0.down = False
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
