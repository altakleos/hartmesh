from __future__ import annotations

import hashlib
import logging
from collections.abc import Collection, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, case, delete, exists, func, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from deerflow.access import schedules as schedules_access
from deerflow.agent_instances.task_name import task_name
from deerflow.config.scheduler_config import DEFAULT_MAX_ACTIVE_TASKS_PER_USER
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.run import RunRepository
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.scheduled_task_details.model import NEW_OWNER, NewTaskDetails, ScheduledTaskDetailsRow, ScheduledTaskPieceRow
from deerflow.persistence.scheduled_task_runs.finalization import FinalizationObserver, automatic_runs_used, end_condition_reached, finalize_occurrence, finish_task_at_end_condition, is_host_pause_marker, utc
from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow
from deerflow.persistence.scheduled_task_runs.notices import WebNoticeObserver, changes_failure_mark, observe_web_notice, record_failure, record_pause
from deerflow.persistence.scheduled_task_runs.projection import account_launch, can_project, date_used_up, keeps_pause, run_metadata_links_occurrence, run_metadata_matches_occurrence
from deerflow.persistence.scheduled_task_runs.retirement import EXECUTION_RETIREMENT_PENDING, holds_occurrence, retirement_pending
from deerflow.persistence.scheduled_tasks.model import (
    ACTIVE_RUN_STATUSES,
    ALL_CONTEXT_MODES,
    ONCE_TASK_STATUS_BY_RUN_STATUS,
    RUN_CONTEXT_MODES,
    SYNTH_CONTEXT_MODE,
    TERMINAL_RUN_STATUSES,
    TERMINAL_TASK_STATUSES,
    TEXT_MOMENTS,
    ScheduledTaskRow,
    occurrence_is_of,
    shown_to,
    task_shown_to,
)
from deerflow.persistence.thread_meta.beginning import OLD, conversation_began, conversations_began
from deerflow.persistence.user.access import SCHEDULE_HOLD, AccountIsOff, IdentityHoldRow, account_stays_on
from deerflow.runtime.events.terminal import RecoveryTerminalPublisher, RecoveryTerminalTarget
from deerflow.scheduler.host_notes import RUN_ERROR_END_REACHED, RUN_ERROR_INTERRUPTED
from deerflow.scheduler.schedules import UNSCHEDULABLE_ERROR_PREFIX, canonical_once_run_at, synth_schedule_allowed
from deerflow.scheduler.schedules import next_run_at as compute_next_run_at
from deerflow.utils.goal_objective import normalize_goal_objective
from deerflow.utils.time import coerce_iso

logger = logging.getLogger(__name__)

_TERMINAL_DURABLE_RUN_STATUSES = frozenset({"success", "error", "timeout", "interrupted"})


def _canonical_schedule_spec(schedule_type: str, spec: dict[str, Any]) -> dict[str, Any]:
    if schedule_type == "once" and isinstance(spec, dict) and "run_at" in spec:
        return {**spec, "run_at": canonical_once_run_at(spec["run_at"])}
    return spec


class ScheduledTaskQuotaExceeded(ValueError):
    """An admission would exceed the owner's active scheduled-task limit."""

    def __init__(self, limit: int = DEFAULT_MAX_ACTIVE_TASKS_PER_USER) -> None:
        self.limit = limit
        super().__init__(f"The limit is {limit} active scheduled tasks per person.")


class ScheduledTaskLimitsExhausted(ValueError):
    """Reactivation would start a task whose safety cap is already used up.

    ``limit`` is ``"end_at"`` when the end time has passed, else ``"max_runs"``.
    Raising ``max_runs`` or moving ``end_at`` in the same update avoids it.
    """

    def __init__(self, *, limit: str, used: int, max_runs: int | None, end_at: str | None) -> None:
        self.limit = limit
        self.used = used
        self.max_runs = max_runs
        self.end_at = end_at
        super().__init__(f"scheduled task safety cap reached ({limit})")


#: A task that can start an occurrence without anyone asking: the statuses a
#: hold pauses.
ACTIVE_TASK_STATUSES: frozenset[str] = frozenset({"enabled", "running"})


async def hold_active_tasks(session: AsyncSession, user_ids: Collection[str], *, now: datetime) -> list[ScheduledTaskRow]:
    """Pause every active task of these owners because their accounts are turned off; returns them, locked by id.

    Unlike the owner's own pause, a hold does not wait for an occurrence
    already launching or running: the owner's run is being cancelled, and
    the bookkeeping after it leaves the pause in place (``keeps_pause``).
    A claim not yet turned into an occurrence is dropped, so it cannot
    queue one. The caller's transaction is the writer on SQLite.
    """
    query = select(ScheduledTaskRow).where(ScheduledTaskRow.user_id.in_(user_ids), ScheduledTaskRow.status.in_(ACTIVE_TASK_STATUSES))
    tasks = list((await session.scalars(query.order_by(ScheduledTaskRow.id).with_for_update().execution_options(populate_existing=True))).all())
    for task in tasks:
        task.status = "paused"
        task.lease_owner = None
        task.lease_expires_at = None
        task.updated_at = now
    return tasks


async def _decided_by_the_person(session: AsyncSession, task_id: str) -> None:
    """Take the task out of what waits to come back after its account was off: its owner said whether it runs.

    Only for that decision, and only while the account is on: an edit of the title
    says nothing of it, and a request that was let in before the refusal nothing of
    what they want after it. In the transaction of the change, after the task is
    written or locked, as a restore does it. A chat app needs nothing of the kind:
    only a refusal makes it ``held``, and whatever a person does with it ends that.
    """
    await session.flush()
    await session.execute(delete(IdentityHoldRow).where(IdentityHoldRow.kind == SCHEDULE_HOLD, IdentityHoldRow.target_id == task_id))


class ActiveScheduledTaskMutationConflict(Exception):
    """A user mutation raced an admitted scheduled-task occurrence."""

    def __init__(self, status: str) -> None:
        self.status = status
        super().__init__(f"scheduled task has an active {status} occurrence")


class ScheduledTaskTooOften(ValueError):
    """A synth's task would come more than once on a day."""

    def __init__(self) -> None:
        super().__init__("A synth's task comes once, or at one time of the day.")


class ScheduledTaskChanged(ValueError):
    """The schedule or limits used to validate a task edit have changed."""


def _lease_is_alive(lease_expires_at: datetime | None, *, now: datetime, grace_seconds: int = 0) -> bool:
    if lease_expires_at is None:
        return False
    if lease_expires_at.tzinfo is None:
        lease_expires_at = lease_expires_at.replace(tzinfo=UTC)
    return lease_expires_at >= now - timedelta(seconds=grace_seconds)


# Task columns that ``_row_to_dict`` serializes as ISO strings and that every
# write path must coerce back (``_coerce_datetime``) before binding.
_TIMESTAMP_KEYS = frozenset({"created_at", "updated_at", "next_run_at", "last_run_at", "lease_expires_at", "end_at", *TEXT_MOMENTS})


def _aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def written_with_the_task(moment: datetime | None, created_at: datetime) -> bool:
    """Whether a text's moment says no more than that the text came with the task.

    An earlier version left it empty, or wrote the time of making there, also
    for a task made in a conversation. A task's conversation is asked then.
    """
    return moment is None or abs(_aware(moment) - _aware(created_at)) < timedelta(seconds=1)


async def texts_since(repo: Any, task: Mapping[str, Any], done_when: str | None, began: Mapping[str, datetime] | None = None) -> datetime | None:
    """The oldest of a task's texts, from the task as the repository gave it.

    A text that came with the task is no newer than the task, nor than the
    conversation that the task was made in. ``began`` holds the beginnings of
    those conversations where a caller has read them for several tasks at once.
    """
    carried = (
        ("prompt_changed_at", True),
        ("goal_changed_at", task.get("goal_objective")),
        ("stop_condition_changed_at", task.get("stop_condition")),
        ("done_when_changed_at", done_when),
        ("standing_notes_since", task.get("standing_notes")),
    )
    created = datetime.fromisoformat(task["created_at"]) if task.get("created_at") else None
    moments, came_with_the_task = [], False
    for key, words in carried:
        if not words:
            continue
        moment = datetime.fromisoformat(task[key]) if task.get(key) else None
        if created is not None and written_with_the_task(moment, created):
            moment, came_with_the_task = created, True
        if moment is not None:
            moments.append(moment)
    if came_with_the_task and task.get("origin_thread_id") is not None:
        origin = task["origin_thread_id"]
        moments.append(await repo.conversation_began(origin) if began is None else began.get(origin, OLD))
    return min(moments) if moments else None


def _coerce_datetime(value: datetime | str | None) -> datetime | None:
    """Convert serialized task timestamps back before binding DateTime fields."""
    if value is None or isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            text = value
            if text.endswith("Z"):
                text = f"{text[:-1]}+00:00"
            dt = datetime.fromisoformat(text)
        except ValueError as exc:
            raise ValueError(f"invalid scheduled task timestamp: {value!r}") from exc
        if dt.tzinfo is None:
            return dt.replace(tzinfo=UTC)
        return dt.astimezone(UTC)
    raise TypeError(f"scheduled task timestamp must be datetime, str, or None: {type(value).__name__}")


