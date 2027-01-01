"""What the owner of a synth does to its tasks: make, change, pause, resume, "Run now" and withdraw.

Each act is one transaction that decides on the owner first and then locks in
the one order of all of these: the owner's limit, the Spaces of the files, the
synth, the task, its times, the assignment. An act sent again gets the answer
it got, which names no person: an account can be deleted later.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import select

from deerflow.agent_instances import timed_tasks
from deerflow.agent_instances.contract import AgentConflict, AgentDenied, Refusal
from deerflow.agent_instances.task_name import task_name
from deerflow.agent_instances.timed_pieces import SourceMissing, TimedPieces
from deerflow.agent_instances.work import UNRESOLVED, AgentWork, _date
from deerflow.agent_instances.work_contract import WorkCommand
from deerflow.agent_instances.work_files import derived
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkRow
from deerflow.persistence.scheduled_task_details.model import NewTaskDetails, ScheduledTaskDetailsRow, ScheduledTaskPieceRow
from deerflow.persistence.scheduled_task_details.sql import first_answer, keep_act
from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow
from deerflow.persistence.scheduled_task_runs.projection import date_used_up
from deerflow.persistence.scheduled_tasks import ScheduledTaskQuotaExceeded, ScheduledTaskRepository
from deerflow.persistence.scheduled_tasks.model import SYNTH_CONTEXT_MODE, TERMINAL_TASK_STATUSES, ScheduledTaskRow
from deerflow.persistence.scheduled_tasks.sql import ACTIVE_TASK_STATUSES, _decided_by_the_person
from deerflow.scheduler.schedules import next_run_at, synth_schedule_allowed
from deerflow.utils.file_io import await_drained

_TIMES = ("schedule_type", "schedule_spec", "timezone")
# With these the owner says whether the task runs, so it no longer waits to come back after their account was off.
_DECIDES = frozenset({"pause", "resume", "withdraw"})
# What the assignment calls each field of a task's words.
_WORDS = {"objective": "prompt", "success_criteria": "done_when", "sources": "sources", "responsibility": "responsibility"}


@dataclass(frozen=True)
class Schedules:
    """The host's rules for times, which it also applies to its own tasks. Each refuses in its own words."""

    # (type, spec, zone, now) -> the spec as it is kept, and the first date
    first: Callable[..., Awaitable[tuple[dict, datetime | None]]]
    # (the task as it is, what changes, now) -> the columns to write
    changed: Callable[..., Awaitable[dict]]
    resumed: Callable[..., Awaitable[dict]]


