"""What Telegram says of a task's time that started no work: skipped, not started, or given up."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import pytest_asyncio
from _storage_spaces_test_support import operation
from _telegram_repository_test_support import db as db
from sqlalchemy import select
from test_agent_instances import create
from test_agent_instances import instances as instances
from test_agent_work_records import work as work
from test_scheduled_telegram_notices import connected_bot
from test_synth_worker import CUTS, Killed
from test_synth_worker import company as company
from test_telegram_task_attempts import in_language, sent, timed
from test_telegram_work_source_delivery import work_delivery as work_delivery
from test_timed_piece_ends import works as works
from test_timed_piece_skips import _asks, answer, restarted, status_of
from test_work_attention_pages import work_pages as work_pages
from test_work_execution import execution as execution

from app.telegram_bots.config import TelegramBotsConfig
from app.telegram_bots.links import BotLinkRepository
from app.telegram_bots.settings import SettingsRepository
from app.telegram_bots.task_time_notices import task_time_observer
from deerflow.persistence.agent_instances.human_input import HumanInputRequestRow
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.channel_connections.sql import ChannelConnectionRepository
from deerflow.persistence.scheduled_task_details.model import ScheduledTaskPieceRow
from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow
from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow
from deerflow.persistence.telegram_bots.model import TelegramInstancePolicyRow, TelegramOutboxRow

BASE_URL = "https://app.example.test"


# ── What is put in the queue ──────────────────────────────────────────────


@pytest_asyncio.fixture
async def telegram(company):
    """The company with a bot of its synth, connected by the synth's owner."""
    from _telegram_repository_test_support import TABLES

    from deerflow.persistence.base import Base

    async with company.sf.kw["bind"].begin() as connection:
        await connection.run_sync(lambda sync: Base.metadata.create_all(sync, tables=TABLES, checkfirst=True))
    config = TelegramBotsConfig(enabled=True, public_base_url=BASE_URL)
    links = BotLinkRepository(company.sf, connection_repo=ChannelConnectionRepository(company.sf), config=config)
    store = SimpleNamespace(sessions=company.sf, links=links, settings=SettingsRepository(company.sf, config), config=config)
    store.link = await connected_bot(store, "alice", synth=company.instance.id)
    company.times.set_time_observer(task_time_observer(company.sf, config))
    return store


async def queued(store):
    async with store.sessions() as session:
        return list(await session.scalars(select(TelegramOutboxRow).where(TelegramOutboxRow.payload["task_time"].as_string().is_not(None)).order_by(TelegramOutboxRow.created_at)))


@pytest.mark.asyncio
async def test_ten_times_skipped_for_one_question_are_told_once(company, works, telegram):
    await company.give()
    await company.poll()
    await _asks(company, works)
    for _ in range(10):
        await company.come_due()
        await company.poll()
    skipped = (await company.history())[-1]
    assert (skipped[1].outcome, skipped[1].skipped) == ("question", 10)
    (row,) = await queued(telegram)
    assert (row.link_id, row.owner_user_id, row.class_, row.instance_id) == (telegram.link.id, "alice", "interrupt", company.instance.id)
    assert row.payload["task_time"] == skipped[0].id
    # Only what finds the words again is kept, none of them.
    assert row.parts[0]["source_ref"] == {"key": "task.time", "values": {"occurrence_id": skipped[0].id}}
    # The answer holds it back for another reason: that is told, once.
    await answer(works[0])
    for _ in range(3):
        await company.come_due()
        await company.poll()
    assert len(await queued(telegram)) == 2


@pytest.mark.asyncio
async def test_the_same_question_is_not_told_again_after_a_pause(company, works, telegram):
    await company.give()
    await company.poll()
    await _asks(company, works)
    for status in ("active", "suspended", "active"):
        await status_of(company, status)
        await company.come_due()
        await company.poll()
    assert [piece.outcome for _time, piece in await company.history()][1:] == ["question", "synth_paused", "question"]
    assert len(await queued(telegram)) == 1


