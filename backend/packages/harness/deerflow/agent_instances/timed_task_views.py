"""What the screens read of a synth's tasks: a person's, a synth's, and one with its earlier times.

What the latest assignment looks like at this moment decides the state of its
task; if there is none, the time does. Everything here takes the same few queries for two
hundred tasks as for one. People are named by their id, as in every answer of
a synth, so that the reader sees their name as it is today.
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy import and_, func, or_, select

from deerflow.access import schedules as schedules_access
from deerflow.access import synths as agent_access
from deerflow.access import tasks as task_access
from deerflow.agent_instances import timed_tasks
from deerflow.agent_instances.contract import AgentDenied
from deerflow.agent_instances.work import UNRESOLVED, AgentWork, _date
from deerflow.agent_instances.work_states import _before, _sign
from deerflow.persistence.agent_instances.human_input import HumanInputRequestRow
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkEventRow, AgentWorkRow
from deerflow.persistence.readers import one_moment
from deerflow.persistence.scheduled_task_details.model import Held, ScheduledTaskDetailsRow, ScheduledTaskPieceRow
from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow
from deerflow.persistence.scheduled_task_runs.projection import date_used_up
from deerflow.persistence.scheduled_tasks.model import ACTIVE_RUN_STATUSES, SYNTH_CONTEXT_MODE, ScheduledTaskRow

# States in which the task's owner has to do something before it goes on.
WAITS = frozenset({"question", "answered", "changes", "review"})
# States of a piece in which no other time starts.
HOLD = frozenset({"working", "question", "answered", "changes"})
_ORDERS = ("decide", "changes_requested", "edit", "reopen", "reconcile_mandate")


@dataclass
class _Piece:
    """An assignment and what decides how it stands."""

    work: AgentWorkRow
    attempt: AgentWorkAttemptRow | None
    question: str | None = None
    revisions: dict[str, int] = field(default_factory=dict)

    def state(self, beside: ScheduledTaskPieceRow | None) -> str:
        """As ``timed_tasks.holds_back`` reads it, and otherwise how its last attempt ended."""
        if self.attempt is not None and self.attempt.status in UNRESOLVED:
            return "working"
        settled = {"completed": "result", "submitted": "review", "cancelled": "stopped"}.get(self.work.status)
        if settled is not None:
            return settled
        began = self.revisions.get("activate", 0)
        if self.question is not None:
            if self.revisions.get("human_response", 0) > began:
                return "answered"
            if self.question == "pending":
                return "question"
        ordered = max(_ORDERS, key=lambda action: self.revisions.get(action, 0))
        if self.revisions.get(ordered, 0) <= began:
            ordered = None
        if ordered in {"decide", "changes_requested"}:
            return "answered" if ordered == "decide" else "changes"
        return self._ended(beside) or ("changed" if ordered is not None else "no_report")

    def _ended(self, beside) -> str | None:
        attempt = self.attempt
        if beside is not None and attempt is not None and beside.activation_id == attempt.activation_id and beside.outcome is not None:
            return beside.outcome if beside.outcome not in {"result", "question"} else None
        # Somebody resumed it since: that attempt has no time of its own.
        if attempt is None or attempt.status == "succeeded":
            return None
        return "paused" if attempt.contained_reason == "lifecycle" else "stopped" if attempt.status == "cancelled" else "error"


async def _pieces(session, work_ids) -> dict[str, _Piece]:
    work_ids = set(work_ids) - {None}
    if not work_ids:
        return {}
    rows = await session.execute(AgentWork._with_attempt(select(AgentWorkRow).where(AgentWorkRow.id.in_(work_ids))).execution_options(populate_existing=True))
    return await _what_decides(session, {work.id: _Piece(work, attempt) for work, attempt in rows})


async def _what_decides(session, pieces: dict[str, _Piece]) -> dict[str, _Piece]:
    """Adds to assignments that are read already what was asked and ordered of them."""
    question, event, work_ids = HumanInputRequestRow, AgentWorkEventRow, set(pieces)
    asked = select(question.work_id, question.state).where(question.work_id.in_(work_ids), question.state != "closed", question.purpose != "review")
    for work_id, state in await session.execute(asked):
        pieces[work_id].question = state
    orders = select(event.work_id, event.action, func.max(event.revision)).where(event.work_id.in_(work_ids), event.action.in_(("activate", "human_response", *_ORDERS)))
    for work_id, action, revision in await session.execute(orders.group_by(event.work_id, event.action)):
        pieces[work_id].revisions[action] = revision
    return pieces


async def state_of(session, work_id: str) -> str | None:
    """How the assignment of a time stands now."""
    piece = (await _pieces(session, [work_id])).get(work_id)
    return piece.state(None) if piece is not None else None


def _at():
    """Where a time stands among the others: a counted skip at its last one."""
    return func.coalesce(ScheduledTaskPieceRow.last_at, ScheduledTaskRunRow.created_at)


def _started():
    return select(AgentWorkAttemptRow.id).where(AgentWorkAttemptRow.work_id == ScheduledTaskPieceRow.work_id).correlate(ScheduledTaskPieceRow).exists()


async def _newest(session, task_ids, *where) -> dict[str, tuple]:
    """Of each task the newest time that meets the condition, with what stands beside it."""
    time, piece = ScheduledTaskRunRow, ScheduledTaskPieceRow
    last = select(piece.task_id, func.max(time.occurrence_seq).label("seq")).join(time, time.id == piece.occurrence_id).where(piece.task_id.in_(task_ids), *where).group_by(piece.task_id).subquery()
    query = select(time, piece).join(piece, piece.occurrence_id == time.id).join(last, (last.c.task_id == time.task_id) & (last.c.seq == time.occurrence_seq))
    return {row.task_id: (row, beside) for row, beside in await session.execute(query.execution_options(populate_existing=True))}


def _came_to_something():
    """A time that takes the place of the one before: it is over and was not skipped, nor ended before anything began."""
    time, piece, work, attempt, question = ScheduledTaskRunRow, ScheduledTaskPieceRow, AgentWorkRow, AgentWorkAttemptRow, HumanInputRequestRow
    working = select(attempt.id).where(attempt.work_id == piece.work_id, attempt.status.in_(UNRESOLVED)).correlate(piece).exists()
    reported = select(work.id).where(work.id == piece.work_id, work.outcome_id.is_not(None)).correlate(piece).exists()
    asked = select(question.id).where(question.work_id == piece.work_id, question.state != "closed").correlate(piece).exists()
    # The next poll will end an active one; what it came to is known already.
    return and_(piece.ended_at.is_not(None), or_(time.status.not_in((*ACTIVE_RUN_STATUSES, "skipped")), and_(time.status.in_(ACTIVE_RUN_STATUSES), ~working, or_(reported, asked))))


async def _came_last(session, task_ids) -> dict[str, tuple]:
    """Of each task the time that ended last of those that came to something: what waits for its owner, if anything does.

    It goes back from the end of each task's history and stops at the first.
    An earlier piece somebody resumed can end after a later time.
    """
    task, time, piece = ScheduledTaskRow, ScheduledTaskRunRow, ScheduledTaskPieceRow
    last = select(piece.occurrence_id).join(time, time.id == piece.occurrence_id).where(piece.task_id == task.id, _came_to_something())
    last = last.order_by(piece.ended_at.desc(), time.occurrence_seq.desc()).limit(1).correlate(task).scalar_subquery()
    # Read by their ids: joined to the search, PostgreSQL without statistics goes through every time.
    found = [time_id for time_id in await session.scalars(select(last).select_from(task).where(task.id.in_(task_ids))) if time_id is not None]
    query = select(time, piece).join(piece, piece.occurrence_id == time.id).where(time.id.in_(found))
    # The session may hold the same time from before it ended.
    return {row.task_id: (row, beside) for row, beside in await session.execute(query.execution_options(populate_existing=True))}


def _time(row, beside, pieces) -> dict:
    piece = pieces.get(beside.work_id)
    skipped = {"reason": beside.outcome, "count": beside.skipped, "first_at": _date(beside.first_at), "last_at": _date(beside.last_at), "work_id": beside.held_by} if row.status == "skipped" else None
    if piece is not None and piece.attempt is not None:
        state = piece.state(beside)
    else:
        state = "waiting" if row.status in ACTIVE_RUN_STATUSES else "skipped" if skipped else beside.outcome
    return {
        "id": row.id,
        # Another one with each result and each attempt: opening it says which of them was seen.
        "key": row.id if piece is None or piece.attempt is None else piece.work.outcome_id or piece.attempt.id,
        "due_at": _date(beside.due_at),
        "at": _date(beside.last_at or row.created_at),
        "state": state,
        "detail": beside.detail,
        "limit_seconds": beside.limit_seconds,
        "skipped": skipped,
        "pressed_by": beside.pressed_by,
        "work_id": beside.work_id if piece is not None and piece.attempt is not None else None,
        "result": piece.work.outcome["statement"] if piece is not None and piece.work.outcome else None,
    }


def _utc(moment: datetime) -> datetime:
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)


def unopened(details, time: dict, beside, pieces) -> bool:
    """Whether the task's owner has yet to open what this time came to. What began for another owner does not count."""
    piece = pieces.get(beside.work_id)
    began = piece.attempt.created_at if piece is not None and piece.attempt is not None else beside.ended_at
    return time["key"] != details.opened_key and _utc(began) >= _utc(details.results_from)


