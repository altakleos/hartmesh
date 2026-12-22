"""After Telegram is switched on again: what a person does now is answered, what the pause left is not."""

from __future__ import annotations

import asyncio
import secrets
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from functools import partial
from types import SimpleNamespace

import pytest
import test_telegram_turn_composition as composition
from _run_output_capture_test_support import capture_environment as capture_environment
from _run_output_capture_test_support import output_store as output_store
from _telegram_human_input_test_support import request
from _telegram_repository_test_support import add_link, bind_link
from _telegram_repository_test_support import db as db
from _telegram_turn_stack import only_turn, output_projection, press_try_again, restart, send, stack, stopped_output, until
from sqlalchemy import select
from test_telegram_bot_handlers import sent
from test_telegram_bot_polling import cancel
from test_telegram_bot_polling import env as polling
from test_telegram_callback_commands import drain
from test_telegram_digest_reservations import setup as digest_members
from test_telegram_every_press_answers import COLOURS, form, live, show, tap
from test_telegram_human_input_sdk import ui as ui
from test_telegram_supervisor import _supervisor_logging as _supervisor_logging
from test_telegram_supervisor import build, per_link_factory

from app.telegram_bots.cipher import token_cipher, wrap_token
from app.telegram_bots.company_pause import CompanyPause
from app.telegram_bots.links import TelegramPaused
from app.telegram_bots.model_source import ModelSource
from app.telegram_bots.producer import DeliveryEligibility, OutboxSender, _item
from deerflow.persistence.channel_runtime_configs.switches import current, set_switch
from deerflow.persistence.telegram_bots.model import TelegramOutboxRow

pytestmark = pytest.mark.asyncio
polling = polling


async def cycle(db):
    """Off and on again, as this process then follows it."""
    await set_switch(db.sessions, "telegram", False, "admin")
    state = await set_switch(db.sessions, "telegram", True, "admin")
    pause = CompanyPause(db.sessions)
    pause.observe(state)
    pause.follow(state)
    return pause


async def allow(link, item, part=None):
    return DeliveryEligibility.allow()


async def deliveries(db):
    async with db.sessions() as session:
        return [_item(row) for row in await session.scalars(select(TelegramOutboxRow).order_by(TelegramOutboxRow.created_at))]


def sender_for(e, pause, eligibility):
    async def deliver(**scope):
        return await e.channel.send_part(**{key: value for key, value in scope.items() if key != "link_id"})

    return OutboxSender(e.services.outbox, run_id="resumed", deliver_part=deliver, eligibility=partial(pause.deliverable, eligibility), jitter=lambda: 0)


async def bots(db, env, count):
    links = []
    for index in range(count):
        bot = 9_000_000_700 + index
        link = await add_link(db, owner=f"owner-{index}", bot=bot)
        link = await db.links.store_token(link.id, wrap_token(token_cipher(env.env), bot, f"{bot}:{secrets.token_urlsafe(30)}"), actor_id=link.owner_user_id)
        links.append(await bind_link(db, link, account=7_000_000_001 + index))
    return links


async def eventually(condition, seconds=8):
    async with asyncio.timeout(seconds):
        while not condition():
            await asyncio.sleep(0.01)


