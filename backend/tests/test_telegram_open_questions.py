"""A message is matched with the open question once, before the handlers that take answers."""

import ast
import asyncio
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
import pytest_asyncio
from _telegram_message_path import synth_path
from _telegram_repository_test_support import db as db
from sqlalchemy import delete, select, update
from test_telegram_work_source_delivery import work_delivery as work_delivery
from test_work_attention_pages import work_pages as work_pages

import app.telegram_bots
from app.telegram_bots import open_questions
from app.telegram_bots.assignment_prompt_sources import PURPOSES as ASSIGNMENT
from app.telegram_bots.open_questions import TAKERS, takers
from app.telegram_bots.settings_prompts import PROMPTS as SETTINGS
from app.telegram_bots.work_typing import PURPOSES as WORK
from deerflow.persistence.channel_connections.model import ChannelConnectionRow
from deerflow.persistence.telegram_bots.model import TelegramActRow, TelegramCallbackRow, TelegramInboundMarkRow, TelegramOutboxRow

PACKAGE = Path(app.telegram_bots.__file__).parent
ENTRY = {"settings_prompts": "handle_text", "task_changes": "handle", "work_chat": "handle_text", "work_text_inputs": "handle_text", "human_inputs": "handle_text"}
KINDS = {
    "settings_prompts": {"quiet_times"},
    "task_changes": {"task_changes"},
    "work_chat": {*ASSIGNMENT, "work_edit"},
    "work_text_inputs": set(WORK.values()),
    "human_inputs": {"form_field", "clarify_other"},
}
# Who opens a question, and the kinds that it opens. A new place that opens one belongs here and in the kinds above.
OPENED = {
    "assignment_prompt_delivery": set(ASSIGNMENT),
    "human_input": {"form_field", "clarify_other"},
    "settings_prompts": {purpose for purpose, _prefix in SETTINGS.values()},
    "work_interaction_delivery": set(WORK.values()),
    "work_management_editing": {"work_edit"},
}


@pytest_asyncio.fixture
async def chat(work_delivery, monkeypatch, tmp_path):
    async with synth_path(work_delivery, monkeypatch, tmp_path) as path:
        yield path


async def opened(chat, purpose, message_id=700, *, seconds=300):
    """A question of this kind, shown in the chat."""
    link = chat.e.link
    identity = await chat.host.prompts.open(link, purpose, {}, chat_id=link.chat_id, message_thread_id=None, message_id=message_id)
    async with chat.e.db.sessions.begin() as writer:
        now = chat.host.callbacks.clock()
        await writer.execute(update(TelegramCallbackRow).where(TelegramCallbackRow.id == identity).values(created_at=now, expires_at=now + timedelta(seconds=seconds)))
    return identity


async def saved(chat, message_id):
    async with chat.e.db.sessions() as reader:
        return await reader.get(TelegramInboundMarkRow, (chat.e.link.id, message_id, chat.e.link.chat_id))


async def prompt(chat, identity):
    async with chat.e.db.sessions() as reader:
        return await reader.get(TelegramCallbackRow, identity)


def watched(chat, monkeypatch, *, takes=None):
    """Which handlers are asked, and about which question."""
    asked = []
    for name, entry in ENTRY.items():
        real = getattr(getattr(chat.host, name), entry)

        async def handler(*args, _real=real, _name=name, question=None, **kwargs):
            asked.append((_name, None if question is None else question.id))
            return True if _name == takes else await _real(*args, question=question, **kwargs)

        monkeypatch.setattr(getattr(chat.host, name), entry, handler)
    return asked


def between(monkeypatch, step):
    """Something that happens after the look and before the first handler."""
    real = open_questions.look

    async def look(*args, **kwargs):
        result = await real(*args, **kwargs)
        await step()
        return result

    monkeypatch.setattr("app.telegram_bots.adapter.look", look)


# ── Every kind of question is known ───────────────────────────────────────


def trees():
    return {path.stem: ast.parse(path.read_text(encoding="utf-8")) for path in PACKAGE.glob("*.py")}


