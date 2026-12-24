"""PostgreSQL text cannot hold a NUL. One in a message must not hold up the conversation."""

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
from deerflow.persistence.run.model import RunRow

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


def test_a_run_that_cannot_be_stored_leaves_the_conversation_free(real_gateway):  # noqa: F811
    thread = _conversation(real_gateway)
    for body in ({"context": {"note": "a\x00b"}}, {"config": {"configurable": {"note": "a\x00b"}}}, {"assistant_id": "lead\x00agent"}):
        _say(real_gateway, thread, "one", **body)

    said = _say(real_gateway, thread, "and now?")

    assert said.status_code == 200, said.text
    assert not {"pending", "running"} & {run["status"] for run in real_gateway.get(f"/api/threads/{thread}/runs").json()}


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
