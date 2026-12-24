"""An address with a NUL in it names nothing. Every address answers so, to everybody, before anything is asked of a database."""

import re
import uuid

import pytest
from starlette.websockets import WebSocketDisconnect
from support.real_gateway import PASSWORD
from support.real_gateway import real_gateway as real_gateway
from test_text_that_cannot_be_stored import routes

pytestmark = pytest.mark.no_auto_user


def _addresses(app):
    """Every method and path, with a NUL in one parameter after another, and once more with one in the query."""
    for route in routes(app.routes):
        for method in sorted(route.methods):
            names = re.findall(r"{(\w+)", route.path)
            for spoiled in names:
                yield method, re.sub(r"{(\w+)(:\w+)?}", lambda part: "o%00ne" if part[1] == spoiled else "one", route.path), 404
            yield method, re.sub(r"{\w+(:\w+)?}", "one", route.path) + "?limit=1&anything=o%00ne", 422


def test_every_address_answers_alike(real_gateway):
    tried = {404: 0, 422: 0}
    for person in ("signed in", "a stranger"):
        if person == "a stranger":
            real_gateway.cookies.clear()
        for method, path, status in _addresses(real_gateway.app):
            answered = real_gateway.request(method, path)
            assert answered.status_code == status, (person, method, path, answered.text)
            assert method == "HEAD" or set(answered.json()) == {"detail"}
            assert answered.headers["cache-control"] == "no-store"
            tried[status] += 1
        for path in ("/api/threads/o%00ne/browser/stream", "/api/threads/one/browser/stream?frame_format=o%00ne"):
            with pytest.raises(WebSocketDisconnect), real_gateway.websocket_connect(path):
                pass

    assert tried[404] > 400 and tried[422] > 400


def test_a_checkpoint_named_in_a_body_is_refused_too(real_gateway):
    """The library that keeps checkpoints asks its database itself, so its refusal is another one."""
    thread = str(uuid.uuid4())
    assert real_gateway.post("/api/threads", json={"thread_id": thread, "metadata": {}}).status_code == 200
    run = {"assistant_id": "lead_agent", "input": {"messages": [{"role": "user", "content": "one"}]}}
    for path, body in (("history", {"before": "a\x00b"}), ("state", {"values": {"title": "one"}, "checkpoint_id": "a\x00b"}), ("runs/wait", {**run, "checkpoint_id": "a\x00b"})):
        answered = real_gateway.post(f"/api/threads/{thread}/{path}", json=body)
        assert (answered.status_code, set(answered.json())) == (422, {"detail"}), (path, answered.text)
    assert real_gateway.post(f"/api/threads/{thread}/runs/wait", json=run).status_code == 200


def test_the_sign_for_a_percent_is_none(real_gateway):
    assert real_gateway.get("/api/projects?anything=a%2500b").status_code == 200


def test_words_to_search_for_lose_it(real_gateway):
    real_gateway.cookies.clear()
    del real_gateway.headers["X-CSRF-Token"]
    assert real_gateway.post("/api/v1/auth/register", json={"email": "somebody@example.com", "password": PASSWORD}).status_code == 201
    found = real_gateway.get("/api/v1/auth/users?limit=5&query=per%00son@example.com")
    assert (found.status_code, [person["email"] for person in found.json()["users"]]) == (200, ["person@example.com"]), found.text