class ScheduledTaskRepository:
    """Scheduled tasks. ``kinds`` means here what it means in ``ScheduledTaskRunRepository``."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        max_active_tasks_per_user: int = DEFAULT_MAX_ACTIVE_TASKS_PER_USER,
        run_repository: RunRepository | None = None,
        recovery_terminal_publisher: RecoveryTerminalPublisher | None = None,
    ) -> None:
        self._sf = session_factory
        self.max_active_tasks_per_user = max_active_tasks_per_user
        self._run_repository = run_repository or RunRepository(session_factory)
        self._recovery_terminal_publisher = recovery_terminal_publisher
        self._finalization_observer: FinalizationObserver | None = None
        self._web_notice_observer: WebNoticeObserver | None = None
        # ``once`` parents whose startup reconciliation failed. No later
        # single-instance poll calls ``cancel_stuck_once_tasks`` again, so the
        # service retries these exact task ids. By the kinds the sweep looked
        # at, so that one worker's sweep does not drop what another has left.
        self._startup_once_pending: dict[frozenset[str], list[str]] = {}

    def set_finalization_observer(self, callback: FinalizationObserver | None) -> None:
        self._finalization_observer = callback

    def set_web_notice_observer(self, callback: WebNoticeObserver | None) -> None:
        self._web_notice_observer = callback

    @staticmethod
    def _row_to_dict(row: ScheduledTaskRow) -> dict[str, Any]:
        data = row.to_dict(exclude={"instructions_edited_at", "last_occurrence_seq", "unmet_streak_after_seq", "web_notice", "unrecorded_scheduled_failure"})
        data["schedule_spec"] = _canonical_schedule_spec(row.schedule_type, row.schedule_spec)
        for key in _TIMESTAMP_KEYS:
            if data.get(key) is not None:
                data[key] = coerce_iso(data[key])
        return data

    @staticmethod
    async def _lock_task(session: AsyncSession, task_id: str) -> ScheduledTaskRow | None:
        # Match scheduled-run admission on SQLite, where FOR UPDATE is ignored:
        # acquire the database writer before checking the child occurrence.
        if session.get_bind().dialect.name == "sqlite":
            await session.execute(update(ScheduledTaskRow).where(ScheduledTaskRow.id == task_id).values(updated_at=ScheduledTaskRow.updated_at))
        return await session.get(ScheduledTaskRow, task_id, with_for_update=True)

    @staticmethod
    async def _serialize_owner_quota(session: AsyncSession, user_id: str) -> None:
        dialect = session.get_bind().dialect.name
        if dialect == "sqlite":
            await session.execute(text("BEGIN IMMEDIATE"))
        elif dialect == "postgresql":
            digest = hashlib.sha256(f"scheduler-conversation-quota\x00{user_id}".encode()).digest()
            key = int.from_bytes(digest[:8], "big") & 0x7FFFFFFFFFFFFFFF
            await session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": key})

    async def _hold_owner(self, session: AsyncSession, user_id: str) -> bool:
        """Take the owner's account, then their quota, then the caller takes the schedule; whether the account is on."""
        if session.get_bind().dialect.name == "sqlite":
            await self._serialize_owner_quota(session, user_id)
            return await account_stays_on(session, user_id)
        on = await account_stays_on(session, user_id)
        await self._serialize_owner_quota(session, user_id)
        return on

    async def _check_owner_quota(self, session: AsyncSession, user_id: str) -> None:
        count = await session.scalar(select(func.count()).select_from(ScheduledTaskRow).where(schedules_access.owned_by(ScheduledTaskRow, user_id), ScheduledTaskRow.status.in_(ACTIVE_TASK_STATUSES)))
        if int(count or 0) >= self.max_active_tasks_per_user:
            raise ScheduledTaskQuotaExceeded(self.max_active_tasks_per_user)

    async def create(
        self,
        *,
        task_id: str,
        user_id: str,
        thread_id: str | None,
        context_mode: str,
        assistant_id: str | None,
        title: str,
        prompt: str,
        schedule_type: str,
        schedule_spec: dict[str, Any],
        timezone: str,
        next_run_at: datetime | None,
        origin_thread_id: str | None = None,
        goal_objective: str | None = None,
        max_runs: int | None = None,
        end_at: datetime | str | None = None,
        standing_notes: list[str] | None = None,
        stop_condition: str | None = None,
        notification_group_connection_id: str | None = None,
        details: NewTaskDetails | None = None,
        session: AsyncSession | None = None,
        written_in: str | None = None,
        words_from: Any | None = None,
        instruction_material=None,
    ) -> dict[str, Any]:
        """Make a task, and ``details`` beside it in the same transaction.

        With a ``session`` that is the caller's, who took the owner's quota lock before any other
        and then the row of a synth of theirs: turning the account off waits for that one.

        A synth's task (``SYNTH_CONTEXT_MODE``) always has details that name the synth.

        ``written_in`` is the conversation whose words the texts are; a task's own
        form names none, and they count from now. ``words_from`` (a ``WordsFrom``)
        says where a form took its words from; unaltered ones keep their age.
        """
        for_synth = context_mode == SYNTH_CONTEXT_MODE
        if for_synth != (details is not None and details.instance_id is not None):
            raise ValueError("a synth's task has details that name the synth, and no other task has")
        if for_synth and not synth_schedule_allowed(schedule_type, schedule_spec):
            raise ScheduledTaskTooOften()
        if goal_objective is not None:
            normalize_goal_objective(goal_objective)
        if goal_objective is not None and context_mode != "fresh_thread_per_run":
            raise ValueError("goal-backed schedules require fresh_thread_per_run")
        if max_runs is not None and (not isinstance(max_runs, int) or isinstance(max_runs, bool) or max_runs < 1):
            raise ValueError("max_runs must be a positive integer")
        if standing_notes is not None and (len(standing_notes) > 10 or any(not isinstance(note, str) or not note.strip() or len(note) > 500 for note in standing_notes)):
            raise ValueError("standing notes allow at most 10 nonempty notes of 500 characters")
        now = datetime.now(UTC)
        row = ScheduledTaskRow(
            id=task_id,
            user_id=user_id,
            thread_id=thread_id,
            origin_thread_id=origin_thread_id,
            goal_objective=goal_objective,
            stop_condition=stop_condition,
            notification_group_connection_id=notification_group_connection_id,
            max_runs=max_runs,
            end_at=_coerce_datetime(end_at),
            standing_notes=list(standing_notes) if standing_notes is not None else None,
            context_mode=context_mode,
            assistant_id=assistant_id,
            title=title,
            prompt=prompt,
            schedule_type=schedule_type,
            schedule_spec=_canonical_schedule_spec(schedule_type, schedule_spec),
            timezone=timezone,
            next_run_at=next_run_at,
            created_at=now,
            updated_at=now,
        )

        async def add(session: AsyncSession) -> None:
            await self._check_owner_quota(session, user_id)
            since = now if written_in is None else await conversation_began(session, written_in)
            done_when = details.done_when if details is not None else None
            for moment, words in (
                ("prompt_changed_at", prompt),
                ("goal_changed_at", goal_objective),
                ("stop_condition_changed_at", stop_condition),
                ("done_when_changed_at", done_when),
                ("standing_notes_since", standing_notes),
            ):
                setattr(row, moment, since if words else None)
            if words_from is not None:
                from deerflow.agent_instances.words_from import words_since

                kept = await words_since(session, words_from, user_id, prompt, done_when, copy_to=row)
                for moment, older in zip(("prompt_changed_at", "done_when_changed_at"), kept, strict=True):
                    if older is not None:
                        setattr(row, moment, older)
            if instruction_material is not None:
                from deerflow.scheduler.instruction_sources import encode

                row.instruction_sources = encode(row, instruction_material)
            session.add(row)
            await session.flush()
            if details is not None:
                session.add(details.row(task_id, now=now))

        if session is not None:
            await add(session)
            return self._row_to_dict(row)
        async with self._sf() as session:
            if not await self._hold_owner(session, user_id):
                raise AccountIsOff("This account is off")
            await add(session)
            await session.commit()
            await session.refresh(row)
            return self._row_to_dict(row)

    async def made_before(self, request: dict[str, Any], *, session: AsyncSession | None = None) -> dict[str, Any] | None:
        """The task this request of a person made. ``request`` is what ``first_answer`` takes; other content is refused there."""
        from deerflow.persistence.scheduled_task_details.sql import first_answer

        if session is None:
            async with self._sf() as session:
                return await self.made_before(request, session=session)
        made = await first_answer(session, **request)
        row = await session.get(ScheduledTaskRow, made["id"]) if made is not None else None
        return self._row_to_dict(row) if row is not None else None

    async def create_once(self, request: dict[str, Any], *, task_id: str, user_id: str, **task: Any) -> dict[str, Any]:
        """``create``, unless the same request has made its task already."""
        from deerflow.persistence.scheduled_task_details.sql import keep_act

        async with self._sf() as session:
            # Under this lock two of them come one after the other.
            await self._serialize_owner_quota(session, user_id)
            made = await self.made_before(request, session=session)
            if made is None:
                made = await self.create(task_id=task_id, user_id=user_id, session=session, **task)
                await keep_act(session, **request, task_id=task_id, result={"id": task_id})
                await session.commit()
            return made

    @staticmethod
    def _is_theirs(task: ScheduledTaskRow | None, user_id: str, kinds: Collection[str] = RUN_CONTEXT_MODES) -> bool:
        return task is not None and schedules_access.owned_by(task, user_id) and shown_to(kinds, task.context_mode)

    async def get(self, task_id: str, *, user_id: str, kinds: Collection[str] = RUN_CONTEXT_MODES) -> dict[str, Any] | None:
        async with self._sf() as session:
            row = await session.get(ScheduledTaskRow, task_id)
            return self._row_to_dict(row) if self._is_theirs(row, user_id, kinds) else None

    async def get_internal(self, task_id: str) -> dict[str, Any] | None:
        """Load a task for the internal queue worker without an auth boundary."""
        async with self._sf() as session:
            row = await session.get(ScheduledTaskRow, task_id)
            return self._row_to_dict(row) if row is not None else None

    async def list_by_user(self, user_id: str, *, kinds: Collection[str] = RUN_CONTEXT_MODES) -> list[dict[str, Any]]:
        stmt = select(ScheduledTaskRow).where(schedules_access.owned_by(ScheduledTaskRow, user_id), task_shown_to(kinds)).order_by(ScheduledTaskRow.created_at.desc(), ScheduledTaskRow.id.desc())
        async with self._sf() as session:
            result = await session.execute(stmt)
            return [self._row_to_dict(row) for row in result.scalars()]

    async def list_by_user_with_synths(self, user_id: str) -> list[dict[str, Any]]:
        """Every task of a person with what else they gave with it; one that a synth does also says which."""
        rows = await self.list_by_user(user_id, kinds=ALL_CONTEXT_MODES)
        details, synth = ScheduledTaskDetailsRow, AgentInstanceRow
        given = select(details, synth.name).outerjoin(synth, synth.id == details.instance_id).where(details.task_id.in_([row["id"] for row in rows]))
        beside = {}
        async with self._sf() as session:
            for row, name in (await session.execute(given)).all():
                does = {"synth": {"id": row.instance_id, "name": name}} if row.instance_id is not None else {}
                beside[row.task_id] = {**does, "done_when": row.done_when, "sources": row.sources, "responsibility": row.responsibility}
        return [row | beside.get(row["id"], {}) for row in rows]

    async def words_beside(self, tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """The assistant's ``tasks``, each with when it is done and whether a person typed its name."""
        details = ScheduledTaskDetailsRow
        async with self._sf() as session:
            rows = await session.execute(select(details.task_id, details.done_when, details.own_name).where(details.task_id.in_([task["id"] for task in tasks])))
            beside = {task_id: {"done_when": done_when, "own_name": own_name} for task_id, done_when, own_name in rows}
        return [{**task, **beside.get(task["id"], {"done_when": None, "own_name": True})} for task in tasks]

    async def get_active_run_status(self, task_id: str) -> str | None:
        stmt = (
            select(case((retirement_pending(ScheduledTaskRunRow), "running"), else_=ScheduledTaskRunRow.status))
            .where(
                ScheduledTaskRunRow.task_id == task_id,
                holds_occurrence(ScheduledTaskRunRow),
            )
            .limit(1)
        )
        async with self._sf() as session:
            return (await session.execute(stmt)).scalars().first()

    async def active_run_status_for(self, task_ids: Sequence[str]) -> dict[str, str]:
        """Most advanced active occurrence status per task, in one query.

        A recurring task's own ``status`` is ``enabled`` while its occurrence
        runs, so "is something running or waiting" must come from here.
        """
        ids = list(dict.fromkeys(task_ids))
        if not ids:
            return {}
        stmt = select(ScheduledTaskRunRow.task_id, ScheduledTaskRunRow.status).where(ScheduledTaskRunRow.task_id.in_(ids), ScheduledTaskRunRow.status.in_(("queued", "launching", "running")))
        rank = {"queued": 0, "launching": 1, "running": 2}
        result: dict[str, str] = {}
        async with self._sf() as session:
            for task_id, status in (await session.execute(stmt)).all():
                if task_id not in result or rank[status] > rank[result[task_id]]:
                    result[task_id] = status
        return result

    async def automatic_runs_used_for(self, task_ids: Sequence[str]) -> dict[str, int]:
        """Launched automatic runs per task (the ``max_runs`` unit); missing ids map to 0."""
        ids = list(dict.fromkeys(task_ids))
        if not ids:
            return {}
        stmt = select(ScheduledTaskRunRow.task_id, func.count()).where(ScheduledTaskRunRow.task_id.in_(ids), ScheduledTaskRunRow.trigger == "scheduled", ScheduledTaskRunRow.launch_accounted.is_(True)).group_by(ScheduledTaskRunRow.task_id)
        async with self._sf() as session:
            counts = {task_id: int(count) for task_id, count in (await session.execute(stmt)).all()}
        return {task_id: counts.get(task_id, 0) for task_id in ids}

    async def pause_with_queue_cancellation(
        self,
        task_id: str,
        *,
        user_id: str,
        error: str,
        now: datetime,
    ) -> str:
        """Pause a task and cancel its waiting occurrence in one transaction.

        Returns ``"paused"``, ``"not_found"``, ``"executing"`` (an occurrence is
        launching or running) or ``"finished"`` (a completed, failed or
        cancelled task has no schedule left to pause; Resume reactivates it).
        """
        async with self._sf() as session:
            on = await self._hold_owner(session, user_id)
            task = await self._lock_task(session, task_id)
            if not self._is_theirs(task, user_id):
                await session.rollback()
                return "not_found"
            if task.status in TERMINAL_TASK_STATUSES:
                await session.rollback()
                return "finished"
            run = (
                (
                    await session.execute(
                        select(ScheduledTaskRunRow)
                        .where(
                            ScheduledTaskRunRow.task_id == task_id,
                            holds_occurrence(ScheduledTaskRunRow),
                        )
                        .limit(1)
                        .with_for_update()
                    )
                )
                .scalars()
                .first()
            )
            if run is not None and (run.status in {"launching", "running"} or run.lease_owner == EXECUTION_RETIREMENT_PENDING):
                await session.rollback()
                return "executing"
            if run is not None:
                run.status = "interrupted"
                run.error = error
                run.finished_at = now
                run.lease_owner = None
                run.lease_expires_at = None
            task.status = "paused"
            task.lease_owner = None
            task.lease_expires_at = None
            task.updated_at = now
            if on:
                await _decided_by_the_person(session, task_id)
            await session.commit()
            return "paused"

    async def delete_with_queue_cancellation(
        self,
        task_id: str,
        *,
        user_id: str,
        error: str,
        now: datetime,
    ) -> str:
        """Delete a task only before queue execution begins.

        This is the repository's only delete. Occurrences carry no foreign key
        to their task, so a plain row delete would also remove a task whose
        occurrence is already launching or running.
        """
        async with self._sf() as session:
            task = await self._lock_task(session, task_id)
            if not self._is_theirs(task, user_id):
                await session.rollback()
                return "not_found"
            run = (
                (
                    await session.execute(
                        select(ScheduledTaskRunRow)
                        .where(
                            ScheduledTaskRunRow.task_id == task_id,
                            holds_occurrence(ScheduledTaskRunRow),
                        )
                        .limit(1)
                        .with_for_update()
                    )
                )
                .scalars()
                .first()
            )
            if run is not None and (run.status in {"launching", "running"} or run.lease_owner == EXECUTION_RETIREMENT_PENDING):
                await session.rollback()
                return "executing"
            if run is not None:
                run.status = "interrupted"
                run.error = error
                run.finished_at = now
                run.lease_owner = None
                run.lease_expires_at = None
            await session.delete(task)
            await session.commit()
            return "deleted"

    @staticmethod
    async def _name_and_end(session: AsyncSession, row: ScheduledTaskRow, updates: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        """Keep when an assistant's task is done, and give it the name it has now.

        An empty title takes the typed name away: from then on the name comes
        from the words, until another one is typed. Returns what is left to
        change on the task itself, and whether its work ends otherwise.
        """
        updates = dict(updates)
        details = await session.get(ScheduledTaskDetailsRow, row.id, with_for_update=True)
        own_name = details is None or details.own_name
        done_when = kept = details.done_when if details is not None else None
        if "done_when" in updates:
            done_when = updates.pop("done_when")
        if "title" in updates and updates["title"] != row.title:
            own_name = bool(updates["title"])
        if not own_name:
            updates["title"] = task_name(updates.get("prompt", row.prompt)) or row.title
        if done_when != kept:
            row.instructions_edited_at = row.done_when_changed_at = datetime.now(UTC)
        if details is not None:
            details.own_name, details.done_when = own_name, done_when
        elif not own_name or done_when is not None:
            session.add(NewTaskDetails(given_by=row.user_id, own_name=own_name, done_when=done_when).row(row.id, now=datetime.now(UTC)))
        return updates, done_when != kept

    async def update(
        self,
        task_id: str,
        *,
        user_id: str,
        updates: dict[str, Any],
        require_mutable: bool = False,
        expected_schedule: dict[str, Any] | None = None,
        kinds: Collection[str] = RUN_CONTEXT_MODES,
        written_in: str | None = None,
        instruction_material=None,
    ) -> dict[str, Any] | None:
        """``written_in``: the conversation whose words a changed text is; a task's own form names none."""
        if updates.get("goal_objective") is not None:
            normalize_goal_objective(updates["goal_objective"])
        # They follow the texts; no caller says them.
        updates = {key: value for key, value in updates.items() if key not in TEXT_MOMENTS and key not in {"instruction_sources", "instructions_edited_at"}}
        async with self._sf() as session:
            quota_transition = updates.get("status") in ACTIVE_TASK_STATUSES
            on = None
            if "status" in updates:
                # Acquire the owner mutex before the task lock. All admissions
                # share this order, including a paused task returning to active.
                on = await self._hold_owner(session, user_id)
                if quota_transition and not on:
                    raise AccountIsOff("This account is off")
            definition_changed = bool({"context_mode", "goal_objective", "prompt", "stop_condition", "done_when"} & updates.keys())
            reactivation_requested = updates.get("status") == "enabled"
            lock_required = require_mutable or expected_schedule is not None or quota_transition or definition_changed or reactivation_requested
            row = await self._lock_task(session, task_id) if lock_required else await session.get(ScheduledTaskRow, task_id)
            if not self._is_theirs(row, user_id, kinds):
                return None
            for_synth = row.context_mode == SYNTH_CONTEXT_MODE
            if (updates.get("context_mode", row.context_mode) == SYNTH_CONTEXT_MODE) != for_synth:
                raise ValueError("a task cannot be moved to a synth or away from it")
            schedule = updates.get("schedule_type", row.schedule_type), updates.get("schedule_spec", row.schedule_spec)
            if for_synth and not synth_schedule_allowed(*schedule):
                raise ScheduledTaskTooOften()
            new_words_or_times = for_synth and any(key in updates and updates[key] != getattr(row, key) for key in ("title", "prompt", "schedule_type", "schedule_spec", "timezone"))
            reactivating = reactivation_requested and row.status != "enabled"
            # A goal, instruction or stop-rule change starts a new unmet count:
            # every occurrence so far was judged against the old definition
            # (edits require no active occurrence). Resume does not move it.
            moves_boundary = any(key in updates and updates[key] != getattr(row, key) for key in ("goal_objective", "prompt", "stop_condition"))
            effective_goal = updates.get("goal_objective", row.goal_objective)
            effective_context = updates.get("context_mode", row.context_mode)
            if effective_goal is not None and effective_context != "fresh_thread_per_run":
                raise ValueError("goal-backed schedules require fresh_thread_per_run")
            if require_mutable:
                if row.status == "running":
                    await session.rollback()
                    raise ActiveScheduledTaskMutationConflict("running")
                active_status = await session.scalar(
                    select(case((retirement_pending(ScheduledTaskRunRow), "running"), else_=ScheduledTaskRunRow.status))
                    .where(
                        ScheduledTaskRunRow.task_id == task_id,
                        holds_occurrence(ScheduledTaskRunRow),
                    )
                    .limit(1)
                )
                if active_status is not None:
                    await session.rollback()
                    raise ActiveScheduledTaskMutationConflict(active_status)
            if expected_schedule is not None:
                # PATCH and resume validate the cadence, next occurrence and limits before taking this lock.
                # Compare the same canonical values returned by get(), including legacy once schedules.
                current = self._row_to_dict(row)
                if any(current[key] != expected_schedule[key] for key in ("schedule_type", "schedule_spec", "timezone", "status", "next_run_at", "end_at", "max_runs")):
                    raise ScheduledTaskChanged("Scheduled task changed during validation. Refresh and try again.")
            if quota_transition and row.status not in ACTIVE_TASK_STATUSES:
                await self._check_owner_quota(session, user_id)
            before = {moment: getattr(row, moment) for moment in TEXT_MOMENTS}
            if not for_synth and {"title", "prompt", "done_when"} & updates.keys():
                updates, ends_otherwise = await self._name_and_end(session, row, updates)
                moves_boundary = moves_boundary or ends_otherwise
            retained = None
            if moves_boundary:
                from deerflow.scheduler.instruction_sources import retain

                retained = await retain(session, row, updates, instruction_material)
            for key, value in updates.items():
                if hasattr(row, key):
                    if key == "schedule_spec":
                        value = _canonical_schedule_spec(updates.get("schedule_type", row.schedule_type), value)
                    # Callers pass timestamps back in the serialized form
                    # ``_row_to_dict`` returned (the PATCH route reuses an
                    # interval task's ``next_run_at`` unchanged); bind datetimes.
                    setattr(row, key, _coerce_datetime(value) if key in _TIMESTAMP_KEYS else value)
            if retained is not None:
                row.instruction_sources = retained
            if written_in is not None and (rewritten := [moment for moment in TEXT_MOMENTS if getattr(row, moment) != before[moment]]):
                # Read without sending the changed row ahead: it is written once.
                with session.no_autoflush:
                    since = await conversation_began(session, written_in)
                for moment in rewritten:
                    setattr(row, moment, since)
            if moves_boundary:
                row.unmet_streak_after_seq = row.last_occurrence_seq
            if new_words_or_times:
                # In one statement, for the lock above is not taken for every change.
                await session.execute(update(ScheduledTaskDetailsRow).where(ScheduledTaskDetailsRow.task_id == task_id).values(revision=ScheduledTaskDetailsRow.revision + 1))
            if reactivating:
                # Single choke point for every reactivation (REST resume, PATCH
                # re-arm, chat update/resume). Renewal fields were applied
                # above, so raising max_runs or moving end_at in the same
                # request passes; history and run_count stay untouched.
                now = datetime.now(UTC)
                if await end_condition_reached(session, row, now=now):
                    used = await automatic_runs_used(session, row.id)
                    end_at = row.end_at
                    limit = "end_at" if end_at is not None and utc(end_at) <= now else "max_runs"
                    max_runs = row.max_runs
                    await session.rollback()
                    raise ScheduledTaskLimitsExhausted(limit=limit, used=used, max_runs=max_runs, end_at=coerce_iso(utc(end_at)) if end_at is not None else None)
                if is_host_pause_marker(row.last_error):
                    # As on resume: a later manual pause must not read as
                    # "Paused by agent" or "Auto-paused".
                    row.last_error = None
            row.updated_at = datetime.now(UTC)
            if on:
                await _decided_by_the_person(session, task_id)
            await session.commit()
            await session.refresh(row)
            return self._row_to_dict(row)

    async def claim_due_tasks(
        self,
        *,
        now: datetime,
        lease_owner: str,
        lease_seconds: int,
        limit: int,
        kinds: Collection[str] = RUN_CONTEXT_MODES,
    ) -> list[dict[str, Any]]:
        lease_expires_at = now + timedelta(seconds=lease_seconds)
        async with self._sf() as session:
            active_run_for_task = exists(
                select(ScheduledTaskRunRow.id).where(
                    ScheduledTaskRunRow.task_id == ScheduledTaskRow.id,
                    holds_occurrence(ScheduledTaskRunRow),
                )
            )
            if limit <= 0:
                return []
            if session.get_bind().dialect.name == "sqlite":
                # SQLite ignores FOR UPDATE: a task paused or handed over after
                # this read would be written back to running.
                await session.execute(text("BEGIN IMMEDIATE"))
            stmt = (
                select(ScheduledTaskRow)
                .where(
                    ScheduledTaskRow.next_run_at.is_not(None),
                    ScheduledTaskRow.next_run_at <= now,
                    ScheduledTaskRow.context_mode.in_(kinds),
                    # A synth's date that meets the time before is recorded as skipped.
                    or_(~active_run_for_task, and_(ScheduledTaskRow.context_mode == SYNTH_CONTEXT_MODE, ScheduledTaskRow.schedule_type != "once")),
                    # A due task in "running" with no live lease and no active
                    # occurrence runs nowhere: the claiming process died before
                    # dispatch. It must stay reclaimable or the task is dead
                    # forever. Without any lease, an older version's failed
                    # manual start dropped the claim.
                    ScheduledTaskRow.status.in_(("enabled", "running")),
                    or_(
                        ScheduledTaskRow.lease_expires_at.is_(None),
                        ScheduledTaskRow.lease_expires_at < now,
                    ),
                )
                .order_by(ScheduledTaskRow.next_run_at.asc(), ScheduledTaskRow.id.asc())
                .limit(limit)
                .with_for_update(skip_locked=True)
            )
            if steps := session.info.get("final_steps"):
                rows = await steps.claimable(session, stmt, now, limit)
            else:
                result = await session.execute(stmt)
                rows = list(result.scalars())
            for row in rows:
                row.lease_owner = lease_owner
                row.lease_expires_at = lease_expires_at
                row.status = "running"
                row.updated_at = datetime.now(UTC)
            await session.commit()
            return [self._row_to_dict(row) for row in rows]

    async def list_web_notices(self, user_id: str) -> list[dict[str, Any]]:
        task = ScheduledTaskRow
        async with self._sf() as session:
            rows = (await session.execute(select(task.id, task.title, task.timezone, task.web_notice).where(schedules_access.owned_by(task, user_id), task_shown_to(RUN_CONTEXT_MODES), task.web_notice.is_not(None)).order_by(task.id))).all()
        return [{**notice, "task_id": task_id, "title": title, "timezone": timezone} for task_id, title, timezone, notice in rows if notice]

    async def acknowledge_web_notice(self, user_id: str, task_id: str, notice_id: str) -> bool:
        """Clear only the version the owner saw, even if another run just ended."""
        task = ScheduledTaskRow
        async with self._sf() as session:
            theirs = task.id == task_id, schedules_access.owned_by(task, user_id), task_shown_to(RUN_CONTEXT_MODES)
            result = await session.execute(update(task).where(*theirs, task.web_notice["id"].as_string() == notice_id).values(web_notice=None, updated_at=task.updated_at))
            await session.commit()
            return result.rowcount == 1

    async def latest_scheduled_run_for(self, task_ids: Sequence[str]) -> dict[str, dict[str, Any]]:
        if not task_ids:
            return {}
        run = ScheduledTaskRunRow
        ranked = (
            select(
                run.task_id,
                run.occurrence_seq,
                run.status,
                run.error,
                run.finished_at,
                func.row_number()
                .over(
                    partition_by=run.task_id,
                    order_by=(run.occurrence_seq.desc().nulls_last(), run.finished_at.desc().nulls_last(), run.created_at.desc(), run.id.desc()),
                )
                .label("rank"),
            )
            .where(run.task_id.in_(task_ids), changes_failure_mark())
            .subquery()
        )
        task = ScheduledTaskRow
        async with self._sf() as session:
            results = (
                await session.execute(
                    select(task.id, task.unrecorded_scheduled_failure, ranked.c.occurrence_seq, ranked.c.status, ranked.c.error, ranked.c.finished_at)
                    .outerjoin(ranked, and_(ranked.c.task_id == task.id, ranked.c.rank == 1))
                    .where(task.id.in_(task_ids))
                )
            ).all()
        latest = {}
        for task_id, unrecorded, seq, status, error, finished_at in results:
            if unrecorded and unrecorded["sequence"] > (seq or 0):
                latest[task_id] = {"status": "failed", "error": unrecorded["error"], "finished_at": unrecorded["finished_at"]}
            elif status is not None:
                latest[task_id] = {"status": status, "error": error, "finished_at": coerce_iso(finished_at) or None}
        return latest

    async def release_dispatch_lease(
        self,
        task_id: str,
        *,
        expected_lease_owner: str | None,
        status: str,
    ) -> bool:
        """Release the short due-task claim after its occurrence is queued.

        The lease-owner guard is only as fresh as the row it reads, so the
        read takes the writer first (``_lock_task``): on SQLite a plain
        ``SELECT`` sees a pre-pause snapshot, and the unconditional
        ``row.status = status`` below would then write the caller's
        ``"enabled"`` over a pause that had already committed.
        """
        async with self._sf() as session:
            row = await self._lock_task(session, task_id)
            if row is None:
                return False
            if expected_lease_owner is not None and row.lease_owner != expected_lease_owner:
                await session.rollback()
                return False
            row.status = status
            row.lease_owner = None
            row.lease_expires_at = None
            row.updated_at = datetime.now(UTC)
            await session.commit()
            return True

    async def release_queued_admission_lease(self, task_id: str) -> bool:
        """Recover a crash after queue insert but before parent-lease release."""
        async with self._sf() as session:
            task = await self._lock_task(session, task_id)
            if task is None or task.status != "running" or task.lease_owner is None:
                await session.rollback()
                return False
            queued = await session.scalar(
                select(ScheduledTaskRunRow).where(
                    ScheduledTaskRunRow.task_id == task_id,
                    ScheduledTaskRunRow.status == "queued",
                )
            )
            if queued is None or not can_project(task, queued):
                await session.rollback()
                return False
            task.status = "enabled"
            task.lease_owner = None
            task.lease_expires_at = None
            task.updated_at = datetime.now(UTC)
            await session.commit()
            return True

    async def update_after_launch(
        self,
        task_id: str,
        *,
        status: str,
        next_run_at: datetime | str | None,
        last_run_at: datetime | str | None,
        last_run_id: str | None,
        last_thread_id: str | None,
        last_error: str | None,
        increment_run_count: bool,
        protect_terminal: bool = False,
        expected_lease_owner: str | None = None,
        task_run_id: str | None = None,
        unrecorded_scheduled_failure: bool = False,
    ) -> bool:
        async with self._sf() as session:
            row = await self._lock_task(session, task_id)
            if row is None:
                return False
            if expected_lease_owner is not None and row.lease_owner != expected_lease_owner:
                logger.warning(
                    "Fenced stale scheduled-task update for task %s: expected lease owner %s, current owner %s",
                    task_id,
                    expected_lease_owner,
                    row.lease_owner,
                )
                await session.rollback()
                return False
            occurrence = None
            if task_run_id is not None:
                occurrence = await session.get(ScheduledTaskRunRow, task_run_id, with_for_update=True)
                if occurrence is None or occurrence.task_id != task_id or occurrence.run_id not in (None, last_run_id):
                    logger.warning(
                        "Fenced stale scheduled-task launch update for task %s: occurrence %s does not belong to run %s",
                        task_id,
                        task_run_id,
                        last_run_id,
                    )
                    await session.rollback()
                    return False
            elif last_run_id is not None:
                # Preserve direct repository callers that identify the launch
                # by its durable run id rather than its occurrence id.
                occurrence = await session.scalar(select(ScheduledTaskRunRow).where(ScheduledTaskRunRow.task_id == task_id, ScheduledTaskRunRow.run_id == last_run_id).with_for_update())
            should_increment_run_count = increment_run_count and (last_run_id is None or row.last_run_id != last_run_id)
            if occurrence is not None:
                if increment_run_count and last_run_id is not None:
                    account_launch(row, occurrence, last_run_id)
                should_increment_run_count = False
                if not can_project(row, occurrence):
                    await session.commit()
                    return True
            if row.context_mode == SYNTH_CONTEXT_MODE and last_run_id is not None:
                # Its date moved when the time entered the queue and its status
                # when the assignment was made; both may have changed since.
                row.last_run_at, row.last_run_id, row.last_thread_id, row.last_error = _coerce_datetime(last_run_at), last_run_id, last_thread_id, None
                await session.commit()
                return True
            previous_status = row.status
            if protect_terminal and (row.status in TERMINAL_TASK_STATUSES or (occurrence is not None and occurrence.status in TERMINAL_RUN_STATUSES)):
                # A fast-failing run can reach handle_run_completion (which
                # finalizes a `once` task) before this launch-path write
                # commits. Cron parents stay enabled even after completion,
                # so also protect the terminal occurrence's status/error.
                pass
            elif keeps_pause(row, status) or (row.status == "paused" and status == "running" and last_run_id is None):
                # Without a run nothing was spent, so a "running" read before the pause does not lift it either.
                # Paused while this occurrence was launching -- its owner was
                # turned off -- so the launch is recorded and the pause stands.
                # A manual trial on a task the host paused keeps its pause
                # reason too (upstream), whichever branch records the launch.
                if not (occurrence is not None and occurrence.trigger == "manual" and is_host_pause_marker(row.last_error)):
                    row.last_error = last_error
            else:
                # A trial on a task the host paused keeps its pause reason.
                keep_pause_marker = occurrence is not None and occurrence.trigger == "manual" and row.status == "paused" and status == "paused" and is_host_pause_marker(row.last_error)
                row.status = status
                if not keep_pause_marker:
                    row.last_error = last_error
            previous_due_at = row.next_run_at
            # Manual admission may already have advanced a date covered by
            # an earlier decision. The caller has the pre-admission snapshot.
            if not (session.info.get("final_steps") and occurrence is not None and occurrence.trigger == "manual" and row.schedule_type != "once"):
                row.next_run_at = _coerce_datetime(next_run_at)
            row.last_run_at = _coerce_datetime(last_run_at)
            previous_notice = row.web_notice
            if unrecorded_scheduled_failure:
                finished_at = row.last_run_at or datetime.now(UTC)
                row.last_occurrence_seq += 1
                row.unrecorded_scheduled_failure = {
                    "sequence": row.last_occurrence_seq,
                    "error": last_error,
                    "finished_at": coerce_iso(finished_at),
                    "scheduled_for": coerce_iso(previous_due_at or finished_at),
                }
                record_failure(row, when=finished_at)
            if previous_status != "paused" and row.status == "paused" and last_error and last_error.startswith(UNSCHEDULABLE_ERROR_PREFIX) and (unrecorded_scheduled_failure or (occurrence is not None and occurrence.trigger == "scheduled")):
                record_pause(row, reason="schedule_invalid", when=row.last_run_at or datetime.now(UTC))
            row.last_run_id = last_run_id
            row.last_thread_id = last_thread_id
            if should_increment_run_count:
                row.run_count += 1
            if occurrence is None and expected_lease_owner is not None:
                row.lease_owner = None
                row.lease_expires_at = None
            # else: a launch write never owns the parent lease. Scheduled
            # admission released the due-task claim with the queue insert and a
            # manual trial never took one, so a lease here is a newer claim
            # (e.g. the poller claiming a once task an early trial left due,
            # before this late write); clearing it would make that claim's
            # admission fail as stale and strand the task in "running".
            row.updated_at = datetime.now(UTC)
            await observe_web_notice(self._web_notice_observer, session, row, occurrence, previous_notice)
            await session.commit()
            return True

    # ── Held while the owner is turned off ──────────────────────────────

    async def authority_now(self, *, fallback: datetime) -> datetime:
        """The database's clock on PostgreSQL, the caller's aware clock on SQLite."""
        if fallback.tzinfo is None or fallback.utcoffset() is None:
            raise ValueError("scheduler fallback clock must be timezone-aware")
        async with self._sf() as session:
            if session.get_bind().dialect.name != "postgresql":
                return fallback.astimezone(UTC)
            value = await session.scalar(text("SELECT CURRENT_TIMESTAMP"))
        if not isinstance(value, datetime):
            raise RuntimeError("scheduler_database_time_unavailable")
        if value.tzinfo is None or value.utcoffset() is None:
            value = value.replace(tzinfo=UTC)
        return value.astimezone(UTC)

    async def list_queued_occurrences(self, user_ids: list[str]) -> list[tuple[str, str]]:
        """``(occurrence, task)`` of what still waits to launch for these users, manual triggers included."""
        if not user_ids:
            return []
        async with self._sf() as session:
            keys = await session.execute(
                select(ScheduledTaskRunRow.id, ScheduledTaskRunRow.task_id)
                .join(ScheduledTaskRow, ScheduledTaskRow.id == ScheduledTaskRunRow.task_id)
                .where(ScheduledTaskRow.user_id.in_(user_ids), ScheduledTaskRunRow.status == "queued")
                .order_by(ScheduledTaskRunRow.task_id.asc(), ScheduledTaskRunRow.id.asc())
            )
            return list(keys.tuples())

    async def end_queued_occurrences(self, user_ids: list[str], *, error: str, now: datetime, occurrences: list[tuple[str, str]] | None = None) -> int:
        """End every occurrence of these users' tasks still waiting to launch, manual triggers included; returns how many.

        A manual trigger runs even on a paused task, so pausing alone would
        leave one to run once the owner is back. An occurrence already
        launching is left to its launch, which the owner's refusal fails.
        ``occurrences`` ends only these, as ``list_queued_occurrences`` named
        them, and none that came since.
        """
        if occurrences is None:
            occurrences = await self.list_queued_occurrences(user_ids)
        ended = 0
        for run_id, task_id in occurrences:
            async with self._sf() as session:
                task = await self._lock_task(session, task_id)
                run = await session.get(ScheduledTaskRunRow, run_id, with_for_update=True)
                if run is None or run.status != "queued":
                    await session.rollback()
                    continue
                run.status = "interrupted"
                run.error = error
                run.finished_at = now
                run.lease_owner = None
                run.lease_expires_at = None
                if task is not None and task.context_mode == SYNTH_CONTEXT_MODE:
                    await session.execute(update(ScheduledTaskPieceRow).where(ScheduledTaskPieceRow.occurrence_id == run_id).values(outcome="stopped"))
                await session.commit()
                ended += 1
        return ended

    async def count_launching_occurrences(self, user_ids: list[str]) -> int:
        """How many occurrences of these users' tasks a scheduler has claimed and is launching now."""
        if not user_ids:
            return 0
        async with self._sf() as session:
            stmt = select(func.count()).select_from(ScheduledTaskRunRow).join(ScheduledTaskRow, ScheduledTaskRow.id == ScheduledTaskRunRow.task_id).where(ScheduledTaskRow.user_id.in_(user_ids), ScheduledTaskRunRow.status == "launching")
            return int((await session.execute(stmt)).scalar_one())

    async def restore_held(self, task_id: str, *, user_id: str, now: datetime, session: AsyncSession | None = None) -> str:
        """Resume a task a hold paused, at its next occurrence after ``now``.

        Returns ``restored``; ``time_passed`` for a ``once`` task whose time
        went by during the hold, which stays paused; ``changed_since`` for a
        task no longer paused, or one of a synth that had another owner
        meanwhile; ``gone`` for one deleted or not ``user_id``'s.
        In the caller's transaction when it lends its ``session``.
        """
        if session is None:
            async with self._sf() as own, own.begin():
                return await self.restore_held(task_id, user_id=user_id, now=now, session=own)
        task = await self._lock_task(session, task_id)
        if task is None or not schedules_access.owned_by(task, user_id):
            return "gone"
        passed_on = task.context_mode == SYNTH_CONTEXT_MODE and await session.scalar(select(ScheduledTaskDetailsRow.off_reason).where(ScheduledTaskDetailsRow.task_id == task_id)) == NEW_OWNER
        if task.status != "paused" or passed_on:
            return "changed_since"
        upcoming = compute_next_run_at(task.schedule_type, task.schedule_spec, task.timezone, now=now)
        if upcoming is None or date_used_up(task):
            return "time_passed"
        task.status = "enabled"
        task.next_run_at = upcoming
        task.lease_owner = None
        task.lease_expires_at = None
        task.updated_at = now
        await session.flush()
        return "restored"

    async def complete_run(
        self,
        task_id: str,
        *,
        user_id: str,
        task_run_id: str,
        run_id: str,
        status: str,
        error: str | None,
        finished_at: datetime,
        only_if_active: bool = False,
        retirement_pending: bool = False,
        goal_verdict: dict[str, Any] | None = None,
        stop_reason: str | None = None,
    ) -> bool:
        """Commit occurrence completion, accounting and eligible parent outcome.

        ``only_if_active`` makes it a compare-and-set: an occurrence that has
        already ended keeps its outcome and the call answers ``False``.
        ``stop_reason`` is the durable run's (see ``finalize_occurrence``).
        """
        if status not in TERMINAL_RUN_STATUSES:
            raise ValueError(f"unsupported terminal occurrence status: {status!r}")
        if retirement_pending and (status != "failed" or not only_if_active):
            raise ValueError("execution retirement requires an active-to-failed transition")
        async with self._sf() as session:
            task = await self._lock_task(session, task_id)
            occurrence = await session.get(ScheduledTaskRunRow, task_run_id, with_for_update=True)
            if occurrence is None or occurrence.task_id != task_id or occurrence.run_id not in (None, run_id) or (task is not None and not schedules_access.owned_by(task, user_id)):
                await session.rollback()
                return False
            if occurrence.lease_owner == EXECUTION_RETIREMENT_PENDING or (only_if_active and occurrence.status not in ACTIVE_RUN_STATUSES):
                await session.rollback()
                return False
            accepted = await finalize_occurrence(
                session,
                task,
                occurrence,
                status=status,
                error=error,
                finished_at=finished_at,
                run_id=run_id,
                goal_verdict=goal_verdict,
                observer=self._finalization_observer,
                web_notice_observer=self._web_notice_observer,
                stop_reason=stop_reason,
            )
            if accepted and retirement_pending:
                # The run is still executing: it keeps its capacity charge until
                # its worker retires (scheduled_task_runs/retirement.py).
                occurrence.lease_owner = EXECUTION_RETIREMENT_PENDING
            await session.commit()
            return accepted

    async def reconcile_terminal_runs(self, *, now: datetime, limit: int = 100, skip_task_run_ids: Collection[str] = frozenset(), kinds: Collection[str] = RUN_CONTEXT_MODES) -> int:
        """Finalize running occurrences whose durable run already finished.

        A completion hook can fail after the durable run committed its terminal
        status, leaving the occurrence in ``running`` until a restart. This
        non-destructive pass only consumes already-terminal ``runs`` rows; it
        never takes over, interrupts, or otherwise touches a live run.

        Each candidate commits in its own transaction. A poisoned occurrence
        (for example, the same observer/database failure that made the sweep
        necessary) rolls back only its own savepoint, is logged, and cannot
        prevent later candidates from finalizing or the rest of the poller from
        running.

        ``skip_task_run_ids`` names occurrences a local worker still owns: their
        durable run may already be terminal while the worker has not yet
        released its lease, and finalizing them here would free capacity early.
        """
        skipped = frozenset(skip_task_run_ids)
        async with self._sf() as session:
            candidates = list(
                (
                    await session.execute(
                        select(ScheduledTaskRunRow.id, ScheduledTaskRunRow.task_id)
                        .join(RunRow, RunRow.run_id == ScheduledTaskRunRow.run_id)
                        .where(
                            ScheduledTaskRunRow.status == "running",
                            ScheduledTaskRunRow.run_id.is_not(None),
                            RunRow.status.in_(tuple(_TERMINAL_DURABLE_RUN_STATUSES)),
                            RunRow.operation_kind == "run",
                            occurrence_is_of(ScheduledTaskRunRow, kinds),
                        )
                        .order_by(ScheduledTaskRunRow.created_at.asc(), ScheduledTaskRunRow.id.asc())
                        .limit(limit)
                    )
                ).all()
            )
        finalized = 0
        for occurrence_id, task_id in candidates:
            if occurrence_id in skipped:
                continue
            try:
                async with self._sf() as session:
                    task = await self._lock_task(session, task_id)
                    occurrence = await session.get(ScheduledTaskRunRow, occurrence_id, with_for_update=True)
                    if occurrence is None or occurrence.task_id != task_id or occurrence.status != "running" or occurrence.run_id is None:
                        continue
                    run = await session.get(RunRow, occurrence.run_id)
                    if run is None or run.status not in _TERMINAL_DURABLE_RUN_STATUSES or run.operation_kind != "run":
                        continue
                    metadata = run.metadata_json if isinstance(run.metadata_json, dict) else {}
                    if metadata.get("scheduled_task_id") != task_id or metadata.get("scheduled_task_run_id") != occurrence_id:
                        continue
                    if run.status == "success":
                        status, error = "success", None
                    elif run.status == "interrupted":
                        status, error = "interrupted", run.error or RUN_ERROR_INTERRUPTED
                    else:
                        status, error = "failed", run.error
                    accepted = await finalize_occurrence(
                        session,
                        task,
                        occurrence,
                        status=status,
                        error=error,
                        finished_at=now,
                        run_id=run.run_id,
                        goal_verdict=run.goal_verdict,
                        observer=self._finalization_observer,
                        web_notice_observer=self._web_notice_observer,
                        stop_reason=run.stop_reason,
                    )
                    await session.commit()
                    if accepted:
                        finalized += 1
            except Exception:
                logger.exception(
                    "Failed to reconcile scheduled occurrence %s from its terminal run; leaving it for the next poll",
                    occurrence_id,
                )
        return finalized

    async def claim_dispatch_lease(
        self,
        task_id: str,
        *,
        lease_owner: str,
        now: datetime,
        lease_seconds: int,
    ) -> dict[str, Any] | None:
        """Reserve the short pre-launch window for a manual dispatch."""
        stmt = (
            select(ScheduledTaskRow)
            .where(
                ScheduledTaskRow.id == task_id,
                or_(
                    ScheduledTaskRow.lease_expires_at.is_(None),
                    ScheduledTaskRow.lease_expires_at < now,
                ),
            )
            .with_for_update(skip_locked=True)
        )
        async with self._sf() as session:
            row = (await session.execute(stmt)).scalars().first()
            if row is None:
                return None
            row.lease_owner = lease_owner
            row.lease_expires_at = now + timedelta(seconds=lease_seconds)
            row.updated_at = datetime.now(UTC)
            await session.commit()
            await session.refresh(row)
            return self._row_to_dict(row)

    async def list_by_user_and_thread(self, user_id: str, thread_id: str) -> list[dict[str, Any]]:
        """Tasks related to a conversation: created in it, running in it, or one of its runs.

        Each dict gains ``thread_relation`` (``origin`` / ``reuse`` / ``run``) and,
        for ``run``, ``thread_run``: the latest occurrence of that task in the thread.
        """
        ran_in_thread = exists(select(ScheduledTaskRunRow.id).where(ScheduledTaskRunRow.task_id == ScheduledTaskRow.id, ScheduledTaskRunRow.thread_id == thread_id))
        stmt = (
            select(ScheduledTaskRow)
            .where(
                schedules_access.owned_by(ScheduledTaskRow, user_id),
                task_shown_to(RUN_CONTEXT_MODES),
                or_(ScheduledTaskRow.thread_id == thread_id, ScheduledTaskRow.origin_thread_id == thread_id, ran_in_thread),
            )
            .order_by(ScheduledTaskRow.created_at.desc(), ScheduledTaskRow.id.desc())
        )
        async with self._sf() as session:
            rows = list((await session.execute(stmt)).scalars())
            items: list[dict[str, Any]] = []
            for row in rows:
                data = self._row_to_dict(row)
                if row.origin_thread_id == thread_id:
                    data["thread_relation"], data["thread_run"] = "origin", None
                elif row.thread_id == thread_id:
                    data["thread_relation"], data["thread_run"] = "reuse", None
                else:
                    data["thread_relation"] = "run"
                    data["thread_run"] = await self._latest_thread_run(session, row.id, thread_id)
                items.append(data)
            return items

    @staticmethod
    async def _latest_thread_run(session: AsyncSession, task_id: str, thread_id: str) -> dict[str, Any] | None:
        from deerflow.persistence.scheduled_task_runs.sql import run_number_expression

        number = run_number_expression(ScheduledTaskRunRow)
        stmt = (
            select(ScheduledTaskRunRow.trigger, ScheduledTaskRunRow.scheduled_for, ScheduledTaskRunRow.status, number)
            .where(ScheduledTaskRunRow.task_id == task_id, ScheduledTaskRunRow.thread_id == thread_id)
            .order_by(ScheduledTaskRunRow.occurrence_seq.desc().nulls_last(), ScheduledTaskRunRow.created_at.desc(), ScheduledTaskRunRow.id.desc())
            .limit(1)
        )
        found = (await session.execute(stmt)).first()
        if found is None:
            return None
        trigger, scheduled_for, status, run_number = found
        return {"run_number": int(run_number) if run_number is not None else None, "trigger": trigger, "scheduled_for": coerce_iso(utc(scheduled_for)), "status": status}

    async def list_by_origin_thread(self, user_id: str, origin_thread_id: str) -> list[dict[str, Any]]:
        theirs = schedules_access.owned_by(ScheduledTaskRow, user_id), task_shown_to(RUN_CONTEXT_MODES)
        async with self._sf() as session:
            rows = await session.execute(select(ScheduledTaskRow).where(*theirs, schedules_access.created_in(ScheduledTaskRow, origin_thread_id)).order_by(ScheduledTaskRow.created_at.desc(), ScheduledTaskRow.id.desc()))
            return [self._row_to_dict(row) for row in rows.scalars()]

    async def list_manageable_from_thread(self, user_id: str, thread_id: str) -> list[dict[str, Any]]:
        """Tasks a conversation may manage: created in it, or whose run it is."""
        ran_in_thread = exists(select(ScheduledTaskRunRow.id).where(ScheduledTaskRunRow.task_id == ScheduledTaskRow.id, ScheduledTaskRunRow.thread_id == thread_id))
        theirs = schedules_access.owned_by(ScheduledTaskRow, user_id), task_shown_to(RUN_CONTEXT_MODES)
        stmt = select(ScheduledTaskRow).where(*theirs, schedules_access.manageable_from(ScheduledTaskRow, thread_id, ran_in_thread)).order_by(ScheduledTaskRow.created_at.desc(), ScheduledTaskRow.id.desc())
        async with self._sf() as session:
            return [self._row_to_dict(row) for row in (await session.execute(stmt)).scalars()]

    async def conversation_began(self, thread_id: str) -> datetime:
        """When a task's conversation began; one without a row counts as old."""
        async with self._sf() as session:
            return await conversation_began(session, thread_id)

    async def conversations_began(self, thread_ids: Collection[str]) -> dict[str, datetime]:
        """``conversation_began`` for several tasks' conversations in one query."""
        async with self._sf() as session:
            return await conversations_began(session, thread_ids)

    async def append_standing_note(self, task_id: str, *, user_id: str, note: str, origin_thread_id: str | None = None, written_in: str | None = None) -> dict[str, Any] | None:
        """Append one standing note; ``origin_thread_id`` additionally scopes the task when given.

        ``written_in`` is the conversation the note was said in. The notes are as
        old as the oldest of them.
        """
        if not isinstance(note, str) or not note.strip() or len(note) > 500:
            raise ValueError("a standing note must contain 1 to 500 characters")
        async with self._sf() as session:
            task = await self._lock_task(session, task_id)
            if not self._is_theirs(task, user_id) or (origin_thread_id is not None and not schedules_access.created_in(task, origin_thread_id)):
                return None
            active = await session.scalar(select(ScheduledTaskRunRow.status).where(ScheduledTaskRunRow.task_id == task_id, ScheduledTaskRunRow.status.in_(ACTIVE_RUN_STATUSES)).limit(1))
            if active is not None or task.status == "running":
                raise ActiveScheduledTaskMutationConflict(active or "running")
            notes = list(task.standing_notes or [])
            if len(notes) >= 10:
                raise ValueError("at most 10 standing notes per scheduled task")
            since = None
            if written_in is not None:
                since = await conversation_began(session, written_in)
                if notes:
                    older = [_aware(task.created_at)]
                    if not written_with_the_task(task.standing_notes_since, task.created_at):
                        older = [_aware(task.standing_notes_since)]
                    elif task.origin_thread_id is not None:
                        older.append(await conversation_began(session, task.origin_thread_id))
                    since = min(since, *older)
            task.standing_notes = notes + [note]
            if since is not None:
                task.standing_notes_since = since
            # New notes change what later runs are told; restart the unmet count.
            task.unmet_streak_after_seq = task.last_occurrence_seq
            task.updated_at = datetime.now(UTC)
            await session.commit()
            return self._row_to_dict(task)

    async def complete_if_ended(self, task_id: str, *, user_id: str | None = None, now: datetime, scheduled_only: bool = True) -> bool:
        """Return true when an automatic dispatch must stop at a durable limit.

        Ended waiting work is cancelled; executing work keeps its slot until
        first-terminal completion. Manual trial admission can opt out entirely.
        """
        if not scheduled_only:
            return False
        async with self._sf() as session:
            task = await self._lock_task(session, task_id)
            if task is None or (user_id is not None and not schedules_access.owned_by(task, user_id)):
                return False
            if not await end_condition_reached(session, task, now=now):
                return False
            active = await session.scalar(select(ScheduledTaskRunRow).where(ScheduledTaskRunRow.task_id == task_id, ScheduledTaskRunRow.status.in_(ACTIVE_RUN_STATUSES)).with_for_update())
            if active is not None and active.status in {"launching", "running"}:
                # Completion owns the lifecycle while work is already executing.
                return True
            if active is not None and active.trigger == "scheduled":
                # Skipping the waiting row finishes the task and emits there;
                # the helper below then only clears the lease.
                await finalize_occurrence(session, task, active, status="skipped", error=RUN_ERROR_END_REACHED, finished_at=now, run_id=None, observer=self._finalization_observer)
            # No queued row (or a queued manual trial): an idle finish.
            await finish_task_at_end_condition(session, task, occurrence=None, now=now, observer=self._finalization_observer)
            await session.commit()
            return True

    @staticmethod
    async def _fetch_latest_run(session: AsyncSession, task_id: str) -> ScheduledTaskRunRow | None:
        """Return the latest ``scheduled_task_runs`` row for a task (no status filter).

        The caller must not hold a pre-lock snapshot of this row; the outcome
        used for finalization must come from a fresh read.  ``populate_existing``
        bypasses the session identity map so a concurrently committed status is
        read back fresh.

        Once any sequenced row exists, the parent-locked ``occurrence_seq`` is
        the only recency key and the highest sequence wins: caller clocks never
        reorder sequenced rows, and unsequenced rows (legacy history or an
        admission by a pre-upgrade writer) are not consulted, matching the
        ``can_project`` rule applied by every other parent write.  Only a task
        whose history is entirely unsequenced keeps the previous timestamp
        ordering.
        """
        base = select(ScheduledTaskRunRow).where(ScheduledTaskRunRow.task_id == task_id)
        sequenced_stmt = base.where(ScheduledTaskRunRow.occurrence_seq.is_not(None)).order_by(ScheduledTaskRunRow.occurrence_seq.desc()).limit(1).execution_options(populate_existing=True)
        sequenced = (await session.execute(sequenced_stmt)).scalars().first()
        if sequenced is not None:
            return sequenced
        legacy_stmt = (
            base.order_by(
                ScheduledTaskRunRow.created_at.desc(),
                ScheduledTaskRunRow.scheduled_for.desc(),
                ScheduledTaskRunRow.id.desc(),
            )
            .limit(1)
            .execution_options(populate_existing=True)
        )
        return (await session.execute(legacy_stmt)).scalars().first()

    @staticmethod
    async def _has_active_occurrence(session: AsyncSession, task_id: str) -> bool:
        """True while any occurrence row of the task is queued/launching/running.

        ``uq_scheduled_task_run_active`` allows one such row per task, so a live
        row is the newest admission regardless of its caller clock or whether
        it carries a sequence.
        """
        stmt = (
            select(ScheduledTaskRunRow.id)
            .where(
                ScheduledTaskRunRow.task_id == task_id,
                holds_occurrence(ScheduledTaskRunRow),
            )
            .limit(1)
        )
        return (await session.execute(stmt)).scalars().first() is not None

    @staticmethod
    def _finalise_once_task_from_run(
        task_row: ScheduledTaskRow,
        run_row: ScheduledTaskRunRow | None,
        *,
        error: str,
        now: datetime,
    ) -> bool:
        """Finalise a stuck ``once`` task parent to match its latest run outcome.

        success -> completed, failed -> failed, interrupted -> cancelled,
        skipped -> cancelled (no work performed).  An active occurrence
        (queued/launching/running) is left untouched — a concurrent completion
        or a later recovery pass will finalize it once the run reaches a
        terminal state.  When there is no run row at all the parent keeps
        the original generic cancellation.

        Returns ``True`` if the parent was finalised, ``False`` for an active
        occurrence that must be retried by a later recovery pass.
        """
        if run_row is not None and run_row.status in TERMINAL_RUN_STATUSES:
            task_row.status = ONCE_TASK_STATUS_BY_RUN_STATUS[run_row.status]
            if run_row.status == "success":
                task_row.last_error = None
            elif run_row.status == "interrupted":
                task_row.last_error = run_row.error or error
            else:
                task_row.last_error = run_row.error
            task_row.updated_at = now
            return True
        if run_row is not None and run_row.status in ACTIVE_RUN_STATUSES:
            # Active occurrence — leave the parent unchanged.  A concurrent
            # completion or a later recovery pass will finalize it.
            return False
        # No run row, or an unrecognised legacy status — generic cancel.
        task_row.status = "cancelled"
        task_row.last_error = error
        task_row.updated_at = now
        return True

    async def cancel_stuck_once_tasks(self, *, error: str, kinds: Collection[str] = RUN_CONTEXT_MODES) -> int:
        """Reconcile ``once`` tasks orphaned in ``running`` by a process crash.

        A launched ``once`` task stays ``running`` until the in-process
        completion hook moves it to a terminal status; its lease was cleared at
        launch, so the claim query's expired-lease reclaim branch never sees
        it. After a crash the hook is gone and the task would be stuck forever.
        Tasks still holding a lease are left alone — they were claimed but not
        launched, and expired-lease reclaim recovers them safely.

        Outcome-aware: for each stuck task, looks up the latest
        ``scheduled_task_runs`` row.  If the run already reached a terminal
        status the parent task is finalised to match (``success`` →
        ``completed``, ``failed`` → ``failed``, ``interrupted`` →
        ``cancelled``, ``skipped`` → ``cancelled``).  While any occurrence
        row is still active (queued/launching/running), sequenced or not, the
        parent is left untouched: ``uq_scheduled_task_run_active`` makes that
        row the task's newest admission.  Tasks whose latest run row is absent
        receive the generic cancellation.
        """
        stmt = select(ScheduledTaskRow.id).where(
            ScheduledTaskRow.schedule_type == "once",
            ScheduledTaskRow.status == "running",
            ScheduledTaskRow.lease_expires_at.is_(None),
            # Launching clears the date; one still set is left to claim_due_tasks.
            ScheduledTaskRow.next_run_at.is_(None),
            ScheduledTaskRow.context_mode.in_(kinds),
        )
        async with self._sf() as session:
            task_ids = list((await session.execute(stmt)).scalars())
        now = datetime.now(UTC)
        reconciled, failed = await self._cancel_stuck_once_task_ids(task_ids, error=error, now=now, phase="at startup")
        # Single-instance startup is the only pass that repairs these tasks; a
        # task whose repair failed stays running with no lease, which neither
        # terminal-run reconciliation nor admission revisits.
        self._startup_once_pending[frozenset(kinds)] = failed
        return reconciled

    async def retry_pending_startup_once_tasks(self, *, error: str, now: datetime, kinds: Collection[str] = RUN_CONTEXT_MODES) -> int:
        """Retry the stuck ``once`` tasks whose startup reconciliation failed.

        Only ids that failed at startup are revisited. The per-row lock and
        status checks skip a task another pass already finalised, so the retry
        cannot touch live work.
        """
        pending = self._startup_once_pending.get(frozenset(kinds))
        if not pending:
            return 0
        reconciled, failed = await self._cancel_stuck_once_task_ids(pending, error=error, now=now, phase="on startup retry")
        self._startup_once_pending[frozenset(kinds)] = failed
        return reconciled

    async def _cancel_stuck_once_task_ids(self, task_ids: list[str], *, error: str, now: datetime, phase: str) -> tuple[int, list[str]]:
        reconciled = 0
        failed: list[str] = []
        for task_id in task_ids:
            try:
                async with self._sf() as session:
                    # Row lock (no SQLite writer emulation, so the race
                    # regressions can still commit concurrently): on Postgres
                    # this serialises against admission, which locks the parent
                    # before inserting a queued occurrence, so no live row can
                    # appear between the probe below and this commit.
                    task_row = await session.get(ScheduledTaskRow, task_id, with_for_update=True)
                    if task_row is None or task_row.status != "running" or task_row.lease_expires_at is not None:
                        await session.rollback()
                        continue
                    run_row = await self._fetch_latest_run(session, task_id)
                    if await self._has_active_occurrence(session, task_id):
                        # The live row is the newest admission whatever its clock
                        # or sequence; its own completion, or a later pass once it
                        # is terminal, owns the parent.
                        await session.rollback()
                        continue
                    if run_row is not None and not can_project(task_row, run_row):
                        # Same eligibility rule as every other parent write: a
                        # row that cannot project leaves the parent untouched.
                        await session.rollback()
                        continue
                    finalised = self._finalise_once_task_from_run(task_row, run_row, error=error, now=now)
                    await session.commit()
                    if finalised:
                        # Count only durably committed work: a commit failure is
                        # contained below and must not be logged as reconciled.
                        reconciled += 1
            except Exception:
                # The per-row session above rolls back this task only. A damaged
                # occurrence must not abort the startup sweep or leave every
                # other stuck once task unreconciled.
                failed.append(task_id)
                logger.exception(
                    "Failed to reconcile stuck once task %s %s; continuing with the remaining tasks",
                    task_id,
                    phase,
                )
        return reconciled, failed

    async def reconcile_stuck_once_tasks(
        self,
        *,
        error: str,
        now: datetime,
        lease_grace_seconds: int = 10,
        kinds: Collection[str] = RUN_CONTEXT_MODES,
    ) -> int:
        """Cancel once tasks only after their underlying run is no longer live."""
        recovery_targets: list[RecoveryTerminalTarget] = []
        try:
            return await self._reconcile_stuck_once_tasks(
                error=error,
                now=now,
                lease_grace_seconds=lease_grace_seconds,
                recovery_targets=recovery_targets,
                kinds=kinds,
            )
        finally:
            if self._recovery_terminal_publisher is not None:
                for target in recovery_targets:
                    confirmation = await self._recovery_terminal_publisher.publish(target)
                    if not confirmation.confirmed:
                        logger.warning(
                            "Scheduled recovery terminal publication for run %s returned %s",
                            target.run_id,
                            confirmation.value,
                            extra={"run_id": target.run_id, "recovery_path": "reconcile_stuck_once_tasks", "confirmation": confirmation.value},
                        )

    async def _reconcile_stuck_once_tasks(
        self,
        *,
        error: str,
        now: datetime,
        lease_grace_seconds: int,
        recovery_targets: list[RecoveryTerminalTarget],
        kinds: Collection[str],
    ) -> int:
        async with self._sf() as session:
            result = await session.execute(
                select(ScheduledTaskRow.id).where(
                    ScheduledTaskRow.schedule_type == "once",
                    ScheduledTaskRow.status == "running",
                    # Claimed but never launched: claim_due_tasks takes it again.
                    ScheduledTaskRow.next_run_at.is_(None),
                    ScheduledTaskRow.context_mode.in_(kinds),
                )
            )
            task_ids = list(result.scalars())
        cancelled = 0
        for task_id in task_ids:
            try:
                async with self._sf() as session:
                    task = await session.get(ScheduledTaskRow, task_id, with_for_update=True)
                    if task is None or task.status != "running":
                        await session.rollback()
                        continue
                    if _lease_is_alive(task.lease_expires_at, now=now, grace_seconds=0):
                        await session.rollback()
                        continue
                    run_result = await session.execute(
                        select(ScheduledTaskRunRow)
                        .where(
                            ScheduledTaskRunRow.task_id == task.id,
                            holds_occurrence(ScheduledTaskRunRow),
                        )
                        .order_by(ScheduledTaskRunRow.created_at.desc())
                        .limit(1)
                    )
                    task_run = run_result.scalars().first()
                    candidate = await self._find_underlying_run(session, task_run, task)
                    if candidate is not None and candidate.status in {"pending", "running"}:
                        if _lease_is_alive(candidate.lease_expires_at, now=now, grace_seconds=lease_grace_seconds):
                            await session.rollback()
                            continue
                        # Run takeover commits the durable RunRow in its own short
                        # transaction.  Its occurrence projection may remain active
                        # until reconcile_active_runs runs, so this pass can defer
                        # the parent and let the next poll finish task bookkeeping.
                        claimed = await self._run_repository.claim_for_takeover(
                            candidate.run_id,
                            grace_seconds=lease_grace_seconds,
                            error=error,
                            stop_reason="scheduled_task_orphan_recovered",
                        )
                        if claimed and self._recovery_terminal_publisher is not None:
                            target = self._recovery_terminal_publisher.authorize_takeover(
                                claimed=claimed,
                                thread_id=candidate.thread_id,
                                run_id=candidate.run_id,
                                user_id=candidate.user_id,
                                operation_kind=candidate.operation_kind,
                                run_incarnation=candidate.run_incarnation,
                                retention_revision=candidate.evidence_retention_revision,
                            )
                            if target is not None:
                                recovery_targets.append(target)
                        if not claimed:
                            refreshed = await self._run_repository.get(candidate.run_id, user_id=None)
                            if refreshed is not None and refreshed.get("status") in {"pending", "running"}:
                                await session.rollback()
                                continue
                    # Finalise from the latest scheduled_task_run (unconditional lookup).
                    # Filtering by terminal status only could exclude a newer skipped
                    # or active row, causing us to finalise based on an older run.
                    run_row = await self._fetch_latest_run(session, task.id)
                    if await self._has_active_occurrence(session, task.id):
                        # Any live occurrence, sequenced or not, is the newest
                        # admission; reconcile_active_runs terminalises it once its
                        # durable run is gone and the next pass finalises the parent.
                        await session.rollback()
                        continue
                    if run_row is not None and not can_project(task, run_row):
                        # Same eligibility rule as every other parent write.
                        await session.rollback()
                        continue
                    finalised = self._finalise_once_task_from_run(task, run_row, error=error, now=now)
                    await session.commit()
                    if finalised:
                        # Count only durably committed work; a failed commit is
                        # contained by the handler below.
                        cancelled += 1
            except Exception:
                # The per-row session above rolls back this task only. Keep the
                # remaining tasks eligible for this pass instead of letting one
                # damaged occurrence block every stuck once task.
                logger.exception(
                    "Failed to reconcile stuck once task %s; continuing with the remaining tasks",
                    task_id,
                )
        return cancelled

    @staticmethod
    async def _find_underlying_run(session: AsyncSession, task_run: ScheduledTaskRunRow | None, task: ScheduledTaskRow) -> RunRow | None:
        if task_run is None:
            # No occurrence row to match: the parent's latest run is the only
            # link available, then the run tagged with this task.
            if task.last_run_id:
                candidate = await session.get(RunRow, task.last_run_id)
                if candidate is not None:
                    return candidate
            result = await session.execute(select(RunRow).where(RunRow.metadata_json["scheduled_task_id"].as_string() == task.id).order_by(RunRow.created_at.desc()).limit(1))
            return result.scalars().first()
        # A run recorded directly on the occurrence is authoritative when its
        # stored link agrees with this occurrence.
        if task_run.run_id:
            candidate = await session.get(RunRow, task_run.run_id)
            if candidate is not None and run_metadata_matches_occurrence(candidate.metadata_json, task_run.id):
                return candidate
        # A parent ``last_run_id`` is a hint: a recurring task can still carry
        # the previous occurrence's run while the new occurrence's durable run
        # is committed but not yet recorded. The exact occurrence match must
        # outrank that unverified fallback.
        result = await session.execute(select(RunRow).where(RunRow.metadata_json["scheduled_task_run_id"].as_string() == task_run.id).order_by(RunRow.created_at.desc()).limit(1))
        exact = result.scalars().first()
        if exact is not None:
            return exact
        # ``last_run_id`` predates this occurrence, so it is only usable when
        # its metadata names this occurrence. An unverifiable hint must not
        # finalize a new occurrence from the previous run's outcome.
        if task.last_run_id and task.last_run_id != task_run.run_id:
            candidate = await session.get(RunRow, task.last_run_id)
            if candidate is not None and run_metadata_links_occurrence(candidate.metadata_json, task_run.id):
                return candidate
        return None