@pytest.mark.asyncio
async def test_a_paused_synth_is_told_only_for_a_task_with_one_time(company, works, telegram):
    await status_of(company, "suspended")
    await company.give()
    await company.poll()
    assert (await company.history())[-1][1].outcome == "synth_paused" and await queued(telegram) == []
    await company.once()
    await company.poll()
    (row,) = await queued(telegram)
    assert row.payload["task_time"] == (await company.history("once"))[-1][0].id


@pytest.mark.asyncio
async def test_a_time_that_could_not_start_and_one_given_up_are_told(company, works, telegram):
    await company.give(details={"sources": [{"kind": "file", "space_id": company.instance.home_id, "path": "library/gone.txt"}]})
    await company.poll()
    (row,) = await queued(telegram)
    assert row.payload["task_time"] == (await company.history())[-1][0].id
    # The next one finds every place taken for longer than a time may wait.
    await company.give("first", instance=await create(company.service.agents, name="Reporter"))
    await company.poll()
    await company.give("late")
    await company.poll()
    await company.write(ScheduledTaskRunRow, ScheduledTaskRunRow.task_id == "late", created_at=datetime.now(UTC) - timedelta(days=1))
    await company.poll()
    ((time, piece),) = await company.history("late")
    assert piece.outcome == "waited_too_long"
    assert [row.payload["task_time"] for row in await queued(telegram)][1:] == [time.id]


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["another person's bot", "only questions", "Telegram is off", "run by hand", "stopped before a run"])
async def test_nobody_else_is_told_and_nothing_when_unwanted(company, works, telegram, case):
    await company.give()
    await company.poll()
    await _asks(company, works)
    if case == "another person's bot":
        await company.write(ScheduledTaskRow, ScheduledTaskRow.id == "weekly", user_id="bob")
    elif case == "only questions":
        await telegram.settings.update("alice", notify="questions")
    elif case == "Telegram is off":
        from deerflow.persistence.channel_runtime_configs.switches import set_switch

        await set_switch(company.sf, "telegram", False, "admin")
    if case in {"run by hand", "stopped before a run"}:
        trigger, status, outcome = ("manual", "skipped", "question") if case == "run by hand" else ("scheduled", "interrupted", "stopped")
        async with company.sf() as session:
            row = ScheduledTaskRunRow(id=operation(), task_id="weekly", thread_id="", scheduled_for=datetime.now(UTC), trigger=trigger, status=status)
            piece = ScheduledTaskPieceRow(occurrence_id=row.id, task_id="weekly", repeats=True, due_at=datetime.now(UTC), pressed_by="alice", outcome=outcome, held_on="q", skipped=1)
            await task_time_observer(company.sf, telegram.config)(session, await session.get(ScheduledTaskRow, "weekly"), row, piece)
            await session.commit()
    else:
        await company.come_due()
        await company.poll()
    assert await queued(telegram) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("schedule", ["weekly", "once"])
async def test_a_start_lost_before_the_storage_was_turned_off_is_told(company, works, telegram, schedule):
    """Nobody makes the start again then, and its assignment says nothing of it."""
    await (company.give() if schedule == "weekly" else company.once())
    with company.monkeypatch.context() as patched:
        CUTS["the attempt is written"](patched)
        with pytest.raises(Killed):
            await company.poll()
    await company.settle("failed", contained_reason="run-never-started")
    assert await queued(telegram) == []
    await restarted(company, storage_on=False)
    await company.poll(3)
    ((time, piece),) = await company.history(schedule)
    assert (time.status, time.error, piece.outcome) == ("failed", "provider_paused", "paused")
    assert [row.payload["task_time"] for row in await queued(telegram)] == [time.id]


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["succeeded", "failed"])
async def test_a_time_whose_work_had_a_run_is_left_to_that_work(company, works, telegram, status):
    await company.give()
    await company.poll()
    await company.settle(status)
    await company.poll()
    ((time, _piece),) = await company.history()
    assert time.status in {"success", "failed"} and time.run_id is not None
    assert await queued(telegram) == []


