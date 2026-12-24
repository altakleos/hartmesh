"""PostgreSQL text cannot hold a NUL. One in a message must not hold up the conversation."""

import hashlib
import json
import uuid
from functools import partial

import pytest
from fastapi import HTTPException
from sqlalchemy import select, update
from support.real_gateway import ANSWER, AnsweringModel, real_gateway, started_again  # noqa: F401 - fixture

from app.gateway.run_inputs import RunInputRequest, _parse_input
from app.gateway.services import launch_scheduled_thread_run
from deerflow.persistence.engine import get_session_factory
from deerflow.persistence.models.run_event import RunEventRow
from deerflow.persistence.run.model import RunRow
from deerflow.runtime.events.store.db import DbRunEventStore

pytestmark = pytest.mark.no_auto_user

_LEAD = {"assistant_id": "lead_agent"}


def _conversation(browser) -> str:
    thread = str(uuid.uuid4())
    assert browser.post("/api/threads", json={"thread_id": thread, "metadata": {}}).status_code == 200
    return thread


def _say(browser, thread, content, **more):
    body = {**_LEAD, "input": {"messages": [{"role": "user", "content": content}]}, **more}
    return browser.post(f"/api/threads/{thread}/runs/wait", json=body)


def _goes_on(browser, thread, *before) -> None:
    """The next message is answered, and every run has ended."""
    said = _say(browser, thread, "and now?")
    assert said.status_code == 200, said.text
    statuses = [run["status"] for run in browser.get(f"/api/threads/{thread}/runs").json()]
    assert statuses == ["success", *before]


def test_a_message_is_answered_and_kept_without_it(real_gateway):  # noqa: F811
    for content in ("one\x00two", [{"type": "text", "text": "one\x00two"}]):
        thread = _conversation(real_gateway)

        assert _say(real_gateway, thread, content, metadata={"note": "a\x00b"}).status_code == 200

        kept = real_gateway.get(f"/api/threads/{thread}/messages").text
        assert "onetwo" in kept and "\\u0000" not in kept and ANSWER in kept
        assert real_gateway.get(f"/api/threads/{thread}/state").json()["values"]["title"] == "onetwo"
        _goes_on(real_gateway, thread, "success")


def test_half_a_surrogate_is_refused_before_anything_starts(real_gateway):  # noqa: F811
    thread = _conversation(real_gateway)
    body = '{"assistant_id": "lead_agent", "input": {"messages": [{"role": "user", "content": "half \\ud83d"}]}}'

    said = real_gateway.post(f"/api/threads/{thread}/runs/wait", content=body, headers={"content-type": "application/json"})

    assert said.status_code == 422 and "cannot be stored" in said.json()["detail"]
    _goes_on(real_gateway, thread)


@pytest.mark.parametrize("says,ended", [("noted\x00", "success"), (RuntimeError("broken\x00 answer"), "error")], ids=["answer", "error"])
def test_what_the_model_says_cannot_keep_a_run_from_ending(real_gateway, monkeypatch, says, ended):  # noqa: F811
    thread = _conversation(real_gateway)
    with monkeypatch.context() as during:
        during.setattr(AnsweringModel, "says", says)
        _say(real_gateway, thread, "one")

    _goes_on(real_gateway, thread, ended)


@pytest.mark.parametrize("sent", ["a\x00b", "a\ud83d"], ids=["nul", "half a surrogate"])
def test_what_names_something_in_a_run_is_refused_before_it_starts(real_gateway, sent):  # noqa: F811
    thread = _conversation(real_gateway)
    for more in (
        {"config": {"configurable": {"checkpoint_id": sent}}},
        {"config": {"configurable": {"checkpoint_ns": sent}}},
        {"config": {"configurable": {"note": [{"one": sent}]}}},
        {"config": {"configurable": {sent: "one"}}},
        {"config": {"tags": [sent]}},
        {"config": {"context": {"note": sent}}},
        {"context": {"note": sent}},
        {"checkpoint": {"checkpoint_id": sent}},
        {"checkpoint_id": sent},
        {"interrupt_before": [sent]},
        {"interrupt_after": [sent]},
    ):
        body = {**_LEAD, "input": {"messages": [{"role": "user", "content": "one"}]}, **more}
        said = real_gateway.post(f"/api/threads/{thread}/runs/wait", content=json.dumps(body), headers={"content-type": "application/json"})
        assert (said.status_code, "cannot be stored" in said.text) == (422, True), (more, said.text)
    # These have a rule of their own, which keeps its answer.
    for status, words, more in (
        (400, "not in the configured model allowlist", {"context": {"model_name": sent}}),
        (400, "not in the configured model allowlist", {"config": {"configurable": {"model_name": sent}}}),
        (400, "not_offered", {"context": {"model_selection_requested": sent}}),
        (422, "Invalid agent_name", {"context": {"agent_name": sent}}),
        (422, "Invalid assistant_id", {"assistant_id": sent}),
        (400, "does not match", {"checkpoint": {"thread_id": sent}}),
        (400 if "\x00" in sent else 422, "", {"conversation_references": [sent]}),
    ):
        body = {**_LEAD, "input": {"messages": [{"role": "user", "content": "one"}]}, **more}
        said = real_gateway.post(f"/api/threads/{thread}/runs/wait", content=json.dumps(body), headers={"content-type": "application/json"})
        assert (said.status_code, words in said.text) == (status, True), (more, said.text)

    # What a person notes about a run is free text here too.
    assert _say(real_gateway, thread, "one", config={"metadata": {"note": "a\x00b"}}).status_code == 200
    _goes_on(real_gateway, thread, "success")


