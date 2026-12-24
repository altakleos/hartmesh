"""What Telegram says of work that a task's time started: its task, why it ended and when it is done again."""

from datetime import UTC, datetime, timedelta

import pytest
from _telegram_repository_test_support import db as db
from sqlalchemy import select
from test_telegram_attempt_notices import ended
from test_telegram_bot_adapter import message
from test_telegram_work_news_delivery import prepare
from test_telegram_work_source_delivery import work_delivery as work_delivery
from test_work_attention_pages import work_pages as work_pages

from app.telegram_bots.attempt_text import attempt_html
from app.telegram_bots.result_notices import present_result
from deerflow.agent_instances import timed_tasks
from deerflow.agent_instances.work_files import derived
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow
from deerflow.persistence.scheduled_task_details.model import ScheduledTaskDetailsRow, ScheduledTaskPieceRow
from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow
from deerflow.persistence.scheduled_tasks.model import SYNTH_CONTEXT_MODE, ScheduledTaskRow
from deerflow.persistence.telegram_bots.model import TelegramOutboxRow, TelegramPersonSettingsRow

NEXT = datetime(2031, 3, 7, 14, tzinfo=UTC)


async def timed(e, monkeypatch, *, work_id=None, next_run_at=NEXT, title="Sales overview", occurrence="time-1", time=None, details=None, piece=None, **task):
    """A task of the synth whose time made this assignment, or none."""
    monkeypatch.setattr(timed_tasks, "SYNTH_TASKS_READY", True)
    async with e.db.engine.begin() as connection:
        for model in (ScheduledTaskRow, ScheduledTaskRunRow, ScheduledTaskDetailsRow, ScheduledTaskPieceRow):
            await connection.run_sync(lambda sync, table=model.__table__: table.create(sync, checkfirst=True))
    now = datetime.now(UTC)
    owner = e.link.owner_user_id
    given = dict(schedule_type="cron", schedule_spec={"cron": "0 9 * * 5"}, timezone="UTC", status="enabled") | task
    async with e.db.sessions.begin() as writer:
        writer.add(ScheduledTaskRow(id="task-1", user_id=owner, title=title, prompt="Write the overview", context_mode=SYNTH_CONTEXT_MODE, next_run_at=next_run_at, **given))
        await writer.flush()
        writer.add(ScheduledTaskDetailsRow(task_id="task-1", instance_id=e.instance.id, own_name=True, given_by=owner, given_at=now, results_from=now, **details or {}))
        writer.add(ScheduledTaskRunRow(id=occurrence, task_id="task-1", thread_id="", scheduled_for=now, trigger="scheduled", **{"status": "failed"} | (time or {})))
        await writer.flush()
        writer.add(ScheduledTaskPieceRow(occurrence_id=occurrence, task_id="task-1", work_id=work_id, repeats=given["schedule_type"] != "once", due_at=now, **piece or {}))


async def in_language(e, locale):
    async with e.db.sessions.begin() as writer:
        (await writer.get(TelegramPersonSettingsRow, e.link.owner_user_id)).locale = locale


async def sent(e, *, identity=2901, times=1):
    """The texts that reach Telegram's own client."""
    for number in range(times):
        message(e.channel.bot.request, identity=identity + number)
    await e.sender.tick()
    await e.sender.drain()
    assert not e.dispatch_errors, e.dispatch_errors
    return [call.parameters["text"] for call in e.channel.bot.request.calls if call.endpoint == "sendMessage"]


@pytest.mark.asyncio
@pytest.mark.parametrize("locale", ["en-US", "zh-CN"])
async def test_an_error_names_the_task_and_its_next_time(work_delivery, monkeypatch, locale):
    e = work_delivery
    item = await ended(e, "attempt.failed", reason="unrecognized")
    await timed(e, monkeypatch, work_id=item.work_id)
    await in_language(e, locale)
    await prepare(e, item=item)
    (text,) = await sent(e)
    first, second = text.splitlines()[:2]
    name = e.instance.name
    if locale == "en-US":
        assert first == 'Did not finish: "Sales overview"'
        assert second == f"{name} stopped because of an error. What {name} had done is kept in its files. It will try again Fri 7 Mar, 09:00."
    else:
        assert first == "未完成：“Sales overview”"
        assert second == f"{name} 因出错而停止。已完成的内容保留在它的文件中。将在 周五 3月7日，09:00 再试一次。"


