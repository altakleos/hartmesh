"""Who does the work of a scheduled task.

The scheduler owns the clock, the queue, the places and the bookkeeping. A
``Worker`` starts, stops and recovers the times of its kinds of task, named by
``context_mode``. ``RunWorker`` does it with a run of the agent.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Collection
from datetime import UTC, datetime
from typing import Any, Protocol
from zoneinfo import ZoneInfo

from deerflow.agent_instances import timed_tasks
from deerflow.persistence.scheduled_tasks.model import RUN_CONTEXT_MODES
from deerflow.persistence.scheduled_tasks.sql import written_with_the_task
from deerflow.runtime import ConflictError
from deerflow.scheduler.host_notes import RUN_ERROR_LEASE_LOST, RUN_ERROR_RESTARTED
from deerflow.scheduler.runtime import ScheduledLaunchClaim
from deerflow.scheduler.schedules import validate_timezone
from deerflow.scheduler.stop_rule import launch_prompt

logger = logging.getLogger(__name__)


class Wait(Exception):
    """The work cannot start now and nothing is wrong: the time goes back to the queue."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


class CannotStart(Exception):
    """This time cannot start, and waiting would not help. ``str`` is the reason, ``detail`` what is kept beside it."""

    def __init__(self, reason: str, detail: dict[str, str] | None = None) -> None:
        self.detail = detail
        super().__init__(reason)


class Worker(Protocol):
    """A worker can also have ``hold(session, task_id, *, besides=None)``.

    It is asked in the transaction that admits a time and again in one before
    its start, and returns the ``Held`` that keeps it from starting, or None.
    A repeating task's time is then skipped, and so is a one-time task's for an open question; else that ends as failed.
    """

    kinds: frozenset[str]
    # Past this the scheduler fails the time and asks for ``stop``; None is no limit.
    max_run_seconds: int | None

    async def preflight(self) -> Collection[str] | None:
        """The ids of the times in the queue that could only wait now, if any.

        Raise ``Wait`` while no time of these kinds could start. Asked before a
        time is claimed, so waiting here costs it no attempt and its place in
        the batch goes to another.
        """

    async def start(self, task: dict[str, Any], occurrence: dict[str, Any], *, now: datetime, claim: ScheduledLaunchClaim | None) -> dict[str, Any] | None:
        """Start one claimed time and return its ``run_id`` and ``thread_id``.

        None: earlier work went on in its place and the time is gone, so nothing is recorded.

        ``Wait`` puts the time back into the queue; any other error fails it.
        The same time can come again, so a start must be repeatable.
        """

    async def stop(self, run_id: str) -> object:
        """Ask the work to end. It holds its place until ``ended`` says so."""

    async def ended(self, run_id: str) -> asyncio.Future | bool | None:
        """Whether nothing of the work is left: a future when this process holds it, None when unknown."""

    async def recover(self, *, now: datetime, starting: bool = False) -> None:
        """Settle times whose work was lost: on every poll, and once before the first (``starting``).

        An error while starting keeps the scheduler from starting. Each recovery
        of the repositories, the retries too, looks at the kinds of ``RunWorker``
        unless it is given ``kinds``: any other worker passes its own.
        """


def is_overlap_conflict(exc: Exception) -> bool:
    if isinstance(exc, ConflictError):
        return True
    # ``start_run`` converts a run-manager admission conflict into this
    # typed HTTP 409. Other 409s (idempotency-key mismatch, thread or
    # assistant drift) are permanent launch failures; retrying them would
    # keep the occurrence queued until the queue timeout.
    #
    # Keep the import local to avoid changing the scheduler module's
    # load-time import graph. The scheduler is wired by the Gateway, where
    # ``app.gateway.services`` is already loaded, so this lookup is
    # guaranteed; do not make it optional without moving the
    # classification to a dependency that is always importable here.
    from app.gateway.services import BusyThreadConflict

    return isinstance(exc, BusyThreadConflict)


def _zone_is_placeholder(task: dict[str, Any]) -> bool:
    """Whether the stored "UTC" only means "no zone was needed" (timezone_source not_needed).

    A chat can save an interval task, or a one-time task whose run_at carries
    an offset, without knowing the user's zone; it stores "UTC". Those times
    are shown in the viewer's zone, so a UTC wall-clock time must not appear
    in the run conversation's title.
    """
    if task.get("timezone") != "UTC":
        return False
    if task.get("schedule_type") == "interval":
        return True
    if task.get("schedule_type") == "once":
        run_at = (task.get("schedule_spec") or {}).get("run_at")
        try:
            return isinstance(run_at, str) and datetime.fromisoformat(run_at).tzinfo is not None
        except ValueError:
            return False
    return False


