"""What proves that a chat without an owner is one person's, and every kind of saved state that leaves it in doubt.

In each doubtful chat something is Toni's, and the only replies on record are Casey's:
Casey had the address and wrote there. Neither may get it by asking for it.
"""

import asyncio
import copy
import json
import threading
import time
import uuid

import pytest
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langgraph.checkpoint.base import uuid6
from support.real_gateway import ANSWER, AnsweringModel, started_again
from support.two_people import NO_OWNER, NO_ROW, WORDS, requests_for, run_with
from support.two_people import house as house
from support.two_people import real_gateway as real_gateway

from app.gateway import unowned_chats
from app.gateway.account_data.chats import whose as really_whose
from deerflow.config import app_config
from deerflow.persistence.scheduled_tasks.model import TERMINAL_RUN_STATUSES
from deerflow.persistence.thread_meta.memory import THREADS_NS
from deerflow.runtime import checkpoint_mode

pytestmark = pytest.mark.no_auto_user


def _begun(house, person="toni", **metadata):
    """A chat with nothing in it but what a chat begins with."""
    with house.as_(person) as asks:
        return asks.post("/api/threads", json={"metadata": metadata}).json()["thread_id"]


def _latest(house, chat):
    return house.browser.portal.call(house.browser.app.state.checkpointer.aget_tuple, {"configurable": {"thread_id": chat, "checkpoint_ns": ""}})


def _stored(house, chat, values, *, node=None, ns="", own_id=None, **noted):
    """Save *values* as earlier releases did for a state somebody sent: no channel got a new version."""
    found = _latest(house, chat)
    checkpoint, metadata = copy.deepcopy(found.checkpoint), found.metadata | noted
    checkpoint["channel_values"] = checkpoint["channel_values"] | values
    checkpoint["id"] = own_id or str(uuid6())
    if node:
        metadata |= {"source": "update", "step": metadata["step"] + 1, "writes": {node: values}}
    saver = house.browser.app.state.checkpointer
    house.browser.portal.call(saver.aput, {"configurable": {"thread_id": chat, "checkpoint_ns": ns}}, checkpoint, metadata, {})


def _casey_wrote_there(house, chat):
    house.sql("UPDATE threads_meta SET user_id = :casey WHERE thread_id = :chat", casey=house.ids["casey"], chat=chat)
    answered = house.ask("casey", chat, "run")
    assert answered.status_code == 200 and ANSWER in answered.text, answered.text


def _nobodys(house, chat, what):
    for lost in (NO_OWNER, NO_ROW):
        house.sql(lost, chat=chat)
        before = house.holds(chat)
        for person in ("casey", "toni"):
            for name in ("messages", "state", "run named in the body"):
                assert house.ask(person, chat, name).status_code == 404, (what, person, name)
        assert house.holds(chat) == before, what


def test_words_from_before_the_only_replies_leave_it_in_doubt(house):
    said = {"messages": [{"type": "human", "content": WORDS}], "title": WORDS}
    for node in (None, "human"):
        chat = _begun(house)
        _stored(house, chat, said, node=node)
        _casey_wrote_there(house, chat)
        _nobodys(house, chat, f"a state sent to {node}")

    chat = _begun(house, note=WORDS)
    _casey_wrote_there(house, chat)
    _nobodys(house, chat, "noted when it began")

    chat = _begun(house)
    begins = _latest(house, chat).config
    house.browser.portal.call(house.browser.app.state.checkpointer.aput_writes, begins, [("title", WORDS)], str(uuid.uuid4()))
    _casey_wrote_there(house, chat)
    _nobodys(house, chat, "a write that was still waiting")


