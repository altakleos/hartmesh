"""Does the times of the synths' tasks: each becomes one assignment and is started as its owner would.

It implements ``app.scheduler.workers.Worker``. The Gateway gives it to the
scheduler at its start, if ``timed_tasks.SYNTH_TASKS_READY`` is on then.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Collection
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select

from app.gateway.storage_spaces import storage_state
from app.gateway.work_execution import activate_work
from app.scheduler.run_time_bound import _STOP_REQUEST_TIMEOUT_SECONDS as STOP_REQUEST_TIMEOUT_SECONDS
from app.scheduler.run_time_bound import _STOP_RETRY_DELAYS as STOP_RETRY_DELAYS
from app.scheduler.workers import CannotStart, Wait
from app.telegram_bots.authority import AccessOff, AuthorityUnavailable, CeilingRefused, internal_request, require
from deerflow.agent_instances import timed_tasks
from deerflow.agent_instances.contract import AgentConflict, AgentDenied, ExecutionUnavailable, InstanceIdentity, Refusal
from deerflow.agent_instances.timed_pieces import MAX_STARTS, SourceMissing, TimedPieces
from deerflow.agent_instances.work import AgentWork
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.scheduled_task_details import ScheduledTaskDetailsRepository
from deerflow.persistence.scheduled_task_details.model import Held
from deerflow.persistence.scheduled_tasks.model import SYNTH_CONTEXT_MODE
from deerflow.runtime.run_origin import make_origin
from deerflow.scheduler.runtime import ScheduledLaunchClaim
from deerflow.spaces.runtime_owner import StorageRuntimeUnavailable

logger = logging.getLogger(__name__)

# What a task's owner has to have when its time comes.
STARTS = ("agents:write", "runs:create")

# Nothing is wrong with the task: there is no room, or the host is not ready
# yet. After ``held``, ``hold`` is asked again what becomes of the time.
WAITS = frozenset({"busy", "work-limit", "run-limit", "restarting", "starting-elsewhere", "storage-busy", "execution-unavailable", "lifecycle-pending", "held"})


async def with_rights(tasks: list[dict]) -> list[dict]:
    """These tasks as they are read; where an owner may not start work, that keeps their next time from starting."""
    waiting = [task for task in tasks if task["status"] == "enabled" and task["next_run_at"] is not None and task["next_blocked"] is None]
    for owner_id in {task["synth"]["owner_id"] for task in waiting}:
        try:
            await require(owner_id, *STARTS)
        except CeilingRefused:
            for task in waiting:
                if task["synth"]["owner_id"] == owner_id:
                    task["next_blocked"] = CeilingRefused.reason
        except (AccessOff, AuthorityUnavailable):
            pass  # The tasks of an account that is off are held; a fault says nothing about the rights.
    return tasks


class SynthWorker:
    kinds = frozenset({SYNTH_CONTEXT_MODE})
    # The scheduler would fail the time before its work has ended: ``recover`` keeps the limit instead.
    max_run_seconds = None

    def __init__(self, app: Any, *, limit_seconds: int | None = None) -> None:
        """``limit_seconds`` is ``scheduler.synth_max_run_seconds``."""
        self._app = app
        self._limit_seconds = limit_seconds
        self._recovered = False
        # How often each run past its limit was asked to end, and when to ask next.
        self._stops: dict[str, tuple[int, datetime]] = {}

    def _agents(self):
        agents = getattr(self._app.state, "agent_instances", None)
        if agents is None:
            raise Wait("execution-unavailable")
        return agents

    def _pieces(self) -> TimedPieces:
        return TimedPieces(AgentWork(self._agents()))

    async def _provider_paused(self) -> bool:
        """The provider turned the storage of all synths off. A fault of it is no pause: then a time waits."""
        return (await storage_state(self._app)).state == "off"

    async def hold(self, session, task_id: str, *, besides: str | None = None) -> Held | None:
        if await self._provider_paused():
            return Held("provider_paused")
        return await timed_tasks.holds_back(session, task_id, besides=besides)

    async def preflight(self) -> Collection[str]:
        """The waiting times whose synth has no room now. Reads only."""
        if await self._provider_paused():
            return ()  # nothing waits for room: ``hold`` ends them
        agents = self._agents()
        waiting = await ScheduledTaskDetailsRepository(agents._sf).list_waiting()
        if not waiting:
            return ()
        async with agents._sf() as session:
            # One that is paused needs no room: ``hold`` ends its times.
            rows = await session.scalars(select(AgentInstanceRow).where(AgentInstanceRow.id.in_({time["instance_id"] for time in waiting}), AgentInstanceRow.status == "active"))
            synths = [InstanceIdentity.from_row(row) for row in rows]
        busy = set()
        for synth in synths:
            state = await agents.execution_probe(synth.id) if agents.execution_probe is not None else None
            try:
                if state is not None and state.execution != "ready":
                    raise ExecutionUnavailable(state.reason)
                if agents.residents is not None and synth.home_id is not None:
                    agents.residents.require_room(synth, work=True)
            except Refusal:
                busy.add(synth.id)
        # One that has its assignment may be under way already: ``start`` finds out.
        return {time["occurrence_id"] for time in waiting if time["instance_id"] in busy and time["work_id"] is None}

    async def start(self, task: dict[str, Any], occurrence: dict[str, Any], *, now: datetime, claim: ScheduledLaunchClaim | None) -> dict[str, Any] | None:
        if claim is None:
            raise RuntimeError("a synth's time starts only under a numbered claim")
        pieces = self._pieces()
        try:
            return await self._start(pieces, claim, owner_id=task["user_id"])
        except Exception:
            # Whatever was refused or changed meanwhile: with a run at work, the time follows it.
            run = await pieces.run_of(claim)
            if run is None:
                raise
            return run

    async def _start(self, pieces: TimedPieces, claim: ScheduledLaunchClaim, *, owner_id: str) -> dict[str, Any] | None:
        try:
            await require(owner_id, *STARTS)
            resumes = await pieces.goes_on(claim, owner_id=owner_id)
            if resumes is not None:
                try:
                    await activate_work(await self._request(owner_id, claim, resumes), instance_id=resumes.instance_id, work_id=resumes.work_id, body=resumes.request, admission=pieces.goes_on_admission(claim, owner_id=owner_id))
                except (AgentConflict, Refusal) as exc:
                    # "piece-working": the work does not wait for "Resume" any more, so this very time is to run anew.
                    if exc.reason in {"work-changed", "work-closed", "piece-working"}:
                        raise Wait("held") from exc  # by a person, just now: it is looked at again
                    raise
                return None
            await pieces.make(claim, owner_id=owner_id)
            return await self._activate(pieces, claim, owner_id=owner_id)
        except AuthorityUnavailable:
            raise Wait("authority-unavailable") from None
        except AccessOff as exc:
            raise CannotStart("account-off", {"code": "account-off"}) from exc
        except SourceMissing as exc:
            raise CannotStart(exc.reason, {"code": exc.reason, "file": exc.file}) from exc
        except StorageRuntimeUnavailable as exc:
            await pieces.discard(claim.occurrence_id, claim=claim)
            raise Wait("execution-unavailable") from exc
        except (Refusal, AgentDenied, AgentConflict, CeilingRefused) as exc:
            reason = "held" if await pieces.paused_first(claim.occurrence_id) else getattr(exc, "reason", None)
            if reason in WAITS:
                # The words are read again when there is room.
                await pieces.discard(claim.occurrence_id, claim=claim)
                raise Wait(reason) from exc
            raise CannotStart(reason or str(exc), {"code": reason} if reason else None) from exc

    async def _request(self, owner_id: str, claim, start):
        from deerflow.runtime.result_history import Transfer
        from deerflow.scheduler.instruction_sources import for_assignment

        material = await for_assignment(self._agents()._sf, owner_id, claim.occurrence_id, start)
        request = internal_request(self._app, owner_id)
        request.state.run_origin = make_origin("schedule")
        request.state._notification_source = (Transfer(claim.occurrence_id, material),)
        return request

    async def _activate(self, pieces: TimedPieces, claim: ScheduledLaunchClaim, *, owner_id: str) -> dict[str, Any]:
        for _ in range(MAX_STARTS + 1):
            start = await pieces.next_start(claim, owner_id=owner_id)
            if start.run_id is not None:
                return {"run_id": start.run_id, "thread_id": start.thread_id}
            request = await self._request(owner_id, claim, start)
            await activate_work(request, instance_id=start.instance_id, work_id=start.work_id, body=start.request, admission=pieces.start_admission(claim, owner_id=owner_id))
        raise CannotStart("run-never-started", {"code": "run-never-started"})

    async def stop(self, run_id: str) -> object:
        return await self._app.state.run_manager.cancel(run_id, action="interrupt")

    async def ended(self, run_id: str) -> asyncio.Future | bool | None:
        # ``recover`` reads the end from the attempt; there is nothing to observe here.
        return None

    async def recover(self, *, now: datetime, starting: bool = False) -> None:
        off = await self._provider_paused()
        if off or getattr(self._app.state, "agent_instances", None) is not None:
            pieces = TimedPieces(None, sessions=self._app.state.scheduled_task_run_repo._sf) if off else self._pieces()
            too_long = await pieces.recover(now=now, everything=not self._recovered, limit_seconds=self._limit_seconds)
            self._recovered = True
            self._stops = {run_id: asked for run_id, asked in self._stops.items() if run_id in too_long}
            await asyncio.gather(*(self._stop_again(run_id, now=now) for run_id in too_long))

    async def _stop_again(self, run_id: str, *, now: datetime) -> None:
        """Ask a run past its limit to end, as often as the scheduler asks its own. It keeps its place until it has."""
        asked, next_at = self._stops.get(run_id, (0, now))
        if asked > len(STOP_RETRY_DELAYS) or now < next_at:
            return
        delay = STOP_RETRY_DELAYS[min(asked, len(STOP_RETRY_DELAYS) - 1)]
        self._stops[run_id] = asked + 1, now + timedelta(seconds=delay)
        try:
            await asyncio.wait_for(self.stop(run_id), timeout=STOP_REQUEST_TIMEOUT_SECONDS)
        except Exception:
            logger.warning("Run %s of a synth's task is past its time limit and did not answer stop request %d", run_id, asked + 1, exc_info=True)
