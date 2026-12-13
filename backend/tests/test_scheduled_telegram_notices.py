"""Scheduled failure notices enter the ordinary bot's durable outbox once."""

import asyncio
import secrets
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from _scheduled_rows import create_task
from _telegram_bot_test_support import ManualClock, RecordingRequest
from _telegram_repository_test_support import add_link, bind_link, code_of, welcome
from sqlalchemy import select
from test_scheduled_task_notices import finish
from test_scheduled_task_notices import repositories as notice_repositories

from app.scheduler.service import ScheduledTaskService
from app.telegram_bots.adapter import TelegramBotChannel
from app.telegram_bots.config import TelegramBotsConfig
from app.telegram_bots.links import BotLinkRepository
from app.telegram_bots.producer import DeliveryEligibility, Outbox, OutboxSender
from app.telegram_bots.render import render
from app.telegram_bots.scheduled_notices import scheduled_notice_observer
from app.telegram_bots.settings import SettingsRepository
from deerflow.persistence.channel_connections.sql import ChannelConnectionRepository
from deerflow.persistence.telegram_bots.model import TelegramBotLinkRow, TelegramOutboxRow
from deerflow.persistence.user.model import UserRow

pytestmark = pytest.mark.asyncio
repositories = notice_repositories


def install(repositories, *, public_base_url=None):
    factory, tasks, runs = repositories
    config = TelegramBotsConfig(enabled=True, public_base_url=public_base_url)
    links = BotLinkRepository(factory, connection_repo=ChannelConnectionRepository(factory), config=config)
    settings = SettingsRepository(factory, config)
    ScheduledTaskService(
        task_repo=tasks,
        task_run_repo=runs,
        launch_run=None,
        poll_interval_seconds=10,
        lease_seconds=30,
        max_concurrent_runs=2,
        web_notice_observer=scheduled_notice_observer(factory, config),
    )
    return SimpleNamespace(sessions=factory, links=links, settings=settings, config=config)


async def connected_bot(store, owner="user-1", *, bot=9_000_000_001, account=7_000_000_001, notify="all", synth=None):
    await store.settings.ensure(owner, timezone="UTC", locale="en-US")
    await store.settings.update(owner, notify=notify)
    link = await store.links.add(
        owner_user_id=owner,
        agent_kind="lead_agent" if synth is None else "instance",
        agent_ref=synth or "lead_agent",
        bot_id=bot,
        bot_username=f"fixture_{bot}_bot",
        encrypted_token="test",
        actor_id=owner,
    )
    code = code_of(await store.links.mint_code(link))
    return await store.links.bind(
        await store.links.get(link.id),
        telegram_user_id=account,
        chat_id=account,
        first_name="Fixture",
        username=None,
        code=code,
        start_identity={"update_id": bot, "message_id": bot, "chat_id": account},
        hello_parts=welcome("hello.chat" if synth is None else "hello.synth"),
    )


async def notices(store):
    async with store.sessions() as session:
        return list(await session.scalars(select(TelegramOutboxRow).where(TelegramOutboxRow.class_ == "info").order_by(TelegramOutboxRow.created_at)))


async def test_first_failure_after_acknowledgment_or_success(repositories):
    _, tasks, runs = repositories
    store = install(repositories)
    bot = await connected_bot(store)
    other = await connected_bot(store, "user-2", bot=9_000_000_002, account=7_000_000_002)
    await create_task(tasks)

    for offset in range(1, 4):
        await finish(tasks, runs, f"failure-{offset}", offset=offset, status="failed", error="Execution detail")
    (initial,) = await notices(store)
    assert (initial.owner_user_id, initial.link_id) == ("user-1", bot.id)
    assert initial.link_id != other.id
    ref = initial.parts[0]["source_ref"]
    assert "task-1" in render(ref["key"], "en", **ref["values"])
    assert "failed" in render(ref["key"], "en", **ref["values"])
    assert "Scheduled tasks" in render(ref["key"], "en", **ref["values"])
    assert "定时任务" in render(ref["key"], "zh-CN", **ref["values"])
    assert "Execution detail" not in str(ref)

    (web,) = await tasks.list_web_notices("user-1")
    assert web["failures"] == 3
    assert await tasks.acknowledge_web_notice("user-1", "task-1", web["id"])
    await finish(tasks, runs, "after-reading", offset=4, status="failed")
    await finish(tasks, runs, "successful", offset=5, status="success")
    (web,) = await tasks.list_web_notices("user-1")
    assert web["failures"] == 1
    await finish(tasks, runs, "after-success", offset=6, status="failed")
    assert len(await notices(store)) == 3
    (web,) = await tasks.list_web_notices("user-1")
    assert web["failures"] == 2


@pytest.mark.parametrize("recipient", ["no-bot", "custom", "synth", "none", "questions"])
async def test_failure_has_no_outgoing_message_without_an_eligible_ordinary_bot(repositories, recipient):
    _, tasks, runs = repositories
    store = install(repositories)
    if recipient == "custom":
        await bind_link(store, await add_link(store, owner="user-1"))
    elif recipient == "synth":
        await connected_bot(store, synth="fixture-synth")
    elif recipient != "no-bot":
        await connected_bot(store, notify=recipient)
    await create_task(tasks)
    await finish(tasks, runs, "failed", offset=1, status="failed")
    assert await notices(store) == []
    assert len(await tasks.list_web_notices("user-1")) == 1


