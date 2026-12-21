"""A service's question through the served Gateway: card, admission, answer, replay, and the question's route.

Real auth, run admission, worker, journal, checkpoints and the remote MCP
sender; the model and the service are loopback stand-ins
(``_service_question_gateway``, ``AskingService``).
"""

from __future__ import annotations

import json
import logging
import sqlite3
import uuid
from contextlib import closing
from types import SimpleNamespace

import httpx
import pytest
from _service_question_gateway import ASK, SEEN, answer_body, serve_asking_gateway
from support.asking_service import FOUR, MARKER, AskingService
from support.mcp_endpoint_stubs import EndpointStub
from test_turn_phase_gateway_stream_e2e import _register_and_create_thread, _run_body

from deerflow.mcp import service_questions as words


@pytest.fixture(scope="module")
def stub():
    with EndpointStub() as served:
        yield served


@pytest.fixture(scope="module")
def gateway(tmp_path_factory, stub):
    with serve_asking_gateway(tmp_path_factory.mktemp("service-questions"), stub) as served:
        yield served


@pytest.fixture
def asking(stub):
    stub.tool_answers["echo"] = service = AskingService(FOUR)
    return service


def _person(gateway):
    client = httpx.Client(base_url=gateway.loopback_url, timeout=60)
    csrf, thread_id = _register_and_create_thread(client, gateway.loopback_url)
    client.headers["X-CSRF-Token"] = csrf
    return SimpleNamespace(client=client, thread="/api/threads/" + thread_id, thread_id=thread_id)


def _wait(person, body):
    return person.client.post(person.thread + "/runs/wait", json=body)


@pytest.fixture
def asked(gateway, asking):
    SEEN.clear()
    person = _person(gateway)
    response = _wait(person, _run_body(ASK))
    assert response.is_success, response.text
    card = response.json()["messages"][-1]["artifact"]["human_input"]
    assert card["source"] == "service_question"
    yield SimpleNamespace(person=person, card=card, request_id=card["request_id"])
    person.client.close()


def test_the_card_carries_ids_and_only_the_asker_reads_the_question(gateway, asked):
    state = asked.person.client.get(asked.person.thread + "/state").json()
    feed = asked.person.client.get(asked.person.thread + "/messages/page").json()
    for stored in (state, feed):
        assert MARKER not in json.dumps(stored) and "opaque-state" not in json.dumps(stored)
    question = asked.person.client.get(f"{asked.person.thread}/service-questions/{asked.request_id}").json()
    assert question["state"] == "open" and MARKER in question["message"] and question["vendor"] == "records"
    assert question["scope"] == "company"
    assert [choice["value"] for choice in question["choices"]] == [value for value, _ in FOUR if question["administrator"] or "ALWAYS" not in value]
    assert "request_state" not in question and "opaque-state" not in json.dumps(question)

    stranger = _person(gateway)
    assert stranger.client.get(f"{asked.person.thread}/service-questions/{asked.request_id}").status_code in {403, 404}


def test_the_question_text_and_state_reach_no_stored_or_logged_surface(gateway, asking, caplog):
    # The Gateway's configured level. At DEBUG the MCP library logs every request it sends, whole.
    caplog.set_level(logging.INFO)
    person = _person(gateway)
    first = _wait(person, _run_body(ASK))
    request_id = first.json()["messages"][-1]["artifact"]["human_input"]["request_id"]
    _wait(person, answer_body(request_id, "ALLOW_THIS_TIME"))
    surfaces = {"wait": first.text, "state": person.client.get(person.thread + "/state").text, "feed": person.client.get(person.thread + "/messages/page").text, "export": person.client.get(person.thread + "/export").text}
    for run in person.client.get(person.thread + "/runs").json():
        surfaces["events " + run["run_id"]] = person.client.get(f"{person.thread}/runs/{run['run_id']}/events").text
    surfaces["log"] = "\n".join(record.getMessage() for record in caplog.records)
    for name, text in surfaces.items():
        assert MARKER not in text and "opaque-state" not in text and "Always for everything" not in text, name
    person.client.close()


def test_an_answer_is_replayed_once_and_the_model_reads_the_result_not_the_answer(gateway, asked, asking):
    response = _wait(asked.person, answer_body(asked.request_id, "ALLOW_THIS_TIME", text="I pick ALLOW_THIS_TIME, Just this time"))
    assert response.is_success, response.text
    assert asking.replays[0]["inputResponses"]["approval"]["content"] == {"decision": "ALLOW_THIS_TIME"}
    assert response.json()["messages"][-1]["content"].endswith("done:ALLOW_THIS_TIME")
    given = SEEN[-1]
    hidden = [message for message in given if getattr(message, "additional_kwargs", {}).get("human_input_response")]
    [answer] = [message.text for message in hidden]
    assert words.ANSWER_TEXT in answer and "ALLOW_THIS_TIME" not in answer and "pick" not in answer
    assert hidden[0].additional_kwargs["human_input_response"]["option_id"] == "answer"
    assert "Just this time" not in json.dumps([message.model_dump() for message in given if message.type == "human"], default=str)

    question = asked.person.client.get(f"{asked.person.thread}/service-questions/{asked.request_id}").json()
    assert question["state"] == "answered" and question["outcome"] == {"kind": "once", "label": "Just this time"} and "message" not in question

    again = _wait(asked.person, answer_body(asked.request_id, "ALLOW_THIS_TIME"))
    assert again.status_code == 409 and len(asking.replays) == 1