async def test_try_again_after_the_pause_is_answered_and_sent(db, monkeypatch, tmp_path):
    s = await stack(db, monkeypatch, tmp_path)
    s.services.model_source = ModelSource(read_output=s.services.publications.read_output)
    sender = None
    try:
        assert await send(s, 9725, "A question") is True
        first = only_turn(s)
        await until(lambda: first.record is not None and first.record.publication_id in s.gateway.runs)
        s.gateway.finish(first.record.publication_id, status="error", output=stopped_output(first.record, "error"))
        first.wake.set()
        await until(lambda: not s.turns._turns)
        (failed,) = [item for item in await deliveries(db) if "turn_outcome_basis" in item.payload]
        pause = await cycle(db)
        s.gateway.count = 0
        s.gateway.runs.clear()
        await press_try_again(s, first.record.publication_id)
        again = only_turn(s)
        await until(lambda: again.record is not None and again.record.publication_id in s.gateway.runs)
        s.gateway.finish(again.record.publication_id, output=output_projection(again.record))
        again.wake.set()
        await until(lambda: not s.turns._turns)
        (reply,) = [item for item in await deliveries(db) if "reply_basis" in item.payload]

        # The ending of the first attempt belongs to a message from before the pause.
        assert await pause.deliverable(allow, s.e.link, failed) == DeliveryEligibility.skip("policy-off")
        async with db.sessions.begin() as session:
            for row in await session.scalars(select(TelegramOutboxRow).where(TelegramOutboxRow.id != reply.id)):
                row.state = "skipped"
        sender = sender_for(s.e, pause, s.e.live.authority.delivery)
        s.e.request.enqueue("sendMessage", result=sent(s.e, identity=801))
        s.e.clock.advance(5)
        await sender.tick()
        await sender.drain()
        assert (await s.services.outbox.get(s.e.link, reply.id)).state == "sent"
        assert s.e.request.calls[-1].endpoint == "sendMessage"

        # One more pause: the press is from before it now.
        assert await (await cycle(db)).deliverable(allow, s.e.link, reply) == DeliveryEligibility.skip("policy-off")
    finally:
        if sender is not None:
            await sender.stop()
        await s.close()


async def test_an_open_form_goes_on_after_the_pause(ui, db):
    e = ui
    await show(e, form(dict(COLOURS, name="a", type="select", label="Alpha"), {"name": "agree", "label": "Beta", "type": "checkbox", "required": False}))
    await e.sender.stop()
    e.sender = sender_for(e, await cycle(db), e.services.eligibility)
    e.request.enqueue("sendMessage", result=sent(e, identity=702))
    e.request.enqueue("editMessageText", result=sent(e, identity=701))
    shown = len(e.request.calls)
    await tap(e, 1710, await live(e, "form_option", "red"))
    for _ in range(3):
        await drain(e)
    assert any("Beta" in (call.parameters.get("text") or "") for call in e.request.calls[shown:])


@pytest.mark.parametrize("dialogue,case", [("choice", "no_user_text"), ("form", "no_user_custom_text")])
async def test_an_answer_to_a_question_from_before_the_pause_gets_its_reply(capture_environment, monkeypatch, tmp_path, dialogue, case):
    """The question was shown before the pause, the person answers after it, and the next answer is sent."""
    complete, resumed = composition._complete_actual_human_input_dialogue, []

    async def with_a_pause(env, *, dialogue):
        handle = env.channel.handle_update

        async def after_the_pause(update):
            if not resumed:
                await set_switch(env.e.sf, "telegram", False, "admin")
                resumed.append(await set_switch(env.e.sf, "telegram", True, "admin"))
                env.supervisor.pause.observe(resumed[0])
                env.supervisor.pause.follow(resumed[0])
            return await handle(update)

        env.channel.handle_update = after_the_pause
        await complete(env, dialogue=dialogue)

    monkeypatch.setattr(composition, "_complete_actual_human_input_dialogue", with_a_pause)
    await composition.test_actual_managed_turn_creates_once_and_delivers_only_verified_output(capture_environment, monkeypatch, tmp_path, case, managed_ingress=True, dialogue=dialogue)
    assert resumed


async def test_a_question_nobody_saw_before_the_pause_stays_unsent(ui, db):
    identity = await ui.offer(request())
    item = await ui.services.outbox.get(ui.link, identity)
    assert await (await cycle(db)).deliverable(allow, ui.link, item) == DeliveryEligibility.skip("policy-off")