def test_whatever_came_beside_the_replies_leaves_it_in_doubt(house):
    async def forgets(chat):
        store = house.browser.app.state.store
        await store.aput(THREADS_NS, chat, {"thread_id": chat, "metadata": {"title": WORDS}})

    async def loses_its_first(chat):
        saver = house.browser.app.state.checkpointer
        ids = [found.config["configurable"]["checkpoint_id"] async for found in saver.alist({"configurable": {"thread_id": chat, "checkpoint_ns": ""}})]
        return min(ids)

    beside = {
        "a new title": lambda chat: house.ask("toni", chat, "write"),
        "a goal": lambda chat: house.ask("toni", chat, "goal set"),
        "a title as earlier releases saved it": lambda chat: _stored(house, chat, {"title": WORDS}, node="human"),
        "a state of a part": lambda chat: _stored(house, chat, {"title": WORDS}, ns="part"),
        "a state that does not say when": lambda chat: _stored(house, chat, {"title": WORDS}, own_id=str(uuid.UUID(int=1))),
        "a state that is gone": lambda chat: house.sql("DELETE FROM checkpoints WHERE thread_id = :chat AND checkpoint_id = :own", chat=chat, own=house.browser.portal.call(loses_its_first, chat)),
        "an old entry without a name": lambda chat: house.browser.portal.call(forgets, chat),
    }
    for what, happens in beside.items():
        chat = house.chat(person="casey")
        with_owner = "UPDATE threads_meta SET user_id = :toni WHERE thread_id = :chat"
        house.sql(with_owner, toni=house.ids["toni"], chat=chat)
        happens(chat)
        _nobodys(house, chat, what)

    # The records of a reply can be written again much later, and that makes nothing of the time between hers.
    later = "'2099-01-01 00:00:00'"
    row = f"UPDATE runs SET updated_at = {later} WHERE thread_id = :chat"
    event = f"UPDATE run_events SET created_at = {later} WHERE thread_id = :chat AND seq = (SELECT max(seq) FROM run_events WHERE thread_id = :chat)"
    for again in ([row], [event], [row, event]):
        chat = house.chat(person="casey")
        house.sql("UPDATE threads_meta SET user_id = :toni WHERE thread_id = :chat", toni=house.ids["toni"], chat=chat)
        if len(again) == 1:
            assert house.ask("toni", chat, "write").status_code == 200
        else:
            # Earlier releases also saved such a state beside a reply that was still being written.
            _stored(house, chat, {"title": WORDS}, updated_at="2026-01-01T00:00:00+00:00")
        for change in again:
            house.sql(change, chat=chat)
        _nobodys(house, chat, again)

    # What is noted in its row says it too, as long as there is a row.
    chat = house.chat(person="casey")
    house.sql("UPDATE threads_meta SET user_id = :toni WHERE thread_id = :chat", toni=house.ids["toni"], chat=chat)
    with house.as_("toni") as asks:
        assert asks.patch(f"/api/threads/{chat}", json={"metadata": {"note": WORDS}}).status_code == 200
    house.sql(NO_OWNER, chat=chat)
    assert [house.ask(person, chat, "messages").status_code for person in ("casey", "toni")] == [404, 404]
    # So does a name that no state has, as when what gave it was lost and the row stayed.
    chat = house.chat(person="casey")
    house.sql("UPDATE threads_meta SET display_name = 'Toni named it', user_id = NULL WHERE thread_id = :chat", chat=chat)
    assert [house.ask(person, chat, "messages").status_code for person in ("casey", "toni")] == [404, 404]


def _gets_it(house, chat, what):
    for lost in (NO_OWNER, NO_ROW):
        house.sql(lost, chat=chat)
        assert house.ask("casey", chat, "messages").status_code == 404, what
        assert house.ask("toni", chat, "messages").status_code == 200, what
        assert house.owner(chat) == house.ids["toni"], what


