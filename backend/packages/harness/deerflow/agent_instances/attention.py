"""What waits for a person, from two sources in one order: questions of their synths, and what their tasks at set times came to.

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

from deerflow.agent_instances.contract import AgentDenied
from deerflow.agent_instances.human_input import HumanInput
from deerflow.agent_instances.timed_task_views import _came_last, _pieces, _time
from deerflow.agent_instances.work import AgentWork, _date
from deerflow.agent_instances.work_states import InvalidPosition, _sign
from deerflow.persistence.agent_instances.human_input import HumanInputRequestRow
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.scheduled_task_details.model import ScheduledTaskDetailsRow, ScheduledTaskPieceRow
from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow
from deerflow.persistence.scheduled_tasks.model import ACTIVE_RUN_STATUSES, SYNTH_CONTEXT_MODE, ScheduledTaskRow

UNFINISHED = frozenset({"error", "time_limit", "no_report", "paused", "could_not_start", "waited_too_long", "synth_paused"})
_REQUEST, _TIME = "request", "time"
_BATCH = 100


def _utc(moment: datetime) -> datetime:
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)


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


def _entry(task, synth, time, beside, pieces) -> tuple[_Entry, datetime] | None:
    """The entry of a time and when what it tells of began, if it makes one."""
    seen, piece = _time(time, beside, pieces), pieces.get(beside.work_id)
    if seen["state"] in UNFINISHED:
        kind = "unfinished"
    elif seen["state"] == "result" and not piece.work.review_required:
        kind = "result"
    else:
        # A question or a review is a request, which stands for itself.
        return None
    if time.status == "skipped" or (time.status in ACTIVE_RUN_STATUSES and (piece is None or piece.work.outcome_id is None)):
        # Its end is not read yet: only a report is certain already.
        return None
    attempt = piece.attempt if piece is not None else None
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
    return _Entry(_TIME, time.id, at, value), _utc(attempt.created_at) if attempt is not None else at


def _owned(user_id: str, *columns):
    task, details, synth = ScheduledTaskRow, ScheduledTaskDetailsRow, AgentInstanceRow
    query = select(task, details, synth, *columns).join(details, details.task_id == task.id).join(synth, synth.id == details.instance_id)
    return query.where(task.context_mode == SYNTH_CONTEXT_MODE, task.user_id == user_id, synth.owner_id == user_id, synth.status.not_in(("provisioning", "deleted")))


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
        entry, began = _entry(task, synth, time, beside, pieces) or (None, None)
        if entry is not None and entry.value["key"] != details.opened_key and began >= _utc(details.results_from):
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
            waiting = {"pending": await _waiting_times(session, actor.subject_id), "answered": []}
            still = {entry.value["key"] for entry in waiting["pending"]}
            for entry, bucket in await self._questions(session, actor, self.requests.visible(actor).where(HumanInputRequestRow.state != "closed"), can_write):
                if bucket is not None:
                    waiting[bucket].append(entry)
            counts = {name: len(entries) for name, entries in waiting.items()}
            if view == "all":
                page = await self._everything(session, actor, limit + 1, position, can_write)
            else:
                entries = sorted(waiting[view], key=lambda entry: entry.place, reverse=True)
                behind = (position.at, position.source, position.id) if position is not None else None
                page = [entry for entry in entries if behind is None or entry.place < behind][: limit + 1]
        shown = [entry.value | {"waits": entry.value["key"] in still} if entry.source == _TIME else entry.value for entry in page[:limit]]
        return {"entries": shown, "counts": counts, "next_cursor": _Position.write(scope, page[limit - 1]) if len(page) > limit else None}

    async def _questions(self, session, actor, query, can_write) -> list[tuple[_Entry, str | None]]:
        """An entry for each question of the query, and the list it waits on. Many take no more queries than one."""
        found = (await session.execute(query)).all()
        piece = ScheduledTaskPieceRow
        tasks = dict((await session.execute(select(piece.work_id, piece.task_id).where(piece.work_id.in_([row.work_id for row, *_beside in found])))).tuples().all())
        entries = []
        for (row, _synth, work), value in zip(found, await self.requests.without_sources(session, actor, found, can_write=can_write), strict=True):
            at = _utc(row.updated_at)
            entry = _Entry(_REQUEST, row.id, at, {"kind": "request", "key": row.id, "at": _date(at), "task_id": tasks.get(row.work_id), "request": HumanInput.public(value)})
            bucket = HumanInput._bucket(value, row)
            if bucket is None and row.state == "answered" and value["can_recover_response"] and HumanInput._source_current(row, work):
                # The task ran again before anybody resumed this. The answer was given, so its owner still finds it.
                bucket = "answered"
            entries.append((entry, bucket))
        return entries

    async def _everything(self, session, actor, limit: int, position: _Position | None, can_write: bool) -> list[_Entry]:
        """Both sources as the database orders them. Only between the two is compared here: its order of ids can be another than ours."""
        row = HumanInputRequestRow
        query = self.requests.visible(actor)
        if position is not None:
            query = query.where(position.before(_REQUEST, row.updated_at, row.id))
        requests = [entry for entry, _bucket in await self._questions(session, actor, query.limit(limit), can_write)]
        times = await self._times(session, actor.subject_id, limit, position)
        return list(islice(merge(requests, times, key=lambda entry: (entry.at, entry.source), reverse=True), limit))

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
            entries += [entry for entry, _began in filter(None, made)]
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
            await self.work._parent(session, actor, instance_id, owner=True, lock=True)
            row = await session.get(details, task_id, with_for_update=True, populate_existing=True)
            waiting = [entry.value["key"] for entry in await _waiting_times(session, actor.subject_id, ScheduledTaskRow.id == task_id)]
            if key in waiting:
                row.opened_key, row.opened_by, row.opened_at = key, actor.subject_id, datetime.now(UTC)
            return {"id": task_id, "waits": bool(waiting) and key not in waiting}
