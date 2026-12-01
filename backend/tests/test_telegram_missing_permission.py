"""A press the account's permissions refuse says so, and never names the owner.

The installed press handlers, real SQL and the real outbox. The Bot API is recorded, and the
account loses the permission to write before the press or while the press is being handled.
"""

from uuid import uuid4

import pytest
from _telegram_bot_test_support import ManualClock
from _telegram_compose_turn_support import _answer_every_call
from _telegram_repository_test_support import db as db
from sqlalchemy import select
from test_agent_work_records import submit_fixture
from test_telegram_callback_commands import press
from test_telegram_notification_runtime import runtime
from test_telegram_work_source_delivery import work_delivery as work_delivery
from test_work_attention_pages import work_pages as work_pages

from app.gateway import authz
from app.telegram_bots.render import render
from deerflow.agent_instances.human_input_contract import CreateRequest
from deerflow.agent_instances.work_contract import DelegateWork
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow
from deerflow.persistence.telegram_bots.model import TelegramActRow, TelegramCallbackRow

DENIED = render("denied.permission", "en-US")
OWNER_ONLY = {render(key, "en-US", name="Fixture employee") for key in ("denied.respond", "denied.decide", "denied.accept", "denied.changes", "denied.other")}
NOTHING_WAITING = render("stale.not_waiting", "en-US")
TAP_AGAIN = render("tap.failed", "en-US")

# Every press on a question or its views: the kind, the purpose of the card and the presses that open its view first.
PRESSES = {
    "hi_choice": ("information", ()),
    "hi_answer": ("information", ()),
    "hi_cant_open": ("information", ()),
    "hi_cannot": ("information", ("hi_cant_open",)),
    "decide_choice": ("decision", ()),
    "decide_own": ("decision", ()),
    "decide_confirm": ("decision", ("decide_choice",)),
    "decide_note": ("decision", ("decide_choice",)),
    "back": ("decision", ("decide_choice",)),
    "accept_open": ("review", ()),
    "accept_confirm": ("review", ("accept_open",)),
    "changes_open": ("review", ()),
}
# The presses that change the assignment's work, which the account may not do without writing.
ACTIONS = ("hi_choice", "decide_confirm", "accept_confirm")


