"""A source that moves while its message is sent delays the message; only one that is gone ends it."""

from contextlib import asynccontextmanager

import pytest
from _telegram_bot_test_support import ManualClock
from _telegram_repository_test_support import db as db
from sqlalchemy import select
from test_telegram_bot_adapter import message
from test_telegram_work_file_exports import work_exports as work_exports
from test_telegram_work_source_delivery import work_delivery as work_delivery
from test_work_attention_pages import work_pages as work_pages

from app.telegram_bots.producer import SOURCE_LOOKS, ProductSourceRetired, SourceEnded
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.agent_instances.work import AgentWorkEventRow
from deerflow.persistence.telegram_bots.model import TelegramOutboxRow, TelegramPersonSettingsRow

WORK = {"question", "news", "stopped", "failed", "status", "status-change", "summary-preview"}
SENDS = {"sendMessage", "sendDocument", "editMessageText"}


async def due(e, kind, monkeypatch):
    """One prepared message of this kind, with the owners the running product gives it."""
    services = e.channel._services
    if kind == "question":
        from app.telegram_bots.work_request_recovery import WorkRequestRecovery
        from app.telegram_bots.work_request_source import WorkRequestSources

        services.work_request_sources = WorkRequestSources(reader=e.reader, outbox=services.outbox, callbacks=services.callbacks, recovery=WorkRequestRecovery(e.plans))
        return e.identity
    if kind in {"news", "stopped", "failed"}:
        from test_telegram_attempt_notices import ended
        from test_telegram_work_news_delivery import prepare
        from test_telegram_work_stop_news import stopped

        item = await stopped(e, "stop") if kind == "stopped" else await ended(e, "attempt.failed") if kind == "failed" else None
        return (await prepare(e, item=item))[1]
    if kind == "status":
        from test_telegram_work_status import status_attempt
        from test_telegram_work_status_delivery import prepare

        item, *_ = await status_attempt(e)
        await prepare(e, item)
        return item.id
    if kind == "status-change":
        from test_telegram_status_updates import progress, shown

        _root, _work, execution, scope, _run, worker, clock, updates = await shown(e)
        identity = await progress(e, execution, scope, worker, "Checked the first guide.")
        clock.advance(30)
        assert await updates.materialize(e.link, identity)
        return identity
    if kind == "summary-preview":
        from test_telegram_summary_items import pending

        from app.telegram_bots.work_navigation_recovery import WorkNavigationRecovery

        items, _clock, _anchor, _callback, identity, _options = await pending(e, False)
        services.work_request_sources.recovery = WorkNavigationRecovery(e.plans, navigation=items.navigation)
        return identity
    if kind == "result":
        from test_telegram_result_notice_delivery import prepare

        return (await prepare(e))[1]
    if kind == "review":
        from test_telegram_work_review_event_delivery import queued

        from app.telegram_bots.work_result_recovery import WorkResultRecovery
        from app.telegram_bots.work_review_event_delivery import WorkReviewEventDelivery

        plans, identity = await queued(e)
        assert await WorkReviewEventDelivery(plans).materialize(e.link, identity)
        services.work_result_sources.recovery = WorkResultRecovery(plans)
        return identity
    from test_telegram_digest_family_recovery import pending_family

    return (await pending_family(e, "results" if kind == "result-preview" else "review", monkeypatch))[1]


