"""A failed read of the full mem0 or Honcho memory is an error with either ``failure_policy.read``.

The services are stand-ins behind the real HTTP clients of mem0 and Honcho.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from types import SimpleNamespace

import httpx
import pytest
from _router_auth_helpers import make_authed_test_app
from fastapi.testclient import TestClient
from test_account_export import (
    _REAL_MEMORY_EXPORT_DOCUMENT,
    A_ID,
    MEMORY_READ,
    MEMORY_UNREADABLE,
    PERSON_A,
    _archive,
    _Deployment,
    _memory_lines,
    _skipped,
    _two_people,
)

from app.gateway import account_export
from app.gateway.routers import memory as memory_router
from deerflow.agents.lead_agent.prompt import _get_memory_context
from deerflow.agents.memory import tools
from deerflow.agents.memory.backends.honcho.client import HonchoClient
from deerflow.agents.memory.backends.honcho.honcho_manager import HonchoMemoryManager
from deerflow.agents.memory.backends.mem0 import mem0_manager
from deerflow.agents.memory.backends.mem0.client import Mem0Client
from deerflow.agents.memory.manager import MemoryReadError
from deerflow.config.memory_config import MemoryConfig

SERVICE_TEXT = "private-service-text"
ANSWER = {"detail": "The memory could not be read. Try again later."}
BACKENDS = ["mem0", "honcho"]
POLICIES = ["fail_open", "fail_closed"]
ROUTES = [("GET", "/api/memory"), ("GET", "/api/memory/export"), ("POST", "/api/memory/reload"), ("GET", "/api/memory/status")]


def _unreachable(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError(SERVICE_TEXT, request=request)


FAILURES: dict[str, Callable[[httpx.Request], httpx.Response]] = {
    "server-error": lambda request: httpx.Response(500, text=SERVICE_TEXT),
    "unreachable": _unreachable,
    "proxy-404": lambda request: httpx.Response(404, text=f"<html>{SERVICE_TEXT}</html>"),
    # What Honcho says for its own 404s is no statement that a person has no memory.
    "service-404": lambda request: httpx.Response(404, json={"detail": "Peer or session not found"}),
}


def _empty(request: httpx.Request) -> httpx.Response:
    """What each service answers when it holds nothing, also for somebody it never heard of."""
    return httpx.Response(200, json={"representation": ""} if request.url.path.endswith("/representation") else {"results": []})


@pytest.fixture
def anyio_backend():
    return "asyncio"


def _manager(monkeypatch, backend: str, policy: str, handler):
    requests: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return handler(request)

    config = {"failure_policy": {"read": policy}}
    if backend == "mem0":
        monkeypatch.setenv("MEM0_API_KEY", "synthetic-key")
        monkeypatch.setattr(mem0_manager, "Mem0Client", lambda **kwargs: Mem0Client(**kwargs, transport=httpx.MockTransport(record)))
        return mem0_manager.Mem0Manager(backend_config=config), requests
    manager = HonchoMemoryManager.from_config({"base_url": "http://honcho.test", **config})
    manager._client = HonchoClient(manager._config, transport=httpx.MockTransport(record))
    return manager, requests


def _app():
    app = make_authed_test_app(user_factory=lambda: PERSON_A, bind_current_user=True)
    app.include_router(memory_router.router)
    return app


@pytest.mark.parametrize("failure", FAILURES)
@pytest.mark.parametrize("policy", POLICIES)
@pytest.mark.parametrize("backend", BACKENDS)
def test_the_memory_routes_answer_503_without_the_service_s_words(monkeypatch, caplog, backend, policy, failure):
    manager, requests = _manager(monkeypatch, backend, policy, FAILURES[failure])
    monkeypatch.setattr("deerflow.agents.memory.get_memory_manager", lambda: manager)

    with TestClient(_app(), raise_server_exceptions=False) as client:
        answers = [client.request(method, path) for method, path in ROUTES]

    assert [(answer.status_code, answer.json()) for answer in answers] == [(503, ANSWER)] * len(ROUTES)
    assert len(requests) == len(ROUTES)  # One call each, as when the read succeeds.
    assert "could not be read" in caplog.text or "read failed" in caplog.text
    assert SERVICE_TEXT not in caplog.text


@pytest.mark.parametrize("policy", POLICIES)
@pytest.mark.parametrize("backend", BACKENDS)
def test_a_memory_that_is_read_and_empty_is_an_empty_document(monkeypatch, backend, policy):
    manager, requests = _manager(monkeypatch, backend, policy, _empty)
    monkeypatch.setattr("deerflow.agents.memory.get_memory_manager", lambda: manager)

    with TestClient(_app()) as client:
        answers = [client.request(method, path) for method, path in ROUTES]

    assert [answer.status_code for answer in answers] == [200] * len(ROUTES)
    assert answers[0].json()["facts"] == []
    assert len(requests) == len(ROUTES)


async def _download(tmp_path, monkeypatch, backend: str, policy: str, handler) -> tuple[dict[str, bytes], dict[str, str], str]:
    deployment = _Deployment(tmp_path, monkeypatch)
    await _two_people(deployment)
    deployment.agents[A_ID] = [{"name": "analyst"}]
    manager, _ = _manager(monkeypatch, backend, policy, handler)
    monkeypatch.setattr(account_export, "memory_export_document", _REAL_MEMORY_EXPORT_DOCUMENT)
    monkeypatch.setattr("deerflow.agents.memory.get_memory_manager", lambda: manager)
    job = await deployment.export(PERSON_A)
    return _archive(job), _skipped(job), job.state


@pytest.mark.anyio
@pytest.mark.parametrize("policy", POLICIES)
@pytest.mark.parametrize("backend", BACKENDS)
async def test_a_download_names_the_memory_that_could_not_be_read(tmp_path, monkeypatch, backend, policy):
    entries, skipped, state = await _download(tmp_path, monkeypatch, backend, policy, FAILURES["server-error"])

    assert state == "ready"
    assert _memory_lines(entries) == [MEMORY_UNREADABLE, "- memory.json: it could not be read"]
    assert "memory.json" not in entries and "agents/analyst/memory.json" not in entries
    # Honcho keeps no memory per custom agent, so there is nothing to leave out.
    expected = {"memory.json": "unreadable"} | ({"agents/analyst/memory.json": "unreadable"} if backend == "mem0" else {})
    assert skipped == expected


@pytest.mark.anyio
@pytest.mark.parametrize("policy", POLICIES)
@pytest.mark.parametrize("backend", BACKENDS)
async def test_a_download_of_an_empty_memory_has_the_usual_line(tmp_path, monkeypatch, backend, policy):
    entries, skipped, _ = await _download(tmp_path, monkeypatch, backend, policy, _empty)

    assert _memory_lines(entries) == [MEMORY_READ]
    assert json.loads(entries["memory.json"])["facts"] == []
    assert skipped == {}


@pytest.mark.parametrize("backend", BACKENDS)
def test_a_run_still_follows_the_policy_while_the_service_fails(monkeypatch, backend):
    app_config = SimpleNamespace(memory=MemoryConfig())
    for policy in POLICIES:
        manager, _ = _manager(monkeypatch, backend, policy, FAILURES["server-error"])
        monkeypatch.setattr("deerflow.agents.memory.get_memory_manager", lambda: manager)
        if policy == "fail_open":
            assert _get_memory_context(app_config=app_config, user_id="u1") == ""
            assert manager.search("anything", user_id="u1") == []
        else:
            with pytest.raises(MemoryReadError):
                _get_memory_context(app_config=app_config, user_id="u1")
            with pytest.raises(MemoryReadError):
                manager.search("anything", user_id="u1")


def _call(monkeypatch, manager, tool: str) -> dict:
    monkeypatch.setattr("deerflow.agents.memory.get_memory_manager", lambda: manager)
    runtime = SimpleNamespace(context={"user_id": "runtime-user"})
    arguments = "m1" if tool == "memory_get" else "The stockroom is counted on Fridays"
    return json.loads(getattr(tools, f"{tool}_tool").func(runtime, arguments))


@pytest.mark.parametrize("tool", ["memory_get", "memory_add"])
@pytest.mark.parametrize("policy", POLICIES)
@pytest.mark.parametrize("backend", BACKENDS)
def test_a_memory_tool_says_that_the_memory_could_not_be_read_and_stops(monkeypatch, caplog, backend, policy, tool):
    manager, requests = _manager(monkeypatch, backend, policy, FAILURES["server-error"])

    def never(*args, **kwargs):
        raise AssertionError("nothing is added after a read that failed")

    monkeypatch.setattr(type(manager), "create_fact", never)

    assert _call(monkeypatch, manager, tool) == {"error": "The memory could not be read."}
    assert len(requests) == 1
    assert SERVICE_TEXT not in caplog.text


@pytest.mark.parametrize(
    ("tool", "error"),
    [("memory_get", "Fact not found: m1"), ("memory_add", "memory backend {} does not support create_fact")],
)
@pytest.mark.parametrize("backend", BACKENDS)
def test_a_memory_tool_answers_as_before_when_the_read_succeeds(monkeypatch, backend, tool, error):
    manager, _ = _manager(monkeypatch, backend, "fail_open", _empty)

    assert _call(monkeypatch, manager, tool) == {"error": error.format(type(manager).__name__)}