class Chat:
    """A person's chat with the synth, as the installed runtime drives it."""

    def __init__(self, e, monkeypatch):
        self.e, self.monkeypatch, self.updates = e, monkeypatch, iter(range(9_000, 10_000))

    @classmethod
    async def open(cls, e, monkeypatch):
        chat = cls(e, monkeypatch)
        chat.runtime = await runtime(e)
        _answer_every_call(e.channel.bot.request, monkeypatch)
        outbox = e.channel._services.outbox
        chat.clock = ManualClock(outbox.clock())
        outbox.clock = chat.clock.now
        return chat

    async def deliver(self):
        for _ in range(12):
            self.clock.advance(5)
            if not await self.e.sender.tick():
                return
            await self.e.sender.drain()

    async def card(self, purpose):
        e = self.e
        record = await e.human.work.delegate(actor=e.actor, instance_id=e.instance.id, request=DelegateWork(operation_id=uuid4().hex, objective="Review the guide", success_criteria="Explain gaps"))
        if purpose == "review":
            await submit_fixture(e.db.sessions, record)
            async with e.db.sessions.begin() as writer:
                # The seeded report has no real Start behind it; give it the revision one would carry.
                for attempt in await writer.scalars(select(AgentWorkAttemptRow).where(AgentWorkAttemptRow.work_id == record["id"])):
                    attempt.request = {"expected_revision": 1}
        request = await e.human.create(
            actor=e.actor,
            instance_id=e.instance.id,
            work_id=record["id"],
            request=CreateRequest(
                operation_id=uuid4().hex,
                expected_work_revision=1,
                expected_assignment_revision=1,
                purpose=purpose,
                question="Which guide?",
                reason="The source is missing",
                expected_response="A reference",
                **({"choices": ["Guide A", "Guide B"]} if purpose != "review" else {}),
            ),
        )
        await e.plans.plan(e.link, request_id=request["id"], dedupe_key="card:" + request["id"])
        await self.deliver()
        return request

    async def button(self, kind, request):
        async with self.e.db.sessions() as reader:
            query = select(TelegramCallbackRow).where(TelegramCallbackRow.kind == kind, TelegramCallbackRow.target_id == request["id"], TelegramCallbackRow.consumed_at.is_(None), TelegramCallbackRow.message_id.is_not(None))
            control = await reader.scalar(query.order_by(TelegramCallbackRow.created_at.desc()))
        assert control is not None, kind
        return control

    async def tap(self, control):
        """What the person reads back: the alert on the button and the messages that follow."""
        calls = self.e.channel.bot.request.calls
        before = len(calls)
        assert await self.e.channel.handle_update(press(self.e, next(self.updates), control.id, message_id=control.message_id))
        await self.e.channel._drain_ingress()
        await self.deliver()
        return [call.parameters["text"] for call in calls[before:] if call.endpoint in {"answerCallbackQuery", "sendMessage"} and call.parameters.get("text")]

    async def ready(self, kind):
        purpose, openers = PRESSES[kind]
        request = await self.card(purpose)
        for opener in openers:
            await self.tap(await self.button(opener, request))
        return request, await self.button(kind, request)

    def lose_write(self):
        """From now on the account may not write to the synth's work."""
        actual = authz.resolve_route_permissions

        async def resolve(*args, **kwargs):
            return [value for value in await actual(*args, **kwargs) if value != "agents:write"]

        self.monkeypatch.setattr(authz, "resolve_route_permissions", resolve)

    def lose_write_before(self, owner, name):
        """The permission goes the moment `owner.name` is called, as the press is being handled."""
        actual = getattr(owner, name)

        async def call(*args, **kwargs):
            self.lose_write()
            return await actual(*args, **kwargs)

        self.monkeypatch.setattr(owner, name, call)

    async def untouched(self, request):
        """The question still stands and nothing of the person's was saved."""
        assert (await self.e.human.get(actor=self.e.actor, request_id=request["id"]))["state"] == "pending"
        async with self.e.db.sessions() as reader:
            assert not [row for row in await reader.scalars(select(TelegramActRow)) if row.state == "done"]


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", PRESSES)
async def test_a_press_the_account_may_not_make_says_so_and_the_question_stands(work_delivery, monkeypatch, kind):
    """The owner of a standing question is never told that nothing is waiting, nor that only the owner may."""
    chat = await Chat.open(work_delivery, monkeypatch)
    request, control = await chat.ready(kind)
    chat.lose_write()
    assert await chat.tap(control) == [DENIED]
    await chat.untouched(request)


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["hi_choice", "decide_choice"])
async def test_a_person_with_access_who_does_not_own_the_synth_is_told_the_same(work_delivery, monkeypatch, kind):
    """The permission is asked before who owns the synth, as it is for Stop: the owner's name is never the reason given."""
    from uuid import uuid4

    from deerflow.persistence.user.model import UserRow

    chat = await Chat.open(work_delivery, monkeypatch)
    e = work_delivery
    request, control = await chat.ready(kind)
    successor = str(uuid4())
    async with e.db.sessions.begin() as writer:
        writer.add(UserRow(id=successor, email="next-owner@example.com", system_role="user"))
        await e.db.hold(writer, e.link.agent_ref, e.link.owner_user_id, "shared", next_owner=successor)
    chat.lose_write()
    assert await chat.tap(control) == [DENIED]
    await chat.untouched(request)


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ACTIONS)
@pytest.mark.parametrize("moment", ["before-admission", "at-admission", "before-effect"])
async def test_a_permission_taken_away_while_the_press_is_handled_says_the_same(work_delivery, monkeypatch, kind, moment):
    """The same sentence as when it was gone at the press, whichever step finds it gone."""
    import importlib

    chat = await Chat.open(work_delivery, monkeypatch)
    request, control = await chat.ready(kind)
    e = work_delivery
    callbacks = e.channel._services.work_callbacks
    if moment == "before-admission":
        chat.lose_write_before(callbacks.controls, "stage")
    elif moment == "before-effect":
        chat.lose_write_before(callbacks.acts, "check")
    else:
        module = importlib.import_module("app.telegram_bots.work_control_admission")
        prepare = module.prepare_attention

        async def prepared(*args, **kwargs):
            admission = await prepare(*args, **kwargs)

            async def checked(**options):
                held, target = await admission(**options)
                return (held - {"agents:write"}, target) if options.get("session") is not None else (held, target)

            return checked

        monkeypatch.setattr(module, "prepare_attention", prepared)
    assert await chat.tap(control) == [DENIED]
    await chat.untouched(request)


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["hi_answer", "accept_open", "decide_choice"])
async def test_a_view_the_account_may_no_longer_open_says_the_same(work_delivery, monkeypatch, kind):
    chat = await Chat.open(work_delivery, monkeypatch)
    request, control = await chat.ready(kind)
    callbacks = work_delivery.channel._services.work_callbacks
    chat.lose_write_before(callbacks.interactions, "open")
    assert await chat.tap(control) == [DENIED]
    await chat.untouched(request)


