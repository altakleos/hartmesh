"""The closed tasks of others at a synth, as its owner sees them: a person, two moments and a state for each.

The owner cannot read them. So nothing here returns a word, a name, a file, a
question or a conversation of one, and its id opens nothing. They can stop one
that is worked on. Only what is under way, waits or did not finish is listed.

What the owner stops is the very work they were shown. The list gives each a
key that says nothing by itself, and Stop has to bring it: a late or repeated
one never reaches work that began afterwards.
"""

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import func, not_, select

from deerflow.access import synths as agent_access
from deerflow.access import tasks as task_access
from deerflow.agent_instances.contract import AgentConflict, AgentDenied, Refusal
from deerflow.agent_instances.timed_task_views import _ORDERS, _pieces
from deerflow.agent_instances.work import UNRESOLVED, AgentWork, _date
from deerflow.agent_instances.work_contract import WorkCommand
from deerflow.agent_instances.work_files import derived
from deerflow.agent_instances.work_states import InvalidPosition, _before, _sign
from deerflow.persistence.agent_instances.human_input import HumanInputRequestRow
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkEventRow, AgentWorkRow
from deerflow.spaces.contract import PrincipalRef
from deerflow.utils.file_io import await_drained

# What a stop reaches. One that got stuck is sent again with the same key, also by whoever owns the synth by then.
_CAN_END = frozenset({"starting", "running", "stopping"})
_NOT_RESUMED = frozenset({"answered", "changes", "changed"})
# A page can end with a task that the list leaves out, so its position is not readable. Like every other it ends with the process.
_POSITIONS = Fernet(Fernet.generate_key())


def _opened(cursor: str) -> str:
    try:
        return _POSITIONS.decrypt(cursor.encode()).decode()
    except InvalidToken:
        raise InvalidPosition from None


def work_key(attempt_id: str) -> str:
    return derived("work-of-others", attempt_id)


def _stands(piece, answered_at, asked_at):
    """How it stands and since when, or None for what is over."""
    work, attempt = piece.work, piece.attempt
    if attempt is not None and attempt.status in UNRESOLVED:
        # Work whose outcome is still being checked is not lost from the list.
        return (attempt.status, None) if attempt.status in {"starting", "stopping"} else ("working", attempt.created_at)
    state = piece.state(None)
    if state == "question":
        return "waiting", asked_at
    if state == "review":
        return "waiting", work.updated_at
    if state == "stopped":
        return None
    if attempt is None and state in {"changed", "no_report"} and work.status != "blocked":
        return "not-started", None
    if state in _NOT_RESUMED:
        return "not-resumed", answered_at
    if work.status == "blocked":
        # Asked before questions had a row of their own.
        return "waiting", work.updated_at
    return "did-not-finish", attempt.settled_at if attempt is not None else None


async def _found(session, instance_id, owner_id, *where, limit: int) -> tuple[list[dict], AgentWorkRow | None]:
    """The newest of them, in the same few queries for each number, and the last one looked at if there are more."""
    work, event, question = AgentWorkRow, AgentWorkEventRow, HumanInputRequestRow
    query = select(work.id).join(AgentInstanceRow, AgentInstanceRow.id == work.instance_id).where(work.instance_id == instance_id, work.status.not_in(("completed", "cancelled")), *where)
    ids = list(await session.scalars(query.where(not_(task_access.reads(owner_id))).order_by(work.created_at.desc(), work.id.desc()).limit(limit + 1)))
    more, ids = len(ids) > limit, ids[:limit]
    pieces = await _pieces(session, ids)
    answers = select(event.work_id, func.max(event.created_at)).where(event.work_id.in_(ids), event.action.in_(("human_response", *_ORDERS))).group_by(event.work_id)
    answered = dict((await session.execute(answers)).tuples().all())
    asked = dict((await session.execute(select(question.work_id, func.max(question.created_at)).where(question.work_id.in_(ids), question.state != "closed").group_by(question.work_id))).tuples().all())
    told = []
    for work_id in ids:
        row, attempt = pieces[work_id].work, pieces[work_id].attempt
        stands = _stands(pieces[work_id], answered.get(work_id), asked.get(work_id))
        if stands is not None:
            state, at = stands
            key = work_key(attempt.id) if attempt is not None and attempt.status in _CAN_END else None
            told.append({"id": row.id, "giver_id": row.giver_id or row.creator_id, "given_at": _date(row.created_at), "state": state, "at": _date(at) if at is not None else None, "attempt": key})
    return told, pieces[ids[-1]].work if more else None