@pytest.mark.asyncio
async def test_a_time_that_waited_in_the_queue_is_told_when_the_pause_ends_it(company, works, telegram):
    await company.give("first", instance=await create(company.service.agents, name="Reporter"))
    await company.poll()
    await company.once()
    await company.poll()
    assert [time.status for time, _piece in await company.history("once")] == ["queued"]
    await status_of(company, "suspended")
    await company.settle()
    await company.poll(2)
    ((time, piece),) = await company.history("once")
    assert (time.status, piece.outcome) == ("failed", "synth_paused")
    assert [row.payload["task_time"] for row in await queued(telegram)] == [time.id]


# ── What is sent ──────────────────────────────────────────────────────────


ASKED = datetime(2026, 10, 16, 15, tzinfo=UTC)


async def tell(e, monkeypatch, *, outcome, status="skipped", detail=None, **options):
    """Put one time in the queue as the scheduler does, with the synth's question open."""
    if outcome in {"question", "answered", "changes"}:
        async with e.db.sessions.begin() as writer:
            (await writer.get(HumanInputRequestRow, e.request["id"])).created_at = ASKED
        options["piece"] = {"outcome": outcome, "held_by": e.work["id"], "held_on": e.request["id"], "skipped": 1}
    else:
        options["piece"] = {"outcome": outcome, "detail": detail}
    await timed(e, monkeypatch, time={"status": status}, **options)
    async with e.db.sessions.begin() as writer:
        for row in await writer.scalars(select(TelegramOutboxRow)):
            row.state = "sent"
        observer = task_time_observer(e.db.sessions, TelegramBotsConfig(enabled=True, public_base_url=BASE_URL))
        for _ in range(2):
            await observer(writer, await writer.get(ScheduledTaskRow, "task-1"), await writer.get(ScheduledTaskRunRow, "time-1"), await writer.get(ScheduledTaskPieceRow, "time-1"))
    async with e.db.sessions() as reader:
        (row,) = await reader.scalars(select(TelegramOutboxRow).where(TelegramOutboxRow.state == "pending"))
    return row


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("days", "day_en", "day_zh"),
    [(0, "today", "今天"), (1, "yesterday", "昨天"), (4, "Fri 16 Oct", "周五 10月16日")],
)
@pytest.mark.parametrize("locale", ["en-US", "zh-CN"])
async def test_a_skipped_time_says_since_when_the_question_waits(work_delivery, monkeypatch, locale, days, day_en, day_zh):
    e = work_delivery
    await in_language(e, locale)
    row = await tell(e, monkeypatch, outcome="question")
    e.channel._now = lambda: ASKED + timedelta(days=days)
    from app.telegram_bots.task_time_notices import render_time

    text = await render_time(e.channel._services, e.link, row.parts[0]["source_ref"], now=e.channel._now(), plain=True)
    name = e.instance.name
    if locale == "en-US":
        assert text == f'Skipped: "Sales overview"\n{name} is still waiting for your answer from {day_en}. The next time is Fri 7 Mar, 09:00.'
    else:
        assert text == f"已跳过：“Sales overview”\n{name} 仍在等待你回答{day_zh}的问题。下次执行时间为 周五 3月7日，09:00。"


@pytest.mark.asyncio
async def test_the_message_reaches_the_owners_chat_with_a_way_to_the_question(work_delivery, monkeypatch):
    e = work_delivery
    await tell(e, monkeypatch, outcome="question")
    (text,) = await sent(e)
    assert text.startswith('Skipped: "Sales overview"\n') and "The next time is Fri 7 Mar, 09:00." in text
    (call,) = [call for call in e.channel.bot.request.calls if call.endpoint == "sendMessage"]
    ((button,),) = call.parameters["reply_markup"]["inline_keyboard"]
    assert button["text"].startswith("Open ") and "{" not in button["text"]
    assert button["url"] == f"{BASE_URL}/workspace/instances?instance={e.instance.id}&work={e.work['id']}"