def is_result(time: dict, beside, pieces) -> bool:
    """A reviewed one is a question to its owner before, and settled afterwards."""
    return time["state"] == "result" and not pieces[beside.work_id].work.review_required


def _acts(task, synth, state) -> list[str]:
    """What the owner can do now."""
    if task.status == "cancelled":
        return []
    acts = ["change", "withdraw"]
    if task.status in {"enabled", "running"}:
        acts.append("pause")
    elif task.status == "paused" and not date_used_up(task):
        acts.append("resume")
    if synth.status == "active" and state not in HOLD | {"waiting"}:
        acts.append("run")
    return acts


def _next_blocked(task, synth, state) -> str | None:
    """Why its next time will not start work as things stand now, as ``timed_tasks.holds_back`` finds it; None if it will, or there is none."""
    if task.status not in {"enabled", "running"} or task.next_run_at is None:
        return None
    if synth.status != "active":
        return "synth_paused"
    # What is about to start will be at work.
    state = "working" if state == "waiting" else state
    return state if state in HOLD and Held(state).ends(repeats=task.schedule_type != "once") else None


def _end(beside, pieces) -> str | None:
    """When a time was over, as the list of assignments has it: a reviewed one with its acceptance, a resumed one with its last attempt."""
    piece = pieces.get(beside.work_id)
    accepted = (piece.work.review or {}).get("accepted_at") if piece is not None else None
    end = datetime.fromisoformat(accepted) if accepted else beside.ended_at
    return _date(end) if end is not None else None