def test_every_handler_of_typed_text_is_asked_through_the_look():
    entry = next(node for node in ast.walk(trees()["adapter"]) if isinstance(node, ast.AsyncFunctionDef) and node.name == "_on_text")
    names = {
        node.targets[0].id: node.value.args[1].value for node in ast.walk(entry) if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call) and ast.unparse(node.value.func) == "getattr" and isinstance(node.targets[0], ast.Name)
    }
    called = {names[node.func.value.id] for node in ast.walk(entry) if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in {"handle", "handle_text"} and isinstance(node.func.value, ast.Name)}
    # `_task_changes` is a method of the channel, because voice notes and files use it too.
    assert called | {"task_changes"} == set(TAKERS) == set(ENTRY)
    assert tuple(ENTRY) == TAKERS
    # A class with a text entry of its own is one of the five, or stands behind one of them.
    behind = {"AssignmentCommands"}
    owners = {node.name for tree in trees().values() for node in tree.body if isinstance(node, ast.ClassDef) if any(isinstance(item, ast.AsyncFunctionDef) and item.name == "handle_text" for item in node.body)}
    assert owners - behind == {"SettingsPrompts", "WorkChatRuntime", "WorkTextInputs", "HumanInputs"}, "a new handler of typed text must be one of open_questions.TAKERS"


def test_every_place_that_opens_a_question_opens_a_known_kind():
    places = {
        name
        for name, tree in trees().items()
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "open" and ast.unparse(node.func.value).endswith("prompts") and len(node.args) == 3
    }
    assert places == OPENED.keys(), "a new place opens questions: name its kinds, and the handler that takes them"
    assert set().union(*OPENED.values()) == set().union(*KINDS.values())


@pytest.mark.asyncio
async def test_each_kind_has_exactly_one_handler(chat):
    assert {name: set(getattr(chat.host, name).purposes) for name in TAKERS} == KINDS
    kinds = [kind for purposes in KINDS.values() for kind in purposes]
    assert len(kinds) == len(set(kinds))
    unknown = open_questions.Look(SimpleNamespace(id="x", payload={"purpose": "a sixth kind"}))
    assert takers(chat.host, unknown) == TAKERS and not unknown.ordinary


# ── An open question gets its answer ──────────────────────────────────────


@pytest.mark.asyncio
async def test_the_handler_of_the_open_question_is_asked_first(chat, monkeypatch):
    asked = watched(chat, monkeypatch)
    for number, (owner, purpose) in enumerate((owner, purpose) for owner, purposes in KINDS.items() for purpose in sorted(purposes)):
        with monkeypatch.context() as only:
            entry = getattr(chat.host, owner)

            async def take(channel, update, *, question=None, **kwargs):
                asked.append((owner, question and question.id))
                channel._classified(update)
                return True

            only.setattr(entry, ENTRY[owner], take)
            asked.clear()
            identity = await opened(chat, purpose, 700 + number)
            await chat.say(8000 + 2 * number, "The answer", admitted=False)
            assert asked == [(owner, identity)], purpose
            # A reply goes to every handler as before. Each finds by itself what it answers.
            asked.clear()
            await chat.say(8001 + 2 * number, "The answer", reply=700 + number, admitted=False)
            assert (owner, None) in asked and [name for name, _ in asked] == list(TAKERS)[: TAKERS.index(owner) + 1], purpose
    assert not chat.turns._turns


@pytest.mark.asyncio
async def test_words_for_an_assignment_reach_it_and_not_the_agent(chat, monkeypatch):
    from app.telegram_bots.assign import DraftAssignment

    words = []

    async def draft(text, **kwargs):
        words.append(text)
        return DraftAssignment(objective="Review the handbook", success_criteria="Record the corrections")

    monkeypatch.setattr("app.telegram_bots.assignment_requests.draft_assignment", draft)
    from test_telegram_work_preview_recovery import dispatch

    await chat.say(8000, "/assign", admitted=False)
    await dispatch(chat.e, 8001)
    await chat.say(8002, "Review the handbook", admitted=False)
    assert words == ["Review the handbook"] and not chat.turns._turns
    assert (await saved(chat, 8002)).route_kind == "assignment_draft"