def stopping(kind, *, missing):
    """What the press of a Stop button decides, for an account that lacks one permission."""
    from types import SimpleNamespace

    from app.telegram_bots.press_permissions import STOP_PRESSES, permission_denial

    held = frozenset({"agents:read", "agents:write", "threads:read", "runs:cancel"}) - {missing}

    async def ceilings(owner):
        return held

    async def decide():
        return await permission_denial(None, SimpleNamespace(agent_kind="lead_agent", owner_user_id="owner"), SimpleNamespace(kind=kind, payload={}, target_kind="draft", target_id="draft"))

    assert kind in STOP_PRESSES
    return ceilings, decide


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["stop_answer", "stop_which"])
async def test_stopping_what_the_account_may_not_cancel_says_so(monkeypatch, kind):
    ceilings, decide = stopping(kind, missing="runs:cancel")
    monkeypatch.setattr("app.telegram_bots.press_permissions.ceilings", ceilings)
    assert await decide() == "denied.permission"
    # Choosing the chat answer to stop does not need the permission to write; an assignment's own Stop asks for it.
    for kept in ("agents:write", "threads:write"):
        ceilings, decide = stopping(kind, missing=kept)
        monkeypatch.setattr("app.telegram_bots.press_permissions.ceilings", ceilings)
        assert await decide() is None


@pytest.mark.asyncio
async def test_the_stop_button_of_an_answer_the_account_may_not_cancel_says_so_and_stops_nothing(db, monkeypatch):
    from unittest.mock import AsyncMock

    from test_telegram_every_press_answers import live_turn, said, stop_button, tap

    world = await live_turn(db, monkeypatch, identity=2511, real_view=True)
    e = world.e
    try:
        stop = await stop_button(db, world)
        world.turns._observer.request_stop = AsyncMock(return_value="requested")
        ceilings, _decide = stopping("stop_answer", missing="runs:cancel")
        monkeypatch.setattr("app.telegram_bots.press_permissions.ceilings", ceilings)
        await tap(e, 2512, stop.id, message_id=stop.message_id)
        for number in range(3):
            e.request.enqueue("sendMessage", result={"message_id": 1650 + number, "date": 1_893_456_000, "chat": {"id": e.link.chat_id, "type": "private"}, "text": "Saved product text"})
        await world.settle()
        assert said(e)[-1:] == [DENIED]
        world.turns._observer.request_stop.assert_not_called()
    finally:
        await world.turns.stop()
        await e.channel.stop()


@pytest.mark.asyncio
async def test_a_question_that_was_answered_is_still_told_nothing_is_waiting(work_delivery, monkeypatch):
    """The permission is not what refuses a press on a question that no longer waits."""
    from deerflow.agent_instances.human_input_contract import Respond

    chat = await Chat.open(work_delivery, monkeypatch)
    e = work_delivery
    request, control = await chat.ready("hi_choice")
    await e.human.respond(
        actor=e.actor, request_id=request["id"], request=Respond(operation_id=uuid4().hex, expected_request_revision=request["request_revision"], expected_assignment_revision=request["assignment_revision"], choice="Guide A")
    )
    chat.lose_write()
    replies = await chat.tap(control)
    assert replies == [NOTHING_WAITING]