def test_a_run_that_fails_on_such_a_name_leaves_the_conversation_free(real_gateway, monkeypatch):  # noqa: F811
    """Should one get past the rule, the run ends all the same."""
    monkeypatch.setattr("app.gateway.services.refuse_unstorable", lambda sent: None)
    for name in ("checkpoint_id", "checkpoint_ns"):
        thread = _conversation(real_gateway)
        _say(real_gateway, thread, "one", config={"configurable": {name: "a\x00b"}})

        said = _say(real_gateway, thread, "and now?")

        assert said.status_code == 200, said.text
        assert not {"pending", "running"} & {run["status"] for run in real_gateway.get(f"/api/threads/{thread}/runs").json()}


def test_what_a_run_leaves_as_evidence_keeps_it(real_gateway):  # noqa: F811
    """PostgreSQL cannot hold it in bare text, so there the event is kept as JSON. Its digest is that of what is kept."""
    said = "before\x00after"

    async def kept():
        events = DbRunEventStore(get_session_factory())
        put = await events.put(thread_id="t", run_id="r", event_type="test", category="message", content=said)
        (batched,) = await events.put_batch([{"thread_id": "t", "run_id": "r", "event_type": "test", "category": "message", "content": said}])
        async with get_session_factory()() as session:
            rows = (await session.scalars(select(RunEventRow).where(RunEventRow.run_id == "r"))).all()
        return [put["content"], batched["content"], *(DbRunEventStore._row_to_dict(row)["content"] for row in rows)], [(row.content_sha256, row.content) for row in rows]

    contents, digests = real_gateway.portal.call(kept)
    assert contents == [said] * 4
    assert all(digest == hashlib.sha256(content.encode()).hexdigest() for digest, content in digests)


def test_a_change_of_the_state_keeps_the_title_without_it(real_gateway):  # noqa: F811
    thread = _conversation(real_gateway)

    def change(**body):
        return real_gateway.post(f"/api/threads/{thread}/state", json=body)

    changed = change(values={"title": "one\x00two"})
    assert (changed.status_code, changed.json()["values"]["title"]) == (200, "onetwo"), changed.text
    assert real_gateway.get(f"/api/threads/{thread}").json()["values"]["title"] == "onetwo"
    assert change(values={"title": "three"}, as_node="a\x00b").status_code == 422
    assert real_gateway.get(f"/api/threads/{thread}/state").json()["values"]["title"] == "onetwo"
    assert change(values={"title": "three"}, as_node="a_node").status_code == 200


def test_a_schedule_with_older_words_runs(real_gateway):  # noqa: F811
    """What a schedule holds may have been kept before its own door cleaned it."""
    thread = _conversation(real_gateway)
    owner = real_gateway.get("/api/v1/auth/me").json()["id"]
    launch = partial(launch_scheduled_thread_run, app=real_gateway.app, thread_id=thread, assistant_id="lead_agent", prompt="every\x00day", owner_user_id=owner)

    run = real_gateway.portal.call(launch)["run_id"]
    assert real_gateway.get(f"/api/threads/{thread}/runs/{run}/join").status_code == 200

    assert "everyday" in real_gateway.get(f"/api/threads/{thread}/messages").text
    _goes_on(real_gateway, thread, "success")


def test_a_message_for_a_run_that_works_already_loses_it_too():
    sent = {"request_id": "one", "mode": "queue", "text": "one\x00two"}

    assert _parse_input(RunInputRequest, json.dumps(sent)).text == "onetwo"
    with pytest.raises(HTTPException):
        _parse_input(RunInputRequest, json.dumps({**sent, "text": "\x00"}))
    # The run it starts later would be refused, so this is told at once.
    with pytest.raises(HTTPException):
        _parse_input(RunInputRequest, json.dumps({**sent, "context": {"note": "a\x00b"}}))


def test_a_conversation_that_is_blocked_already_is_free_after_the_next_start(real_gateway):  # noqa: F811
    """As an older version left it: the run goes on for ever, and what it was asked is kept with its NUL."""
    thread = _conversation(real_gateway)
    assert _say(real_gateway, thread, "one").status_code == 200

    async def block():
        async with get_session_factory()() as session, session.begin():
            kept = (await session.execute(select(RunRow).where(RunRow.thread_id == thread))).scalar_one()
            kwargs = {**kept.kwargs_json, "input": {"messages": [{"role": "user", "content": "one\x00two"}]}}
            await session.execute(update(RunRow).where(RunRow.thread_id == thread).values(status="running", kwargs_json=kwargs, metadata_json={"note": "a\x00b"}))

    real_gateway.portal.call(block)
    assert _say(real_gateway, thread, "and now?").status_code == 409

    with started_again(real_gateway) as browser:
        _goes_on(browser, thread, "error")