async def deliver(e, identity, monkeypatch, *, moment, move, before=None):
    """Send it, and let its source move just before the given settings read or write of its delivery."""
    from app.telegram_bots.producer import Outbox
    from app.telegram_bots.settings import SettingsRepository

    clock, passed, moved = ManualClock(e.sender.outbox.clock()), [], []
    e.sender.outbox.clock = e.channel._now = clock.now
    read, write = SettingsRepository.get, Outbox._writer

    counting = True

    async def step(name):
        if not counting:
            return
        passed.append(name)
        if len(passed) == moment:
            async with e.db.sessions.begin() as writer:
                await move(writer)
            moved.append(name)

    async def reads(self, *args, **kwargs):
        value = await read(self, *args, **kwargs)
        await step("read")
        return value

    @asynccontextmanager
    async def writes(self, link_id, *, session=None):
        if session is None:
            await step("write")
        async with write(self, link_id, session=session) as value:
            yield value

    start = len(e.channel.bot.request.calls)
    async with e.db.sessions() as reader:
        parts = (await reader.get(TelegramOutboxRow, identity)).parts
    for number, endpoint in enumerate(sorted(SENDS) * 3):
        message(e.channel.bot.request, endpoint, identity=parts[-1]["target_message_id"] if "target_message_id" in parts[-1] else 9000 + number)
    with monkeypatch.context() as patched:
        patched.setattr(SettingsRepository, "get", reads)
        patched.setattr(Outbox, "_writer", writes)
        for _ in range(12):
            clock.advance(6)
            if before is not None:
                counting = False
                await before()
                counting = True
            await e.sender.tick()
            await e.sender.drain()
    sent = [call.endpoint for call in e.channel.bot.request.calls[start:] if call.endpoint in SENDS]
    async with e.db.sessions() as reader:
        row = await reader.get(TelegramOutboxRow, identity)
    return row, sent, moved


async def sends_once(e, kind, monkeypatch, moment, refused):
    """The text is out of date from the start, so it is renewed, and the source moves again meanwhile."""
    identity = await due(e, kind, monkeypatch)
    async with e.db.sessions.begin() as writer:
        (await writer.get(TelegramPersonSettingsRow, e.link.owner_user_id)).locale = "zh-CN"

    async def move(writer):
        (await writer.get(AgentInstanceRow, e.link.agent_ref)).name = "Renamed meanwhile"
        (await writer.get(TelegramPersonSettingsRow, e.link.owner_user_id)).locale = "en-US"

    row, sent, moved = await deliver(e, identity, monkeypatch, moment=moment, move=move)
    assert moved
    # Without this the source would have moved at a harmless moment, and the test would show nothing.
    assert any(isinstance(error, ProductSourceRetired) for error in e.dispatch_errors) is refused, e.dispatch_errors
    assert (row.state, row.skip_reason) == ("sent", None), e.dispatch_errors
    assert sent == (["editMessageText"] if kind == "status-change" else ["sendMessage"] if kind in WORK else ["sendDocument", "sendMessage"])


# Before which settings read or write the source moves, and whether that read or write then finds it gone.
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "kind,moment,refused",
    [
        ("question", 6, False),
        ("news", 7, False),
        ("stopped", 7, True),
        ("failed", 7, True),
        ("status", 8, True),
        ("status", 11, True),
        ("status-change", 6, True),
        ("status-change", 14, True),
        ("summary-preview", 5, True),
        ("summary-preview", 7, True),
    ],
)
async def test_a_message_whose_source_moves_arrives_once(work_delivery, monkeypatch, kind, moment, refused):
    await sends_once(work_delivery, kind, monkeypatch, moment, refused)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "work_exports,kind,moment,refused",
    [
        ("review_event", "review", 6, False),
        ("done_event", "result", 7, True),
        ("done_event", "result", 26, True),
        ("done_event", "result-preview", 6, True),
        ("done_event", "result-preview", 8, True),
        ("review_event", "review-preview", 7, True),
    ],
    indirect=["work_exports"],
)
async def test_a_message_with_files_whose_source_moves_arrives_once(work_exports, monkeypatch, kind, moment, refused):
    """At 26 the file has arrived, and its text is about to be sent."""
    await sends_once(work_exports, kind, monkeypatch, moment, refused)


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["news", "stopped", "failed", "status", "status-change"])
async def test_a_message_whose_source_is_gone_ends(work_delivery, monkeypatch, kind):
    e = work_delivery
    identity = await due(e, kind, monkeypatch)
    async with e.db.sessions() as reader:
        event = (await reader.get(TelegramOutboxRow, identity)).event_id

    async def move(writer):
        (await writer.get(AgentWorkEventRow, event)).actor_id = "different-actor"

    row, sent, moved = await deliver(e, identity, monkeypatch, moment=1, move=move)
    assert moved and not sent
    assert (row.state, row.skip_reason) == ("skipped", "superseded"), e.dispatch_errors
    assert len([error for error in e.dispatch_errors if isinstance(error, ProductSourceRetired)]) == SOURCE_LOOKS


