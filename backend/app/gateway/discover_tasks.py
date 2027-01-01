"""Readable tasks and their dedicated discussions. A relationship never admits a reader."""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, select, tuple_

from app.gateway.agent_conversations import synth_reads_allowed
from app.gateway.routers import agent_instances
from deerflow.access import schedules
from deerflow.access import tasks as task_access
from deerflow.agent_instances import timed_tasks
from deerflow.agent_instances.contract import AgentDenied
from deerflow.agent_instances.task_name import task_name
from deerflow.agent_instances.work import UNRESOLVED
from deerflow.persistence.agent_instances.model import AgentConversationRow as Binding
from deerflow.persistence.agent_instances.model import AgentInstanceRow as Synth
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow as Attempt
from deerflow.persistence.agent_instances.work import AgentWorkRow as Work
from deerflow.persistence.readers import one_moment
from deerflow.persistence.scheduled_task_details.model import ScheduledTaskDetailsRow as Details
from deerflow.persistence.scheduled_task_details.model import ScheduledTaskPieceRow as Piece
from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow as Run
from deerflow.persistence.scheduled_task_runs.retirement import holds_occurrence
from deerflow.persistence.scheduled_tasks.model import SYNTH_CONTEXT_MODE
from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow as Schedule
from deerflow.persistence.thread_meta.model import ThreadMetaRow as Chat


def _latest(*values):
    return max(x.replace(tzinfo=UTC) if x.tzinfo is None else x.astimezone(UTC) for x in values if x is not None)


@dataclass(frozen=True)
class Task:
    key: str
    title: str
    words: tuple[str, ...]
    at: datetime
    completed_once: bool
    kind: str
    instance_id: str | None
    _sf: Any
    _batch: int

    def public(self):
        return dict(id=self.key.split(":", 1)[1], kind=self.kind, title=self.title, instance_id=self.instance_id)

    async def discussions(self):
        task_id = self.key.split(":", 1)[1]
        query = select(Chat.thread_id, Chat.created_at)
        if self.kind == "schedule":
            query = query.where(Chat.created_for_schedule == task_id)
        else:
            query = query.join(Binding, Binding.thread_id == Chat.thread_id).where(Binding.kind == "assignment", Binding.instance_id == self.instance_id)
            if self.kind == "assignment":
                query = query.where(Binding.work_id == task_id)
            else:
                query = query.join(Piece, Piece.work_id == Binding.work_id).where(Piece.task_id == task_id)
        query = query.order_by(Chat.created_at.desc(), Chat.thread_id.desc()).limit(self._batch)
        page_query = query
        while True:
            async with self._sf() as session:
                rows = (await session.execute(page_query)).all()
            for thread_id, created in rows:
                yield thread_id
            if len(rows) < self._batch:
                return
            page_query = query.where(tuple_(Chat.created_at, Chat.thread_id) < (created, thread_id))


async def _sources(request):
    auth = request.state.auth
    if auth.has_permission("threads", "read"):
        repo = getattr(request.app.state, "scheduled_task_repo", None)
        if repo is not None:
            owner = str(auth.require_user().id)
            query = select(Schedule, Details).outerjoin(Details, Details.task_id == Schedule.id).where(schedules.owned_by(Schedule, owner), Schedule.context_mode != SYNTH_CONTEXT_MODE)
            yield repo._sf, "schedule", query
    if not synth_reads_allowed(request) or not auth.has_permission("agents", "read"):
        return
    try:
        agents = await agent_instances._service(request)
        actor = await agent_instances._actor(request)
        await agents._human(actor)
    except AgentDenied:
        return
    except HTTPException as exc:
        if exc.status_code in (403, 501):
            return
        raise
    visible = Synth.status.in_(("active", "suspended"))
    assignments = select(Work).join(Synth, Synth.id == Work.instance_id).where(visible, task_access.reads(actor.subject_id), ~timed_tasks.made_for_a_time())
    yield agents._sf, "assignment", assignments
    if timed_tasks.SYNTH_TASKS_READY:
        query = select(Schedule, Details).join(Details, Details.task_id == Schedule.id).join(Synth, Synth.id == Details.instance_id)
        yield agents._sf, "synth_schedule", query.where(visible, Schedule.context_mode == SYNTH_CONTEXT_MODE, task_access.reads_task(actor.subject_id))


async def _attempts(session, column, ids, *, pieces=False):
    query = select(column, func.max(Attempt.created_at), func.max(Attempt.settled_at), func.count().filter(Attempt.status.in_(UNRESOLVED))).select_from(Attempt)
    if pieces:
        query = query.join(Piece, Piece.work_id == Attempt.work_id)
    return {key: values for key, *values in await session.execute(query.where(column.in_(ids)).group_by(column))}


async def _assignments(session, rows, sf, batch):
    times = await _attempts(session, Attempt.work_id, [w.id for (w,) in rows])
    for (w,) in rows:
        start, end, active = times.get(w.id, (None, None, 0))
        yield Task("assignment:" + w.id, task_name(w.objective) or "", (w.objective, w.success_criteria), _latest(w.created_at, w.updated_at, start, end), w.status == "completed" and not active, "assignment", w.instance_id, sf, batch)


