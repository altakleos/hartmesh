"""A message is matched with the open question once, before the handlers that take answers."""

import ast
import asyncio
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
import pytest_asyncio
from _telegram_bot_test_support import make_update
from _telegram_message_path import synth_path
from _telegram_repository_test_support import db as db
from sqlalchemy import delete, select, update
from test_telegram_callback_commands import press
from test_telegram_task_changes import reported
from test_telegram_work_preview_recovery import dispatch
from test_telegram_work_source_delivery import work_delivery as work_delivery
from test_telegram_work_typing_prompts import clear_old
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
    """What this cannot see: typed text taken inside one of these calls, taken by an entry other than
    ``_on_text``, or run without being awaited there."""
    entry = next(node for node in ast.walk(trees()["adapter"]) if isinstance(node, ast.AsyncFunctionDef) and node.name == "_on_text")
    services = {
        node.targets[0].id: node.value.args[1].value
        for node in ast.walk(entry)
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call) and ast.unparse(node.value.func) == "getattr" and ast.unparse(node.value.args[0]) == "self._services"
    }
    assert services == {"settings_prompts": "settings_prompts", "work_inputs": "work_text_inputs", "work_chat": "work_chat", "turns": "turns", "human_inputs": "human_inputs"}
    awaited = {ast.unparse(node.value.func if isinstance(node.value, ast.Call) else node.value) for node in ast.walk(entry) if isinstance(node, ast.Await)}
    assert awaited == {
        "self._on_other_slash",
        "look",
        "settings_prompts.handle_text",
        "self._task_changes",  # A method of the channel, because voice notes and files use it too.
        "work_inputs.files.handle",  # Files, not typed text.
        "work_chat.handle_text",
        "work_inputs.handle_text",
        "self._on_unsupported",
        "human_inputs.handle_text",
        "work_inputs.handle_untied",  # Words for a request, without a question for typing.
        "turns.accept",
    }, "a new handler of typed text must be one of open_questions.TAKERS"
    assert tuple(ENTRY) == TAKERS
    # A class with a text entry of its own is one of the five, or stands behind one of them.
    behind = {"AssignmentCommands"}
    owners = {node.name for tree in trees().values() for node in tree.body if isinstance(node, ast.ClassDef) if any(isinstance(item, ast.AsyncFunctionDef) and item.name == "handle_text" for item in node.body)}
    assert owners - behind == {"SettingsPrompts", "WorkChatRuntime", "WorkTextInputs", "HumanInputs"}, "a new handler of typed text must be one of open_questions.TAKERS"


def test_every_place_that_opens_a_question_opens_a_known_kind():
    """``Prompts.open`` is known by its receiver's name, or else by the arguments that it requires.

    What this cannot see: a call that spreads those arguments from ``**`` or goes through another name for the
    method; a kind that is passed in a variable, which ``OPENED`` states by hand; and a written kind outside
    the call and a ``"purpose"`` entry of a dict in the module that opens it.
    """
    calls, parsed = [], trees()
    for name, tree in parsed.items():
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "open"):
                continue
            keywords = {keyword.arg: keyword.value for keyword in node.keywords}
            purpose = node.args[1] if len(node.args) > 1 else keywords.get("purpose")
            required = {"chat_id", "message_thread_id", "message_id"} <= keywords.keys()
            if ast.unparse(node.func.value).endswith("prompts") or (required and purpose is not None):
                calls.append((name, purpose))
    assert {name for name, _ in calls} == OPENED.keys(), "a new place opens questions: name its kinds, and the handler that takes them"
    for name, kinds in OPENED.items():
        entries = [value for node in ast.walk(parsed[name]) if isinstance(node, ast.Dict) for key, value in zip(node.keys, node.values) if isinstance(key, ast.Constant) and key.value == "purpose"]
        written = {node.value for node in [*entries, *(purpose for module, purpose in calls if module == name)] if isinstance(node, ast.Constant)}
        assert written <= kinds, f"{name} writes a kind of question that OPENED does not name"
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
    first = make_update(8000, account=chat.e.link.chat_id, text="Good morning")
    with pytest.raises(ConnectionError):
        await chat.e.channel.handle_update(first)
    assert (await saved(chat, 8000)).route_kind is None
    asked = watched(chat, monkeypatch)
    await chat.say(8000, "Good morning")
    assert [name for name, _ in asked] == list(TAKERS)
    assert (await saved(chat, 8000)).route_kind == "turn" and chat.gateway.posts() == 1