class OthersTasks:
    def __init__(self, work: AgentWork) -> None:
        self.work, self._sf = work, work._sf

    async def _owned(self, session, actor, instance_id, *, lock=False) -> None:
        """Nobody but the owner is told that there is such a list."""
        _synth, view = await self.work._parent(session, actor, instance_id, lock=lock)
        if not agent_access.manages(view.access):
            raise AgentDenied("Task is unavailable")

    async def list(self, *, actor, instance_id, limit: int = 50, cursor: str | None = None) -> dict:
        """A page of them. It can be shorter than ``limit`` although more follow: what is over is left out after reading."""
        scope = (actor.subject_id, instance_id, "others-tasks")
        behind = (_before(scope, _opened(cursor), AgentWorkRow.created_at),) if cursor is not None else ()
        async with self._sf() as session:
            await self._owned(session, actor, instance_id)
            told, last = await _found(session, instance_id, actor.subject_id, *behind, limit=limit)
        position = f"{_date(last.created_at)}/{last.id}" if last is not None else None
        return {"tasks": told, "next_cursor": _POSITIONS.encrypt(f"{position}.{_sign(scope, position)}".encode()).decode() if position else None}

    async def owner(self, instance_id) -> PrincipalRef | None:
        async with self._sf() as session:
            owner_id = await session.scalar(select(AgentInstanceRow.owner_id).where(AgentInstanceRow.id == instance_id))
        return PrincipalRef("human", owner_id) if owner_id else None

    async def under_way(self, *, actor, instance_id) -> dict:
        """The synth's name, whether it works on something its owner cannot read, and all the owner could end: only ids and keys, never shown to anybody."""
        async with self._sf() as session:
            await self._owned(session, actor, instance_id)
            work, attempt = AgentWorkRow, AgentWorkAttemptRow
            query = select(work.id, attempt.id, task_access.reads(actor.subject_id)).join(attempt, attempt.work_id == work.id).join(AgentInstanceRow, AgentInstanceRow.id == work.instance_id)
            query = query.where(work.instance_id == instance_id, attempt.status.in_(_CAN_END)).order_by(work.created_at, work.id)
            name = await session.scalar(select(AgentInstanceRow.name).where(AgentInstanceRow.id == instance_id))
            found = (await session.execute(query)).all()
            return {"name": name, "unread": any(not readable for _work, _attempt, readable in found), "work": [{"work_id": work_id, "key": work_key(attempt_id)} for work_id, attempt_id, _readable in found]}

    async def stop(self, *, actor, instance_id, work_id, operation_id, key, can_stop, opened=False) -> tuple[dict | None, str]:
        """Ask the work with this key to end. Returns the task as it now stands, and the attempt whose run is to be cancelled.

        ``opened``: also one the owner can read by now. Their right to end it is the synth's, and nothing of the task is returned.
        """

        async def perform():
            async with self._sf() as session, session.begin():
                await self.work.agents._reserve_writer(session)
                await self._owned(session, actor, instance_id, lock=True)
                row = await session.scalar(select(AgentWorkRow).where(AgentWorkRow.id == work_id, AgentWorkRow.instance_id == instance_id))
                attempts = list(await session.scalars(select(AgentWorkAttemptRow).where(AgentWorkAttemptRow.work_id == work_id))) if row is not None else []
                attempt = next((one for one in attempts if work_key(one.id) == key), None)
                if attempt is None:
                    raise AgentDenied("Task is unavailable")
                if not opened and await task_access.may_read(session, work_id, actor.subject_id):
                    raise Refusal("You can open this task now, and stop it there.", reason="task-open")
                if not can_stop:
                    raise Refusal("You are not allowed to stop work.", status=403, reason="stop-not-allowed")
                found = [] if opened else (await _found(session, instance_id, actor.subject_id, AgentWorkRow.id == work_id, limit=1))[0]
                if attempt.status not in _CAN_END:
                    if any(one.status in UNRESOLVED for one in attempts if one is not attempt):
                        raise Refusal("That work has ended, and newer work is running.", reason="newer-work")
                    raise Refusal("That work has already ended.", reason="already-ended")
                if not found and not opened:
                    raise AgentDenied("Task is unavailable")
                event = AgentWorkEventRow
                before = await session.scalar(select(event).where(event.instance_id == instance_id, event.operation_id == operation_id))
                if before is not None and (before.work_id, before.action, before.actor_id, before.request.get("attempt_id")) != (work_id, "stop", actor.subject_id, attempt.id):
                    raise AgentConflict("Operation identity belongs to another request", reason="operation-mismatch")
                if attempt.status != "stopping":
                    request = WorkCommand(action="stop", operation_id=operation_id, attempt_id=attempt.id, expected_revision=row.revision, expected_assignment_revision=row.assignment_revision)
                    await self.work._command(session, actor, instance_id, work_id, request, can_stop=True, unread=True)
                return {**found[0], "state": "stopping", "at": None} if found else None, attempt.id

        return await await_drained(perform())
