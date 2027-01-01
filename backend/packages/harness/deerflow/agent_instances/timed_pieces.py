"""What one time of a synth's task makes: an assignment, its start, and nothing twice.

The time (``scheduled_task_runs``), the assignment and its attempt commit apart,
so whoever starts one can be gone between any two of them. Every identity here
therefore follows from the time: whoever comes next finds what is there and
goes on with it. Each write names the claim it was made under and is refused
once another claim has the time.
"""

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import PurePosixPath
from typing import Any

from sqlalchemy import and_, delete, exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from deerflow.access import schedules as schedules_access
from deerflow.access import tasks as task_access
from deerflow.agent_instances import timed_tasks
from deerflow.agent_instances.contract import AgentConflict, AgentDenied, InstanceIdentity, ResidentFilesBusy
from deerflow.agent_instances.service import AgentInstances
from deerflow.agent_instances.work import UNRESOLVED, AgentWork
from deerflow.agent_instances.work_contract import DelegateWork, WorkSource
from deerflow.agent_instances.work_execution_contract import ActivateWork
from deerflow.agent_instances.work_files import company_shared_space, derived, in_company_shared
from deerflow.persistence.agent_instances.model import AgentConversationRow, AgentInstanceRow
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkEventRow, AgentWorkRow
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.scheduled_task_details.model import ScheduledTaskDetailsRow, ScheduledTaskPieceRow
from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow
from deerflow.persistence.scheduled_task_runs.notices import time_ended
from deerflow.persistence.scheduled_task_runs.projection import account_launch
from deerflow.persistence.scheduled_task_runs.sql import ScheduledTaskRunRepository, _launch_lease_is_alive
from deerflow.persistence.scheduled_tasks.model import TERMINAL_RUN_STATUSES, ScheduledTaskRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.runtime.runs.terminal import TERMINAL_STATUSES
from deerflow.scheduler.runtime import ScheduledLaunchClaim
from deerflow.scheduler.schedules import UNSCHEDULABLE_ERROR_PREFIX
from deerflow.spaces.contract import PrincipalRef, SpaceConflict, SpaceDenied
from deerflow.spaces.filesystem import FilesystemUnavailable
from deerflow.utils.file_io import await_drained

logger = logging.getLogger(__name__)

# A start can be lost before a run exists. After so many the time has failed.
MAX_STARTS = 3
_READS = 3

# The status of a time after each outcome of its work; every other one failed.
_ENDS = {"result": "success", "question": "success", "stopped": "interrupted"}
_SETTLED_BY = ("attempt_settled", "attempt_contained", "reconcile_attempt")


class ClaimLost(Exception):
    """Another claim has the time now, or nobody waits for it any more."""


class SourceMissing(AgentDenied):
    """The task names a file that is gone, so trying again would not help."""

    def __init__(self, file: str) -> None:
        self.file = file
        super().__init__("A file of the task is missing", reason="source-missing")


class _TaskChanged(Exception):
    """The words, files or times changed after they were read."""


@dataclass(frozen=True)
class TimedStart:
    """The next start of a time's assignment. With a ``run_id`` it has happened."""

    instance_id: str
    work_id: str
    request: ActivateWork
    run_id: str | None = None
    thread_id: str | None = None


def _attempt_of(piece):
    return and_(AgentWorkAttemptRow.work_id == piece.work_id, AgentWorkAttemptRow.activation_id == piece.activation_id)


async def starts_again(session: AsyncSession, attempt: AgentWorkAttemptRow) -> bool:
    """Whether this start was made for a time and lost before its run: the time goes on and makes another, or tells why not."""
    if not timed_tasks.SYNTH_TASKS_READY or attempt.run_id is not None:
        return False
    occurrence_id = await session.scalar(select(ScheduledTaskPieceRow.occurrence_id).where(ScheduledTaskPieceRow.work_id == attempt.work_id))
    return occurrence_id is not None and attempt.activation_id in {_start_id(occurrence_id, number) for number in range(MAX_STARTS)}


def _start_id(occurrence_id: str, number: int) -> str:
    return derived("task-start", occurrence_id, str(number))


