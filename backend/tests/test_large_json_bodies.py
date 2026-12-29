"""A body of thousands of entries is read off the event loop, and answered as FastAPI answers any other."""

from __future__ import annotations

import json
import sys
import threading

import pytest
from fastapi import Depends, FastAPI, Request
from fastapi.testclient import TestClient
from pydantic import BaseModel, Field

from app.gateway import large_json as large
from app.gateway.app import create_app
from app.gateway.large_json import checked, large_json, loads_in_steps
from app.gateway.storable_text import invalid_handler, storable_text

GOOD = (
    {"facts": [{"id": "a", "content": 'say "hi", {then} [go]\n\\'}, {"id": "b", "content": "ß 漢 😀", "topics": ["x", ["y"]]}], "user": {}, "n": [], "deep": {"document": {"facts": [1, -2.5e3, True, None]}}},
    [],
    {},
    [[], [[]], {"": {"": ""}}],
    "text",
    7,
    None,
    {"twice": 1},
)
BAD = ("", "{", "[1", "[1,]", "[1 2]", '{"a"}', '{"a":}', '{"a":1,}', "{a:1}", '{"a":1} x', "[1]]", "nope", '{"a":"\n"}', "[,1]", '{"a" 1}', '{"facts":[{"id":1,}]}')


@pytest.mark.parametrize("value", GOOD)
@pytest.mark.parametrize("written", [{}, {"indent": 3}, {"ensure_ascii": False, "separators": (",", ":")}])
def test_it_reads_what_the_parser_reads(value, written):
    text = json.dumps(value, **written)
    for body in (text.encode(), text.encode("utf-16"), f" \r\n\t{text} \n".encode()):
        assert loads_in_steps(body) == json.loads(body) == value


def test_the_last_of_two_equal_names_counts():
    assert loads_in_steps(b'{"a": 1, "a": 2}') == {"a": 2}


@pytest.mark.parametrize("text", BAD)
def test_it_refuses_what_the_parser_refuses(text):
    for parse in (json.loads, loads_in_steps):
        with pytest.raises(json.JSONDecodeError):
            parse(text.encode())


class Entry(BaseModel):
    id: str
    content: str = Field(min_length=2)


class Sent(BaseModel):
    entries: list[Entry] = Field(default_factory=list)


@pytest.fixture
def client():
    app = FastAPI(dependencies=[Depends(storable_text("content"))])
    app.exception_handler(large.RequestValidationError)(invalid_handler)
    app.state.threads = []

    @app.post("/ordinary")
    async def ordinary(body: Sent):
        return body

    @app.post("/large")
    async def in_steps(request: Request):
        app.state.threads.append(threading.current_thread())

        def check(sent):
            app.state.threads.append(threading.current_thread())
            return checked(Sent, sent)

        return await large_json(request, check, "content")

    with TestClient(app) as client:
        yield client


def body(content="A text", **more):
    return json.dumps({"entries": [{"id": "a", "content": content, **more}]}).encode()


@pytest.mark.parametrize(
    ("sent", "kind"),
    [
        (body(), "application/json"),
        (body(), "application/problem+json; charset=utf-8"),
        (body("a\0b"), "application/json"),
        (body("a\ud800b"), "application/json"),
        (body(id="a\0"), "application/json"),
        (body("x"), "application/json"),
        (b'{"entries": 5}', "application/json"),
        (b"[]", "application/json"),
        (b"{", "application/json"),
        (b"", "application/json"),
        (body(), "text/plain"),
        (body(), "application/x-www-form-urlencoded"),
        (b"\xff\xfe\xff", "application/json"),
    ],
)
def test_it_answers_as_an_ordinary_route_does(client, sent, kind):
    ordinary, in_steps = (client.post(path, content=sent, headers={"content-type": kind}) for path in ("/ordinary", "/large"))
    assert in_steps.status_code == ordinary.status_code
    if ordinary.status_code == 200:
        assert in_steps.json() == ordinary.json()
    elif isinstance(ordinary.json()["detail"], list):
        assert [(one["type"], one["loc"][0]) for one in in_steps.json()["detail"]] == [(one["type"], one["loc"][0]) for one in ordinary.json()["detail"]]


def test_reading_and_checking_are_not_done_on_the_loop(client):
    assert client.post("/large", content=body(), headers={"content-type": "application/json"}).status_code == 200
    loop, checking = client.app.state.threads
    assert checking is not loop


def test_no_step_takes_the_whole(monkeypatch):
    """The parser and the models hold the interpreter until they are done, so what each gets at once stays small."""
    sizes, scan = [], large._scan

    def noted(text, at):
        value, end = scan(text, at)
        sizes.append(end - at)
        return value, end

    monkeypatch.setattr(large, "_scan", noted)
    for sent in ({"facts": [{"id": f"i{number}", "content": "x" * 50} for number in range(500)]}, {"document": {"facts": [{"id": f"i{number}", "content": "x" * 50} for number in range(500)]}}):
        assert loads_in_steps(json.dumps(sent).encode()) == sent
    assert max(sizes) < 200


def test_a_body_too_deep_is_refused_and_not_a_failure(client):
    depth = sys.getrecursionlimit() * 200
    answer = client.post("/large", content=b"[" * depth + b"]" * depth, headers={"content-type": "application/json"})
    assert answer.status_code in (400, 422)


def test_the_api_still_describes_both_imports():
    schema = create_app().openapi()
    for path in ("/api/memory/import", "/api/agent-instances/{instance_id}/memory/import"):
        described = schema["paths"][path]["post"]["requestBody"]
        assert described["required"]
        for ref in set(json.dumps(described).split('"#/components/schemas/')[1:]):
            assert ref.split('"')[0] in schema["components"]["schemas"], ref