@pytest.mark.parametrize("ending", ["success", "error"])
async def test_a_turn_that_ends_after_the_pause_sends_neither_answer_nor_notice(db, monkeypatch, tmp_path, ending):
    s = await stack(db, monkeypatch, tmp_path)
    recovery = None
    try:
        assert await send(s, 9721, "A question") is True
        turn = only_turn(s)
        await until(lambda: turn.record is not None and turn.record.publication_id in s.gateway.runs)
        record, before = turn.record, {item.id for item in await deliveries(db)}
        recovery = await restart(s)
        pause = await cycle(db)
        s.gateway.finish(record.publication_id, status=ending, output=output_projection(record) if ending == "success" else stopped_output(record, "error"))
        await recovery.tick()
        late = [item for item in await deliveries(db) if item.id not in before]
        assert late
        for item in late:
            assert await pause.deliverable(allow, s.e.link, item) == DeliveryEligibility.skip("policy-off")
    finally:
        if recovery is not None:
            await recovery.stop()
        await s.close()


async def test_a_message_the_pause_interrupted_gets_no_restart_notice(db, monkeypatch, tmp_path):
    s = await stack(db, monkeypatch, tmp_path)
    gate = asyncio.Event()

    async def held(*args, **kwargs):
        await gate.wait()

    monkeypatch.setattr(s.services.threads, "ensure_thread", held)
    try:
        assert await send(s, 501, "Question") is True
        await s.turns.retire(s.e.channel)
        pause = await cycle(db)
        s.turns._retired.clear()
        await s.turns.recover_link(s.e.channel)
        (notice,) = [item for item in await deliveries(db) if [part.get("source_ref", {}).get("key") for part in item.parts] == ["chat.restarted"]]
        assert await pause.deliverable(allow, s.e.link, notice) == DeliveryEligibility.skip("policy-off")
    finally:
        gate.set()
        await s.close()


@pytest.mark.parametrize("name,allowed", [("chat-wait:7000000001:501", False), ("callback:" + "a" * 64, True)])
async def test_a_notice_is_judged_by_the_message_or_the_press_it_answers(db, name, allowed):
    link = await bind_link(db, await add_link(db))
    async with db.sessions() as session:
        welcome = await session.scalar(select(TelegramOutboxRow))
    pause = await cycle(db)
    basis = {"origins": [[link.id, 501, link.chat_id]], "finish_route": True}
    item = SimpleNamespace(created_at=datetime.now(UTC), dedupe_key="notice:" + name, payload={"product_basis": basis})
    assert (await pause.deliverable(allow, link, item)).decision == ("allow" if allowed else "skip")
    assert await pause.deliverable(allow, link, _item(welcome)) == DeliveryEligibility.skip("policy-off")


async def test_a_failed_delivery_asked_for_again_after_the_pause_is_sent(db, monkeypatch):
    """The first try ended before the pause; a pause ends every retry asked for before it."""
    link = await bind_link(db, await add_link(db))
    env = build(db, monkeypatch, factory=per_link_factory({}))
    async with db.sessions.begin() as session:
        welcome = await session.scalar(select(TelegramOutboxRow))
        welcome.state, welcome.failed_reason, welcome.payload = "failed", "http-400", {**welcome.payload, "failure_version": 1}
        identity = welcome.id
    try:
        await env.supervisor.check()
        await env.supervisor.start()
        outbox = env.supervisor.outbox
        await outbox.retry(link, identity)
        await set_switch(db.sessions, "telegram", False, "admin")
        await env.supervisor.refresh_switch()
        assert (await outbox.get(link, identity)).state == "skipped"
        async with db.sessions.begin() as session:
            (await session.get(TelegramOutboxRow, identity)).state = "failed"
        pause = await cycle(db)
        await outbox.retry(link, identity)
        item = await outbox.get(link, identity)
        assert await pause.deliverable(allow, link, item) == DeliveryEligibility.allow()
        file_asked = replace(item, payload={"file_events": [{"old": "a" * 32, "new": ["b" * 32], "reason": "file-retry"}]})
        assert await pause.deliverable(allow, link, file_asked) == DeliveryEligibility.allow()
        assert await pause.deliverable(allow, link, replace(item, payload={})) == DeliveryEligibility.skip("policy-off")
    finally:
        await env.supervisor.begin_shutdown()
        await env.supervisor.stop()