class TimedTasks:
    def __init__(self, work: AgentWork, tasks: ScheduledTaskRepository, schedules: Schedules) -> None:
        self.work, self.tasks, self.schedules = work, tasks, schedules
        self._sf = work._sf

    # ── What every act does ───────────────────────────────────────────────

    async def _owned(self, session, actor, instance_id):
        """The synth, locked, for its owner. Whoever may not see it learns nothing of its tasks."""
        return await self.work._parent(session, actor, instance_id, owner=True, lock=True)

    @staticmethod
    async def _synth_of(session, task_id: str) -> str:
        instance_id = await session.scalar(select(ScheduledTaskDetailsRow.instance_id).where(ScheduledTaskDetailsRow.task_id == task_id))
        if instance_id is None:
            raise AgentDenied("Task is unavailable")
        return instance_id

    async def _act(self, actor, task_id, action, body, perform, *, sources=()) -> dict:
        """Do ``perform`` once for this request, and keep its answer in the same transaction."""
        request = body.model_dump(mode="json", exclude_unset=True)

        async def once() -> dict:
            async with self._sf() as session, session.begin():
                await self.tasks._serialize_owner_quota(session, actor.subject_id)
                instance_id = await self._synth_of(session, task_id)
                await self.work._lock_sources(session, sources)
                parent, _view = await self.work.parent_of_task(session, actor, instance_id, task_id)
                kept = {"instance_id": instance_id, "operation_id": body.operation_id, "actor_id": actor.subject_id, "action": action, "request": request, "task_id": task_id}
                before = await first_answer(session, **kept)
                if before is not None:
                    return before
                (task,) = await session.scalars(select(ScheduledTaskRow).where(ScheduledTaskRow.id == task_id).with_for_update().execution_options(populate_existing=True))
                details = await session.get(ScheduledTaskDetailsRow, task_id, with_for_update=True, populate_existing=True)
                if task.status == "cancelled":
                    raise timed_tasks.task_withdrawn()
                if task.status == "running":
                    # Taken by a poll that has not queued its time yet: without its lease that poll lets go.
                    task.status = "enabled"
                task.lease_owner = task.lease_expires_at = None
                now = datetime.now(UTC)
                more = await perform(session, parent, task, details, now) or {}
                task.updated_at = now
                answer = self._answer(task, details) | more
                await keep_act(session, **kept, result=answer)
                if action in _DECIDES:
                    await _decided_by_the_person(session, task_id)
                return answer

        return await await_drained(once())

    @staticmethod
    def _answer(task, details) -> dict:
        return {"id": task.id, "instance_id": details.instance_id, "revision": details.revision, "status": task.status, "next_run_at": _date(task.next_run_at) if task.next_run_at is not None else None}

    async def _within_limit(self, session, user_id: str) -> None:
        try:
            await self.tasks._check_owner_quota(session, user_id)
        except ScheduledTaskQuotaExceeded as exc:
            raise Refusal(str(exc), reason="limit-reached", limit=exc.limit) from None

    async def _admit_words(self, session, actor, parent, *, repeats, sources=(), held=(), responsibility=None, review=None) -> None:
        policy = await self.work._policy(session, parent)
        self.work._responsibility(policy, responsibility)
        if policy.review_required and review is False and not repeats:
            raise AgentConflict("The adopted policy requires review", reason="review-required")
        await self.work._admit_sources(session, actor, parent, sources, held=held)

    async def _look_for(self, sources, instance_id: str, owner_id: str) -> None:
        try:
            await TimedPieces(self.work)._look_for(sources, instance_id, owner_id)
        except SourceMissing as exc:
            raise Refusal("A file of the task is missing", reason="source-missing", file=exc.file) from None

    @classmethod
    def _not_an_interval(cls, schedule_type: str | None) -> None:
        """Before the host's rules for intervals, which would name a shortest one."""
        if schedule_type == "interval":
            cls._no_more_than_daily(schedule_type, {})

    @staticmethod
    def _no_more_than_daily(schedule_type: str, schedule_spec: dict) -> None:
        if not synth_schedule_allowed(schedule_type, schedule_spec):
            raise Refusal("A synth's task comes once, or at one time of the day.", status=422, reason="too-often")

    # ── The acts ──────────────────────────────────────────────────────────

    async def make(self, *, actor, body) -> dict:
        request, instance_id = body.model_dump(mode="json", exclude_unset=True), body.instance_id
        kept = {"instance_id": instance_id, "operation_id": body.operation_id, "actor_id": actor.subject_id, "action": "make", "request": request}

        async def begun(session):
            await self.work._lock_sources(session, body.sources)
            parent, _view = await self._owned(session, actor, instance_id)
            return parent, await first_answer(session, **kept)

        if body.sources:
            # Files are looked for outside the transaction that writes, and only for the owner.
            async with self._sf() as session, session.begin():
                parent, before = await begun(session)
                if before is not None:
                    return before
                await self.work._admit_sources(session, actor, parent, body.sources)
            await self._look_for(body.sources, instance_id, actor.subject_id)

        async def once() -> dict:
            async with self._sf() as session, session.begin():
                await self.tasks._serialize_owner_quota(session, actor.subject_id)
                parent, before = await begun(session)
                if before is not None:
                    return before
                self._not_an_interval(body.schedule_type)
                spec, next_run_at = await self.schedules.first(body.schedule_type, body.schedule_spec, body.timezone, now=datetime.now(UTC))
                self._no_more_than_daily(body.schedule_type, spec)
                await self._admit_words(session, actor, parent, repeats=body.schedule_type != "once", sources=body.sources, responsibility=body.responsibility, review=body.review_required)
                await self._within_limit(session, actor.subject_id)
                given = NewTaskDetails(
                    given_by=actor.subject_id,
                    instance_id=instance_id,
                    own_name=body.name is not None,
                    done_when=body.success_criteria or None,
                    sources=[source.model_dump() for source in body.sources],
                    responsibility=body.responsibility,
                    review=body.review_required,
                    open_to_everyone=self.work.opened(parent, body.open_to_everyone),
                )
                task_id = f"task-{uuid4().hex}"
                await self.tasks.create(
                    task_id=task_id,
                    user_id=actor.subject_id,
                    thread_id=None,
                    context_mode=SYNTH_CONTEXT_MODE,
                    assistant_id=None,
                    title=body.name or task_name(body.objective),
                    prompt=body.objective,
                    schedule_type=body.schedule_type,
                    schedule_spec=spec,
                    timezone=body.timezone,
                    next_run_at=next_run_at,
                    details=given,
                    words_from=body.words_from,
                    session=session,
                )
                await session.flush()
                answer = self._answer(await session.get(ScheduledTaskRow, task_id), await session.get(ScheduledTaskDetailsRow, task_id))
                await keep_act(session, **kept, task_id=task_id, result=answer)
                return answer

        return await await_drained(once())

    async def change(self, *, actor, task_id: str, body) -> dict:
        changes = body.changes()
        if changes.get("sources"):
            await self._new_files(actor, task_id, body)

        async def perform(session, parent, task, details, now) -> None:
            if details.revision != body.revision:
                raise Refusal("The task changed in the meantime. Read it again before you change it.", reason="task-changed")
            held = details.sources
            words = self._new_words(task, details, changes)
            times = await self._new_times(session, task, {key: changes[key] for key in _TIMES if key in changes}, now)
            review = "review_required" in changes and changes["review_required"] != details.review
            name = self._new_name(task, details, changes)
            if not (words or times or review or name):
                return
            if review:
                details.review = changes["review_required"]
            await self._admit_words(session, actor, parent, repeats=task.schedule_type != "once", sources=words.get("sources", ()), held=held, responsibility=words.get("responsibility"), review=details.review)
            details.revision += 1
            await session.flush()
            if words:
                await self._tell_the_piece(session, actor, task, body.operation_id, words)

        return await self._act(actor, task_id, "change", body, perform, sources=changes.get("sources") or ())

    async def _new_files(self, actor, task_id: str, body) -> None:
        """Look for the files the task did not name before."""
        async with self._sf() as session, session.begin():
            instance_id = await self._synth_of(session, task_id)
            await self.work._lock_sources(session, body.sources)
            parent, _view = await self.work.parent_of_task(session, actor, instance_id, task_id)
            if await first_answer(session, instance_id=instance_id, operation_id=body.operation_id, actor_id=actor.subject_id, action="change", request=body.model_dump(mode="json", exclude_unset=True), task_id=task_id) is not None:
                return
            named = await session.scalar(select(ScheduledTaskDetailsRow.sources).where(ScheduledTaskDetailsRow.task_id == task_id))
            await self.work._admit_sources(session, actor, parent, body.sources, held=named)
        await self._look_for([source for source in body.sources if source.model_dump() not in named], instance_id, actor.subject_id)

    @staticmethod
    def _new_words(task, details, changes) -> dict:
        """Write the words that differ, and return them as an assignment takes them."""
        words = {}
        for key, column in _WORDS.items():
            if key not in changes:
                continue
            row = task if key == "objective" else details
            value = [source.model_dump() for source in changes[key]] if key == "sources" else changes[key]
            if key == "success_criteria":
                value = value or None
            if value != getattr(row, column):
                setattr(row, column, value)
                if column == "done_when":
                    task.done_when_changed_at = datetime.now(UTC)
                words[key] = (value or "") if key == "success_criteria" else changes[key]
        return words

    @staticmethod
    def _new_name(task, details, changes) -> bool:
        if "name" in changes:
            details.own_name = changes["name"] is not None
        title = changes.get("name") or (task.title if details.own_name or not {"name", "objective"} & set(changes) else task_name(task.prompt) or task.title)
        if title == task.title:
            return False
        task.title = title
        return True

    async def _new_times(self, session, task, times: dict, now: datetime) -> bool:
        existing = self.tasks._row_to_dict(task)
        times = {key: value for key, value in times.items() if value != existing[key]}
        if not times:
            return False
        self._not_an_interval(times.get("schedule_type"))
        updates = await self.schedules.changed(existing, times, now=now)
        self._no_more_than_daily(updates.get("schedule_type", task.schedule_type), updates.get("schedule_spec", task.schedule_spec))
        if date_used_up(task) and self._names_the_same_date(existing, existing | updates):
            del updates["next_run_at"]
            updates.pop("status", None)
        if updates.get("status") in ACTIVE_TASK_STATUSES and task.status not in ACTIVE_TASK_STATUSES:
            await self._within_limit(session, task.user_id)
        for key, value in updates.items():
            setattr(task, key, value)
        if task.status == "paused" and task.schedule_type != "once":
            task.next_run_at = None
        return True

    @staticmethod
    def _names_the_same_date(before: dict, after: dict) -> bool:
        """Whether two one-time schedules mean one moment, or one time of the clock in two zones."""

        def moments(schedule):
            moment = next_run_at("once", schedule["schedule_spec"], schedule["timezone"], now=datetime.min.replace(tzinfo=UTC))
            return {moment, moment.astimezone(ZoneInfo(schedule["timezone"])).replace(tzinfo=None)}

        return after["schedule_type"] == "once" and not moments(before).isdisjoint(moments(after))

    async def _tell_the_piece(self, session, actor, task, operation_id: str, words: dict) -> None:
        """Give the newest assignment the new words too, if it rests without a result.

        That closes its question. One that is worked on or done keeps its
        words, and so does one that was made and is about to start. While a
        task for one time is about to run again, that piece will read them.
        """
        work_id = await timed_tasks.last_made(session, task.id)
        if work_id is None or await self._started(session, work_id) != "at rest" or await timed_tasks.gone_on(session, [work_id]):
            return
        row = await session.get(AgentWorkRow, work_id, populate_existing=True)
        if row.status in {"open", "blocked"}:
            await self._command(session, actor, row, "edit", operation_id, **words)

    @staticmethod
    async def _started(session, work_id: str) -> str | None:
        attempts = set(await session.scalars(select(AgentWorkAttemptRow.status).where(AgentWorkAttemptRow.work_id == work_id)))
        return None if not attempts else "working" if attempts & set(UNRESOLVED) else "at rest"

    async def _command(self, session, actor, row, action: str, operation_id: str, **fields) -> None:
        request = WorkCommand(operation_id=derived("task-" + action, row.id, operation_id), expected_revision=row.revision, expected_assignment_revision=row.assignment_revision, action=action, **fields)
        # It is the owner's act on the task: no right of theirs to cancel runs is asked for.
        await self.work._command(session, actor, row.instance_id, row.id, request, can_stop=True)

    async def pause(self, *, actor, task_id: str, body) -> dict:
        async def perform(session, _parent, task, _details, now) -> None:
            if task.status in TERMINAL_TASK_STATUSES:
                raise Refusal("The task has finished, so there is nothing to pause.", reason="task-finished")
            await timed_tasks.end_what_waits(session, [task.id], now=now, error="task-paused")
            task.status = "paused"
            if task.schedule_type != "once":
                task.next_run_at = None

        return await self._act(actor, task_id, "pause", body, perform)

    async def resume(self, *, actor, task_id: str, body) -> dict:
        async def perform(session, _parent, task, details, now) -> None:
            if task.status == "enabled":
                return
            updates = await self.schedules.resumed(self.tasks._row_to_dict(task), now=now)
            if date_used_up(task):
                raise Refusal("The task's only date is used up. Give it a new one to run it again.", reason="task-finished")
            await self._within_limit(session, task.user_id)
            for key, value in updates.items():
                setattr(task, key, value)
            details.off_reason = details.off_at = None

        return await self._act(actor, task_id, "resume", body, perform)

    async def run_now(self, *, actor, task_id: str, body) -> dict:
        async def perform(session, parent, task, _details, now) -> dict:
            await self.work.require_active(session, parent)
            held = await timed_tasks.holds_back(session, task.id)
            if held is not None and held.reason == "working":
                raise Refusal("The task is being worked on, or about to be.", reason="piece-working")
            if held is not None:
                raise Refusal("The task still waits for a person.", reason="piece-waits", because=held.reason)
            if (steps := session.info.get("final_steps")) and await steps.held(session, task, now, trial=True):
                raise Refusal("The task still waits for a person.", reason="piece-waits", because="question")
            time = ScheduledTaskRunRow(id=f"task-run-{uuid4().hex}", task_id=task.id, thread_id=str(uuid4()), scheduled_for=now, trigger="manual", status="queued", launch_accounted=False, created_at=now)
            task.last_occurrence_seq += 1
            time.occurrence_seq = task.last_occurrence_seq
            session.add(time)
            await session.flush()
            session.add(ScheduledTaskPieceRow(occurrence_id=time.id, task_id=task.id, repeats=task.schedule_type != "once", due_at=now, pressed_by=actor.subject_id))
            if task.schedule_type == "once":
                # Its only time is used up, in the commit that makes this one.
                task.next_run_at = None
            return {"occurrence_id": time.id}

        return await self._act(actor, task_id, "run", body, perform)

    async def withdraw(self, *, actor, task_id: str, body) -> dict:
        async def perform(session, _parent, task, details, now) -> None:
            await timed_tasks.end_what_waits(session, [task.id], now=now, error="task-withdrawn")
            work_id = await timed_tasks.last_made(session, task.id)
            if work_id is not None and await self._started(session, work_id) is not None:
                row = await session.get(AgentWorkRow, work_id, populate_existing=True)
                if row.status in {"open", "blocked"}:
                    await self._command(session, actor, row, "cancel", body.operation_id)
            task.status, task.next_run_at = "cancelled", None
            details.withdrawn_by, details.withdrawn_at = actor.subject_id, now

        return await self._act(actor, task_id, "withdraw", body, perform)

    async def runs_to_stop(self, task_id: str) -> list[str]:
        """The runs of a withdrawn task that still have to end. Its owner withdrew it, so the host asks them to."""
        attempt, piece, task = AgentWorkAttemptRow, ScheduledTaskPieceRow, ScheduledTaskRow
        query = select(attempt.run_id).join(piece, piece.work_id == attempt.work_id).join(task, task.id == piece.task_id)
        async with self._sf() as session:
            return list(await session.scalars(query.where(task.id == task_id, task.status == "cancelled", attempt.status == "stopping", attempt.run_id.is_not(None))))