async def _schedules(session, rows, sf, batch, kind):
    ids = [r.id for r, _ in rows]
    synth = kind == "synth_schedule"
    times = await _attempts(session, Piece.task_id, ids, pieces=True) if synth else {}
    # A resumed older occurrence may be the most recent activity. Only
    # the last occurrence determines whether the current one-off succeeded.
    query = select(Run.task_id, func.max(Run.started_at), func.max(Run.finished_at), func.count().filter(holds_occurrence(Run))).where(Run.task_id.in_(ids)).group_by(Run.task_id)
    runs = {key: values for key, *values in await session.execute(query)}
    rank = func.row_number().over(partition_by=Run.task_id, order_by=(Run.occurrence_seq.desc().nulls_last(), Run.created_at.desc(), Run.id.desc()))
    newest = select(Run.task_id, Run.id, Run.status, rank.label("n")).where(Run.task_id.in_(ids)).subquery()
    last = select(newest.c.task_id, newest.c.status).where(newest.c.n == 1)
    if synth:
        # The run records the first attempt. An accepted outcome after
        # resuming that work supersedes even an earlier failed attempt.
        last = select(newest.c.task_id, Work.status).select_from(newest).join(Piece, Piece.occurrence_id == newest.c.id).join(Work, Work.id == Piece.work_id).where(newest.c.n == 1, Piece.repeats.is_(False))
        changes = select(Piece.task_id, func.max(Work.updated_at)).join(Work, Work.id == Piece.work_id).where(Piece.task_id.in_(ids)).group_by(Piece.task_id)
        edits = dict((await session.execute(changes)).all())
    latest = dict((await session.execute(last)).all())
    for row, details in rows:
        started, ended, running = runs.get(row.id, (None, None, 0))
        began, settled, working = times.get(row.id, (None, None, 0))
        at = _latest(row.created_at, row.instructions_edited_at, started, ended, began, settled, edits.get(row.id) if synth else None)
        done = row.schedule_type == "once" and row.status == "completed" and row.next_run_at is None and not running and not working and latest.get(row.id) == ("completed" if synth else "success")
        words = [row.prompt]
        if details and timed_tasks.SYNTH_TASKS_READY:
            words.append(details.done_when)
        if not synth:
            words.extend((row.goal_objective, row.stop_condition, *(row.standing_notes or ())))
        yield Task("schedule:" + row.id, row.title, tuple(w for w in words if w), at, done, kind, details.instance_id if synth else None, sf, batch)


async def unchanged(session, sf, kind, query, expected):
    """Rebuild the same task fields under the final access snapshot."""
    assignment = kind == "assignment"
    column = Work.id if assignment else Schedule.id
    rows = (await session.execute(query.where(column.in_(expected.keys())))).all()
    if len(rows) != len(expected):
        return False
    source = _assignments(session, rows, sf, 1) if assignment else _schedules(session, rows, sf, 1, kind)
    async for task in source:
        if task != expected[task.key.split(":", 1)[1]]:
            return False
    return True


async def _read(request, batch, key=None, after=None):
    async for sf, kind, query in _sources(request):
        if after:
            order = ("schedule", "assignment", "synth_schedule")
            if order.index(kind) < order.index(after[0]):
                continue
        assignment = kind == "assignment"
        column = Work.id if assignment else Schedule.id
        if after and kind == after[0]:
            query = query.where(column > after[1])
        if key is not None:
            prefix, _, identity = key.partition(":")
            if prefix != ("assignment" if assignment else "schedule"):
                continue
            query = query.where(column == identity)
        query = query.order_by(column).limit(batch)
        page_query = query
        while True:
            async with one_moment(sf) as session:
                rows = (await session.execute(page_query)).all()
                if not rows:
                    break
                source = _assignments(session, rows, sf, batch) if assignment else _schedules(session, rows, sf, batch, kind)
                page = [task async for task in source]
            for task in page:
                yield task
            if key is not None or len(rows) < batch:
                break
            page_query = query.where(column > rows[-1][0].id)


async def tasks(request, batch: int, after=None):
    if batch < 1:
        raise ValueError("Task batch size must be positive")
    async for task in _read(request, batch, after=after):
        yield task


async def current(request, key):
    if not key:
        return None
    return await anext(_read(request, 1, key), None)


async def parent(request, thread_id):
    sf = getattr(request.app.state.thread_store, "_sf", None)
    if sf is None:
        return None
    query = (
        select(Chat.created_for_schedule, Binding.work_id, Piece.task_id, Binding.kind, Binding.instance_id)
        .outerjoin(Binding, Binding.thread_id == Chat.thread_id)
        .outerjoin(Piece, Piece.work_id == Binding.work_id)
        .where(Chat.thread_id == thread_id)
    )
    async with sf() as session:
        found = (await session.execute(query)).one_or_none()
    if not found:
        return None
    schedule, assignment, piece, kind, instance_id = found
    if schedule and kind is None:
        return await current(request, "schedule:" + schedule)
    if assignment and not schedule and kind == "assignment":
        task = await current(request, "schedule:" + piece if piece else "assignment:" + assignment)
        if task and task.instance_id == instance_id:
            return task
    return None