@pytest.mark.asyncio
async def test_two_questions_at_once_leave_the_newest_to_be_answered(chat, monkeypatch):
    await opened(chat, "quiet_times", 700)
    newest = await opened(chat, "answer", 701)
    asked = watched(chat, monkeypatch, takes="work_text_inputs")
    await chat.say(8000, "The answer", admitted=False)
    assert asked == [("work_text_inputs", newest)]


# ── An ordinary message ───────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_an_ordinary_message_asks_no_handler(chat, monkeypatch):
    asked = watched(chat, monkeypatch)
    await chat.say(8000, "Good morning")
    mark = await saved(chat, 8000)
    assert asked == [] and mark.route_kind == "turn" and mark.sanitized_input == {"type": "text", "text": "Good morning"}
    assert chat.gateway.posts() == 1


@pytest.mark.asyncio
async def test_a_replay_starts_nothing_twice(chat, monkeypatch):
    update = await chat.say(8000, "Good morning")
    assert await chat.e.channel.handle_update(update)
    await chat.e.channel._drain_ingress()
    assert chat.gateway.posts() == 1 and len(chat.turns._turns) == 1


@pytest.mark.asyncio
async def test_a_message_saved_before_a_crash_goes_the_whole_way_again(chat, monkeypatch):
    crash = [True]

    async def step():
        if crash:
            crash.clear()
            raise ConnectionError("stopped here")

    between(monkeypatch, step)
    from _telegram_bot_test_support import make_update

    first = make_update(8000, account=chat.e.link.chat_id, text="Good morning")
    with pytest.raises(ConnectionError):
        await chat.e.channel.handle_update(first)
    assert (await saved(chat, 8000)).route_kind is None
    asked = watched(chat, monkeypatch)
    await chat.say(8000, "Good morning")
    assert [name for name, _ in asked] == list(TAKERS)
    assert (await saved(chat, 8000)).route_kind == "turn" and chat.gateway.posts() == 1


@pytest.mark.asyncio
async def test_two_messages_at_the_same_moment_are_both_kept(chat):
    await asyncio.gather(chat.say(8000, "One"), chat.say(8001, "Two"))
    marks = [await saved(chat, 8000), await saved(chat, 8001)]
    assert [mark.route_kind for mark in marks] == ["turn", "turn"]
    assert {identity for _link, identity in chat.turns._origins} == {8000, 8001}


# ── Something changes between the look and the handlers ───────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize("purpose", ["quiet_times", "assign_words", "answer", "clarify_other"])
async def test_a_question_that_opens_after_the_message_does_not_take_it(chat, monkeypatch, purpose):
    """The same as today for a question that opens a moment later, when the handlers have been asked."""
    ends = []
    for moment, number in (("after the look", 8000), ("after the handlers", 8100)):
        questions = []

        async def open_one():
            if not questions:
                questions.append(await opened(chat, purpose, number + 50))

        with monkeypatch.context() as patched:
            if moment == "after the look":
                between(patched, open_one)
            else:
                accept = chat.turns.accept

                async def later(*args, _accept=accept, **kwargs):
                    await open_one()
                    return await _accept(*args, **kwargs)

                patched.setattr(chat.turns, "accept", later)
            await chat.say(number, "Good morning")
        mark, question = await saved(chat, number), await prompt(chat, questions[0])
        async with chat.e.db.sessions() as reader:
            assert not list(await reader.scalars(select(TelegramActRow)))
        ends.append((mark.route_kind, mark.route_basis.get("input_profile"), mark.turn_id is not None, question.closed_reason, question.consumed_at is not None))
        await chat.finish()
    assert chat.gateway.posts() == 2
    # It reached the synth, and its run closed the question as every new message does.
    assert ends[0] == ends[1] == ("turn", {"version": 1, "kind": "plain_text", "forwarded": False}, True, "navigation", True)