@pytest.mark.asyncio
@pytest.mark.parametrize("error,state,attempts", [("ended", "skipped", 1), ("denied", "skipped", SOURCE_LOOKS), ("denied-while-off", "pending", 1)])
async def test_a_refusal_ends_a_message_only_while_its_person_may_be_written_to(work_delivery, monkeypatch, error, state, attempts):
    """A paused synth refuses the last check too. The next claim asks for that first, and waits."""
    from app.telegram_bots.producer import DeliveryEligibility
    from deerflow.agent_instances.contract import AgentDenied

    e, tried = work_delivery, []

    async def refuse(**kwargs):
        tried.append(True)
        if error == "denied-while-off":
            e.sender.eligibility = waits
        raise SourceEnded() if error == "ended" else AgentDenied("Attention is unavailable")

    async def waits(*args):
        return DeliveryEligibility.wait()

    e.sender.deliver_part = refuse
    row, _sent, _moved = await deliver(e, e.identity, monkeypatch, moment=0, move=None)
    assert (row.state, len(tried)) == (state, attempts)
    assert row.skip_reason == {"ended": "superseded", "denied": "no-access", "denied-while-off": None}[error]


@pytest.mark.asyncio
async def test_a_status_message_whose_run_ends_during_its_renewal_leaves_nothing_waiting(work_delivery, monkeypatch):
    """The order that once stopped everything behind it: the message was dropped, and the change that edits it was prepared every second."""
    from test_telegram_notification_runtime import runtime
    from test_telegram_status_updates import progress
    from test_telegram_work_status import status_attempt

    from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow
    from deerflow.persistence.run.model import RunRow

    e = work_delivery
    item, _work, execution, scope, _run, worker = await status_attempt(e)
    for _ in range(6):
        e.channel.bot.request.enqueue("pinChatMessage")
    owner = await runtime(e, preserve=True)
    async with e.db.sessions.begin() as writer:
        for row in await writer.scalars(select(TelegramOutboxRow).where(TelegramOutboxRow.id != item.id)):
            row.state = "sent"
    await owner.before_send()
    # The assignment has moved on since the message was written, so it is renewed.
    change = await progress(e, execution, scope, worker, "Checked the first guide.")

    async def move(writer):
        attempt = await writer.get(AgentWorkAttemptRow, scope.attempt_id)
        named = {"agent_instance_id": e.instance.id, "agent_work_id": attempt.work_id, "agent_work_attempt_id": attempt.id}
        writer.add(RunRow(run_id=attempt.run_id, thread_id=attempt.thread_id, user_id=attempt.requester_id, idempotency_key="agent-work:" + attempt.id, metadata_json=named, operation_kind="run", status="success"))

    row, sent, moved = await deliver(e, item.id, monkeypatch, moment=11, move=move, before=owner.before_send)
    assert moved == ["write"] and any(isinstance(error, ProductSourceRetired) for error in e.dispatch_errors), e.dispatch_errors
    assert row.state == "sent" and sent == ["sendMessage", "editMessageText"]
    async with e.db.sessions() as reader:
        waiting = list(await reader.scalars(select(TelegramOutboxRow.dedupe_key).where(TelegramOutboxRow.state.in_({"pending", "sending"}))))
        assert waiting == [], (await reader.get(TelegramOutboxRow, change)).payload
    await owner.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize("what", ["synth", "language", "assignment", "question", "workspace", "run", "files", "for-an-hour"])
