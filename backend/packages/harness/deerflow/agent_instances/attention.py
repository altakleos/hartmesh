"""What waits for a person, from three sources in one order: questions, what their tasks at set times came to, and what other work did (``work_news``).

A question is a stored request. A result or a failed time is none: nobody has
to answer it, so it is read from the task's times and the last one waits until
its owner opened it. Opening names what was shown, so that what came
later is not taken for seen.
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from heapq import merge
from hmac import compare_digest
from itertools import islice

from sqlalchemy import and_, false, func, or_, select, true
from sqlalchemy.orm import aliased

from deerflow.access import schedules as schedules_access
from deerflow.access import tasks as task_access
from deerflow.agent_instances import timed_tasks, work_news
from deerflow.agent_instances.contract import AgentDenied
from deerflow.agent_instances.human_input import HumanInput
from deerflow.agent_instances.timed_task_views import _ORDERS, _came_last, _pieces, _time, _utc, is_result, unopened
from deerflow.agent_instances.work import UNRESOLVED, AgentWork, _date
from deerflow.agent_instances.work_states import InvalidPosition, _sign
from deerflow.persistence.agent_instances.human_input import HumanInputEventRow, HumanInputRequestRow
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkEventRow, AgentWorkRow
from deerflow.persistence.scheduled_task_details.model import ScheduledTaskDetailsRow, ScheduledTaskPieceRow
from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow
from deerflow.persistence.scheduled_tasks.model import ACTIVE_RUN_STATUSES, SYNTH_CONTEXT_MODE, ScheduledTaskRow

UNFINISHED = frozenset({"error", "time_limit", "no_report", "paused", "could_not_start", "waited_too_long", "synth_paused"})
_REQUEST, _TIME, _WORK = "request", "time", "work"
_BATCH = 100


@dataclass
class _Entry:
    source: str
    id: str
    at: datetime
    value: dict

    @property
    def place(self):
        return self.at, self.source, self.id


@dataclass(frozen=True)
class _Position:
    """The last entry somebody was shown. The next page begins behind it."""

    at: datetime
    source: str
    id: str

    @classmethod
    def read(cls, scope, cursor: str) -> "_Position":
        position, _, signature = cursor.rpartition(".")
        if not compare_digest(signature.encode(), _sign(scope, position).encode()):
            raise InvalidPosition
        at, source, row_id = position.split("/")
        return cls(datetime.fromisoformat(at), source, row_id)

    @staticmethod
    def write(scope, entry: _Entry) -> str:
        position = f"{_date(entry.at)}/{entry.source}/{entry.id}"
        return position + "." + _sign(scope, position)

    def before(self, source: str, at, row_id):
        """The rows of one source that come after this in the order of both."""
        same = row_id < self.id if source == self.source else true() if source < self.source else false()
        return or_(at < self.at, and_(at == self.at, same))


def _entry(task, synth, time, beside, pieces) -> _Entry | None:
    """The entry of a time, if it makes one."""
    seen, piece = _time(time, beside, pieces), pieces.get(beside.work_id)
    if seen["state"] in UNFINISHED:
        kind = "unfinished"
    elif is_result(seen, beside, pieces):
        kind = "result"
    else:
        # A question or a review is a request, which stands for itself.
        return None
    if time.status == "skipped" or (time.status in ACTIVE_RUN_STATUSES and (piece is None or piece.work.outcome_id is None)):
        # Its end is not read yet: only a report is certain already.
        return None
    at = _utc(beside.ended_at)
    value = {
        "kind": kind,
        "key": seen["key"],
        "at": _date(at),
        "task": {"id": task.id, "name": task.title},
        "synth": {"id": synth.id, "name": synth.name},
        "time_id": time.id,
        "work_id": seen["work_id"],
        "state": seen["state"],
        "detail": seen["detail"],
        "result": seen["result"],
    }
    return _Entry(_TIME, time.id, at, value)


def _of_work(news: work_news.News) -> _Entry:
    """The same entry for an assignment without a set time, which is a task of its own: it names no other."""
    value = {
        "kind": news.kind,
        "key": news.key,
        "at": _date(news.at),
        "task": {"id": None, "name": news.work.objective},
        "synth": {"id": news.synth.id, "name": news.synth.name},
        "time_id": None,
        "work_id": news.work.id,
        "state": news.state,
        "detail": None,
        "result": news.work.outcome["statement"] if news.work.outcome else None,
    }
    return _Entry(_WORK, news.work.id, news.at, value | ({"by": news.by} if news.kind == "stopped" else {}))


def _owned(user_id: str, *columns):
    task, details, synth = ScheduledTaskRow, ScheduledTaskDetailsRow, AgentInstanceRow
    query = select(task, details, synth, *columns).join(details, details.task_id == task.id).join(synth, synth.id == details.instance_id)
    return query.where(task.context_mode == SYNTH_CONTEXT_MODE, schedules_access.owned_by(task, user_id), task_access.holds_task(user_id), synth.status.not_in(("provisioning", "deleted")))


async def _waiting_times(session, user_id: str, *where) -> list[_Entry]:
    """For each task what it came to last, unless its owner opened that or it began for another owner."""
    found = {task.id: (task, details, synth) for task, details, synth in await session.execute(_owned(user_id).where(*where))}
    if not found:
        return []
    came = await _came_last(session, list(found))
    pieces = await _pieces(session, [beside.work_id for _row, beside in came.values()])
    entries = []
    for task_id, (time, beside) in came.items():
        task, details, synth = found[task_id]
        entry = _entry(task, synth, time, beside, pieces)
        if entry is not None and unopened(details, entry.value, beside, pieces):
            entries.append(entry)
    return entries


class Attention:
    def __init__(self, work: AgentWork) -> None:
        self.work, self.requests, self._sf = work, HumanInput(work), work._sf

    async def page(self, *, actor, view: str = "pending", limit: int = 50, cursor: str | None = None, can_write: bool = True) -> dict:
        scope = (actor.subject_id, "attention", view)
        position = _Position.read(scope, cursor) if cursor is not None else None
        await self.work.agents._human(actor)
        async with self._sf() as session:
            ended = [_of_work(news) for news in await work_news.waiting(session, actor.subject_id)]
            waiting = {"pending": await _waiting_times(session, actor.subject_id) + ended, "answered": []}
            still = {entry.value["key"] for entry in waiting["pending"]}
            resumes = await self._to_resume(session, actor) if can_write else {}
            asked = self.requests.visible(actor).where(or_(HumanInputRequestRow.state != "closed", HumanInputRequestRow.id.in_(resumes)))
            for entry, bucket in await self._questions(session, actor, asked, can_write, resumes):
                if bucket is not None:
                    waiting[bucket].append(entry)
            counts = {name: len(entries) for name, entries in waiting.items()}
            if view == "all":
                page = await self._everything(session, actor, limit + 1, position, can_write, resumes)
            else:
                entries = sorted(waiting[view], key=lambda entry: entry.place, reverse=True)
                behind = (position.at, position.source, position.id) if position is not None else None
                page = [entry for entry in entries if behind is None or entry.place < behind][: limit + 1]
        shown = [entry.value | {"waits": entry.value["key"] in still} if entry.source != _REQUEST else entry.value for entry in page[:limit]]
        return {"entries": shown, "counts": counts, "next_cursor": _Position.write(scope, page[limit - 1]) if len(page) > limit else None}

    async def _to_resume(self, session, actor) -> dict[str, str]:
        """The questions of tasks this person has in hand that were answered or decided, not by its giver themselves, and who did.

        The host starts such work itself. What it could not start waits here
        until work begins or a person changes the task: nobody else is told.
        """
        if not timed_tasks.SYNTH_TASKS_READY:
            return {}
        question, work, event, receipt, attempt = HumanInputRequestRow, AgentWorkRow, AgentWorkEventRow, HumanInputEventRow, AgentWorkAttemptRow
        later = aliased(event)
        since = select(later.id).where(later.work_id == work.id, later.revision > event.revision, later.action.in_(("activate", "human_response", *_ORDERS))).correlate(work, event).exists()
        working = select(attempt.id).where(attempt.work_id == work.id, attempt.status.in_(UNRESOLVED)).correlate(work).exists()
        answered = and_(question.state == "answered", event.action == "human_response")
        decided = and_(question.state == "closed", question.closed_reason == "resolved", event.action == "decide")
        query = self.requests.visible(actor).with_only_columns(question.id, work.id, event.actor_id).order_by(None)
        query = query.join(receipt, receipt.request_id == question.id).join(event, and_(event.instance_id == receipt.instance_id, event.operation_id == receipt.operation_id))
        # The giver starts it with their own answer. Whoever took the task over may have given theirs before that.
        theirs = task_access.giver_answered(event, actor.subject_id)
        query = query.where(work.status.in_(("open", "blocked")), ~theirs, or_(answered, decided), ~since, ~working)
        found = (await session.execute(query.where(task_access.who_else(actor.subject_id).is_(None)))).tuples().all()
        gone = await timed_tasks.gone_on(session, {work_id for _request_id, work_id, _person in found})
        return {request_id: person for request_id, work_id, person in found if work_id not in gone}

    async def _questions(self, session, actor, query, can_write, resumes) -> list[tuple[_Entry, str | None]]:
        """An entry for each question of the query, and the list it waits on. Many take no more queries than one."""
        found = (await session.execute(query)).all()
        piece = ScheduledTaskPieceRow
        tasks = dict((await session.execute(select(piece.work_id, piece.task_id).where(piece.work_id.in_([row.work_id for row, *_beside in found])))).tuples().all())
        entries = []
        for (row, _synth, work), value in zip(found, await self.requests.without_sources(session, actor, found, can_write=can_write), strict=True):
            at = _utc(row.updated_at)
            entry = _Entry(_REQUEST, row.id, at, {"kind": "request", "key": row.id, "at": _date(at), "task_id": tasks.get(row.work_id), "request": HumanInput.public(value)})
            bucket = HumanInput._bucket(value, row)
            if row.id in resumes:
                entry.value.update(to_resume=True, answered_by=resumes[row.id])
                bucket = "pending"
            entries.append((entry, bucket))
        return entries

    async def _everything(self, session, actor, limit: int, position: _Position | None, can_write: bool, resumes: dict[str, str]) -> list[_Entry]:
        """Each source as the database orders it. Only between them is compared here: its order of ids can be another than ours."""
        row = HumanInputRequestRow
        query = self.requests.visible(actor)
        if position is not None:
            query = query.where(position.before(_REQUEST, row.updated_at, row.id))
        requests = [entry for entry, _bucket in await self._questions(session, actor, query.limit(limit), can_write, resumes)]
        times = await self._times(session, actor.subject_id, limit, position)

        def behind(last, at, work_id):
            place = _Position(last[0], _WORK, last[1]) if last is not None else position
            return true() if place is None else place.before(_WORK, at, work_id)

        ended = [_of_work(news) for news in await work_news.all_of(session, actor.subject_id, limit, behind)]
        return list(islice(merge(requests, times, ended, key=lambda entry: (entry.at, entry.source), reverse=True), limit))

    async def _times(self, session, user_id: str, limit: int, position: _Position | None) -> list[_Entry]:
        """Every time that came to something since the synth is this person's."""
        time, details, older = ScheduledTaskRunRow, ScheduledTaskDetailsRow, aliased(ScheduledTaskPieceRow)
        entries: list[_Entry] = []
        batch = max(limit, _BATCH)

        def behind(row):
            return true() if position is None else position.before(_TIME, row.ended_at, row.occurrence_id)

        while len(entries) < limit:
            # No task gives more than a batch, however long its history is.
            last = select(older).where(older.task_id == ScheduledTaskRow.id, older.ended_at >= details.results_from, behind(older)).order_by(older.ended_at.desc())
            if session.get_bind().dialect.name == "postgresql":
                # Once for each task, also while the server has no statistics to plan with.
                beside = aliased(ScheduledTaskPieceRow, last.order_by(older.occurrence_id.desc()).limit(batch).correlate(ScheduledTaskRow, details).lateral())
                query = _owned(user_id, beside).join(beside, true())
            else:
                enough = last.with_only_columns(older.ended_at).offset(batch - 1).limit(1).correlate(ScheduledTaskRow, details).scalar_subquery()
                beside = ScheduledTaskPieceRow
                query = _owned(user_id, beside).join(beside, and_(beside.task_id == ScheduledTaskRow.id, beside.ended_at >= func.coalesce(enough, details.results_from), behind(beside)))
            query = query.order_by(beside.ended_at.desc(), beside.occurrence_id.desc())
            rows = (await session.execute(query.limit(batch))).all()
            times = {row.id: row for row in await session.scalars(select(time).where(time.id.in_([piece.occurrence_id for *_rest, piece in rows])))}
            pieces = await _pieces(session, [piece.work_id for *_rest, piece in rows])
            made = (_entry(task, synth, times[piece.occurrence_id], piece, pieces) for task, _details, synth, piece in rows)
            entries += filter(None, made)
            if len(rows) < batch:
                break
            position = _Position(_utc(rows[-1][-1].ended_at), _TIME, rows[-1][-1].occurrence_id)
        return entries[:limit]

    async def opened(self, *, actor, task_id: str, key: str) -> dict:
        """The owner was shown this. Of an earlier one nothing is kept, so that it can't undo a later one."""
        details = ScheduledTaskDetailsRow
        async with self._sf() as session, session.begin():
            await self.work.agents._reserve_writer(session)
            instance_id = await session.scalar(select(details.instance_id).where(details.task_id == task_id))
            if instance_id is None:
                raise AgentDenied("Task is unavailable")
            await self.work.parent_of_task(session, actor, instance_id, task_id)
            row = await session.get(details, task_id, with_for_update=True, populate_existing=True)
            waiting = [entry.value["key"] for entry in await _waiting_times(session, actor.subject_id, ScheduledTaskRow.id == task_id)]
            if key in waiting:
                row.opened_key, row.opened_by, row.opened_at = key, actor.subject_id, datetime.now(UTC)
            return {"id": task_id, "waits": bool(waiting) and key not in waiting}

    async def opened_work(self, *, actor, instance_id: str, work_id: str, key: str) -> dict:
        """The same for an assignment without a set time, by whoever has it in hand. The assignment itself does not change."""
        async with self._sf() as session, session.begin():
            await self.work.agents._reserve_writer(session)
            _parent, view = await self.work._parent(session, actor, instance_id, lock=True)
            row = await self.work._row(session, instance_id, work_id, reader=actor, lock=True)
            await self.work._require_in_hand(session, actor, view, work_id)
            waiting = [news.key for news in await work_news.waiting(session, actor.subject_id, AgentWorkRow.id == work_id)]
            if key in waiting:
                row.opened_key, row.opened_by = key, actor.subject_id
            return {"id": work_id, "waits": bool(waiting) and key not in waiting}
