"""What waits for a person, from two sources in one order: questions of their synths, and what their tasks at set times came to.

A question is a stored request. A result or a failed time is none: nobody has
to answer it, so it is read from the task's newest time and waits until its
owner opened it. Opening names what was shown, so that what came
later is not taken for seen.
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from heapq import merge
from hmac import compare_digest
from itertools import islice

from sqlalchemy import and_, false, func, or_, select, true

from deerflow.agent_instances.contract import AgentDenied
from deerflow.agent_instances.human_input import HumanInput
from deerflow.agent_instances.timed_task_views import _newest, _pieces, _started, _time
from deerflow.agent_instances.work import UNRESOLVED, AgentWork, _date
from deerflow.agent_instances.work_states import InvalidPosition, _sign
from deerflow.persistence.agent_instances.human_input import HumanInputRequestRow
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkRow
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


def _came_to_something():
    """A time that takes the place of the one before: it is over and was not skipped, nor ended before anything began."""
    time, piece, work, attempt, question = ScheduledTaskRunRow, ScheduledTaskPieceRow, AgentWorkRow, AgentWorkAttemptRow, HumanInputRequestRow
    working = select(attempt.id).where(attempt.work_id == piece.work_id, attempt.status.in_(UNRESOLVED)).correlate(piece).exists()
    reported = select(work.id).where(work.id == piece.work_id, work.outcome_id.is_not(None)).correlate(piece).exists()
    asked = select(question.id).where(question.work_id == piece.work_id, question.state != "closed").correlate(piece).exists()
    over = and_(time.status.not_in((*ACTIVE_RUN_STATUSES, "skipped")), or_(func.coalesce(piece.outcome, "") != "stopped", _started()))
    # The next poll will end it; what it came to is known already.
    return or_(over, and_(time.status.in_(ACTIVE_RUN_STATUSES), _started(), ~working, or_(reported, asked)))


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
    attempt = piece.attempt if piece is not None else None
    at = _utc((attempt.settled_at if attempt is not None else None) or time.finished_at or time.created_at)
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
    """For each task what its newest time came to, unless its owner opened that or it began for another owner."""
    found = {task.id: (task, details, synth) for task, details, synth in await session.execute(_owned(user_id).where(*where))}
    if not found:
        return []
    newest = await _newest(session, list(found), _came_to_something())
    pieces = await _pieces(session, [beside.work_id for _row, beside in newest.values()])
    entries = []
    for task_id, (time, beside) in newest.items():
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
            for row, parent, work in (await session.execute(self.requests.visible(actor).where(HumanInputRequestRow.state != "closed"))).all():
                entry, bucket = await self._request(session, actor, row, parent, work, can_write)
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

    async def _request(self, session, actor, row, parent, work, can_write) -> tuple[_Entry, str | None]:
        value = await self.requests._project(session, actor, parent, work, row, can_write=can_write)
        at = _utc(row.updated_at)
        return _Entry(_REQUEST, row.id, at, {"kind": "request", "key": row.id, "at": _date(at), "request": HumanInput.public(value)}), HumanInput._bucket(value, row)

    async def _everything(self, session, actor, limit: int, position: _Position | None, can_write: bool) -> list[_Entry]:
        """Both sources as the database orders them. Only between the two is compared here: its order of ids can be another than ours."""
        row = HumanInputRequestRow
        query = self.requests.visible(actor)
        if position is not None:
            query = query.where(position.before(_REQUEST, row.updated_at, row.id))
        found = (await session.execute(query.limit(limit))).all()
        requests = [(await self._request(session, actor, *each, can_write))[0] for each in found]
        times = await self._times(session, actor.subject_id, limit, position)
        return list(islice(merge(requests, times, key=lambda entry: (entry.at, entry.source), reverse=True), limit))

    async def _times(self, session, user_id: str, limit: int, position: _Position | None) -> list[_Entry]:
        """Every time that came to something since the synth is this person's."""
        time, beside, work, details = ScheduledTaskRunRow, ScheduledTaskPieceRow, AgentWorkRow, ScheduledTaskDetailsRow
        attempt = AgentWorkAttemptRow
        settled = select(attempt.settled_at).where(attempt.work_id == beside.work_id).order_by(attempt.created_at.desc(), attempt.id.desc()).limit(1).correlate(beside).scalar_subquery()
        at = func.coalesce(settled, time.finished_at, time.created_at)
        query = _owned(user_id, time, beside, at).join(beside, beside.task_id == ScheduledTaskRow.id).join(time, time.id == beside.occurrence_id).outerjoin(work, work.id == beside.work_id)
        query = query.where(_came_to_something(), at >= details.results_from, or_(work.id.is_(None), and_(work.status == "completed", ~work.review_required), work.status.in_(("open", "blocked"))))
        entries: list[_Entry] = []
        batch = max(limit, _BATCH)
        while len(entries) < limit:
            page = query if position is None else query.where(position.before(_TIME, at, time.id))
            rows = (await session.execute(page.order_by(at.desc(), time.id.desc()).limit(batch))).all()
            pieces = await _pieces(session, [piece.work_id for *_rest, piece, _at in rows])
            made = (_entry(task, synth, row, piece, pieces) for task, _details, synth, row, piece, _at in rows)
            entries += [entry for entry, _began in filter(None, made)]
            if len(rows) < batch:
                break
            *_rest, last, _piece, moment = rows[-1]
            position = _Position(_utc(moment), _TIME, last.id)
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