@pytest.mark.asyncio
async def test_an_assignment_without_a_time_reads_as_before(work_delivery, monkeypatch):
    e = work_delivery
    item = await ended(e, "attempt.failed", reason="unrecognized")
    await timed(e, monkeypatch, work_id=None)
    await prepare(e, item=item)
    (text,) = await sent(e)
    assert text.startswith("Failed: ") and "Sales overview" not in text


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["paused task", "withdrawn", "only time"])
async def test_nothing_is_promised_when_no_time_follows(work_delivery, monkeypatch, case):
    from app.telegram_bots.work_news_sources import WorkNewsReader

    e = work_delivery
    item = await ended(e, "attempt.failed", reason="unrecognized")
    changes = {"paused task": {"status": "paused"}, "withdrawn": {"status": "cancelled"}, "only time": {"schedule_type": "once", "status": "completed", "next_run_at": None}}[case]
    await timed(e, monkeypatch, work_id=item.work_id, **changes)
    reader = WorkNewsReader(work=e.human.work, authority=e.live.authority, links=e.db.links, clock=lambda: e.sender.outbox.clock())
    source = await reader.read(e.link, item)
    assert source.values["time"]["task"] == "Sales overview" and source.values["time"]["next"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize("may", [True, False])
async def test_no_next_start_is_promised_to_an_owner_who_may_not_start_work(work_delivery, monkeypatch, may):
    from app.gateway import authz
    from app.telegram_bots.attempt_text import attempt_html
    from app.telegram_bots.work_news_sources import WorkNewsReader

    e = work_delivery
    item = await ended(e, "attempt.failed", reason="unrecognized")
    await timed(e, monkeypatch, work_id=item.work_id)
    if not may:
        resolve = authz.resolve_route_permissions

        async def without(*args, **kwargs):
            return set(await resolve(*args, **kwargs)) - {"runs:create"}

        monkeypatch.setattr(authz, "resolve_route_permissions", without)
    reader = WorkNewsReader(work=e.human.work, authority=e.live.authority, links=e.db.links, clock=lambda: e.sender.outbox.clock())
    source = await reader.read(e.link, item)
    text = attempt_html(source.key, source.values, "en-US")
    assert text.endswith("It will try again Fri 7 Mar, 09:00." if may else "is kept in its files. Your account does not have the permission for this. Ask an administrator.")


@pytest.mark.asyncio
async def test_a_next_time_that_moved_before_sending_is_the_one_told(work_delivery, monkeypatch):
    e = work_delivery
    item = await ended(e, "attempt.failed", reason="unrecognized")
    await timed(e, monkeypatch, work_id=item.work_id)
    await prepare(e, item=item)
    async with e.db.sessions.begin() as writer:
        (await writer.get(ScheduledTaskRow, "task-1")).next_run_at = NEXT + timedelta(days=7)
    # The message is written again first, and goes out with the next look.
    await e.sender.tick()
    await e.sender.drain()
    e.dispatch_errors.clear()
    e.sender.outbox.clock = lambda: datetime.now(UTC) + timedelta(seconds=30)
    (text,) = await sent(e)
    # New York's clocks went forward in between.
    assert "It will try again Fri 14 Mar, 10:00." in text


@pytest.mark.asyncio
async def test_the_time_limit_is_told_although_its_run_was_only_stopped(work_delivery, monkeypatch):
    e = work_delivery
    item = await ended(e, "attempt.failed")
    async with e.db.sessions.begin() as writer:
        attempt = await writer.scalar(select(AgentWorkAttemptRow).where(AgentWorkAttemptRow.work_id == item.work_id))
        attempt.contained_reason, activation = "time-limit", attempt.activation_id
        from deerflow.persistence.run.model import RunRow

        (await writer.get(RunRow, attempt.run_id)).status = "interrupted"
    await timed(e, monkeypatch, work_id=item.work_id, piece={"activation_id": activation, "limit_at": datetime.now(UTC), "limit_seconds": 10800})
    await prepare(e, item=item)
    (text,) = await sent(e)
    name = e.instance.name
    assert text.splitlines()[1] == f"It took too long. {name} was still working after 3 hours, the longest a scheduled task may take. Give it less to do, or split it into two tasks. It will try again Fri 7 Mar, 09:00."


@pytest.mark.asyncio
@pytest.mark.parametrize("own", [True, False])
async def test_only_a_lost_start_that_is_made_again_is_kept_quiet(work_delivery, monkeypatch, own):
    e = work_delivery
    item = await ended(e, "interrupted", contained_reason="run-orphaned")
    async with e.db.sessions.begin() as writer:
        # As a start that was lost before its run: the same event, told again.
        attempt = await writer.scalar(select(AgentWorkAttemptRow).where(AgentWorkAttemptRow.work_id == item.work_id))
        attempt.run_id, attempt.contained_reason = None, "run-never-started"
        activation = attempt.activation_id
        if own:
            attempt.activation_id = derived("task-start", "time-1", "0")
        identity = attempt.id
    await timed(e, monkeypatch, work_id=item.work_id, piece={"activation_id": activation, "starts": 1})
    from deerflow.agent_instances.timed_pieces import starts_again

    async with e.db.sessions() as reader:
        assert await starts_again(reader, await reader.get(AgentWorkAttemptRow, identity)) is own


VALUES = {"objective": "Write the overview", "name": "Maya"}


def of_a_time(reason=None, *, limit=None, next="Fri 7 Mar, 09:00"):
    return {"task": "Sales overview", "reason": reason, "limit": limit, "next": next}


@pytest.mark.parametrize(
    ("key", "values", "en", "zh"),
    [
        ("interrupted", {"reason": "lifecycle", "time": of_a_time("paused")}, "Maya was paused while it was working. It will try again Fri 7 Mar, 09:00.", "Maya 在工作时被暂停。将在 Fri 7 Mar, 09:00 再试一次。"),
        ("attempt.failed", {"time": of_a_time("limit", limit=5400, next=None)}, "Maya was still working after 90 minutes, the longest", "Maya 工作了 90 分钟 仍未完成"),
        ("attempt.failed", {"time": of_a_time("limit", limit=3600, next=None)}, "Maya was still working after 1 hour, the longest", "Maya 工作了 1 小时 仍未完成"),
        ("attempt.failed", {"reason": "busy", "time": of_a_time()}, "Too much was running at once, so Maya could not start. It will", "同时运行的工作太多，Maya无法启动。将在"),
        ("interrupted", {"reason": "container-absent", "time": of_a_time()}, "Work so far is kept.\nIt will try again", "已完成的工作已保留。\n将在"),
        ("attempt.no_result", {"time": of_a_time()}, "Maya stopped without reporting a result", "Maya停止了，但未提交结果"),
        ("attempt.stopped_restart", {"time": of_a_time(next=None)}, "The service was restarted or maintained.", "服务已重启或进行了维护。"),
    ],
)
def test_every_end_of_a_time_says_why(key, values, en, zh):
    for locale, title, part in (("en", 'Did not finish: "Sales overview"\n', en), ("zh-CN", "未完成：“Sales overview”\n", zh)):
        text = attempt_html(key, {**VALUES, **values}, locale)
        assert text.startswith(title) and part in text
        assert "Write the overview" not in text
        assert ("again" in text or "再试" in text) is (values["time"]["next"] is not None)


@pytest.mark.parametrize("locale", ["en", "zh-CN"])
@pytest.mark.parametrize(
    ("key", "values"),
    [
        ("interrupted", {"reason": "run-orphaned"}),
        ("interrupted", {"reason": "start-failed"}),
        ("attempt.stopped_restart", {}),
        ("attempt.failed", {"reason": "busy"}),
        ("attempt.failed", {"step_limit": True, "resume_offered": True, "reader_is_manager": True}),
        ("attempt.failed", {"step_limit": True, "resume_offered": True}),
        ("attempt.failed", {"step_limit": True}),
        ("attempt.no_result", {}),
        ("attempt.no_result", {"excerpt": "First line\nSecond line", "progress": "Half done"}),
    ],
)
def test_an_assignment_of_several_lines_leaves_nothing_of_itself_behind(locale, key, values):
    values = {"name": "Maya", **values, "time": of_a_time(next=None)}
    short, long = (attempt_html(key, {**values, "objective": objective}, locale) for objective in ("Overview", "Sales overview\nSend reminders.\nCall Casey"))
    assert long == short and "reminders" not in long


@pytest.mark.asyncio
async def test_a_task_of_several_lines_is_told_without_its_text(work_delivery, monkeypatch):
    from deerflow.persistence.agent_instances.work import AgentWorkRow

    e = work_delivery
    item = await ended(e, "interrupted")
    async with e.db.sessions.begin() as writer:
        (await writer.get(AgentWorkRow, item.work_id)).objective = "Sales overview\nSend reminders."
    await timed(e, monkeypatch, work_id=item.work_id)
    await prepare(e, item=item)
    (text,) = await sent(e)
    assert text.splitlines()[:2] == ['Did not finish: "Sales overview"', f"The service restarted while {e.instance.name} was working."]


@pytest.mark.asyncio
@pytest.mark.parametrize("changed", [True, False])
async def test_a_changed_brief_is_not_told_as_a_pause(work_delivery, monkeypatch, changed):
    from deerflow.persistence.agent_instances.model import AgentDefinitionRevisionRow

    e = work_delivery
    item = await ended(e, "attempt.failed")
    async with e.db.sessions.begin() as writer:
        attempt = await writer.scalar(select(AgentWorkAttemptRow).where(AgentWorkAttemptRow.work_id == item.work_id))
        if changed:
            now = await writer.get(AgentDefinitionRevisionRow, attempt.definition_revision)
            writer.add(AgentDefinitionRevisionRow(revision="0" * 64, owner_id=now.owner_id, config=now.config, soul="An earlier brief"))
            await writer.flush()
            attempt.definition_revision = "0" * 64
        activation = attempt.activation_id
    await timed(e, monkeypatch, work_id=item.work_id, next_run_at=None, piece={"activation_id": activation, "outcome": "paused"})
    await prepare(e, item=item)
    (text,) = await sent(e)
    name = e.instance.name
    assert text.splitlines()[1] == (f"{name}'s owner paused {name} or changed its instructions, which stopped this work." if changed else f"{name} was paused while it was working.")


@pytest.mark.asyncio
@pytest.mark.parametrize("whose", ["the time's own", "a person's", "a later date's"])
async def test_a_lost_start_that_is_made_again_puts_nothing_into_the_queue(work_delivery, monkeypatch, whose):
    from test_telegram_work_event_intents import activate, setup

    from deerflow.persistence.agent_instances.work import AgentWorkEventRow

    e = work_delivery
    _peer, worker = await setup(e)
    work, _execution, scope, _run = await activate(e)
    start = derived("task-start", "time-1", "0")
    async with e.db.sessions.begin() as writer:
        attempt = await writer.get(AgentWorkAttemptRow, scope.attempt_id)
        event = await writer.scalar(select(AgentWorkEventRow).where(AgentWorkEventRow.operation_id == attempt.activation_id))
        attempt.run_id = None
        if whose != "a person's":
            # A later date resumes this work under its own time, and nobody makes that start again.
            attempt.activation_id = event.operation_id = start if whose == "the time's own" else derived("task-start", "time-2", "0")
    await timed(e, monkeypatch, work_id=work["id"], time={"status": "launching"}, piece={"activation_id": start, "starts": 1})
    settled = await scope.service.settle_contained(instance_id=e.instance.id, host_id="fixture-host", reason="run-never-started", attachment_id=None, unstarted_after=0, live_run_ids=frozenset())
    assert settled == [scope.attempt_id]
    await worker.tick()
    async with e.db.sessions() as reader:
        told = [row.payload["work_event_intent"]["key"] for row in await reader.scalars(select(TelegramOutboxRow).where(TelegramOutboxRow.work_id == work["id"]))]
    # The event was read: the message about the running work ends with it.
    assert "status.ended" in told and ("interrupted" in told) is (whose != "the time's own")


@pytest.mark.parametrize("locale", ["en", "zh-CN"])
def test_a_result_of_a_time_is_named_after_its_task(locale):
    outcome = {"id": "a" * 32, "statement": "All is well", "attempt_id": "b" * 32, "assignment_revision": 1, "evidence_revision": 1, "sources": []}
    work = {"id": "w", "objective": "Write the overview", "outcome": outcome, "outcome_id": outcome["id"], "assignment_revision": 1, "suggestion": None}
    view = present_result({**work, "task": "Sales overview"}, key="result.done", name="Maya", person=None, protected=False, locale=locale, capacity=10, max_bytes=10)
    text = view.parts[-1]["visible_text"]
    assert text == ('Done: "Sales overview"\nMaya reports: All is well' if locale == "en" else "已完成：“Sales overview”\nMaya 报告：All is well")


@pytest.mark.asyncio
async def test_a_finished_time_reaches_telegram_under_its_tasks_name(work_delivery, monkeypatch):
    from uuid import uuid4

    from test_telegram_work_event_intents import activate, setup

    from app.telegram_bots.producer import _item
    from app.telegram_bots.result_notice_sources import ResultNoticeReader
    from deerflow.agent_instances.work_execution_contract import ReportWork
    from deerflow.persistence.agent_instances.work import AgentWorkRow

    e = work_delivery
    _peer, worker = await setup(e)
    work, execution, scope, run = await activate(e)
    async with e.db.sessions.begin() as writer:
        (await writer.get(AgentWorkRow, work["id"])).review_required = False
    await timed(e, monkeypatch, work_id=work["id"], time={"status": "running"})
    current = (await scope.context(execution))["work"]
    await scope.report(execution, ReportWork(operation_id=uuid4().hex, expected_revision=current["revision"], action="outcome", statement="All is well"))
    run.status = "success"
    await scope.finish(execution, run, settled=True)
    await worker.tick()
    async with e.db.sessions() as reader:
        row = await reader.scalar(select(TelegramOutboxRow).where(TelegramOutboxRow.work_id == work["id"], TelegramOutboxRow.class_ == "result"))
        item = _item(row)
    source = await ResultNoticeReader(work=e.human.work, authority=e.live.authority, links=e.db.links).read(e.link, item)
    assert (source.key, source.work["task"], source.work["objective"]) == ("result.done", "Sales overview", "Report findings")
