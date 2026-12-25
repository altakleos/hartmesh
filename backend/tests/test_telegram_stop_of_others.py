"""``/stop`` in the chat of a synth's owner also ends work they cannot read, and says nothing of what it was."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
import pytest_asyncio
from _telegram_bot_test_support import make_update
from _telegram_repository_test_support import db as db
from sqlalchemy import select
from test_telegram_activation import seeded_attempt
from test_telegram_bot_adapter import message
from test_telegram_callback_commands import press
from test_telegram_work_chat_runtime import installed_work_runtime
from test_telegram_work_preview_recovery import dispatch
from test_telegram_work_source_delivery import work_delivery as work_delivery
from test_work_attention_pages import work_pages as work_pages

from app.telegram_bots.producer import DeliveryClaimRetired
from app.telegram_bots.render import render_plain
from app.telegram_bots.turns import ChatTurns
from deerflow.agent_instances import timed_tasks
from deerflow.agent_instances.work_contract import DelegateWork
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkEventRow, AgentWorkRow
from deerflow.persistence.telegram_bots.model import TelegramActRow, TelegramCallbackRow, TelegramInboundMarkRow, TelegramOutboxRow
from deerflow.runtime.runs.manager import CancelOutcome

pytestmark = pytest.mark.asyncio
SECRET = "Quincefold ledger"


class Chat:
    """The owner's chat with a synth that works on something of a colleague's."""

    def __init__(self, e, owner):
        self.e, self.owner, self.runs, self.stopped = e, owner, {}, []

        async def cancel(run_id):
            self.stopped.append(run_id)
            return CancelOutcome.requested

        self.manager = SimpleNamespace(get=AsyncMock(side_effect=lambda run_id, **_: self.runs.get(run_id)), cancel=AsyncMock(side_effect=cancel))

    async def begins(self, work):
        attempt_id, run, _manager = await seeded_attempt(SimpleNamespace(**{**vars(self.e), "work": work}))
        self.runs[run.run_id] = run
        self.e.http_app.state.run_manager = self.manager
        return attempt_id, run.run_id

    async def colleague_gives(self, *, opened=False):
        e = self.e
        work = await e.human.work.delegate(actor=e.actor, instance_id=e.instance.id, request=DelegateWork(operation_id=uuid4().hex, objective=SECRET, success_criteria=SECRET))
        async with e.db.sessions.begin() as session:
            (await session.get(AgentInstanceRow, e.instance.id)).sharing = "shared"
            row = await session.get(AgentWorkRow, work["id"])
            row.creator_id, row.open_to_everyone = "colleague", opened
        return work, *await self.begins(work)

    async def says(self, update_id, text):
        assert await self.e.channel.handle_update(make_update(update_id, account=self.e.link.chat_id, text=text))
        await self.e.channel._drain_ingress()

    async def mark(self, message_id):
        async with self.e.db.sessions() as session:
            return await session.get(TelegramInboundMarkRow, (self.e.link.id, message_id, self.e.link.chat_id))

    async def shown(self, message_id):
        """The question "What should stop?" once it is sent, and its buttons."""
        async with self.e.db.sessions() as session:
            card = await session.scalar(select(TelegramOutboxRow).where(TelegramOutboxRow.payload["command_stop_intent"]["message_id"].as_integer() == message_id))
        assert card is not None and card.parts
        self.e.identity = card.id
        for _again in range(2):
            await dispatch(self.e, message_id + 1)
            # Prepared again with what may be named now, it goes out with the next turn.
            assert all(isinstance(error, DeliveryClaimRetired) for error in self.e.dispatch_errors), self.e.dispatch_errors
            async with self.e.db.sessions() as session:
                card = await session.get(TelegramOutboxRow, card.id)
            if card.state == "sent":
                break
        async with self.e.db.sessions() as session:
            rows = list(await session.scalars(select(TelegramCallbackRow).where(TelegramCallbackRow.payload["anchor_outbox_id"].as_string() == card.id)))
        return card.parts[-1]["visible_text"], {row.payload["choice"]: row for row in rows if row.consumed_at is None}

    async def presses(self, update_id, button):
        self.e.channel.bot.request.enqueue("answerCallbackQuery", result=True)
        update = press(self.e, update_id, button.id, message_id=button.message_id)
        assert await self.e.channel.handle_update(update)
        await self.e.channel._drain_ingress()
        return update

    async def replies(self):
        """What it answered, with every word kept or sent for it."""
        async with self.e.db.sessions() as session:
            rows = list(await session.scalars(select(TelegramOutboxRow)))
            kept = [row.payload for row in rows] + [row.parts for row in rows] + [mark.route_basis for mark in await session.scalars(select(TelegramInboundMarkRow))]
        assert SECRET not in json.dumps(kept, default=str)
        return [part["source_ref"]["key"] for row in rows for part in row.parts if row.dedupe_key.startswith("notice:command-stop-others:")]

    async def stands(self, attempt_id):
        async with self.e.db.sessions() as session:
            return (await session.get(AgentWorkAttemptRow, attempt_id)).status

    async def acts(self):
        async with self.e.db.sessions() as session:
            return list(await session.scalars(select(TelegramActRow).where(TelegramActRow.kind == "stop")))


@pytest_asyncio.fixture
async def chat(work_delivery, monkeypatch):
    monkeypatch.setattr(timed_tasks, "SYNTH_TASKS_READY", True)
    e = work_delivery
    owner = await installed_work_runtime(e)
    owner.host.turns = ChatTurns(owner.host)
    e.acts = owner.host.acts
    try:
        yield Chat(e, owner)
    finally:
        await owner.host.turns.stop()
        await owner.stop()


async def test_the_owner_is_asked_first_and_everything_ends_it(chat):
    _work, attempt_id, run_id = await chat.colleague_gives()
    await chat.says(7001, "/stop")
    assert chat.stopped == [] and await chat.stands(attempt_id) == "running"
    text, buttons = await chat.shown(7001)
    assert text == f"{chat.e.instance.name} is working on something else.\n\nWhat should stop?"
    assert set(buttons) == {"all"}

    update = await chat.presses(7003, buttons["all"])
    assert chat.stopped == [run_id] and await chat.stands(attempt_id) == "stopping"
    assert await chat.replies() == ["stop.others"]
    assert await chat.acts() == [], "a saved act names the task"
    assert (await chat.mark(7001)).route_complete
    async with chat.e.db.sessions() as session:
        event = await session.scalar(select(AgentWorkEventRow).where(AgentWorkEventRow.action == "stop"))
        assert event.actor_id == chat.e.link.owner_user_id

    assert await chat.e.channel.handle_update(update)
    await chat.e.channel._drain_ingress()
    assert chat.stopped == [run_id] and await chat.replies() == ["stop.others"]


async def test_everything_is_the_owners_own_work_and_the_others(chat):
    own_attempt, own_run = await chat.begins(chat.e.work)
    _work, attempt_id, run_id = await chat.colleague_gives()
    await chat.says(7011, "/stop")
    text, buttons = await chat.shown(7011)
    assert text.startswith(f"{chat.e.instance.name} is working on something else.")
    assert set(buttons) == {"all", "attempt:" + own_attempt}
    await chat.presses(7013, buttons["all"])
    assert set(chat.stopped) == {own_run, run_id}
    assert {await chat.stands(own_attempt), await chat.stands(attempt_id)} == {"stopping"}
    assert await chat.replies() == ["stop.others"] and await chat.acts() == []
    assert (await chat.mark(7011)).route_complete


@pytest.mark.parametrize("turned,moment,pressed", [("closed", "before", "all"), ("opened", "before", "all"), ("closed", "after", "all"), ("opened", "after", "all"), ("closed", "after", "its own")])
async def test_a_task_that_closes_or_opens_around_the_question_ends_all_the_same(chat, turned, moment, pressed):
    opened = turned == "opened"
    own_attempt, own_run = await chat.begins(chat.e.work)
    work, attempt_id, run_id = await chat.colleague_gives(opened=not opened)
    named = "attempt:" + attempt_id

    async def turns():
        async with chat.e.db.sessions.begin() as session:
            (await session.get(AgentWorkRow, work["id"])).open_to_everyone = opened

    chat.e.clock.advance(60)  # The lists end at this clock's moment.
    await chat.says(7081, "/stop")
    if moment == "before":
        await turns()
    text, buttons = await chat.shown(7081)
    if (turned, moment) == ("closed", "before"):
        assert text == f"{chat.e.instance.name} is working on something else.\n\nWhat should stop?" and named not in buttons
    else:
        assert (named in buttons) == (not opened)
    if moment == "after":
        await turns()
    await chat.presses(7087, buttons["all" if pressed == "all" else named])
    assert set(chat.stopped) == ({own_run, run_id} if pressed == "all" else {run_id})
    assert await chat.stands(attempt_id) == "stopping" and await chat.stands(own_attempt) == ("stopping" if pressed == "all" else "running")
    assert (await chat.mark(7081)).route_complete
    async with chat.e.db.sessions() as session:
        replies = [part["source_ref"]["key"] for row in await session.scalars(select(TelegramOutboxRow)) for part in row.parts if row.dedupe_key.startswith("notice:command-stop-others:")]
    assert replies == ["stop.others"]


async def test_one_of_the_owners_own_leaves_the_others_alone(chat):
    own_attempt, own_run = await chat.begins(chat.e.work)
    _work, attempt_id, _run_id = await chat.colleague_gives()
    await chat.says(7021, "/stop")
    _text, buttons = await chat.shown(7021)
    await chat.presses(7023, buttons["attempt:" + own_attempt])
    assert chat.stopped == [own_run] and await chat.stands(attempt_id) == "running"
    assert await chat.replies() == ["stop.others"] and (await chat.mark(7021)).route_complete


@pytest.mark.parametrize("change", ["ended", "newer", "handed-over", "late"])
async def test_everything_is_what_the_synth_does_when_it_is_pressed_and_only_for_its_owner(chat, change):
    work, attempt_id, _run_id = await chat.colleague_gives()
    await chat.says(7031, "/stop")
    _text, buttons = await chat.shown(7031)
    if change in {"ended", "newer"}:
        async with chat.e.db.sessions.begin() as session:
            attempt = await session.get(AgentWorkAttemptRow, attempt_id)
            attempt.status, attempt.settled_at = "cancelled", chat.e.clock.now()
    newer = (await chat.begins(work))[0] if change == "newer" else None
    if change == "handed-over":
        async with chat.e.db.sessions.begin() as session:
            (await session.get(AgentInstanceRow, chat.e.instance.id)).owner_id = "colleague"
            await chat.e.db.hold(session, chat.e.instance.id, chat.e.link.owner_user_id, "shared")
    await chat.presses(7033, buttons["all"]) if change != "late" else None
    if change == "late":
        from app.telegram_bots import work_command_stop_others

        stop, seen = work_command_stop_others.stop_one, []

        async def interrupted(*args, **kwargs):
            seen.append(args)
            raise RuntimeError("Synthetic interruption")

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(work_command_stop_others, "stop_one", interrupted)
            await chat.presses(7033, buttons["all"])
            assert seen and not (await chat.mark(7031)).route_complete
        assert work_command_stop_others.stop_one is stop
        chat.e.clock.advance(3601)
        await chat.owner.recover_inputs(lambda: True, link_id=chat.e.link.id)
        assert await chat.replies() == ["stop.failed"]
    assert len(chat.stopped) == (change == "newer")
    assert await chat.stands(newer or attempt_id) == {"ended": "cancelled", "newer": "stopping"}.get(change, "running")
    if change != "handed-over":
        assert await chat.replies() == [{"ended": "stop.nothing", "newer": "stop.others"}.get(change, "stop.failed")]
        assert (await chat.mark(7031)).route_complete


async def test_what_was_interrupted_goes_on_by_itself(chat, monkeypatch):
    from app.telegram_bots import work_command_stop_others

    _work, attempt_id, run_id = await chat.colleague_gives()
    await chat.says(7041, "/stop")
    _text, buttons = await chat.shown(7041)
    with monkeypatch.context() as patch:
        patch.setattr(work_command_stop_others, "dispatch_work_stop", AsyncMock(side_effect=RuntimeError("Synthetic interruption")))
        await chat.presses(7043, buttons["all"])
    assert await chat.stands(attempt_id) == "stopping" and chat.stopped == [] and not (await chat.mark(7041)).route_complete
    await chat.owner.recover_inputs(lambda: True, link_id=chat.e.link.id)
    assert chat.stopped == [run_id] and await chat.replies() == ["stop.others"] and (await chat.mark(7041)).route_complete


@pytest.mark.parametrize("closes", [False, True])
async def test_a_stop_without_a_question_goes_on_after_an_interruption_also_if_its_task_closed(chat, monkeypatch, closes):
    from app.telegram_bots import work_command_stop_others

    work, attempt_id, run_id = await chat.colleague_gives(opened=True)
    chat.e.clock.advance(60)
    with monkeypatch.context() as patch:
        patch.setattr(work_command_stop_others, "stop_one", AsyncMock(side_effect=RuntimeError("Synthetic interruption")))
        with pytest.raises(RuntimeError, match="Synthetic interruption"):
            await chat.says(7091, "/stop")
    assert (await chat.mark(7091)).route_kind == "command_stop" and await chat.stands(attempt_id) == "running"
    if closes:
        async with chat.e.db.sessions.begin() as session:
            (await session.get(AgentWorkRow, work["id"])).open_to_everyone = False
    await chat.owner.recover_inputs(lambda: True, link_id=chat.e.link.id)
    assert chat.stopped == [run_id] and await chat.stands(attempt_id) == "stopping"
    assert await chat.replies() == ["stop.others"] and await chat.acts() == [] and (await chat.mark(7091)).route_complete


@pytest.mark.parametrize("ready,said,answer", [(True, "/stop", "stop.failed"), (True, "Hello", "update.refused"), (False, "/stop", "update.refused")])
async def test_a_stop_that_is_let_go_does_not_read_as_a_message_nobody_could_read(chat, monkeypatch, ready, said, answer):
    monkeypatch.setattr(timed_tasks, "SYNTH_TASKS_READY", ready)
    message(chat.e.channel.bot.request, identity=7098)
    await chat.e.channel.refuse_update(make_update(7097, account=chat.e.link.chat_id, text=said), RuntimeError("Synthetic outage"))
    await chat.e.channel._drain_ingress()
    call = chat.e.channel.bot.request.calls[-1]
    assert call.endpoint == "sendMessage" and call.parameters["text"] == render_plain(answer, "en-US")


async def test_a_stop_of_the_owners_own_task_still_names_it(chat):
    attempt_id, run_id = await chat.begins(chat.e.work)
    chat.e.clock.advance(60)
    await chat.says(7095, "/stop")
    assert chat.stopped == [run_id] and await chat.stands(attempt_id) == "stopping"
    assert [act.work_id for act in await chat.acts()] == [chat.e.work["id"]] and await chat.replies() == []


async def test_a_colleague_learns_of_no_closed_task(chat):
    _work, attempt_id, _run_id = await chat.colleague_gives()
    async with chat.e.db.sessions.begin() as session:
        (await session.get(AgentInstanceRow, chat.e.instance.id)).owner_id = "somebody"
        await chat.e.db.hold(session, chat.e.instance.id, chat.e.link.owner_user_id, "shared")
    await chat.says(7051, "/stop")
    assert (await chat.mark(7051)).route_kind != "command_stop" and await chat.stands(attempt_id) == "running" and chat.stopped == []


async def test_while_the_switch_is_off_nothing_of_it_is_there(chat, monkeypatch):
    monkeypatch.setattr(timed_tasks, "SYNTH_TASKS_READY", False)
    _work, attempt_id, _run_id = await chat.colleague_gives()
    await chat.says(7061, "/stop")
    assert (await chat.mark(7061)).route_kind != "command_stop" and await chat.stands(attempt_id) == "running" and chat.stopped == []


async def test_it_is_kept_until_its_answer_is_sent_and_goes_then(chat):
    from datetime import timedelta

    from app.telegram_bots.retention import sweep_rows

    await chat.colleague_gives()
    await chat.says(7071, "/stop")
    _text, buttons = await chat.shown(7071)
    await chat.presses(7073, buttons["all"])
    e = chat.e
    await sweep_rows(e.db.sessions, e.clock.now() + timedelta(days=8), callback_max_age_days=180)
    assert await chat.mark(7071) is not None
    async with e.db.sessions.begin() as session:
        for row in await session.scalars(select(TelegramOutboxRow)):
            row.state, row.closed_at = "sent", e.clock.now()
        mark = await session.get(TelegramInboundMarkRow, (e.link.id, 7071, e.link.chat_id))
        mark.state, mark.closed_at = "done", e.clock.now()
    await sweep_rows(e.db.sessions, e.clock.now() + timedelta(days=181), callback_max_age_days=180)
    assert await chat.mark(7071) is None