def _as_utc(value: datetime | str | None) -> datetime | None:
    """A stored timestamp (ISO string from the repository, or a datetime) as aware UTC."""
    if value is None:
        return None
    if isinstance(value, str):
        value = datetime.fromisoformat(f"{value[:-1]}+00:00" if value.endswith("Z") else value)
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


class RunWorker:
    """Each time is one run of the agent in a conversation."""

    kinds = RUN_CONTEXT_MODES

    def __init__(
        self,
        *,
        task_repo,
        task_run_repo,
        launch_run: Callable[..., Awaitable[dict[str, Any]]],
        unwinding: Callable[[datetime], Awaitable[frozenset[str]]],
        own_stop_available: bool | None = None,
        multi_instance: bool = False,
        run_lease_grace_seconds: int = 10,
        max_run_seconds: int | None = None,
        stop_run: Callable[[str], Awaitable[object]] | None = None,
        run_is_live: Callable[[str], Awaitable[bool | None]] | None = None,
        get_run_task: Callable[[str], Awaitable[asyncio.Task | None]] | None = None,
    ) -> None:
        self._task_repo = task_repo
        self._task_run_repo = task_run_repo
        self._launch_run = launch_run
        # Occurrences whose run a worker task in this process still holds.
        self._unwinding = unwinding
        # Whether scheduled runs get stop_scheduled_task (scheduler.tool_enabled).
        # Decides how a launch phrases the user's stop rule (stop_rule.launch_prompt).
        # None (production) reads the live config at each launch, the same source
        # the run itself uses to grant the tool; a bool is a fixed test override.
        self._own_stop_available = own_stop_available
        self._multi_instance = multi_instance
        self._run_lease_grace_seconds = run_lease_grace_seconds
        self._skip_next_lease_reconciliation = False
        # A run that cannot be stopped has no limit.
        self.max_run_seconds = max_run_seconds if stop_run is not None else None
        self._stop_run = stop_run
        self._run_is_live = run_is_live
        self.get_run_task = get_run_task

    async def preflight(self) -> None:
        return None

    async def start(self, task: dict[str, Any], occurrence: dict[str, Any], *, now: datetime, claim: ScheduledLaunchClaim | None) -> dict[str, Any]:
        try:
            return await self._launch(task, occurrence, now=now, claim=claim)
        except Exception as exc:
            if is_overlap_conflict(exc):
                raise Wait(str(exc)) from exc
            raise

    async def _launch(self, task: dict[str, Any], occurrence: dict[str, Any], *, now: datetime, claim: ScheduledLaunchClaim | None) -> dict[str, Any]:
        thread_id = occurrence["thread_id"]
        # Goals, notes, the stop rule and the previous-run reference apply
        # to every task, whether a chat or the tasks page created it.
        metadata = {
            "scheduled_task_id": task["id"],
            "scheduled_task_run_id": occurrence["id"],
            "scheduled_trigger": occurrence["trigger"],
            "scheduled_context_mode": task.get("context_mode"),
        }
        if task.get("origin_thread_id") is not None:
            metadata["scheduled_tool_created"] = True  # informational only
        # The stop rule is composed only here, never stored in the prompt.
        done_when = await self._done_when(task)
        prompt = launch_prompt(task["prompt"], task.get("stop_condition"), can_stop=await self._can_stop_itself(), done_when=done_when)
        notes = task.get("standing_notes") or []
        if notes:
            prompt += "\n\n<standing_notes>\n" + "\n".join(f"- {note}" for note in notes) + "\n</standing_notes>"
        if task.get("goal_objective") is not None:
            metadata["scheduled_goal_objective"] = task["goal_objective"]
        previous_lookup = getattr(self._task_run_repo, "previous_occurrence", None)
        if task.get("context_mode") == "fresh_thread_per_run" and task["schedule_type"] != "once" and callable(previous_lookup):
            previous = await previous_lookup(task["id"], before_task_run_id=occurrence["id"])
            if previous is not None and previous.get("thread_id") != thread_id:
                metadata["scheduled_previous_thread_id"] = previous["thread_id"]
        origin, title = await self.provenance(task, occurrence, now=now)
        if done_when:
            origin["done_when"] = done_when
        return await self._launch_run(
            thread_id=thread_id,
            assistant_id=task.get("assistant_id"),
            prompt=prompt,
            owner_user_id=task.get("user_id"),
            metadata=metadata,
            origin=origin,
            title=title,
            **({"texts_since": since} if (since := await self._texts_since(task, done_when)) else {}),
            **({"scheduled_launch_claim": claim} if claim is not None else {}),
        )

    async def _texts_since(self, task: dict[str, Any], done_when: str | None) -> str | None:
        """The oldest of the texts that the run is given, from the row they were read from.

        A text that came with the task is no newer than the task, nor than the
        conversation that the task was made in.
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
        for key, text in carried:
            if not text:
                continue
            moment = datetime.fromisoformat(task[key]) if task.get(key) else None
            if created is not None and written_with_the_task(moment, created):
                moment, came_with_the_task = created, True
            if moment is not None:
                moments.append(moment)
        if came_with_the_task and task.get("origin_thread_id") is not None:
            moments.append(await self._task_repo.conversation_began(task["origin_thread_id"]))
        return min(moments).isoformat() if moments else None

    async def _done_when(self, task: dict[str, Any]) -> str | None:
        """Read beside the task. It fails the start rather than leave out what the person asked for."""
        if not timed_tasks.SYNTH_TASKS_READY:
            return None
        (words,) = await self._task_repo.words_beside([task])
        return words["done_when"]

    async def _can_stop_itself(self) -> bool:
        """Whether the launched run will be given stop_scheduled_task.

        Read per launch from the live config, like ``start_run`` (which decides
        whether the run gets the tool) and ``/api/features``, so a config reload
        never tells a run to call a tool it does not have.
        """
        if self._own_stop_available is not None:
            return self._own_stop_available
        from deerflow.config.app_config import get_app_config
        from deerflow.scheduler.runtime import scheduler_tools_enabled

        try:
            return scheduler_tools_enabled(await asyncio.to_thread(get_app_config))
        except Exception:
            logger.warning("Could not read the scheduler tool setting; phrasing the stop rule without the tool", exc_info=True)
            return False

    async def provenance(self, task: dict[str, Any], occurrence: dict[str, Any], *, now: datetime) -> tuple[dict[str, Any], str | None]:
        """What the run thread shows about this launch, and its title.

        ``origin`` carries the user-language parts (instructions, stop
        condition, notes) so the run thread never has to show the launched
        text, which also holds host-written English. The run number is the
        one the run row shows once the launch is accounted.
        """
        trigger = occurrence["trigger"]
        # Use the occurrence's admitted time for every trigger. A manual trial
        # retried by the queue drain must reproduce the first request's origin;
        # falling back to the retry clock changes start_run's idempotent input.
        scheduled_for = _as_utc(occurrence.get("scheduled_for")) or now
        run_number = None
        number_lookup = getattr(self._task_run_repo, "run_number", None)
        if trigger == "scheduled" and callable(number_lookup):
            try:
                run_number = await number_lookup(occurrence["id"])
            except Exception:
                logger.warning("Scheduled task-run %s: run number lookup failed", occurrence["id"], exc_info=True)
        origin = {
            "task_id": task["id"],
            "task_run_id": occurrence["id"],
            "trigger": trigger,
            "run_number": run_number,
            "scheduled_for": scheduled_for.isoformat(),
            "timezone": task["timezone"],
            "schedule_type": task.get("schedule_type"),
            "task_title": task.get("title") or "",
            "instructions": task["prompt"],
            "stop_condition": task.get("stop_condition"),
            "standing_notes": list(task.get("standing_notes") or []),
        }
        title = None
        if task.get("context_mode") == "fresh_thread_per_run":
            title = origin["task_title"][:80]
            if not _zone_is_placeholder(task):
                zone = ZoneInfo(validate_timezone(task["timezone"]))
                title = f"{title} · {scheduled_for.astimezone(zone):%m-%d %H:%M}"
            elif run_number is not None:
                # No zone the reader would recognise: name the run, not a UTC time.
                title = f"{title} · #{run_number}"
        return origin, title

    async def stop(self, run_id: str) -> object:
        if self._stop_run is None:
            raise RuntimeError("scheduled runs cannot be stopped here")
        return await self._stop_run(run_id)

    async def ended(self, run_id: str) -> asyncio.Future | bool | None:
        if self.get_run_task is not None:
            return await self.get_run_task(run_id)
        if self._run_is_live is not None:
            live = await self._run_is_live(run_id)
            return None if live is None else not live
        return None

    async def recover(self, *, now: datetime, starting: bool = False) -> None:
        # The repositories' recovery looks at the kinds of this worker unless
        # it is told otherwise.
        if self._multi_instance:
            if self._skip_next_lease_reconciliation and not starting:
                self._skip_next_lease_reconciliation = False
                return
            await self._reconcile_leases(now=now)
            self._skip_next_lease_reconciliation = starting
        elif starting:
            await self._sweep_after_restart()
        else:
            await self._reconcile_this_process(now=now)

    async def _sweep_after_restart(self) -> None:
        # This destructive sweep is safe only while Gateway lifespan awaits
        # the scheduler's start(): no request or poll admission can create a
        # run owned by this process yet. Complete occurrence -> parent recovery
        # before returning; moving either pass into a poll can interrupt live
        # work or race manual admission.
        try:
            stale = await self._task_run_repo.mark_stale_active_runs(error=RUN_ERROR_RESTARTED)
            if stale:
                logger.warning("Marked %d stale scheduled task run(s) as interrupted after restart", stale)
        except Exception:
            logger.exception("Failed to sweep stale scheduled task runs at startup")
            raise
        try:
            # The run rows above are only half the story: a launched `once`
            # task is parked in "running" until the (now dead) completion hook
            # would have finalized it.
            stuck = await self._task_repo.cancel_stuck_once_tasks(error=RUN_ERROR_RESTARTED)
            if stuck:
                logger.warning("Reconciled %d stuck once task(s) after restart", stuck)
        except Exception:
            logger.exception("Failed to reconcile stuck once tasks at startup")
            raise

    async def _reconcile_this_process(self, *, now: datetime) -> None:
        try:
            await self._task_run_repo.recover_expired_launch_claims(
                error=RUN_ERROR_LEASE_LOST,
                now=now,
            )
        except Exception:
            # Like the reconciliation below: a failed recovery pass must
            # not keep every other due task from being admitted.
            logger.exception("Failed to recover expired scheduled launch claims")
        try:
            finalized = await self._task_repo.reconcile_terminal_runs(now=now, skip_task_run_ids=await self._unwinding(now))
            if finalized:
                logger.info("Finalized %d scheduled occurrence(s) from terminal durable runs", finalized)
        except Exception:
            # The pass already isolates per-occurrence failures; a remaining
            # failure (e.g. the candidate query) must not skip admission or
            # queue draining for this poll.
            logger.exception("Failed to reconcile terminal scheduled runs")
        # A startup repair that failed once keeps its exact identity for a
        # targeted retry. No later single-instance poll revisits an orphaned
        # ``running`` occurrence, or a ``running`` once parent, otherwise.
        try:
            retried = await self._task_run_repo.retry_pending_startup_recovery(
                error=RUN_ERROR_RESTARTED,
                now=now,
            )
            if retried:
                logger.warning("Reconciled %d scheduled occurrence(s) on startup recovery retry", retried)
        except Exception:
            logger.exception("Failed to retry startup scheduled occurrence recovery")
        try:
            retried = await self._task_repo.retry_pending_startup_once_tasks(
                error=RUN_ERROR_RESTARTED,
                now=now,
            )
            if retried:
                logger.warning("Reconciled %d stuck once task(s) on startup recovery retry", retried)
        except Exception:
            logger.exception("Failed to retry startup once task reconciliation")

    async def _reconcile_leases(self, *, now: datetime) -> None:
        try:
            stale = await self._task_run_repo.reconcile_active_runs(
                error=RUN_ERROR_LEASE_LOST,
                now=now,
                lease_grace_seconds=self._run_lease_grace_seconds,
            )
            if stale:
                logger.warning("Marked %d stale scheduled task run(s) as interrupted after lease reconciliation", stale)
        except Exception:
            logger.exception("Failed to reconcile scheduled task runs with leases")
        try:
            stuck = await self._task_repo.reconcile_stuck_once_tasks(
                error=RUN_ERROR_LEASE_LOST,
                now=now,
                lease_grace_seconds=self._run_lease_grace_seconds,
            )
            if stuck:
                logger.warning("Reconciled %d stuck once task(s) after lease reconciliation", stuck)
        except Exception:
            logger.exception("Failed to reconcile once tasks with leases")