def test_an_ordinary_chat_is_its_writers_however_its_replies_ended(house, monkeypatch):
    chat = _begun(house, agent_name="made-up")
    for _ in range(3):
        assert ANSWER in house.ask("toni", chat, "run").text
    with house.as_("toni") as asks:
        assert asks.patch(f"/api/threads/{chat}", json={"metadata": {"deerflow_pinned": True}}).status_code == 200
    _gets_it(house, chat, "three replies")

    chat = house.chat()
    with monkeypatch.context() as broken:
        broken.setattr(AnsweringModel, "says", RuntimeError("no answer"))
        house.ask("toni", chat, "run")
    assert ("error",) in house.sql("SELECT status FROM runs WHERE thread_id = :chat", chat=chat)
    _gets_it(house, chat, "a reply that failed")

    chat, asked, stopped = house.chat(), threading.Event(), threading.Event()

    def answers_after_the_stop(*_args, **_options):
        asked.set()
        assert stopped.wait(60)
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=ANSWER))])

    with monkeypatch.context() as slow:
        slow.setattr(AnsweringModel, "_generate", answers_after_the_stop)
        with house.as_("toni") as asks:
            begun = asks.post(f"/api/threads/{chat}/runs", json=run_with("And then?")).json()["run_id"]
            assert asked.wait(60)
            assert asks.post(f"/api/threads/{chat}/runs/{begun}/cancel").status_code == 202
            stopped.set()
    until = time.monotonic() + 60
    while house.sql("SELECT status FROM runs WHERE run_id = :run", run=begun)[0][0] in ("pending", "running"):
        assert time.monotonic() < until
        time.sleep(0.1)
    assert house.sql("SELECT status FROM runs WHERE run_id = :run", run=begun) == [("interrupted",)]
    _gets_it(house, chat, "a reply that was stopped")

    # Somebody else's request may enter the same person between two questions of this one.
    chat = house.chat(lost=NO_OWNER)

    async def after_another(app, sf, person, thread_id):
        await app.state.thread_store.claim_unowned(thread_id, house.ids["toni"])
        return await really_whose(app, sf, person, thread_id)

    with monkeypatch.context() as beside:
        beside.setattr(unowned_chats, "whose", after_another)
        assert house.ask("casey", chat, "messages").status_code == 404
        house.sql(NO_OWNER, chat=chat)
        assert house.ask("toni", chat, "messages").status_code == 200


def _noted(house, chat, table="threads_meta"):
    """What is noted in the row of a chat, or with each of its replies."""
    found = [noted for (noted,) in house.sql(f"SELECT metadata_json FROM {table} WHERE thread_id = :chat", chat=chat)]
    return [json.loads(noted) if isinstance(noted, str) else noted for noted in found]


def _notes(house, chat, noted):
    house.sql("UPDATE threads_meta SET metadata_json = :noted, user_id = NULL WHERE thread_id = :chat", noted=json.dumps(noted), chat=chat)


def _scheduled(house, times=1, **more):
    """The chats a schedule of Toni's began, one each time."""
    timed = {"title": "Rounds", "prompt": "Go round.", "schedule_type": "cron", "schedule_spec": {"cron": "0 9 1 1 *"}, "timezone": "UTC"}
    chats = []
    with house.as_("toni") as asks:
        made = asks.post("/api/scheduled-tasks", json=timed | more)
        assert made.status_code in (200, 201), made.text
        for _ in range(times):
            begun = asks.post(f"/api/scheduled-tasks/{made.json()['id']}/trigger")
            assert begun.status_code == 200, begun.text
            chats.append(begun.json()["thread_id"])
            until = time.monotonic() + 60
            # The schedule's own record ends last, and only then can it begin another. With a goal nobody judges here it ends otherwise.
            while house.sql("SELECT status FROM scheduled_task_runs WHERE thread_id = :chat", chat=chats[-1])[0][0] not in TERMINAL_RUN_STATUSES:
                assert time.monotonic() < until
                time.sleep(0.1)
            # The reply's own task writes its last record after that.
            _ended(house, chats[-1])
    return chats


def _ended(house, chat):
    """Wait until the task of the only reply in *chat* is over, and with it all that it saves."""
    [(run,)] = house.sql("SELECT run_id FROM runs WHERE thread_id = :chat", chat=chat)

    async def over():
        record = await house.browser.app.state.run_manager.get(run)
        done, _ = await asyncio.wait({record.task}, timeout=60)
        assert done

    house.browser.portal.call(over)