async def test_stop_trial_and_unmet_goal_quiet_and_rowless_pause_notified(repositories):
    _, tasks, runs = repositories
    store = install(repositories)
    await connected_bot(store)
    await create_task(tasks)
    await finish(tasks, runs, "stop", offset=1, status="interrupted", error="run was interrupted before completion")
    await finish(tasks, runs, "trial", offset=2, status="failed", trigger="manual")
    await finish(tasks, runs, "unmet", offset=3, status="unmet")
    assert await notices(store) == []
    when = datetime.now(UTC) + timedelta(hours=1)

    async def fail_without_an_occurrence():
        return await tasks.update_after_launch(
            "task-1",
            status="enabled",
            next_run_at=when + timedelta(hours=1),
            last_run_at=when,
            last_run_id=None,
            last_thread_id=None,
            last_error="The conversation could not be opened.",
            increment_run_count=False,
            unrecorded_scheduled_failure=True,
        )

    assert await fail_without_an_occurrence()
    (failure,) = await notices(store)
    assert failure.parts[0]["source_ref"]["key"] == "scheduled.failed"
    (web,) = await tasks.list_web_notices("user-1")
    assert await tasks.acknowledge_web_notice("user-1", "task-1", web["id"])
    assert await fail_without_an_occurrence()
    assert [row.id for row in await notices(store)] == [failure.id]
    (web,) = await tasks.list_web_notices("user-1")
    assert await tasks.acknowledge_web_notice("user-1", "task-1", web["id"])

    assert await tasks.update_after_launch(
        "task-1",
        status="paused",
        next_run_at=None,
        last_run_at=when + timedelta(hours=1),
        last_run_id=None,
        last_thread_id=None,
        last_error="schedule can no longer be computed: invalid timezone",
        increment_run_count=False,
        unrecorded_scheduled_failure=True,
    )
    _, notice = await notices(store)
    ref = notice.parts[0]["source_ref"]
    assert "paused" in render(ref["key"], "en", **ref["values"])
    assert "暂停" in render(ref["key"], "zh-CN", **ref["values"])


async def test_quiet_notice_reaches_the_ordinary_telegram_chat_through_the_sender(repositories):
    _, tasks, runs = repositories
    store = install(repositories, public_base_url="https://workspace.example.test")
    link = await connected_bot(store)
    async with store.sessions.begin() as session:
        session.add(UserRow(id=link.owner_user_id, email="recipient@example.test"))
        (await session.get(TelegramBotLinkRow, link.id)).last_update_at = datetime.now(UTC) - timedelta(hours=2)
        for row in await session.scalars(select(TelegramOutboxRow)):
            row.state = "sent"
    await create_task(tasks)
    await finish(tasks, runs, "failed", offset=1, status="failed")
    (notice,) = await notices(store)
    # Put dispatch in quiet hours without holding the info row past its expiry.
    instant = notice.created_at.replace(tzinfo=UTC)
    start = (instant.hour * 60 + instant.minute - 1) % 1440
    end = (start + 60) % 1440
    await store.settings.update(link.owner_user_id, quiet_start_minute=start, quiet_end_minute=end, quiet_enabled=True)
    clock = ManualClock(instant + timedelta(minutes=1))
    request, updates = RecordingRequest(), RecordingRequest()
    channels = {}

    async def allow(current, item, part):
        return DeliveryEligibility.allow()

    async def prepare_owner(owner):
        assert owner == link.owner_user_id

        def check(user, disabled):
            assert user.id == owner and disabled == [None]

        return SimpleNamespace(check_snapshot=check)

    outbox = Outbox(store.sessions, config=store.config, clock=clock.now)
    services = SimpleNamespace(
        send_allowed=lambda: True,
        config=store.config,
        links=store.links,
        settings=store.settings,
        outbox=outbox,
        authority=SimpleNamespace(prepare_live_owner=prepare_owner),
        tls_context=object(),
        product_name="HartMesh",
        request_factory=lambda **options: request if options["connection_pool_size"] == 8 else updates,
        eligibility=allow,
        channel=channels.get,
    )
    token = f"{link.bot_id}:{secrets.token_urlsafe(30)}"
    channel = await asyncio.to_thread(TelegramBotChannel, link=link, token=token, supervisor=services, monotonic=clock.monotonic, sleep=clock.sleep, now=clock.now)
    channels[link.id] = channel
    request.enqueue_get_me(bot_id=link.bot_id)
    await channel.start()

    async def deliver(*, link_id, **claim):
        assert link_id == link.id
        return await channel.send_part(**claim)

    sender = OutboxSender(outbox, run_id="scheduled-notice", deliver_part=deliver, eligibility=allow, proactive=True)
    request.enqueue("sendMessage", result={"message_id": 701, "date": int(clock.now().timestamp()), "chat": {"id": link.chat_id, "type": "private"}, "text": "Task failed"})
    try:
        assert await sender.tick() == 1
        await sender.drain()
        (delivery,) = await notices(store)
        assert delivery.state == "sent"
        assert delivery.payload["notification_reserved_at"]
        (call,) = [call for call in request.calls if call.endpoint == "sendMessage"]
        assert call.parameters["chat_id"] == link.chat_id
        assert call.parameters["disable_notification"] is True
        assert "task-1" in call.parameters["text"]
        assert "https://workspace.example.test/workspace/scheduled-tasks" in str(call.parameters["reply_markup"])
    finally:
        await channel.stop()