FAILED = [
    ("synth_paused", None, "{name} was paused at its time.", "到执行时间时，{name} 处于暂停状态。"),
    ("paused", None, "{name} was paused at its time.", "到执行时间时，{name} 处于暂停状态。"),
    ("waited_too_long", None, "The task waited too long to start. Try again later.", "任务等待启动的时间过长。请稍后重试。"),
    (
        "could_not_start",
        {"code": "source-missing", "file": "prices.txt"},
        '"prices.txt" is no longer in {name}\'s files. Edit the task and choose another file, or remove it.',
        "“prices.txt”已不在 {name} 的文件中。请编辑任务，选择其他文件或移除它。",
    ),
    ("could_not_start", {"code": "busy"}, "Too much was running at once, so {name} could not start.", "同时运行的工作太多，{name}无法启动。"),
    ("could_not_start", {"code": "not-owner"}, "{name} could not start.", "{name} 未能启动。"),
    ("error", {"code": "run-never-started"}, "The start was not completed. Nothing was changed.", "启动未完成，没有做出任何更改。"),
    ("could_not_start", None, "{name} could not start.", "{name} 未能启动。"),
]


@pytest.mark.asyncio
@pytest.mark.parametrize(("outcome", "detail", "en", "zh"), FAILED)
async def test_a_time_that_did_not_start_says_why(work_delivery, monkeypatch, outcome, detail, en, zh):
    from app.telegram_bots.task_time_notices import render_time

    e = work_delivery
    row = await tell(e, monkeypatch, outcome=outcome, status="failed", detail=detail)
    for locale, title, why, again in (("zh-CN", "未完成：“Sales overview”", zh, "将在 周五 3月7日，09:00 再试一次。"), ("en-US", 'Did not finish: "Sales overview"', en, " It will try again Fri 7 Mar, 09:00.")):
        await in_language(e, locale)
        text = await render_time(e.channel._services, e.link, row.parts[0]["source_ref"], now=datetime.now(UTC), plain=True)
        assert text == title + "\n" + why.format(name=e.instance.name) + again
    (text,) = await sent(e)
    assert text.startswith('Did not finish: "Sales overview"\n')


@pytest.mark.asyncio
@pytest.mark.parametrize("rights,said", [("lost", "Your account does not have the permission for this. Ask an administrator."), ("unread", "It will try again Fri 7 Mar, 09:00.")])
async def test_no_next_start_is_promised_to_an_owner_who_may_not_start_work(work_delivery, monkeypatch, rights, said):
    from app.telegram_bots import task_time_notices
    from app.telegram_bots.authority import AuthorityUnavailable, CeilingRefused

    e = work_delivery
    row = await tell(e, monkeypatch, outcome="could_not_start", status="failed", detail={"code": "ceiling"})

    async def require(person, *needed):
        assert person == e.link.owner_user_id and set(needed) == {"agents:write", "runs:create"}
        raise CeilingRefused if rights == "lost" else AuthorityUnavailable

    monkeypatch.setattr(task_time_notices, "require", require)
    text = await task_time_notices.render_time(e.channel._services, e.link, row.parts[0]["source_ref"], now=datetime.now(UTC), plain=True)
    assert text == f'Did not finish: "Sales overview"\n{e.instance.name} could not start. {said}'