async def test_events_of_the_pause_do_not_come_back_as_a_digest(db):
    from app.telegram_bots.digests import DigestReservations

    link, _clock, outbox, _digests, ids = await digest_members(db, ["question"] * 3)
    outbox.clock = lambda: datetime.now(UTC)
    async with db.sessions.begin() as session:
        for identity in ids:
            row = await session.get(TelegramOutboxRow, identity)
            row.created_at = row.not_before = datetime.now(UTC)
    before = DigestReservations(outbox, eligible=lambda row: CompanyPause(db.sessions).recent(row.created_at))
    pause = await cycle(db)
    after = DigestReservations(outbox, eligible=lambda row: pause.recent(row.created_at))
    assert await after.reserve(link, category="essential") is None
    assert await before.reserve(link, category="essential") is not None


async def test_the_notification_runtime_leaves_the_pause_out_of_its_digests():
    from app.telegram_bots.notification_runtime import NotificationRuntime

    row = SimpleNamespace(payload={"work_request_basis": {}}, claim_owner=None, claim_id=None, claimed_at=None, created_at=datetime.now(UTC))
    host = SimpleNamespace(links=None)
    assert NotificationRuntime(host).digest_eligible(row)
    assert not NotificationRuntime(host, recent=lambda stamp: stamp > datetime.now(UTC)).digest_eligible(row)


async def test_off_stops_sending_while_the_bots_are_still_starting(db, monkeypatch):
    records, constructed = {}, []
    env = build(db, monkeypatch, factory=per_link_factory(records))
    supervisor = env.supervisor
    await bots(db, env, 2)
    gate = asyncio.Event()
    try:
        await supervisor.check()
        await supervisor.start()
        await set_switch(db.sessions, "telegram", False, "admin")
        await supervisor.refresh_switch()
        records.clear()
        inner = per_link_factory(records, restoring=True)

        def slow(*, link, **kwargs):
            channel = inner(link=link, **kwargs)
            constructed.append(link.id)
            if len(constructed) == 2:
                records[link.id].normal.replies["getMe"][0].release = gate
            return channel

        supervisor._channel_factory = slow
        await set_switch(db.sessions, "telegram", True, "admin")
        await asyncio.wait_for(supervisor.refresh_switch(), 3)  # the request does not wait for the bots
        assert supervisor.send_allowed()
        await eventually(lambda: len(constructed) == 2)
        await set_switch(db.sessions, "telegram", False, "admin")
        await asyncio.wait_for(supervisor.refresh_switch(), 3)
        assert not supervisor.send_allowed() and not supervisor.channels()
        assert not gate.is_set()
    finally:
        gate.set()
        await supervisor.begin_shutdown()
        await supervisor.stop()


async def test_a_slow_retirement_holds_neither_the_request_nor_the_stop(db, monkeypatch):
    from app.telegram_bots import supervisor as module

    monkeypatch.setattr(module, "SWITCH_WAIT_SECONDS", 0.05)
    env = build(db, monkeypatch, factory=per_link_factory({}))
    supervisor = env.supervisor
    await bots(db, env, 1)
    gate, retire = asyncio.Event(), supervisor._retire

    async def slow(*args, **kwargs):
        await gate.wait()
        return await retire(*args, **kwargs)

    try:
        await supervisor.check()
        await supervisor.start()
        supervisor._retire = slow
        await set_switch(db.sessions, "telegram", False, "admin")
        await asyncio.wait_for(supervisor.refresh_switch(), 3)
        assert not supervisor.send_allowed() and supervisor.channels()
        gate.set()
        await eventually(lambda: supervisor.pause.settled)
        assert not supervisor.channels()
    finally:
        gate.set()
        await supervisor.begin_shutdown()
        await supervisor.stop()