@pytest.mark.asyncio
async def test_a_message_waits_in_line_while_a_question_opens_during_a_run(chat, monkeypatch):
    await chat.say(8000, "First")
    questions = []

    async def open_one():
        questions.append(await opened(chat, "answer", 750))

    with monkeypatch.context() as patched:
        between(patched, open_one)
        await chat.say(8001, "Second", admitted=False)
    assert (await saved(chat, 8001)).route_kind == "turn" and chat.gateway.posts() == 1
    assert (await prompt(chat, questions[0])).consumed_at is None  # Nothing answered it.
    chat.gateway.admitted.clear()
    first = next(iter(chat.turns._turns.values()))
    chat.gateway.finish(first.record.publication_id, status="error")
    first.wake.set()
    async with asyncio.timeout(20):
        await chat.gateway.admitted.wait()
    assert chat.gateway.posts() == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("purpose", ["quiet_times", "assign_words", "answer", "clarify_other"])
async def test_a_question_that_replaces_the_open_one_does_not_take_the_message(chat, monkeypatch, purpose):
    await opened(chat, purpose, 700)
    questions = []

    async def replace():
        questions.append(await opened(chat, purpose, 701))

    with monkeypatch.context() as patched:
        between(patched, replace)
        await chat.say(8000, "Said before", admitted=False)
    async with chat.e.db.sessions() as reader:
        assert not list(await reader.scalars(select(TelegramActRow)))
    question, mark = await prompt(chat, questions[0]), await saved(chat, 8000)
    assert question.closed_reason in {None, "navigation"} and mark.route_kind == "turn"


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["answered", "expired"])
async def test_a_question_that_ends_after_the_look_is_not_answered_twice(chat, monkeypatch, change):
    identity = await opened(chat, "clarify_other", 700)

    async def end():
        async with chat.e.db.sessions.begin() as writer:
            now = chat.host.callbacks.clock()
            values = {"consumed_at": now, "closed_reason": "answered"} if change == "answered" else {"expires_at": now - timedelta(seconds=1)}
            await writer.execute(update(TelegramCallbackRow).where(TelegramCallbackRow.id == identity).values(**values))

    with monkeypatch.context() as patched:
        between(patched, end)
        await chat.say(8000, "Late", admitted=change == "answered")
    mark = await saved(chat, 8000)
    async with chat.e.db.sessions() as reader:
        assert not list(await reader.scalars(select(TelegramActRow)))
    if change == "answered":
        assert mark.route_kind == "turn" and chat.gateway.posts() == 1
    else:
        # It is kept with the closed question, and the person is asked what to do with it.
        assert mark.route_basis["human_input_ui"]["held_prompt_id"] == identity and chat.gateway.posts() == 0
        async with chat.e.db.sessions() as reader:
            assert list(await reader.scalars(select(TelegramOutboxRow).where(TelegramOutboxRow.id.in_(mark.delivery_ids))))


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["access", "paused", "chat"])
async def test_access_that_ends_after_the_look_starts_no_run(chat, monkeypatch, change):
    from deerflow.persistence.agent_instances.model import AgentInstanceRow

    async def end():
        async with chat.e.db.sessions.begin() as writer:
            if change == "chat":
                await writer.execute(delete(ChannelConnectionRow).where(ChannelConnectionRow.id == chat.e.link.connection_id))
            elif change == "access":
                await writer.execute(chat.e.db.access_lost())
            else:
                await writer.execute(update(AgentInstanceRow).where(AgentInstanceRow.id == chat.e.link.agent_ref).values(status="suspended"))

    from _telegram_bot_test_support import make_update

    between(monkeypatch, end)
    chat.request.enqueue("sendChatAction", result=True)
    try:
        await chat.e.channel.handle_update(make_update(8000, account=chat.e.link.chat_id, text="Good morning"))
        await asyncio.sleep(0.5)
        await chat.e.channel._drain_ingress()
    except ValueError:
        pass
    assert chat.gateway.posts() == 0