@pytest.mark.asyncio
async def test_a_task_with_one_time_promises_none(work_delivery, monkeypatch):
    e = work_delivery
    await tell(e, monkeypatch, outcome="synth_paused", status="failed", schedule_type="once", next_run_at=None)
    (text,) = await sent(e)
    assert text == f'Did not finish: "Sales overview"\n{e.instance.name} was paused at its time.'


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["handed over", "answered", "withdrawn", "no longer wanted"])
async def test_what_changed_since_it_was_queued_is_not_sent(work_delivery, monkeypatch, change):
    e = work_delivery
    row = await tell(e, monkeypatch, outcome="question")
    async with e.db.sessions.begin() as writer:
        if change == "handed over":
            (await writer.get(ScheduledTaskRow, "task-1")).user_id = "somebody-else"
        elif change == "withdrawn":
            (await writer.get(ScheduledTaskRow, "task-1")).status = "cancelled"
        elif change == "answered":
            question = await writer.get(HumanInputRequestRow, e.request["id"])
            question.state, question.closed_reason = "closed", "resolved"
    if change == "no longer wanted":
        await e.db.settings.update(e.link.owner_user_id, notify="questions")
    assert await sent(e) == []
    async with e.db.sessions() as reader:
        assert (await reader.get(TelegramOutboxRow, row.id)).state == "skipped"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("outcome", "change", "goes_out"),
    [("question", "handed over", False), ("could_not_start", "paused", False), ("synth_paused", "paused", True)],
)
async def test_a_change_in_the_last_moment_is_seen_before_it_is_sent(work_delivery, monkeypatch, outcome, change, goes_out):
    """The last look before Telegram's client asks the database once more."""
    from app.telegram_bots import notification_authority, task_time_notices

    e = work_delivery
    await tell(e, monkeypatch, outcome=outcome, status="skipped" if outcome == "question" else "failed")
    whole, looks = task_time_notices.eligibility, []

    async def then_hand_over(*args):
        verdict = await whole(*args)
        looks.append(verdict)
        return verdict

    monkeypatch.setattr(task_time_notices, "eligibility", then_hand_over)
    authorize = notification_authority.authorize_notification

    async def last(*args, **kwargs):
        async with e.db.sessions.begin() as writer:
            if change == "handed over":
                (await writer.get(ScheduledTaskRow, "task-1")).user_id = "somebody-else"
            else:
                (await writer.get(AgentInstanceRow, e.instance.id)).status = "suspended"
        return await authorize(*args, **kwargs)

    monkeypatch.setattr(notification_authority, "authorize_notification", last)
    message_calls = lambda: [call for call in e.channel.bot.request.calls if call.endpoint == "sendMessage"]  # noqa: E731
    if goes_out:
        from test_telegram_bot_adapter import message

        message(e.channel.bot.request, identity=901)
    assert await e.sender.tick() == 1
    await e.sender.drain()
    assert looks and len(message_calls()) == goes_out


@pytest.mark.asyncio
@pytest.mark.parametrize(("outcome", "status", "shown"), [("question", "skipped", "There is news about an assignment."), ("could_not_start", "failed", "An assignment did not start.")])
async def test_a_synth_whose_messages_say_nothing_says_nothing_here_either(work_delivery, monkeypatch, outcome, status, shown):
    e = work_delivery
    async with e.db.sessions.begin() as writer:
        writer.add(TelegramInstancePolicyRow(instance_id=e.instance.id, policy="protected", updated_by=e.link.owner_user_id, updated_at=datetime.now(UTC)))
    await tell(e, monkeypatch, outcome=outcome, status=status)
    (text,) = await sent(e)
    assert text == shown
    (call,) = [call for call in e.channel.bot.request.calls if call.endpoint == "sendMessage"]
    assert call.parameters["protect_content"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["synth_paused", "could_not_start"])
async def test_while_the_synth_is_paused_only_the_pause_itself_is_told(work_delivery, monkeypatch, outcome):
    e = work_delivery
    row = await tell(e, monkeypatch, outcome=outcome, status="failed", schedule_type="once", next_run_at=None)
    async with e.db.sessions.begin() as writer:
        (await writer.get(AgentInstanceRow, e.instance.id)).status = "suspended"
    told = outcome == "synth_paused"
    assert len(await sent(e)) == told
    async with e.db.sessions() as reader:
        assert (await reader.get(TelegramOutboxRow, row.id)).state == ("sent" if told else "pending")