async def test_a_slower_read_does_not_undo_a_newer_switch(db):
    off = await set_switch(db.sessions, "telegram", False, "admin")
    on = await set_switch(db.sessions, "telegram", True, "admin")
    again = await set_switch(db.sessions, "telegram", False, "admin")
    assert off.changed_at < on.changed_at < again.changed_at
    pause = CompanyPause(db.sessions)
    pause.observe(again)
    pause.observe(on)
    assert pause.state == again and pause.active


async def test_a_start_waits_for_the_switch_to_be_readable(db, monkeypatch):
    from app.telegram_bots import supervisor as module

    records, reads = {}, []
    env = build(db, monkeypatch, factory=per_link_factory(records))
    await bots(db, env, 1)
    await set_switch(db.sessions, "telegram", False, "admin")

    async def flaky(sessions):
        reads.append(sessions)
        if len(reads) < 3:
            raise ConnectionError("database is restarting")
        return await current(sessions)

    monkeypatch.setattr(module, "current_switches", flaky)
    monkeypatch.setattr(module, "SWITCH_RETRY_SECONDS", 0)
    try:
        await env.supervisor.check()
        await asyncio.wait_for(env.supervisor.start(), 8)
        assert env.supervisor.reason() is None and env.supervisor.paused
        assert not records and len(reads) >= 3
    finally:
        await env.supervisor.begin_shutdown()
        await env.supervisor.stop()


async def test_switching_on_what_is_on_leaves_the_bots_alone(db, monkeypatch):
    env = build(db, monkeypatch, factory=per_link_factory({}))
    (link,) = await bots(db, env, 1)
    try:
        await env.supervisor.check()
        await env.supervisor.start()
        channel = env.supervisor.channel(link.id)
        assert await set_switch(db.sessions, "telegram", True, "admin") is None
        await env.supervisor.refresh_switch()
        assert channel is not None and env.supervisor.channel(link.id) is channel
        assert await current(db.sessions) == {}
    finally:
        await env.supervisor.begin_shutdown()
        await env.supervisor.stop()


async def test_a_pause_leaves_no_bot_waiting_for_a_dead_code(db, monkeypatch):
    env = build(db, monkeypatch, factory=per_link_factory({}))
    link = await add_link(db)
    await db.links.mint_code(link)
    try:
        await env.supervisor.check()
        await env.supervisor.start()
        await set_switch(db.sessions, "telegram", False, "admin")
        await env.supervisor.refresh_switch()
        await eventually(lambda: env.supervisor.pause.settled)
        assert (await db.links.get(link.id)).connect_expires_at is None
        await set_switch(db.sessions, "telegram", True, "admin")
        fresh = await db.links.mint_code(link)
        await env.supervisor.refresh_switch()
        await eventually(lambda: env.supervisor.pause.settled)
        assert (await db.links.get(link.id)).connect_expires_at == fresh.expires_at
    finally:
        await env.supervisor.begin_shutdown()
        await env.supervisor.stop()


async def test_a_pause_beside_a_replacement_does_not_deadlock(db, monkeypatch):
    link = await add_link(db)
    await db.links.mint_code(link)
    remove, removed, go = db.links.remove, asyncio.Event(), asyncio.Event()

    async def gated(*args, **kwargs):
        await remove(*args, **kwargs)
        removed.set()
        await go.wait()

    monkeypatch.setattr(db.links, "remove", gated)
    replacing = asyncio.create_task(
        db.links.replace_from_token(
            owner_user_id=link.owner_user_id,
            old_link_id=link.id,
            operation_id=secrets.token_hex(16),
            request_digest=secrets.token_hex(32),
            validated_bot={"id": link.bot_id + 5, "username": "another_fixture_bot"},
            encrypted_token="wrapped-other",
        )
    )
    await asyncio.wait_for(removed.wait(), 5)
    pausing = asyncio.create_task(set_switch(db.sessions, "telegram", False, "admin"))
    await asyncio.sleep(0.3)  # long enough to queue behind the replacement's locks
    go.set()
    receipt, state = await asyncio.wait_for(asyncio.gather(replacing, pausing), 20)
    assert receipt["new_link_id"] != link.id and not state.switched_on
    assert await db.links.codes_waiting(link.owner_user_id) == 0