async def pressed(chat, identity, kind, field=None):
    """A press on the newest button of this kind."""
    async with chat.e.db.sessions() as reader:
        buttons = [row for row in await reader.scalars(select(TelegramCallbackRow).where(TelegramCallbackRow.kind == kind)) if field is None or row.payload.get("field") == field]
    chat.request.enqueue("answerCallbackQuery", result=True)
    await chat.e.channel.handle_update(press(chat.e, identity, buttons[-1].id, message_id=buttons[-1].message_id))
    await chat.e.channel._drain_ingress()


async def ask(chat, purpose):
    """A question of this kind, shown in the chat. Those that compare times are asked as a person meets them."""
    chat.e.clock.advance(5)
    if purpose == "quiet_times":
        await chat.say(8001, "/settings", admitted=False)
        await dispatch(chat.e, 8002)
        await pressed(chat, 8003, "settings_open", "quiet")
        chat.request.enqueue("editMessageText", result=True)
        chat.request.enqueue("editMessageReplyMarkup", result=True)
        chat.e.clock.advance(5)
        await chat.e.sender.tick()
        await chat.e.sender.drain()
        await pressed(chat, 8004, "settings_prompt")
        await dispatch(chat.e, 8005)
    elif purpose == "assign_words":
        await chat.say(8001, "/assign", admitted=False)
        await dispatch(chat.e, 8002)
    elif purpose == "answer":
        await chat.e.plans.plan(chat.e.link, request_id=chat.e.request["id"], dedupe_key="ev:" + "a" * 32)
        await dispatch(chat.e, 8001)
        await pressed(chat, 8002, "hi_answer")
        await clear_old(chat.e)
        await dispatch(chat.e, 8003)
    else:
        await opened(chat, purpose, 700)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("purpose", "route"),
    [
        ("quiet_times", "settings_input"),  # Taken as the answer.
        ("assign_words", "work_card_hold"),  # Held, and the person is told that the question is closed.
        ("answer", "work_card_hold"),
        ("clarify_other", "turn"),
        ("form_field", "turn"),
    ],
)
async def test_a_question_opened_before_a_saved_message_comes_again(chat, monkeypatch, purpose, route):
    crash = [True]

    async def step():
        if crash:
            crash.clear()
            raise ConnectionError("stopped here")

    between(monkeypatch, step)
    with pytest.raises(ConnectionError):
        await chat.e.channel.handle_update(make_update(8000, account=chat.e.link.chat_id, text="Good morning"))
    await ask(chat, purpose)
    async with chat.e.db.sessions() as reader:
        assert [row.payload["purpose"] for row in await reader.scalars(select(TelegramCallbackRow).where(TelegramCallbackRow.kind == "prompt", TelegramCallbackRow.consumed_at.is_(None)))] == [purpose]
    await chat.say(8000, "Good morning", admitted=route == "turn")
    mark = await saved(chat, 8000)
    assert (mark.route_kind, chat.gateway.posts()) == (route, int(route == "turn"))
    assert "human_input_ui" not in mark.route_basis


@pytest.mark.asyncio
async def test_a_task_change_question_takes_a_saved_message_and_does_not_send_it(work_delivery, monkeypatch):
    task = await reported(work_delivery, monkeypatch)
    await task.deliver()
    crash = [True]

    async def step():
        if crash:
            crash.clear()
            raise ConnectionError("stopped here")

    between(monkeypatch, step)
    update = task.update(text="Good morning")
    with pytest.raises(ConnectionError):
        await task.e.channel.handle_update(update)
    await task.asked()
    assert await task.e.channel.handle_update(update)
    await task.e.channel._drain_ingress()
    card = (await task.deliver())[-1]
    assert "Good morning" in card.parameters["text"] and await task.button("changes_confirm")
    assert await task.changes() == 0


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

    between(monkeypatch, end)
    chat.request.enqueue("sendChatAction", result=True)
    try:
        await chat.e.channel.handle_update(make_update(8000, account=chat.e.link.chat_id, text="Good morning"))
        await asyncio.sleep(0.5)
        await chat.e.channel._drain_ingress()
    except ValueError:
        pass
    assert chat.gateway.posts() == 0
