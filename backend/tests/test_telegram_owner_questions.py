"""A question waits for the synth's owner, and nothing passes it on to anybody else."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from _telegram_repository_test_support import db as db
from _telegram_work_test_support import in_hand_of
from sqlalchemy import func, select, update
from test_telegram_bot_adapter import message
from test_telegram_work_callback_dispatch import install_dispatch, press_work
from test_telegram_work_control_admission import admissions
from test_telegram_work_event_delivery import queued
from test_telegram_work_event_intents import intents, request, setup
from test_telegram_work_interaction_delivery import open_view, selected
from test_telegram_work_preview_recovery import dispatch, install
from test_telegram_work_source_delivery import work_delivery as work_delivery
from test_telegram_work_typing_prompts import clear_old
from test_work_attention_pages import work_pages as work_pages

from app.telegram_bots.attention import AttentionReader
from app.telegram_bots.render import render_plain
from app.telegram_bots.summary import sections
from app.telegram_bots.work_event_delivery import WorkEventDelivery
from app.telegram_bots.work_outcome_delivery import WorkOutcomePlans
from app.telegram_bots.work_passed_on import close_passed_on
from app.telegram_bots.work_request_source import WorkRequestSources
from deerflow.persistence.agent_instances.human_input import HumanInputRequestRow
from deerflow.persistence.agent_instances.work import AgentWorkRow
from deerflow.persistence.telegram_bots.model import TelegramActRow, TelegramCallbackRow, TelegramOutboxRow


async def without_recipient(e):
    async with e.db.sessions.begin() as writer:
        await writer.execute(update(HumanInputRequestRow).values(recipient_id=None))


@pytest.mark.asyncio
@pytest.mark.parametrize("purpose", ["information", "decision"])
async def test_the_owners_bot_delivers_a_new_question_that_names_nobody(work_delivery, purpose):
    e = work_delivery
    identity, req = await queued(e, purpose)
    await without_recipient(e)
    assert await WorkEventDelivery(e.plans).materialize(e.link, identity)
    e.channel._services.work_request_sources = WorkRequestSources(reader=e.reader, outbox=e.plans.outbox, callbacks=e.plans.callbacks)
    message(e.channel.bot.request, identity=880)
    assert await e.sender.tick() == 1
    await e.sender.drain()
    assert not e.dispatch_errors, e.dispatch_errors
    call = next(call for call in e.channel.bot.request.calls if call.endpoint == "sendMessage")
    assert "Which source?" in call.parameters["text"] and call.parameters["reply_markup"]["inline_keyboard"]
    async with e.db.sessions() as reader:
        row = await reader.get(TelegramOutboxRow, identity)
        controls = list(await reader.scalars(select(TelegramCallbackRow).where(TelegramCallbackRow.group_id == row.parts[-1]["callback_group_id"])))
    assert row.state == "sent" and not {"hi_wrong", "route_to"} & {control.kind for control in controls}


@pytest.mark.asyncio
@pytest.mark.parametrize("purpose,kind", [("information", "question"), ("decision", "decision")])
@pytest.mark.parametrize("task", ["theirs", "another's", "another's, closed"])
async def test_the_attention_view_and_the_summary_show_it_to_whoever_reads_the_task_and_to_nobody_else(work_delivery, purpose, kind, task):
    from app.gateway.auth.models import User

    e = work_delivery
    peer, worker = await setup(e)
    work, req = await request(e, peer, purpose)
    await without_recipient(e)
    other = await e.live.users.create_user(User(email="next-owner@example.com"))
    async with e.db.sessions.begin() as writer:
        await e.db.hold(writer, e.instance.id, e.actor.subject_id, "owner" if task == "theirs" else "shared", next_owner=str(other.id))
        if task != "theirs":
            await in_hand_of(writer, e.instance.id, str(other.id))
        if task == "another's, closed":
            await writer.execute(update(AgentWorkRow).values(open_to_everyone=False))
    now = datetime.now(UTC) + timedelta(seconds=1)
    attention = await AttentionReader(work=e.human.work, authority=e.live.authority, links=e.db.links).collect(e.link, as_of=now)
    read = task != "another's, closed"
    assert (req["id"] in [row["id"] for row in attention["pending"]]) is read
    assert (work["id"] in [row["id"] for row in attention["work"]]) is read
    waiting = sections(attention, owner_user_id=e.actor.subject_id, since=now - timedelta(days=1))["waiting"]
    assert ((kind, req["id"]) in [(row["kind"], row["request_id"]) for row in waiting]) is read
    if not read:
        assert not [row for row in waiting if row["request_id"] is not None]
    await worker.tick()
    assert bool([row for row in await intents(e) if row.request_id == req["id"]]) is read


@pytest.mark.asyncio
@pytest.mark.parametrize("held,read", [("owner", True), ("shared", True), (None, False)])
async def test_the_summary_reads_only_a_synth_the_person_has_access_to(work_delivery, held, read):
    from app.telegram_bots.authority import AccessOff
    from deerflow.agent_instances.contract import AgentDenied

    e = work_delivery
    async with e.db.sessions.begin() as writer:
        await e.db.hold(writer, e.instance.id, e.actor.subject_id, held)
    attention = AttentionReader(work=e.human.work, authority=e.live.authority, links=e.db.links)
    now = datetime.now(UTC) + timedelta(seconds=1)
    if read:
        assert e.work["id"] in [row["id"] for row in (await attention.collect(e.link, as_of=now))["work"]]
    else:
        with pytest.raises((AgentDenied, AccessOff)):
            await attention.collect(e.link, as_of=now)


@pytest.mark.asyncio
async def test_the_owner_is_offered_i_dont_have_this_and_not_the_wrong_person(work_delivery):
    e = work_delivery
    await without_recipient(e)
    install(e)
    await dispatch(e, 801)
    e.identity = await open_view(e, await selected(e, "hi_cant_open"))
    await clear_old(e)
    await dispatch(e, 802)
    assert not e.dispatch_errors, e.dispatch_errors
    call = [call for call in e.channel.bot.request.calls if call.endpoint == "sendMessage"][-1]
    buttons = [button["text"] for row in call.parameters["reply_markup"]["inline_keyboard"] for button in row]
    assert render_plain("label.cannot_provide", "en") == "I don't have this" and "I don't have this" in buttons
    assert not any("wrong person" in button for button in buttons)
    async with e.db.sessions() as reader:
        assert not list(await reader.scalars(select(TelegramCallbackRow).where(TelegramCallbackRow.kind.in_(("hi_wrong", "route_to")))))


@pytest.mark.asyncio
async def test_the_owner_answers_from_a_message_that_was_sent_before_the_upgrade(work_delivery):
    e = work_delivery
    install(e)
    install_dispatch(e, WorkOutcomePlans(e.plans, admissions(e).acts))
    await dispatch(e, 801)
    async with e.db.sessions.begin() as writer:
        row = await writer.get(TelegramOutboxRow, e.identity)
        basis = row.payload["work_request_basis"]
        saved = {key: value for key, value in basis["source"]["request"].items() if key not in {"can_answer", "can_decide"}}
        saved = {**saved, "recipient_id": e.actor.subject_id, "needs_routing": False, "can_respond": True, "can_manage": True}
        row.payload = {**row.payload, "work_request_basis": {**basis, "source": {**basis["source"], "request": saved}}}
    button = await selected(e, "hi_answer")
    await press_work(e, button, message_id=801)
    async with e.db.sessions() as reader:
        opened = await reader.scalar(select(TelegramOutboxRow).where(TelegramOutboxRow.dedupe_key == "notice:work-interaction:" + button.id))
        assert opened is not None and opened.payload["work_request_basis"]["interaction"]["view"] == "prompt"
    assert not e.dispatch_errors, e.dispatch_errors


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["hi_wrong", "route_to"])
async def test_a_button_of_an_earlier_message_passes_nothing_on(work_delivery, kind):
    e = work_delivery
    install(e)
    install_dispatch(e, WorkOutcomePlans(e.plans, admissions(e).acts))
    await dispatch(e, 801)
    button = await selected(e, "hi_answer")
    async with e.db.sessions.begin() as writer:
        (await writer.get(TelegramCallbackRow, button.id)).kind = kind
    await press_work(e, button, message_id=801)
    answers = [call.parameters for call in e.channel.bot.request.calls if call.endpoint == "answerCallbackQuery"]
    assert [answer.get("text") for answer in answers if answer.get("text")] == [render_plain("stale.not_waiting", "en")]
    async with e.db.sessions() as reader:
        assert not list(await reader.scalars(select(TelegramActRow)))
        row = await reader.get(HumanInputRequestRow, e.request["id"])
        assert (row.state, row.request_revision) == ("pending", 1)


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["pending", "waiting", "uncertain", "done"])
async def test_an_unfinished_action_and_an_unsent_notice_that_passed_a_question_on_are_closed(work_delivery, state):
    e = work_delivery
    _identity, req = await queued(e)
    act = await admissions(e).acts.respond(e.link, operation_id=uuid4().hex, request_id=req["id"], request_revision=1, assignment_revision=1, text="An answer.")
    now = datetime.now(UTC)
    async with e.db.sessions.begin() as writer:
        row = await writer.get(TelegramActRow, act.id)
        row.kind, row.state = "route", state
        notice = await writer.get(TelegramOutboxRow, _identity)
        notice.state = "pending"
        notice.payload = {**notice.payload, "work_event_intent": {**notice.payload["work_event_intent"], "key": "request.unrouted"}}
    for _ in range(2):
        await close_passed_on(e.db.sessions, now)
    async with e.db.sessions() as reader:
        row = await reader.get(TelegramActRow, act.id)
        assert (row.state, row.reason) == ((state, None) if state == "done" else ("refused", "superseded"))
        notice = await reader.get(TelegramOutboxRow, _identity)
        assert (notice.state, notice.skip_reason) == ("skipped", "superseded")
        assert await reader.scalar(select(func.count()).select_from(TelegramOutboxRow).where(TelegramOutboxRow.payload["work_event_intent"]["key"].as_string() == "request.unrouted", TelegramOutboxRow.state != "skipped")) == 0