async def test_a_replacement_that_starts_during_the_pause_changes_nothing(db):
    link = await add_link(db)
    await set_switch(db.sessions, "telegram", False, "admin")
    with pytest.raises(TelegramPaused):
        await db.links.replace_from_token(
            owner_user_id=link.owner_user_id,
            old_link_id=link.id,
            operation_id=secrets.token_hex(16),
            request_digest=secrets.token_hex(32),
            validated_bot={"id": link.bot_id, "username": link.bot_username},
            encrypted_token="wrapped-other",
        )
    assert await db.links.get(link.id) == link


def _press(update_id):
    return {"update_id": update_id, "callback_query": {"id": str(update_id), "from": {"id": 7_000_000_001, "is_bot": False, "first_name": "Fixture"}, "chat_instance": "fixture", "data": "h1:" + "a" * 32}}


def _written(update_id, at, **fields):
    chat = {"id": 7_000_000_001, "type": "private"}
    return {"update_id": update_id, "message": {"message_id": update_id, "date": int(at), "chat": chat, "from": {"id": 7_000_000_001, "is_bot": False, "first_name": "Fixture"}, "text": "Question", **fields}}


def _resumed(e, *, drained=False):
    from app.telegram_bots.polling import PollRecord, PollTask
    from app.telegram_bots.resume_backlog import ResumeBacklog

    since, saved = e.clock.now(), []

    async def on_drained():
        saved.append(e.clock.now())

    backlog = ResumeBacklog(since, drained=drained)
    return PollTask(e.channel, on_health=e.on_health, record=PollRecord(), clock=e.clock.now, sleep=e.clock.sleep, backlog=backlog, on_drained=on_drained), since.timestamp(), saved


async def test_the_first_fetches_after_a_pause_keep_only_what_is_new(polling):
    e = polling
    task, since, saved = _resumed(e)
    person, bot = _written(1, since - 5)["message"], {"id": 1, "is_bot": True, "first_name": "Bot"}
    change = {"old_chat_member": {"status": "member", "user": bot}, "new_chat_member": {"status": "kicked", "until_date": 0, "user": bot}}
    blocked = {"update_id": 15, "my_chat_member": {"chat": person["chat"], "from": person["from"], "date": person["date"], **change}}
    edited = {"update_id": 16, "edited_message": {**_written(16, since - 60)["message"], "edit_date": int(since) + 1}}
    e.updates.enqueue("getUpdates", result=[_written(11, since - 1), _press(12), _written(13, since), _press(14), blocked, edited])
    e.updates.enqueue("getUpdates", result=[_press(17)])
    last = e.updates.enqueue("getUpdates", result=[], release=asyncio.Event())
    running = asyncio.create_task(task.run())
    await asyncio.wait_for(last.started.wait(), 5)
    # A press says no time: it counts once a dated update proves it is new.
    assert e.channel.accepted == [13, 14, 15, 16, 17]
    assert e.channel.unheard == [12]  # not carried out, and the person is told
    assert [call.parameters.get("offset") for call in e.updates.calls] == [None, 17, 18]
    assert [call.parameters["timeout"] for call in e.updates.calls] == [0, 0, 10]
    assert len(saved) == 1  # only after Telegram was told the old ones are done with
    await cancel(running)


async def test_a_long_backlog_is_drained_before_a_press_counts(polling):
    e = polling
    task, since, saved = _resumed(e)
    e.updates.enqueue("getUpdates", result=[_written(index, since - 9) for index in range(1, 101)])
    e.updates.enqueue("getUpdates", result=[_press(101), _press(102)])
    e.updates.enqueue("getUpdates", result=[_press(103)])
    last = e.updates.enqueue("getUpdates", result=[], release=asyncio.Event())
    running = asyncio.create_task(task.run())
    await asyncio.wait_for(last.started.wait(), 5)
    assert e.channel.accepted == [103] and len(saved) == 1
    assert e.channel.unheard == [101, 102]
    await cancel(running)