async def test_a_message_about_a_synth_that_never_rests_is_not_taken_for_gone(work_delivery, monkeypatch, caplog, what):
    """Something else moves during every look, many more times than a source that is gone gets."""
    from datetime import timedelta

    from _telegram_work_test_support import other_space
    from test_telegram_work_status import status_attempt
    from test_telegram_work_status_delivery import prepare

    from app.telegram_bots.producer import HELD_FOR
    from deerflow.persistence.agent_instances.human_input import HumanInputRequestRow
    from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkRow
    from deerflow.persistence.run.model import RunRow
    from deerflow.persistence.spaces.model import SpaceGrantRow

    e, looks = work_delivery, []
    item, _work, _execution, scope, _run, _worker = await status_attempt(e)
    space = await other_space(e, e.link.owner_user_id)
    await prepare(e, item)
    clock = ManualClock(e.sender.outbox.clock())
    e.sender.outbox.clock = e.channel._now = clock.now
    send = e.sender.deliver_part
    start = clock.now()

    async def busy(**kwargs):
        if len(looks) >= 9 and what != "for-an-hour":
            return await send(**kwargs)
        looks.append(clock.now())
        number = len(looks)
        async with e.db.sessions.begin() as writer:
            attempt = await writer.get(AgentWorkAttemptRow, scope.attempt_id)
            if what in {"synth", "for-an-hour"}:
                (await writer.get(AgentInstanceRow, e.link.agent_ref)).name = f"Name {number}"
            elif what == "language":
                (await writer.get(TelegramPersonSettingsRow, e.link.owner_user_id)).locale = ("zh-CN", "en-US")[number % 2]
            elif what == "assignment":  # Another one than the message is about: a summary shows it too.
                (await writer.scalar(select(AgentWorkRow).where(AgentWorkRow.instance_id == e.link.agent_ref, AgentWorkRow.id != attempt.work_id))).revision += 1
            elif what == "question":
                (await writer.get(HumanInputRequestRow, e.request["id"])).revision += 1
            elif what == "workspace":
                attempt.workspace_ready_at = clock.now()
            elif what == "run":
                run = await writer.get(RunRow, attempt.run_id)
                status = ("running", "success")[number % 2]
                named = {"agent_instance_id": e.instance.id, "agent_work_id": attempt.work_id, "agent_work_attempt_id": attempt.id}
                if run is None:
                    writer.add(RunRow(run_id=attempt.run_id, thread_id=attempt.thread_id, user_id=attempt.requester_id, idempotency_key="agent-work:" + attempt.id, metadata_json=named, operation_kind="run", status=status))
                else:
                    run.status = status
            else:
                (await writer.get(SpaceGrantRow, (space, "human", e.link.owner_user_id))).permissions = 1 + 2 * (number % 2)
        raise ProductSourceRetired()

    e.sender.deliver_part = busy
    message(e.channel.bot.request, identity=9000)
    for _ in range(400):
        clock.advance(1 if what != "for-an-hour" else 10)
        await e.sender.tick()
        await e.sender.drain()
        async with e.db.sessions() as reader:
            row = await reader.get(TelegramOutboxRow, item.id)
        if row.state not in {"pending", "sending"}:
            break
    if what == "for-an-hour":
        assert (row.state, row.skip_reason) == ("skipped", "superseded")
        assert HELD_FOR <= clock.now() - start < HELD_FOR + timedelta(minutes=2)
        assert len(looks) < 140
    else:
        assert (len(looks), row.state) == (9, "sent"), (row.skip_reason, e.dispatch_errors)
    assert len([record for record in caplog.records if "kept_moving" in record.message]) == (what == "for-an-hour")


