"""One check asks the database twice, whatever it checks, and the second time is the answer of now."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from _telegram_repository_test_support import db as db
from sqlalchemy import event, select
from test_work_attention_pages import work_pages as work_pages

from app.telegram_bots.attention import AttentionReader
from app.telegram_bots.attention_authority import current_attention, prepare_attention
from app.telegram_bots.authority import AccessOff, AuthorityUnavailable
from app.telegram_bots.route_permissions import PreparedRoutes
from app.telegram_bots.task_relations import TaskUnread
from deerflow.agent_instances import task_access
from deerflow.agent_instances.contract import AgentDenied
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.agent_instances.work import AgentWorkRow
from deerflow.persistence.scheduled_task_details.model import ScheduledTaskDetailsRow, ScheduledTaskPieceRow
from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow
from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow
from deerflow.persistence.telegram_bots.model import TelegramBotLinkRow
from deerflow.persistence.user.access import LOCAL_ACCOUNT_ISSUER, DisabledIdentityRow
from deerflow.persistence.user.model import UserRow

pytestmark = pytest.mark.asyncio
NOW = datetime(2025, 1, 1, tzinfo=UTC)


class ReadsTheTask:
    """A source that reads one task, as those of the messages do."""

    def __init__(self, work_id):
        self.work_id, self.seen = work_id, []

    def extend(self, query):
        return query.add_columns(AgentWorkRow).join(AgentWorkRow, (AgentWorkRow.id == self.work_id) & (AgentWorkRow.instance_id == TelegramBotLinkRow.agent_ref))

    def check(self, rows):
        self.seen.append(rows[0][2])


async def another(e):
    """Somebody else who uses the synth."""
    async with e.db.sessions.begin() as writer:
        row = UserRow(id=str(uuid4()), email="casey@example.com", password_hash="x", system_role="user")
        writer.add(row)
        (await writer.get(AgentInstanceRow, e.instance.id)).sharing = "shared"
        await writer.flush()
        await e.db.hold(writer, e.instance.id, row.id, "shared")
    return row.id


async def turn_off(writer, person):
    writer.add(DisabledIdentityRow(issuer=LOCAL_ACCOUNT_ISSUER, subject=person, disabled_at=NOW))


async def at_a_set_time(writer, e):
    task_id, time_id = uuid4().hex, uuid4().hex
    writer.add(ScheduledTaskRow(id=task_id, user_id=e.actor.subject_id, thread_id=None, context_mode="agent_work", title="Report", prompt="Write", schedule_type="cron", schedule_spec={}, timezone="UTC", status="enabled"))
    await writer.flush()
    writer.add(ScheduledTaskDetailsRow(task_id=task_id, instance_id=e.instance.id, own_name=False, sources=[], given_at=NOW, results_from=NOW, open_to_everyone=False))
    writer.add(ScheduledTaskRunRow(id=time_id, task_id=task_id, thread_id="", scheduled_for=NOW, trigger="schedule", status="success"))
    await writer.flush()
    writer.add(ScheduledTaskPieceRow(occurrence_id=time_id, task_id=task_id, work_id=e.work["id"], repeats=True, due_at=NOW, starts=0, skipped=0))


# What the reader is to the synth, whose the task is, whether it is open, what became of whoever gave it, and what the check says.
RELATIONS = [
    ("owner", "mine", False, None, "in-hand/owner"),
    ("owner", "theirs", False, None, TaskUnread),
    ("owner", "theirs", True, None, "reads/owner"),
    ("owner", "theirs", False, "off", "in-hand/owner"),
    ("owner", "theirs", True, "deleted", "in-hand/owner"),
    ("owner", "theirs", False, "left", TaskUnread),
    ("owner", "theirs", True, "left", "reads/owner"),
    ("owner", "theirs", False, "a set time", "in-hand/owner"),
    ("owner", "theirs", None, "private", "in-hand/owner"),
    ("owner", "mine", False, "reader off", AccessOff),
    ("shared", "mine", False, None, "in-hand/shared"),
    ("shared", "theirs", False, None, TaskUnread),
    ("shared", "theirs", True, None, "reads/shared"),
    ("shared", "theirs", False, "a set time", TaskUnread),
    (None, "mine", True, None, AgentDenied),
    ("administrator", "theirs", True, None, AgentDenied),
]


async def relate(e, held, whose, opened, became):
    """Bring about one of ``RELATIONS``."""
    other = await another(e)
    async with e.db.sessions.begin() as writer:
        if held != "owner":
            await e.db.hold(writer, e.instance.id, e.actor.subject_id, held if held == "shared" else None, next_owner=other)
        if held == "administrator":
            (await writer.get(UserRow, e.actor.subject_id)).system_role = "admin"
        work = await writer.get(AgentWorkRow, e.work["id"])
        work.creator_id, work.open_to_everyone = e.actor.subject_id if whose == "mine" else other, opened
        if became == "off":
            await turn_off(writer, other)
        elif became == "deleted":
            (await writer.get(UserRow, other)).released_at = NOW
        elif became == "left":
            await e.db.hold(writer, e.instance.id, other, None)
        elif became == "private":
            (await writer.get(AgentInstanceRow, e.instance.id)).sharing = "private"
        elif became == "a set time":
            await at_a_set_time(writer, e)
        elif became == "reader off":
            await turn_off(writer, e.actor.subject_id)


@pytest.mark.parametrize("held,whose,opened,became,says", RELATIONS)
async def test_what_a_check_says_of_every_relation(work_pages, held, whose, opened, became, says):
    e = work_pages
    await relate(e, held, whose, opened, became)
    source, reader = ReadsTheTask(e.work["id"]), AttentionReader(work=e.human.work, authority=e.live.authority, links=e.db.links)
    if type(says) is str:
        await current_attention(reader, e.link, projection=source)
        assert source.seen == [says, says]
        return
    with pytest.raises(says):
        await current_attention(reader, e.link, projection=source)
    assert source.seen == []


@pytest.mark.parametrize("within", ["its own session", "the transaction that acts"])
@pytest.mark.parametrize("change", ["closed", "account off", "access gone", None])
async def test_a_check_asks_twice_and_the_second_time_sees_what_changed(work_pages, monkeypatch, change, within):
    """What one check reads is never kept for the next, nor for its own second half."""
    e = work_pages
    other = await another(e)
    async with e.db.sessions.begin() as writer:
        work = await writer.get(AgentWorkRow, e.work["id"])
        work.creator_id, work.open_to_everyone = other, True
    reader = AttentionReader(work=e.human.work, authority=e.live.authority, links=e.db.links)
    evaluate, changed, source, asked = PreparedRoutes.evaluate, [], ReadsTheTask(e.work["id"]), []

    async def changes(writer):
        if change == "closed":
            (await writer.get(AgentWorkRow, e.work["id"])).open_to_everyone = False
        elif change == "account off":
            await turn_off(writer, e.actor.subject_id)
        elif change == "access gone":
            await e.db.hold(writer, e.instance.id, e.actor.subject_id, None, next_owner=other)
        await writer.flush()

    async def between(routes, user):
        decision = await evaluate(routes, user)
        if change is not None and not changed:
            changed.append(True)
            event.remove(engine, "before_cursor_execute", executed)
            if within == "its own session":
                async with e.db.sessions.begin() as writer:
                    await changes(writer)
            else:
                # SQLite has one writer, and it is this one.
                await changes(session)
            event.listen(engine, "before_cursor_execute", executed)
        return decision

    def executed(*_args):
        asked.append(True)

    monkeypatch.setattr(PreparedRoutes, "evaluate", between)
    check, engine = await prepare_attention(reader, e.link), e.db.engine.sync_engine
    async with e.db.sessions() as session, session.begin():
        await session.execute(select(1))
        borrowed = {} if within == "its own session" else {"session": session}
        event.listen(engine, "before_cursor_execute", executed)
        try:
            for again in range(2):
                source.seen.clear()
                asked.clear()
                if change is None:
                    await check(projection=source, **borrowed)
                    assert source.seen == ["reads/owner"] * 2 and len(asked) == 2
                else:
                    with pytest.raises((AgentDenied, AuthorityUnavailable, AccessOff)):
                        await check(projection=source, **borrowed)
                    assert len(asked) == (1 if again else 2)
        finally:
            event.remove(engine, "before_cursor_execute", executed)


async def test_the_parts_of_the_rule_that_name_nobody_are_written_once(monkeypatch):
    """Writing them anew is slow beside the query. They are SQL: no answer is kept with them."""
    task_access.relation("toni"), task_access.relation("toni", "a" * 32)
    made, aliased = [], task_access.aliased
    monkeypatch.setattr(task_access, "aliased", lambda row: made.append(row) or aliased(row))
    one, other = select(task_access.relation("toni")), select(task_access.relation("ana", "b" * 32))
    assert made == []
    assert "toni" in one.compile().params.values() and "ana" not in one.compile().params.values()
    assert "ana" in other.compile().params.values() and "toni" not in other.compile().params.values()