@pytest.mark.parametrize("presser, sentence", [(7_000_000_001, "That did not go through. Tap again."), (7_000_000_099, "These buttons work only for the person who connected this chat.")])
async def test_a_press_in_the_first_fetch_after_a_pause_is_answered_and_not_carried_out(db, monkeypatch, presser, sentence):
    records = {}
    construct = per_link_factory(records)
    press = _press(12)
    press["callback_query"]["from"]["id"] = presser

    def with_a_press(**kwargs):
        channel = construct(**kwargs)
        record = records[kwargs["link"].id]
        record.updates.enqueue("getUpdates", result=[press])
        record.updates.replies["getUpdates"].rotate(1)  # in the first fetch, before the one that is held
        record.normal.enqueue("answerCallbackQuery", result=True)
        return channel

    env = build(db, monkeypatch, factory=with_a_press)
    supervisor = env.supervisor
    (link,) = await bots(db, env, 1)
    await set_switch(db.sessions, "telegram", False, "admin")
    await set_switch(db.sessions, "telegram", True, "admin")
    try:
        await supervisor.check()
        await supervisor.start()

        def answers():
            return [call for call in records[link.id].normal.calls if call.endpoint == "answerCallbackQuery"]

        await eventually(lambda: link.id in records and answers())
        assert [call.parameters["text"] for call in answers()] == [sentence]
        assert all(call.endpoint != "sendMessage" for call in records[link.id].normal.calls)
    finally:
        await supervisor.begin_shutdown()
        # Stopping confirms the offset with one more fetch, which may be the one that is held.
        for record in records.values():
            record.held.release.set()
        await supervisor.stop()


async def test_a_drained_bot_keeps_presses_made_while_the_gateway_was_away(polling):
    e = polling
    task, since, saved = _resumed(e, drained=True)
    e.updates.enqueue("getUpdates", result=[_press(21), _written(22, since - 1)])
    last = e.updates.enqueue("getUpdates", result=[], release=asyncio.Event())
    running = asyncio.create_task(task.run())
    await asyncio.wait_for(last.started.wait(), 5)
    assert e.channel.accepted == [21] and not saved
    assert [call.parameters["timeout"] for call in e.updates.calls] == [10, 10]
    await cancel(running)


@pytest.mark.parametrize("path", ["resume", "restart", "reconcile"])
async def test_every_way_a_bot_starts_after_a_pause_drains_it_once(db, monkeypatch, path):
    records = {}
    env = build(db, monkeypatch, factory=per_link_factory(records, restoring=True))
    supervisor = env.supervisor
    (link,) = await bots(db, env, 1)
    await set_switch(db.sessions, "telegram", False, "admin")
    if path == "restart":
        state = await set_switch(db.sessions, "telegram", True, "admin")
    try:
        await supervisor.check()
        await supervisor.start()
        if path != "restart":
            assert not records
            if path == "reconcile":
                monkeypatch.setattr(supervisor, "reconcile_soon", lambda: None)
            state = await set_switch(db.sessions, "telegram", True, "admin")
            await supervisor.refresh_switch()
            if path == "reconcile":
                await supervisor.reconcile()
        await eventually(lambda: link.id in records and records[link.id].held.started.is_set())
        first = records[link.id].updates.calls[0].parameters
        assert first["timeout"] == 0 and "offset" not in first
        assert (await db.links.get(link.id)).notices["company_resume"] == state.changed_at.isoformat()
        assert not supervisor.notifications.recent(state.changed_at - timedelta(seconds=1)), "digests leave the pause out"
    finally:
        await supervisor.begin_shutdown()
        await supervisor.stop()