def _row(task, details, synth, newest, started, came, pieces, reader: str) -> dict:
    last, piece, ended = (_time(*found, pieces) if found is not None else None for found in (newest, started, came))
    shown = came or started
    if piece is not None and (piece["state"] in HOLD or piece["id"] == last["id"]):
        # Also when a later time could not start: the task waits for this piece.
        state, shown = piece["state"], started
    elif last is not None and last["state"] == "waiting":
        state = "waiting"
    else:
        state = (ended or piece or {}).get("state")
    over = shown is not None and state not in HOLD | {"waiting", "review"}
    withdrawn = {"by": details.withdrawn_by, "at": _date(details.withdrawn_at)} if details.withdrawn_at is not None else None
    return {
        "id": task.id,
        "name": task.title,
        "synth": {"id": synth.id, "name": synth.name, "status": synth.status, "owner_id": synth.owner_id},
        "shared": synth.sharing == "shared",
        "status": "enabled" if task.status == "running" else task.status,
        "schedule_type": task.schedule_type,
        "schedule_spec": task.schedule_spec,
        "timezone": task.timezone,
        "next_run_at": _date(task.next_run_at) if task.next_run_at is not None else None,
        "next_blocked": _next_blocked(task, synth, state),
        "revision": details.revision,
        "off": {"reason": details.off_reason, "at": _date(details.off_at), "previous_owner": details.previous_owner} if details.off_reason is not None else None,
        "withdrawn": withdrawn,
        "state": state,
        "waits_for": synth.owner_id if state in WAITS and withdrawn is None else None,
        "last": last,
        "ended_at": _end(shown[1], pieces) if over else None,
        # What Attention names for this task, so that opening the page ends that waiting.
        "key": ended["key"] if ended is not None else None,
        "new_result": agent_access.owned_by(synth, reader) and ended is not None and is_result(ended, came[1], pieces) and unopened(details, ended, came[1], pieces),
        "work_id": started[1].work_id if started is not None else None,
        "acts": _acts(task, synth, state) if agent_access.owned_by(synth, reader) else [],
        **task_access.standing_of_task(details, synth).seen_by(reader),
    }