class TimedPieces:
    def __init__(self, work: AgentWork | None, *, sessions: async_sessionmaker[AsyncSession] | None = None) -> None:
        """While the storage of synths is off there is no ``work``: then only ``recover`` can be asked, with ``sessions``."""
        self.work = work
        self._sf = work._sf if work is not None else sessions

    @staticmethod
    async def _locked(session: AsyncSession, occurrence_id: str):
        """The task, the time and its record, in the order every writer takes them."""
        task_id = await session.scalar(select(ScheduledTaskRunRow.task_id).where(ScheduledTaskRunRow.id == occurrence_id))
        task = await ScheduledTaskRunRepository._lock_task(session, task_id) if task_id is not None else None
        time = await session.get(ScheduledTaskRunRow, occurrence_id, with_for_update=True, populate_existing=True)
        piece = await session.get(ScheduledTaskPieceRow, occurrence_id, with_for_update=True, populate_existing=True)
        if task is None or time is None or piece is None:
            raise ClaimLost
        return task, time, piece

    async def _claimed(self, session: AsyncSession, claim: ScheduledLaunchClaim):
        task, time, piece = await self._locked(session, claim.occurrence_id)
        if (time.status, time.lease_owner, time.attempt_count) != ("launching", claim.lease_owner, claim.attempt_count):
            raise ClaimLost
        return task, time, piece

    async def _allowed(self, session: AsyncSession, claim: ScheduledLaunchClaim, owner_id: str):
        """The same, while the task is still on and still the owner's, and so is the synth."""
        task, time, piece = await self._claimed(session, claim)
        details = await session.get(ScheduledTaskDetailsRow, task.id, populate_existing=True)
        synth_owner = await session.scalar(select(AgentInstanceRow.owner_id).where(AgentInstanceRow.id == details.instance_id))
        # A start by hand is its presser's, also when it is made again.
        if not schedules_access.may_launch(task, owner_id, synth_owner, time.trigger, piece.pressed_by):
            raise AgentDenied("The task has another owner now", reason="not-owner")
        if task.status == "cancelled" or (task.status == "paused" and time.trigger != "manual"):
            unschedulable = task.status == "paused" and (task.last_error or "").startswith(UNSCHEDULABLE_ERROR_PREFIX)
            raise AgentDenied("The task was turned off", reason="schedule-invalid" if unschedulable else "task-off")
        return task, time, piece, details

    async def make(self, claim: ScheduledLaunchClaim, *, owner_id: str) -> None:
        """Make the assignment of this time, unless it has one: then its words stay as they are."""
        occurrence_id = claim.occurrence_id
        work_id = derived("task-piece", occurrence_id)
        for _ in range(_READS):
            async with self._sf() as session:
                query = (
                    select(ScheduledTaskRow, ScheduledTaskDetailsRow, ScheduledTaskPieceRow)
                    .join(ScheduledTaskDetailsRow, ScheduledTaskDetailsRow.task_id == ScheduledTaskRow.id)
                    .join(ScheduledTaskPieceRow, ScheduledTaskPieceRow.task_id == ScheduledTaskRow.id)
                )
                found = (await session.execute(query.where(ScheduledTaskPieceRow.occurrence_id == occurrence_id))).one_or_none()
            if found is None:
                raise ClaimLost
            task, given, piece = found
            if piece.work_id is not None:
                return
            fields: dict[str, Any] = {"operation_id": derived("task-give", occurrence_id), "objective": task.prompt, "success_criteria": given.done_when or ""}
            if given.sources:
                fields["sources"] = [WorkSource.model_validate(source) for source in given.sources]
                await self._look_for(fields["sources"], given.instance_id, owner_id)
            if given.responsibility is not None:
                fields["responsibility"] = given.responsibility
            # As the task is now: it can have changed since the time was queued.
            repeats = task.schedule_type != "once"
            if given.review is not None and not repeats:
                fields["review_required"] = given.review

            async def admission(session: AsyncSession, revision: int = given.revision, repeats: bool = repeats) -> None:
                task, _time, piece, details = await self._allowed(session, claim, owner_id)
                if details.revision != revision:
                    raise _TaskChanged
                held = await timed_tasks.holds_back(session, task.id, besides=occurrence_id)
                if held is not None and held.ends(repeats=task.schedule_type != "once"):
                    raise AgentConflict("The time may not start any more", reason="held")
                piece.work_id, piece.activation_id, piece.repeats = work_id, _start_id(occurrence_id, piece.starts), repeats
                if task.schedule_type == "once" and task.next_run_at is None:
                    # Its date left with this time. One it was given since is still to come.
                    task.status = "completed"

            try:
                actor = PrincipalRef("human", owner_id)
                await self.work.delegate(actor=actor, instance_id=given.instance_id, request=DelegateWork(**fields), admission=admission, timed_work_id=work_id, review_never=repeats)
            except _TaskChanged:
                continue
            return
        raise AgentConflict("The task kept changing while it was read", reason="task-changed")

    async def goes_on(self, claim: ScheduledLaunchClaim, *, owner_id: str) -> TimedStart | None:
        """The start that resumes the task's newest work, if this is the time of a one-time task and that work waits for "Resume".

        With it the time is used up (``timed_tasks.use_up_date``), so nothing of the time is left once the attempt is written.
        """

        async def perform() -> TimedStart | None:
            async with self._sf() as session, session.begin():
                await self.work.agents._reserve_writer(session)
                task_id = await session.scalar(select(ScheduledTaskPieceRow.task_id).where(ScheduledTaskPieceRow.occurrence_id == claim.occurrence_id))
                held = await timed_tasks.holds_back(session, task_id, besides=claim.occurrence_id)
                task, _time, piece, details = await self._allowed(session, claim, owner_id)
                if task.schedule_type != "once" or piece.work_id is not None or held is None or held.reason not in timed_tasks.GOES_ON:
                    return None
                row = await self.work._row(session, details.instance_id, held.by, reader=None)
                request = ActivateWork(operation_id=_start_id(claim.occurrence_id, 0), expected_revision=row.revision, expected_assignment_revision=row.assignment_revision)
                return TimedStart(details.instance_id, held.by, request)

        return await await_drained(perform())

    def goes_on_admission(self, claim: ScheduledLaunchClaim, *, owner_id: str) -> Callable[[AsyncSession], Awaitable[None]]:
        """``start_admission`` for ``goes_on``: asked again in the same transaction, it finds the time used up by that itself."""
        asked: AsyncSession | None = None

        async def admission(session: AsyncSession) -> None:
            nonlocal asked
            if session is not asked:
                await self._allowed(session, claim, owner_id)
                asked = session

        return admission

    async def _look_for(self, sources: list[WorkSource], instance_id: str, owner_id: str) -> None:
        """Refuse the first file that is gone. A file elsewhere is not looked at: ``delegate`` refuses it."""
        agents = self.work.agents
        async with self._sf() as session:
            row = await session.get(AgentInstanceRow, instance_id)
            shared = await company_shared_space(session)
        synth = InstanceIdentity.from_row(row)
        if agents.files_moving is not None and await agents.files_moving(synth):
            raise ResidentFilesBusy(synth.name)
        for source in sources:
            if source.space_id == synth.home_id:
                reader = synth.principal
            elif in_company_shared(shared, source.space_id, source.path):
                reader = PrincipalRef("human", owner_id)
            else:
                continue
            try:
                await agents.files.entry_stat(actor=reader, space_id=source.space_id, path=source.path, controller_admission=None)
            except (FileNotFoundError, NotADirectoryError):
                raise SourceMissing(PurePosixPath(source.path).name) from None
            except SpaceDenied:
                continue
            except (SpaceConflict, FilesystemUnavailable) as exc:
                raise ResidentFilesBusy(synth.name) from exc

    async def next_start(self, claim: ScheduledLaunchClaim, *, owner_id: str) -> TimedStart:
        """The start to ask for: the one under way, or a new one if that was lost before its run."""

        async def perform() -> TimedStart:
            async with self._sf() as session, session.begin():
                await self.work.agents._reserve_writer(session)
                _task, _time, piece, details = await self._allowed(session, claim, owner_id)
                attempt = await session.scalar(select(AgentWorkAttemptRow).where(_attempt_of(piece)))
                if attempt is not None and attempt.run_id is None and attempt.status not in UNRESOLVED:
                    if piece.starts + 1 >= MAX_STARTS:
                        raise AgentConflict("Every start was lost before a run existed", reason="run-never-started")
                    piece.starts += 1
                    piece.activation_id = _start_id(piece.occurrence_id, piece.starts)
                    attempt = None
                if attempt is not None:
                    return TimedStart(details.instance_id, piece.work_id, ActivateWork.model_validate(attempt.request), attempt.run_id, attempt.thread_id)
                row = await self.work._row(session, details.instance_id, piece.work_id, reader=None)
                request = ActivateWork(operation_id=piece.activation_id, expected_revision=row.revision, expected_assignment_revision=row.assignment_revision)
                return TimedStart(details.instance_id, piece.work_id, request)

        return await await_drained(perform())

    async def run_of(self, claim: ScheduledLaunchClaim) -> dict[str, str] | None:
        """The run this time started, if there is one, whatever became of its task since.

        Refuses to say while an attempt is not settled and its run is not
        known: that may be at work, so the time neither ends nor waits.
        """
        async with self._sf() as session, session.begin():
            try:
                _task, _time, piece = await self._claimed(session, claim)
            except ClaimLost:
                return None
            attempt = await session.scalar(select(AgentWorkAttemptRow).where(_attempt_of(piece)))
            if attempt is not None and attempt.run_id is None and attempt.status in UNRESOLVED:
                raise AgentConflict("The start is not settled")
            return {"run_id": attempt.run_id, "thread_id": attempt.thread_id} if attempt is not None and attempt.run_id is not None else None

    async def paused_first(self, occurrence_id: str) -> bool:
        """Whether the synth was paused before the work of this time began. Each step of a start refuses that in its own words."""
        piece, details = ScheduledTaskPieceRow, ScheduledTaskDetailsRow
        paused = select(piece.occurrence_id).join(details, details.task_id == piece.task_id).join(AgentInstanceRow, AgentInstanceRow.id == details.instance_id)
        began = exists(select(AgentWorkAttemptRow.id).where(AgentWorkAttemptRow.work_id == piece.work_id))
        async with self._sf() as session:
            return await session.scalar(paused.where(piece.occurrence_id == occurrence_id, AgentInstanceRow.status != "active", ~began)) is not None

    def start_admission(self, claim: ScheduledLaunchClaim, *, owner_id: str) -> Callable[[AsyncSession], Awaitable[None]]:
        """What must still be true in the transaction that writes the attempt."""

        async def admission(session: AsyncSession) -> None:
            _task, time, piece, _details = await self._allowed(session, claim, owner_id)
            time.thread_id = await session.scalar(select(AgentConversationRow.thread_id).where(AgentConversationRow.work_id == piece.work_id))

        return admission

    async def discard(self, occurrence_id: str, *, claim: ScheduledLaunchClaim | None = None) -> bool:
        """Take back an assignment that never started, with its conversation.

        Under a ``claim``, or in the queue while the storage is off, the time
        goes on waiting and reads the task again; any other must have ended.
        An attempt keeps all of it.
        """

        async def perform() -> bool:
            async with self._sf() as session, session.begin():
                await AgentInstances._reserve_writer(session)
                work_id = await session.scalar(select(ScheduledTaskPieceRow.work_id).where(ScheduledTaskPieceRow.occurrence_id == occurrence_id))
                if work_id is None:
                    return False
                thread_id = await session.scalar(select(AgentConversationRow.thread_id).where(AgentConversationRow.work_id == work_id))
                await session.execute(select(ThreadMetaRow).where(ThreadMetaRow.thread_id == thread_id).with_for_update())
                instance_id = select(AgentWorkRow.instance_id).where(AgentWorkRow.id == work_id).scalar_subquery()
                await session.execute(select(AgentInstanceRow).where(AgentInstanceRow.id == instance_id).with_for_update())
                task, time, piece = await (self._claimed(session, claim) if claim is not None else self._locked(session, occurrence_id))
                waits = claim is not None or (self.work is None and time.status == "queued")
                if piece.work_id != work_id or not (waits or time.status in TERMINAL_RUN_STATUSES):
                    return False
                if await session.scalar(select(AgentWorkAttemptRow.id).where(AgentWorkAttemptRow.work_id == work_id).limit(1)) is not None:
                    return False
                await session.execute(delete(AgentWorkEventRow).where(AgentWorkEventRow.work_id == work_id))
                await session.execute(delete(AgentConversationRow).where(AgentConversationRow.work_id == work_id))
                await session.execute(delete(ThreadMetaRow).where(ThreadMetaRow.thread_id == thread_id))
                await session.execute(delete(AgentWorkRow).where(AgentWorkRow.id == work_id))
                piece.work_id = piece.activation_id = None
                if waits and task.schedule_type == "once" and task.status == "completed":
                    task.status = "enabled"
                return True

        return await await_drained(perform())

    async def recover(self, *, now: datetime, everything: bool = True, limit_seconds: int | None = None) -> set[str]:
        """Bring each open time to where its attempt is, and take back what was given up.

        What was given up is looked for among the times of the last hour, or
        with ``everything`` in the whole history: once after each start.

        A time ends when its attempt is settled, which only the synth's own
        records say. Each row has its own transaction, so a damaged one holds
        up no other. Returns the runs that worked for longer than
        ``limit_seconds`` and still have to end.

        While the storage of synths is off nothing can work, and nobody settles
        an attempt: a time that has one ends for that and gives its place back.
        The storage is turned off only by a restart, so no run is left either.
        """
        too_long = set()
        piece, time = ScheduledTaskPieceRow, ScheduledTaskRunRow
        started = exists(select(AgentWorkAttemptRow.id).where(AgentWorkAttemptRow.work_id == piece.work_id))
        async with self._sf() as session:
            query = select(piece.occurrence_id, time.status).join(time, time.id == piece.occurrence_id)
            given_up = and_(time.status.in_(TERMINAL_RUN_STATUSES), piece.work_id.is_not(None), ~started)
            if not everything:
                given_up = and_(given_up, time.finished_at > now - timedelta(hours=1))
            began = and_(time.status == "queued", piece.work_id.is_not(None), self.work is None)
            rows = (await session.execute(query.where(or_(time.status.in_(("launching", "running")), given_up, began)))).all()
        for occurrence_id, status in rows:
            try:
                if status in {"launching", "running"} or (not await self.discard(occurrence_id) and status == "queued"):
                    run_id = await self._follow(occurrence_id, now=now, limit_seconds=limit_seconds)
                    if run_id is not None:
                        too_long.add(run_id)
            except ClaimLost:
                continue
            except Exception:
                logger.exception("Could not settle the scheduled time %s of a synth's task", occurrence_id)
        return too_long

    async def _follow(self, occurrence_id: str, *, now: datetime, limit_seconds: int | None = None) -> str | None:
        """Read one time from its attempt. Returns the run that must end because it took too long."""

        async def perform() -> str | None:
            async with self._sf() as session, session.begin():
                await AgentInstances._reserve_writer(session)
                return await self.read(session, occurrence_id, now=now, limit_seconds=limit_seconds, storage_off=self.work is None)

        return await await_drained(perform())

    @classmethod
    async def read(cls, session: AsyncSession, occurrence_id: str, *, now: datetime, limit_seconds: int | None = None, storage_off: bool = False) -> str | None:
        """``_follow`` in the caller's transaction, which writes and has locked no row after the synth's."""
        # An attempt is settled under the piece's row too: of the limit
        # and the end, the second one sees the first.
        task, time, piece = await cls._locked(session, occurrence_id)
        if time.status in TERMINAL_RUN_STATUSES or (time.status == "launching" and await _launch_lease_is_alive(session, time.lease_expires_at)):
            return None
        attempt = await session.scalar(select(AgentWorkAttemptRow).where(_attempt_of(piece)))
        if time.status == "queued" and (attempt is None or not storage_off):
            return None
        too_long = await cls._bring(session, task, time, piece, attempt, now=now, limit_seconds=limit_seconds, storage_off=storage_off)
        if time.status in TERMINAL_RUN_STATUSES:
            await time_ended(session, task, time, piece)
        return too_long

    @classmethod
    async def _bring(cls, session: AsyncSession, task, time, piece, attempt, *, now: datetime, limit_seconds: int | None, storage_off: bool) -> str | None:
        """Write into a time, which these locked rows are, what its attempt says of it."""
        time.lease_owner = time.lease_expires_at = None
        given_up = storage_off and attempt is not None and (attempt.run_id is None or attempt.status in UNRESOLVED)
        if (time.status == "launching") if attempt is None else (attempt.contained_reason == "run-never-started" and not given_up):
            if attempt is not None and not task_access.requested_by(attempt.requester_id, task.user_id):
                # Lost for an owner who gave the synth away since: as what waited then, it ends.
                piece.outcome, time.status, time.error, time.finished_at = "stopped", "interrupted", "owner-changed", now
                return None
            # Whoever started it is gone. The next claim goes on from what is there.
            time.status = "queued"
            return None
        if attempt is None:
            piece.outcome, time.status, time.error, time.finished_at = "error", "failed", "attempt-missing", now
            piece.ended_at = piece.ended_at or now
            return None
        started_at = attempt.created_at.replace(tzinfo=attempt.created_at.tzinfo or UTC)
        too_long = None
        if given_up:
            piece.outcome, time.status, time.error, time.finished_at = "paused", "failed", "provider_paused", now
            piece.ended_at = piece.ended_at or now
        elif attempt.status in UNRESOLVED:
            # It may work, also when it is uncertain or its run is not known
            # yet, so the time keeps its place.
            time.status = "running"
            late = limit_seconds is not None and attempt.run_id is not None and now - started_at > timedelta(seconds=limit_seconds)
            if late and piece.limit_at is None and attempt.status != "stopping" and not await cls._run_is_over(session, attempt):
                piece.limit_at, piece.limit_seconds = now, limit_seconds
            if piece.limit_at is not None:
                too_long = attempt.run_id
        else:
            piece.outcome = await cls._outcome(session, piece, attempt)
            time.status = _ENDS.get(piece.outcome, "failed")
            time.error = None if time.status == "success" else attempt.contained_reason or piece.outcome
            if piece.outcome == "no_report" and (steps := session.info.get("final_steps")):
                previous = await steps.before_delivery(session, task, time)
                if previous is not None:
                    time.status, time.error = "interrupted", None
                    task.last_run_id, task.last_thread_id, task.last_error = previous
            time.finished_at = attempt.settled_at or now
            piece.ended_at = piece.ended_at or time.finished_at
        time.run_id, time.thread_id = attempt.run_id, attempt.thread_id
        time.started_at = time.started_at or started_at
        if attempt.run_id is not None:
            account_launch(task, time, attempt.run_id)
        return too_long

    @staticmethod
    async def _run_is_over(session: AsyncSession, attempt: AgentWorkAttemptRow) -> bool:
        """Whether only the end of the attempt is still to be written: then it is not at work any more."""
        return await session.scalar(select(RunRow.status).where(RunRow.run_id == attempt.run_id)) in TERMINAL_STATUSES

    @staticmethod
    async def _outcome(session: AsyncSession, piece: ScheduledTaskPieceRow, attempt: AgentWorkAttemptRow) -> str:
        """How the work of a time ended, by the assignment as it stood when its attempt was settled.

        Not as it stands now: a person can have answered, reopened or resumed
        it before anybody looked.
        """
        event = AgentWorkEventRow
        of_attempt = event.work_id == attempt.work_id, event.request["attempt_id"].as_string() == attempt.id
        end = await session.scalar(select(event).where(*of_attempt, event.action.in_(_SETTLED_BY)).order_by(event.revision.desc()).limit(1))
        stood = end.result["status"] if end is not None else None
        if stood in {"submitted", "completed"}:
            return "result"
        if stood == "blocked":
            return "question"
        if piece.limit_at is not None:
            return "time_limit"
        if end is not None:
            start = select(event.revision).where(event.work_id == attempt.work_id, event.operation_id == attempt.activation_id).scalar_subquery()
            by_a_person = select(event.id).where(event.work_id == attempt.work_id, event.action.in_(("stop", "edit", "cancel")), event.revision > start, event.revision < end.revision)
            if await session.scalar(by_a_person.limit(1)) is not None:
                return "stopped"
        if attempt.contained_reason == "lifecycle" or piece.outcome == "paused":
            return "paused"
        return "no_report" if attempt.status == "succeeded" else "error"