def test_a_chat_a_schedule_began_is_its_persons(house):
    first, chat = _scheduled(house, times=2)
    [noted] = _noted(house, chat)
    assert noted["scheduled_previous_thread_id"] == first

    others = {
        "another task": noted | {"scheduled_task_id": "task-made-up"},
        "another time of the same task": _noted(house, first)[0],
        "a goal": noted | {"scheduled_goal_objective": WORDS},
        "one note more": noted | {"note": WORDS},
    }
    for what, instead in others.items():
        _notes(house, chat, instead)
        assert [house.ask(person, chat, "messages").status_code for person in ("casey", "toni")] == [404, 404], what
        assert house.owner(chat) is None, what
    _notes(house, chat, noted)
    _gets_it(house, chat, "begun by a schedule")

    # The same notes with somebody else's reply prove nothing for either of them.
    house.sql("UPDATE runs SET user_id = :casey WHERE thread_id = :chat", casey=house.ids["casey"], chat=first)
    house.sql(NO_OWNER, chat=first)
    assert [house.ask(person, first, "messages").status_code for person in ("casey", "toni")] == [404, 404]

    # A goal is saved beside the replies, also a schedule's own.
    [chat] = _scheduled(house, goal_objective="All rooms seen")
    assert _noted(house, chat)[0]["scheduled_goal_objective"] == "All rooms seen"
    _nobodys(house, chat, "a schedule with a goal")


def test_nobody_can_send_the_notes_of_a_schedule_with_a_reply(house):
    _first, chat = _scheduled(house, times=2)
    theirs = {key: value for key, value in _noted(house, chat)[0].items() if key != "deerflow_origin"}
    assert {"scheduled_task_id", "scheduled_task_run_id", "scheduled_previous_thread_id"} <= set(theirs)
    forged = theirs | {"scheduled_goal_objective": WORDS, "scheduled_tool_created": True}

    for name in ("run", "stream", "run named in the body", "stream named in the body"):
        chat = _begun(house, "casey")
        method, path, body = requests_for(chat)[name]
        configured = body.get("config", {}) | {"metadata": forged}
        with house.as_("casey") as asks:
            answered = asks.request(method, path, json=body | {"metadata": forged | {"note": "mine"}, "config": configured})
            assert answered.status_code == 200 and ANSWER in answered.text, (name, answered.text)
            # In the row anybody may enter them, for their own chat.
            assert asks.patch(f"/api/threads/{chat}", json={"metadata": theirs}).status_code == 200
        [reply] = _noted(house, chat, "runs")
        assert reply["note"] == "mine" and not set(forged) & set(reply), name
        assert theirs.items() <= _noted(house, chat)[0].items()
        house.sql(NO_OWNER, chat=chat)
        assert house.ask("casey", chat, "messages").status_code == 404, name


def test_a_chat_saved_in_steps_is_its_writers_too(house, tmp_path, monkeypatch):
    config = tmp_path / "config.yaml"
    text = config.read_text(encoding="utf-8")
    config.write_text(text.replace("\ndatabase:\n", "\ndatabase:\n  checkpoint_channel_mode: delta\n"), encoding="utf-8")
    app_config.reset_app_config()
    # A process keeps the way it saves; the Gateway after a restart is another one.
    for name in ("_frozen_checkpoint_channel_mode", "_frozen_checkpoint_snapshot_frequency"):
        monkeypatch.setattr(checkpoint_mode, name, None)
    with house.as_("toni") as asks, started_again(asks) as house.browser:
        assert app_config.get_app_config().database.checkpoint_channel_mode == "delta"
        house._leaves()
        chat = _begun(house)
        for _ in range(3):
            assert ANSWER in house.ask("toni", chat, "run").text
        _gets_it(house, chat, "saved in steps")
        house.sql("UPDATE threads_meta SET user_id = :toni WHERE thread_id = :chat", toni=house.ids["toni"], chat=chat)
        assert house.ask("toni", chat, "write").status_code == 200
        _nobodys(house, chat, "a title among the steps")
        house.browser.headers["X-CSRF-Token"] = house.people["toni"][1]