@pytest.mark.parametrize(
    ("change", "status"),
    [
        (lambda card: answer_body(card["request_id"], "NOT_OFFERED"), 422),
        (lambda card: answer_body(uuid.uuid4().hex, "ALLOW_THIS_TIME"), 409),
        (lambda card: {**answer_body(card["request_id"], "ALLOW_THIS_TIME"), "metadata": {"regenerate_from_message_id": "m", "replay_kind": "edit"}}, 409),
    ],
    ids=["value-not-offered", "unknown-question", "replay"],
)
def test_answers_that_are_not_admitted_send_nothing(gateway, asked, asking, change, status):
    response = _wait(asked.person, change(asked.card))
    assert response.status_code == status, response.text
    assert asking.replays == []
    assert asked.person.client.get(f"{asked.person.thread}/service-questions/{asked.request_id}").json()["state"] == "open"


@pytest.mark.parametrize("administrator", [False, True])
def test_an_address_configured_for_everyone_limits_lasting_choices_to_administrators(gateway, asked, asking, administrator, monkeypatch):
    async def role(request):
        return administrator

    monkeypatch.setattr("app.gateway.deps.is_admin_user", role)
    question = asked.person.client.get(f"{asked.person.thread}/service-questions/{asked.request_id}").json()
    assert question["scope"] == "company"
    assert question["withheld"] == (0 if administrator else 2)
    response = _wait(asked.person, answer_body(asked.request_id, "ALWAYS_ALLOW_ACTION"))
    if not administrator:
        assert response.status_code == 403
        assert asking.replays == []
        return
    assert response.is_success, response.text
    assert asking.replays[0]["inputResponses"]["approval"]["content"] == {"decision": "ALWAYS_ALLOW_ACTION"}


def test_another_person_cannot_answer(gateway, asked, asking):
    stranger = _person(gateway)
    response = stranger.client.post(asked.person.thread + "/runs/wait", json=answer_body(asked.request_id, "ALLOW_THIS_TIME"))
    assert response.status_code in {403, 404}
    assert asking.replays == []


def test_writing_on_ends_the_open_question_for_good(gateway, asked, asking):
    response = _wait(asked.person, _run_body("Never mind."))
    assert response.is_success, response.text
    question = asked.person.client.get(f"{asked.person.thread}/service-questions/{asked.request_id}").json()
    assert question["state"] == "not_answered" and "message" not in question
    card = next(message for message in SEEN[-1] if message.type == "tool")
    assert words.NOT_ANSWERED.replace("{vendor}", "records") in card.text
    assert _wait(asked.person, answer_body(asked.request_id, "ALLOW_THIS_TIME")).status_code == 409
    assert asking.replays == []


def test_a_token_run_has_nobody_there_and_a_token_cannot_answer(gateway, asked, asking):
    created = asked.person.client.post("/api/v1/auth/pats", json={"name": "script", "scopes": ["threads:read", "threads:write", "runs:create", "runs:read"]})
    assert created.status_code == 201, created.text
    with httpx.Client(base_url=gateway.loopback_url, timeout=60, headers={"Authorization": f"Bearer {created.json()['token']}"}) as api:
        refused = api.post(asked.person.thread + "/runs/wait", json=answer_body(asked.request_id, "ALLOW_THIS_TIME"))
        assert refused.status_code == 403, refused.text
        thread_id = str(uuid.uuid4())
        assert api.post("/api/threads", json={"thread_id": thread_id, "metadata": {}}).status_code == 200
        smuggled = {"service_question_asker": {"user_id": asked.card["requester_id"], "origin": "web"}}
        body = _run_body(ASK)
        body["context"] = {**body["context"], **smuggled}
        body["config"] = {**body["config"], "context": dict(smuggled), "configurable": dict(smuggled)}
        response = api.post(f"/api/threads/{thread_id}/runs/wait", json=body)
        assert response.is_success, response.text
        [run] = api.get(f"/api/threads/{thread_id}/runs").json()
    assert (run["status"], run["stop_reason"]) == ("success", "service_asks:records")
    tools = [message for message in response.json()["messages"] if message["type"] == "tool"]
    assert [message["content"] for message in tools] == [words.NOBODY_THERE.replace("{vendor}", "records")]
    assert not any((message.get("artifact") or {}).get("human_input") for message in tools)
    assert asking.replays == []


def _question_rows(gateway, request_id):
    [database] = [path for path in (gateway.tmp_home / "deer-flow-home" / "db").glob("*.db") if "service_questions" in _tables(path)]
    with closing(sqlite3.connect(database)) as db:
        return db.execute("SELECT state FROM service_questions WHERE id = ?", (request_id,)).fetchall()


def _tables(path):
    with closing(sqlite3.connect(path)) as db:
        return {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def test_deleting_the_conversation_removes_its_questions(gateway, asked):
    assert _question_rows(gateway, asked.request_id) == [("open",)]
    assert asked.person.client.delete(asked.person.thread).is_success
    assert _question_rows(gateway, asked.request_id) == []


def test_a_client_cannot_stamp_who_can_be_asked(gateway, asking):
    SEEN.clear()
    person = _person(gateway)
    smuggled = {"service_question_asker": {"user_id": "someone", "origin": "web"}, "service_question_declined": True}
    body = {**_run_body(ASK), "config": {"recursion_limit": 100, "configurable": dict(smuggled)}}
    body["context"] = {**body["context"], **smuggled}
    response = _wait(person, body)
    assert response.is_success, response.text
    assert response.json()["messages"][-1]["artifact"]["human_input"]["requester_id"] != "someone"