@pytest.mark.asyncio
@pytest.mark.parametrize("answered", [False, True])
async def test_a_question_whose_access_is_withdrawn_while_it_is_sent_waits_unsent_until_access_is_back(work_delivery, monkeypatch, answered):
    """Queued messages have no age limit. When access comes back, what is sent is read afresh, and what no longer waits is not sent."""
    from deerflow.persistence.agent_instances.human_input import HumanInputRequestRow

    e = work_delivery
    identity = await due(e, "question", monkeypatch)

    async def withdraw(writer):
        await e.db.hold(writer, e.link.agent_ref, e.link.owner_user_id, None)

    row, sent, moved = await deliver(e, identity, monkeypatch, moment=6, move=withdraw)
    assert moved and e.dispatch_errors and not sent and row.state == "pending"
    async with e.db.sessions.begin() as writer:
        await e.db.hold(writer, e.link.agent_ref, e.link.owner_user_id, "owner")
        (await writer.get(AgentInstanceRow, e.link.agent_ref)).name = "Renamed meanwhile"
        if answered:
            request = await writer.get(HumanInputRequestRow, e.request["id"])
            request.state, request.closed_reason = "closed", "withdrawn"
    clock = ManualClock(e.sender.outbox.clock())
    clock.advance(10 * 86400)
    monkeypatch.setattr(e.sender.outbox, "clock", clock.now)
    monkeypatch.setattr(e.channel, "_now", clock.now)
    for _ in range(6):
        clock.advance(6)
        await e.sender.tick()
        await e.sender.drain()
    sent = [call for call in e.channel.bot.request.calls if call.endpoint == "sendMessage"]
    async with e.db.sessions() as reader:
        row = await reader.get(TelegramOutboxRow, identity)
    assert (row.state, len(sent)) == (("skipped", 0) if answered else ("sent", 1)), e.dispatch_errors
    assert answered or "Renamed meanwhile" in sent[0].parameters["text"]


@pytest.mark.asyncio
async def test_messages_waiting_for_their_next_look_do_not_hold_up_a_later_reply(work_delivery, monkeypatch):
    """They are older and as urgent as a message can be, and their source never comes to rest."""
    from uuid import uuid4

    e, tried = work_delivery, []
    identity = await due(e, "question", monkeypatch)
    waiting = {identity}
    async with e.db.sessions.begin() as writer:
        original = await writer.get(TelegramOutboxRow, identity)
        for _ in range(4):
            copy = {name: getattr(original, name) for name in TelegramOutboxRow.__mapper__.column_attrs.keys() if name not in {"id", "dedupe_key"}}
            waiting.add(key := uuid4().hex)
            writer.add(TelegramOutboxRow(**copy, id=key, dedupe_key="event:" + key + ":question"))
    clock = ManualClock(e.sender.outbox.clock())
    e.sender.outbox.clock = e.channel._now = clock.now

    async def moving(**kwargs):
        tried.append(kwargs["outbox_id"])
        if kwargs["outbox_id"] not in waiting:
            return [9100]
        async with e.db.sessions.begin() as writer:
            (await writer.get(AgentInstanceRow, e.link.agent_ref)).name = f"Name {len(tried)}"
        raise ProductSourceRetired()

    e.sender.deliver_part = moving

    async def second():
        clock.advance(1.1)
        await e.sender.tick()
        await e.sender.drain()

    for _ in range(12):
        await second()
        if set(tried) == waiting:
            break
    assert set(tried) == waiting
    clock.advance(60)  # All of them are due again.
    reply = await e.sender.outbox.plan_product(e.link, source_id="after-the-waiting", parts=[{"kind": "text", "source_ref": {"key": "hello.privacy", "values": {}}}])
    looked = len(tried)
    await second()
    assert tried[looked:] == [reply]
    async with e.db.sessions() as reader:
        assert (await reader.get(TelegramOutboxRow, reply)).state == "sent"
    await second()
    assert tried[-1] in waiting  # Nobody else is left, so they are read again.