async def _rows(session, reader: str, *where) -> list[dict]:
    """The session is one of ``one_moment``. A time can begin or end between two of these queries: the page would mix
    before and after, and name an end it does not show, which counts as seen once the page is opened."""
    task, details, synth = ScheduledTaskRow, ScheduledTaskDetailsRow, AgentInstanceRow
    query = select(task, details, synth).join(details, details.task_id == task.id).join(synth, synth.id == details.instance_id)
    found = (await session.execute(query.where(task.context_mode == SYNTH_CONTEXT_MODE, synth.status != "deleted", *where).order_by(task.created_at.desc(), task.id.desc()))).all()
    task_ids = [row.id for row, _details, _synth in found]
    if not task_ids:
        return []
    newest = await _newest(session, task_ids)
    started = await _newest(session, task_ids, _started())
    came = await _came_last(session, task_ids)
    pieces = await _pieces(session, [beside.work_id for _time_row, beside in [*newest.values(), *started.values(), *came.values()]])
    return [_row(row, given, of, newest.get(row.id), started.get(row.id), came.get(row.id), pieces, reader) for row, given, of in found]


async def of_person(sessions, user_id: str) -> list[dict]:
    """The tasks of the synths a person owns."""
    async with one_moment(sessions) as session:
        return await _rows(session, user_id, schedules_access.owned_by(ScheduledTaskRow, user_id), task_access.holds_task(user_id))


class TimedTaskViews:
    """For whoever reads the task. To others it does not exist."""

    def __init__(self, work: AgentWork) -> None:
        self.work, self._sf = work, work._sf

    async def of_synth(self, *, actor, instance_id: str) -> list[dict]:
        async with one_moment(self._sf) as session:
            await self.work._parent(session, actor, instance_id)
            return await _rows(session, actor.subject_id, ScheduledTaskDetailsRow.instance_id == instance_id, task_access.reads_task(actor.subject_id))

    async def _visible(self, session, actor, task_id: str):
        instance_id = await session.scalar(select(ScheduledTaskDetailsRow.instance_id).where(ScheduledTaskDetailsRow.task_id == task_id))
        if instance_id is None or not await task_access.may_read_task(session, task_id, actor.subject_id):
            raise AgentDenied("Task is unavailable")
        return await self.work._parent(session, actor, instance_id)

    async def get(self, *, actor, task_id: str) -> dict:
        async with one_moment(self._sf) as session:
            parent, _view = await self._visible(session, actor, task_id)
            (row,) = await _rows(session, actor.subject_id, ScheduledTaskRow.id == task_id)
            task, details = await session.get(ScheduledTaskRow, task_id), await session.get(ScheduledTaskDetailsRow, task_id)
            words = {
                "objective": task.prompt,
                "success_criteria": details.done_when or "",
                "sources": await self.work._redact(session, actor, parent, details.sources),
                "responsibility": details.responsibility,
                "review_required": details.review,
                "own_name": details.own_name,
                "given_by": details.given_by,
                "given_at": _date(details.given_at),
            }
        piece = await self.work.get(actor=actor, instance_id=parent.id, work_id=row["work_id"], web_detail=True) if row["work_id"] is not None else None
        return row | words | {"piece": piece}

    async def earlier(self, *, actor, task_id: str, limit: int = 20, cursor: str | None = None, time_id: str | None = None) -> dict:
        """The times before the newest piece and those that made none, newest first; or only the one with this id."""
        time, beside, at = ScheduledTaskRunRow, ScheduledTaskPieceRow, _at()
        scope = (actor.subject_id, task_id, "earlier")
        async with self._sf() as session:
            await self._visible(session, actor, task_id)
            newest = await timed_tasks.newest(session, task_id)
            query = select(time, beside, at).join(beside, beside.occurrence_id == time.id).where(time.task_id == task_id, time.status.not_in(ACTIVE_RUN_STATUSES), or_(beside.work_id.is_(None), beside.work_id != (newest or "")))
            if time_id is not None:
                query = query.where(time.id == time_id)
            if cursor is not None:
                query = query.where(_before(scope, cursor, at, time.id))
            found = (await session.execute(query.order_by(at.desc(), time.id.desc()).limit(limit + 1))).all()
            pieces = await _pieces(session, [piece.work_id for _row_, piece, _at_ in found[:limit]])
            times = [_time(row, piece, pieces) for row, piece, _moment in found[:limit]]
            held = {skip["work_id"] for shown in times if (skip := shown["skipped"]) and skip["work_id"]}
            if held:
                since = dict((await session.execute(select(beside.work_id, at).join(time, time.id == beside.occurrence_id).where(beside.work_id.in_(held)))).all())
                for shown in times:
                    if (skip := shown["skipped"]) and skip["work_id"] in since:
                        # The day of what was still waiting, which can be far below or on the page itself.
                        skip["held_at"] = _date(since[skip["work_id"]])
            position = None
            if len(found) > limit:
                last, _piece, moment = found[limit - 1]
                position = f"{_date(moment)}/{last.id}"
                position += "." + _sign(scope, position)
            return {"times": times, "next_cursor": position}
