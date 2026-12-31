"""Host-owned explicit Work attempts, fenced reports and terminal reconciliation."""

import logging
import math
import re
from collections.abc import Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import func, select

from deerflow.access import conversations as conversation_access
from deerflow.access import tasks as task_access
from deerflow.agent_instances import timed_tasks
from deerflow.agent_instances.contract import AgentConflict, AgentDenied, NotGiver, WorkRefused
from deerflow.agent_instances.human_input import HumanInput
from deerflow.agent_instances.work import UNRESOLVED, AgentWork, _date
from deerflow.agent_instances.work_contract import WorkSource
from deerflow.agent_instances.work_execution_contract import ActivateWork, ReportWork
from deerflow.persistence.agent_instances.human_input import HumanInputEventRow, HumanInputRequestRow, HumanInputResponseRow
from deerflow.persistence.agent_instances.model import AgentConversationRow, AgentLifecycleRow
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkEventRow, AgentWorkRow
from deerflow.persistence.thread_meta.beginning import conversation_began
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.runtime.runs.capture_io import run_capture_io
from deerflow.runtime.runs.schemas import MODEL_STREAM_INTERRUPTED_STOP_REASON
from deerflow.utils.file_io import await_drained

logger = logging.getLogger(__name__)

# Why an attempt ended that the host stopped at the time limit of its task.
TIME_LIMIT = "time-limit"


@asynccontextmanager
async def _activation_transaction(session, on_rollback):
    transaction = await session.begin()
    try:
        yield
    except BaseException:
        # A failed commit is deliberately outside this branch: an unknown
        # commit outcome must retain its host admission promise.
        await transaction.rollback()
        if on_rollback is not None:
            on_rollback()
        raise
    else:
        await transaction.commit()


@dataclass
class WorkAttempt:
    """Transient host capability. Never deserialize it from messages or run config."""

    service: "WorkExecution" = field(repr=False)
    work_id: str
    attempt_id: str
    run_id: str | None = None
    retired: bool = False
    owned_cleanup_confirmed: bool = False

    async def validate(self, execution):
        if self.retired:
            raise AgentDenied("The Work attempt is no longer active")
        await self.service.validate(execution, self)

    async def bind(self, execution, record, incarnation):
        await self.service.bind(execution, self, record, incarnation)

    async def observe_run(self, execution, record):
        await self.service.observe_run(execution, self, record)

    async def workspace_ready(self, execution, attachment_id: str) -> None:
        await self.service.workspace_ready(execution, self, attachment_id)

    async def report(self, execution, request):
        if self.retired:
            raise AgentDenied("The Work attempt is no longer active")
        return await self.service.report(execution, self, request)

    async def context(self, execution, *, response_offset=0):
        from deerflow.agent_instances.earlier_files import told

        return await told(execution, await self.service.context(execution, self, response_offset=response_offset))

    async def finish(self, execution, record, *, settled):
        self.retired = True
        return await self.service.finish(execution, self, record, settled=settled)


class WorkExecution:
    def __init__(self, work: AgentWork):
        self.work = work
        self.agents = work.agents
        self._sf = work._sf

    async def _sources(self, session, row):
        sources = list(row.sources) + (row.blocker or {}).get("sources", [])
        sources += await HumanInput.decision_sources(session, row)
        attempt = await session.scalar(select(AgentWorkAttemptRow).where(AgentWorkAttemptRow.work_id == row.id, AgentWorkAttemptRow.status.in_(UNRESOLVED)))
        sources += (attempt.candidate or {}).get("sources", []) if attempt else []
        return sources

    async def _locked(self, session, execution, work_id, *, extra_sources=()):
        """Resource → thread → instance → Work; repeat the source snapshot under locks.

        Its person needs the synth here. Only ``reserve`` asks whether they read
        the assignment: work that has begun goes on without that.
        """
        await self.agents._reserve_writer(session)
        initial = await self.work._row(session, execution.instance.id, work_id, reader=None)
        sources = await self._sources(session, initial)
        # Home belongs to the same ordered resource lock domain as source Spaces.
        # Include it without manufacturing a file locator.
        from deerflow.persistence.spaces.model import SpaceRow

        for space_id in sorted({execution.instance.home_id} | {s["space_id"] for s in sources} | {s.space_id for s in extra_sources}):
            await session.execute(select(SpaceRow).where(SpaceRow.id == space_id).with_for_update())
        thread = (await session.execute(select(ThreadMetaRow).where(ThreadMetaRow.thread_id == execution.thread_id).with_for_update())).scalar_one_or_none()
        parent, _ = await self.work._parent(session, execution.requester, execution.instance.id, lock=True)
        row = await self.work._row(session, parent.id, work_id, reader=None, lock=True)
        binding = await session.get(AgentConversationRow, execution.thread_id)
        bound = binding is not None and binding.instance_id == parent.id and (binding.kind != "assignment" or binding.work_id == work_id)
        if thread is None or thread.incarnation != execution.thread_incarnation or not bound:
            raise AgentDenied("Work conversation binding changed", reason="conversation-changed")
        home = await session.get(SpaceRow, execution.instance.home_id)
        if home is None or home.status != "active" or home.generation != execution.home_generation:
            raise AgentDenied("Work Home changed", reason="space-changed")
        if sources != await self._sources(session, row):
            raise AgentConflict("Work sources changed; reload before acting", reason="sources-changed")
        return parent, row

    async def _admit(self, session, execution, parent, row):
        await self.work.require_active(session, parent)
        if parent.generation != execution.instance.generation or parent.definition_revision != execution.definition.revision:
            raise AgentDenied("Work requires an active reconciled mandate", reason="execution-stale")
        await self._require_open(session, parent, row)

    @staticmethod
    async def _require_open(session, parent, row):
        """What an assignment must be for work on it to start, or to go on.

        The files it already names refuse nothing: the synth reads what is still
        there, and the work goes on without what is not.
        """
        if row.definition_revision != parent.definition_revision:
            raise WorkRefused("Work requires an active reconciled mandate", reason="brief-changed")
        if await session.scalar(select(AgentLifecycleRow.operation_id).where(AgentLifecycleRow.instance_id == parent.id, AgentLifecycleRow.phase == "pending")):
            raise WorkRefused(f"Something else is being done to {parent.name} right now. Try again when it has finished.", reason="lifecycle-pending")
        if row.status not in {"open", "blocked"}:
            raise AgentConflict("Work requires Changes requested or Reopen before activation", reason="awaiting-review" if row.status == "submitted" else "work-closed")

    @staticmethod
    def _require_current(row, request):
        if (row.revision, row.assignment_revision) != (request.expected_revision, request.expected_assignment_revision):
            raise AgentConflict("Work changed; reload before activation", reason="work-changed")

    async def require_startable(self, *, actor, instance_id, work_id, request: ActivateWork | None):
        """Refuse before a conversation is started what ``reserve`` would refuse; a replay names no request."""
        async with self._sf() as session:
            parent, view = await self.work._parent(session, actor, instance_id)
            row = await self.work._row(session, instance_id, work_id, reader=actor)
            if request is not None and timed_tasks.SYNTH_TASKS_READY:
                await self.work._require_in_hand(session, actor, view, work_id)
            await self.work.require_active(session, parent)
            if request is not None:
                await self._require_open(session, parent, row)
                self._require_current(row, request)

    async def reserve(self, *, execution, work_id, request: ActivateWork, before_admit: Callable[[str], None] | None = None, on_rollback: Callable[[], None] | None = None, admission=None):
        # Only a saved Telegram act names the conversation it was saved for.
        request = type(request).model_validate(request.model_dump())
        named = getattr(request, "thread_id", None)
        if named not in {None, execution.thread_id} or not execution.execution_allowed:
            raise AgentDenied("Activation requires the admitted conversation", reason="conversation-mismatch")
        await execution.authority.validate(execution)

        async def perform():
            async with self._sf() as session, _activation_transaction(session, on_rollback):
                parent, row = await self._locked(session, execution, work_id)
                if not await task_access.may_read(session, row.id, execution.requester.subject_id):
                    raise AgentDenied("Work is unavailable")
                attempt = await session.scalar(select(AgentWorkAttemptRow).where(AgentWorkAttemptRow.work_id == row.id, AgentWorkAttemptRow.activation_id == request.operation_id))
                if attempt is not None:
                    if not task_access.requested_by(attempt.requester_id, execution.requester.subject_id) or attempt.request != request.model_dump(mode="json"):
                        raise AgentConflict("Activation identity belongs to another request", reason="operation-mismatch")
                    if admission is not None and attempt.run_id is None and attempt.status in UNRESOLVED:
                        # A saved launch promise can still create a run. Its
                        # caller's final consent must survive exact replay too.
                        await admission(session)
                    return WorkAttempt(self, row.id, attempt.id, attempt.run_id, attempt.status not in UNRESOLVED)
                if timed_tasks.SYNTH_TASKS_READY and row.id not in await task_access.held_by(session, [row.id], execution.requester.subject_id):
                    raise NotGiver
                if admission is not None:
                    await admission(session)
                await self._admit(session, execution, parent, row)
                await timed_tasks.require_newest(session, row.id, starts=request.operation_id)
                self._require_current(row, request)
                unresolved = await session.scalar(select(AgentWorkAttemptRow.status).where(AgentWorkAttemptRow.work_id == row.id, AgentWorkAttemptRow.status.in_(UNRESOLVED)))
                if unresolved is not None:
                    raise AgentConflict("Reconcile the prior attempt before activating", reason="attempt-running" if unresolved in {"starting", "running"} else "attempt-unsettled")
                await timed_tasks.use_up_date(session, row.id)
                attempt_id = uuid4().hex
                # Exact replay and current authority precede this pure host
                # predicate. Capacity/physical work belongs outside SQL; bind
                # the retained memory promise before any durable attempt write.
                if before_admit is not None and before_admit(attempt_id) is not None:
                    raise TypeError("Work admission requires a synchronous memory-only predicate")
                attempt = AgentWorkAttemptRow(
                    id=attempt_id,
                    work_id=row.id,
                    activation_id=request.operation_id,
                    requester_id=execution.requester.subject_id,
                    assignment_revision=row.assignment_revision,
                    instance_generation=parent.generation,
                    definition_revision=parent.definition_revision,
                    status="starting",
                    thread_id=execution.thread_id,
                    incarnation=execution.thread_incarnation,
                    request=request.model_dump(mode="json"),
                )
                session.add(attempt)
                self._advance(row)
                await self.work._event(session, execution.requester, row, request, "activate")
                if admission is not None:
                    await admission(session)
                return WorkAttempt(self, row.id, attempt.id)

        return await await_drained(perform())

    async def _current(self, session, execution, scope, *, starting=False, extra_sources=()):
        parent, row = await self._locked(session, execution, scope.work_id, extra_sources=extra_sources)
        attempt = await session.get(AgentWorkAttemptRow, scope.attempt_id)
        if (
            attempt is None
            or attempt.work_id != row.id
            or attempt.assignment_revision != row.assignment_revision
            or attempt.instance_generation != parent.generation
            or attempt.definition_revision != parent.definition_revision
            or not task_access.requested_by(attempt.requester_id, execution.requester.subject_id)
            or attempt.thread_id != execution.thread_id
            or attempt.incarnation != execution.thread_incarnation
            or attempt.status not in (("starting", "running") if starting else ("running",))
            or not starting
            and (not scope.run_id or attempt.run_id != scope.run_id)
        ):
            raise AgentDenied("The current Work attempt changed")
        await self._admit(session, execution, parent, row)
        return parent, row, attempt

    async def validate(self, execution, scope):
        async with self._sf() as session, session.begin():
            await self._current(session, execution, scope)

    async def activation_exists(self, work_id: str, activation_id: str) -> bool:
        """Host-only retry lookup; it does not admit the actor or request."""
        async with self._sf() as session:
            return await session.scalar(select(AgentWorkAttemptRow.id).where(AgentWorkAttemptRow.work_id == work_id, AgentWorkAttemptRow.activation_id == activation_id)) is not None

    async def activation_receipt(self, *, actor, instance_id, work_id, request: ActivateWork):
        """Observe the exact admitted attempt without launching a runless promise.

        A reservation event alone cannot settle a caller's activation journal:
        its original starting attempt may still need the host launch recovery.
        Current access and the original actor/body remain mandatory.
        """
        request = type(request).model_validate(request.model_dump())
        async with self._sf() as session:
            parent, _ = await self.work._parent(session, actor, instance_id)
            receipt = await self.work._receipt(session, actor, parent, request, work_id)
            if receipt is None:
                return None
            attempt = await session.scalar(select(AgentWorkAttemptRow).where(AgentWorkAttemptRow.work_id == work_id, AgentWorkAttemptRow.activation_id == request.operation_id))
            if attempt is None or not task_access.requested_by(attempt.requester_id, actor.subject_id) or attempt.request != request.model_dump(mode="json"):
                raise AgentConflict("Activation receipt binding changed", reason="operation-mismatch")
            if attempt.run_id is None and attempt.status in UNRESOLVED:
                return None
            row = await self.work._row(session, instance_id, work_id, reader=actor)
            result = await self.work._project(session, actor, parent, self.work._snapshot(row), attempt=attempt)
            return {**result, "activation_receipt": {"operation_id": request.operation_id, "attempt_id": attempt.id}}

    @staticmethod
    async def _workspace_attachment(session, parent, attachment_id, *, host_id=None, generation=None):
        """Exact Home/actor correlation; historical generations remain valid."""
        from deerflow.persistence.spaces.lifecycle import SpaceAttachmentRow, SpaceMountRow, StorageHostReplacementRow

        attached = await session.get(SpaceAttachmentRow, attachment_id, populate_existing=True)
        if attached is None or (attached.actor_kind, attached.actor_id) != ("nonhuman", parent.principal_id):
            return None
        if attached.container_id is not None and (not isinstance(attached.container_id, str) or not re.fullmatch(r"[0-9a-f]{64}", attached.container_id)):
            return None
        mounts = (await session.execute(select(SpaceMountRow).where(SpaceMountRow.attachment_id == attached.id))).scalars().all()
        if len(mounts) != 1 or (mounts[0].space_id, mounts[0].alias, mounts[0].writable) != (parent.home_id, "home", 1):
            return None
        if not 1 <= mounts[0].generation <= 2**31 - 1 or (generation is not None and mounts[0].generation != generation):
            return None
        if host_id is not None and attached.host_id != host_id and await session.get(StorageHostReplacementRow, (attached.host_id, host_id)) is None:
            return None
        return attached

    async def workspace_ready(self, execution, scope, attachment_id: str) -> None:
        """Record readiness before execution, under existing admission locks."""
        from deerflow.spaces.attachments import SpaceAttachments

        SpaceAttachments._identifier(attachment_id)

        async def perform():
            async with self._sf() as session, session.begin():
                parent, _row, attempt = await self._current(session, execution, scope)
                expected_host = getattr(getattr(getattr(self.agents.files, "attachments", None), "provider", None), "host_id", None)
                attached = await self._workspace_attachment(session, parent, attachment_id, generation=execution.home_generation)
                if attached is None or attached.phase != "active" or attached.container_id is None or expected_host is None or attached.host_id != expected_host:
                    raise AgentDenied("The ready workspace does not match the Work Home")
                if attempt.attachment_id is not None and attempt.attachment_id != attachment_id:
                    raise AgentConflict("The attempt already recorded another workspace")
                attempt.attachment_id = attachment_id
                if attempt.workspace_ready_at is None:
                    attempt.workspace_ready_at = datetime.now(UTC)

        await await_drained(perform())

    async def settle_contained(
        self, *, instance_id: str, host_id: str, reason: str, attachment_id: str | None, unstarted_after: float | None = None, live_run_ids: frozenset[str], live_attempts: Callable[[], frozenset[str]] | None = None
    ) -> list[str]:
        """Settle failed host outcomes; physical capacity remains independent."""
        from deerflow.persistence.agent_instances.model import AgentInstanceRow
        from deerflow.persistence.spaces.model import SpaceRow
        from deerflow.spaces.attachments import FENCE_REASONS, SpaceAttachments

        if not isinstance(host_id, str) or not host_id or len(host_id) > 128 or reason not in FENCE_REASONS | {"run-never-started"}:
            raise ValueError("Host settlement requires bounded host and reason facts")
        if attachment_id is not None:
            SpaceAttachments._identifier(attachment_id)
        if unstarted_after is not None and (isinstance(unstarted_after, bool) or not math.isfinite(unstarted_after) or unstarted_after < 0):
            raise ValueError("Unstarted age must be finite and nonnegative")

        async def perform():
            settled = []
            async with self._sf() as session, session.begin():
                await self.agents._reserve_writer(session)
                home_id = await session.scalar(select(AgentInstanceRow.home_id).where(AgentInstanceRow.id == instance_id))
                if home_id is None or await session.scalar(select(SpaceRow).where(SpaceRow.id == home_id).with_for_update()) is None:
                    return []
                parent = await session.scalar(select(AgentInstanceRow).where(AgentInstanceRow.id == instance_id).with_for_update().execution_options(populate_existing=True))
                if parent is None or parent.home_id != home_id:
                    raise AgentConflict("Work Home changed during host settlement")
                candidates = (
                    await session.execute(
                        select(AgentWorkAttemptRow.id, AgentWorkAttemptRow.work_id)
                        .join(AgentWorkRow, AgentWorkRow.id == AgentWorkAttemptRow.work_id)
                        .where(AgentWorkRow.instance_id == instance_id, AgentWorkAttemptRow.status.in_(UNRESOLVED))
                        .order_by(AgentWorkAttemptRow.created_at, AgentWorkAttemptRow.id)
                    )
                ).all()
                now = datetime.now(UTC)
                for attempt_id, work_id in candidates:
                    row = await self.work._row(session, instance_id, work_id, reader=None, lock=True)
                    attempt = await session.get(AgentWorkAttemptRow, attempt_id, populate_existing=True)
                    if live_attempts is not None:
                        current_live = live_attempts()
                        if not isinstance(current_live, frozenset):
                            raise TypeError("Host settlement requires a synchronous memory-only live attempt snapshot")
                        if attempt_id in current_live:
                            continue
                    if attempt is None or attempt.work_id != row.id or attempt.status not in UNRESOLVED or attempt.run_id in live_run_ids:
                        continue
                    if attempt.run_id is None:
                        created = attempt.created_at.replace(tzinfo=UTC) if attempt.created_at.tzinfo is None else attempt.created_at.astimezone(UTC)
                        if unstarted_after is None or created > now - timedelta(seconds=unstarted_after):
                            continue
                        contained_reason = "run-never-started"
                    elif attempt.attachment_id is not None:
                        if attachment_id is not None and attempt.attachment_id != attachment_id:
                            continue
                        attached = await self._workspace_attachment(session, parent, attempt.attachment_id, host_id=host_id)
                        if attached is None or attached.phase != "fenced":
                            continue
                        contained_reason = SpaceAttachments._closure_reason(attached, reason)
                    elif parent.generation != attempt.instance_generation or parent.definition_revision != attempt.definition_revision:
                        contained_reason = "lifecycle"
                    else:
                        contained_reason = "run-orphaned" if reason == "run-orphaned" else "start-failed"
                    if await timed_tasks.settles(session, attempt, parent):
                        contained_reason = TIME_LIMIT
                    attempt.status, attempt.settled_at, attempt.contained_reason = "failed", now, contained_reason
                    await timed_tasks.note_end(session, attempt)
                    self._advance(row)
                    session.add(
                        AgentWorkEventRow(
                            id=uuid4().hex,
                            instance_id=instance_id,
                            work_id=row.id,
                            actor_kind="host",
                            actor_id=host_id,
                            operation_id=uuid4().hex,
                            action="attempt_contained",
                            revision=row.revision,
                            assignment_revision=row.assignment_revision,
                            request={"attempt_id": attempt.id, "run_id": attempt.run_id, "status": "failed", "reason": contained_reason, "attachment_id": attempt.attachment_id},
                            result=self.work._snapshot(row),
                        )
                    )
                    settled.append((attempt.id, contained_reason))
            for attempt_id, contained_reason in settled:
                logger.info("agents: attempt %s settled (%s)", attempt_id, contained_reason)
            return [attempt_id for attempt_id, _reason in settled]

        return await await_drained(perform())

    async def bind(self, execution, scope, record, incarnation):
        if record.thread_id != execution.thread_id or not conversation_access.requested_by(record, execution.requester.subject_id) or incarnation != execution.thread_incarnation:
            raise AgentDenied("The admitted run does not match the Work attempt")
        # Record the host identity even if a concurrent cancellation/revocation
        # prevents dispatch. The worker can then settle that exact failed launch.
        await self.observe_run(execution, scope, record)

        async def perform():
            async with self._sf() as session, session.begin():
                _, row, attempt = await self._current(session, execution, scope, starting=True)
                if attempt.run_id and attempt.run_id != record.run_id:
                    raise AgentConflict("The attempt already owns another run")
                attempt.run_id, attempt.status = record.run_id, "running"
                scope.run_id = record.run_id

        await await_drained(perform())

    async def observe_run(self, execution, scope, record):
        if (
            record.thread_id != execution.thread_id
            or not conversation_access.requested_by(record, execution.requester.subject_id)
            or record.idempotency_key != "agent-work:" + scope.attempt_id
            or (record.metadata or {}).get("agent_work_attempt_id") != scope.attempt_id
            or (record.metadata or {}).get("agent_work_id") != scope.work_id
        ):
            raise AgentDenied("The host run does not match the reserved attempt")

        async def perform():
            async with self._sf() as session, session.begin():
                await self.agents._reserve_writer(session)
                from deerflow.persistence.agent_instances.model import AgentInstanceRow

                await session.execute(select(AgentInstanceRow).where(AgentInstanceRow.id == execution.instance.id).with_for_update())
                row = await self.work._row(session, execution.instance.id, scope.work_id, reader=None, lock=True)
                attempt = await session.get(AgentWorkAttemptRow, scope.attempt_id)
                if (
                    attempt is None
                    or attempt.work_id != row.id
                    or attempt.thread_id != record.thread_id
                    or not task_access.requested_by(attempt.requester_id, record.user_id)
                    or attempt.incarnation != execution.thread_incarnation
                    or attempt.run_id not in (None, record.run_id)
                ):
                    raise AgentDenied("The reserved attempt changed")
                attempt.run_id = scope.run_id = record.run_id
                status = getattr(record.status, "value", record.status)
                if attempt.status in UNRESOLVED and getattr(record, "idempotency_reused", False) and status in {"success", "error", "timeout", "interrupted"}:
                    # Durable terminal status alone cannot certify host cleanup.
                    attempt.status = "uncertain"

        await await_drained(perform())

    @staticmethod
    def _advance(row):
        if row.revision >= 2147483647:
            raise AgentConflict("Work revision exhausted", reason="revision-exhausted")
        row.revision += 1
        row.updated_at = datetime.now(UTC)

    async def _told(self, session, execution, parent, snapshot):
        """The Work as the synth reads it; an empty finish line is not mentioned."""
        shown = await self.work._project(session, execution.requester, parent, snapshot, at_work=snapshot["id"])
        return {key: value for key, value in shown.items() if key != "success_criteria" or value}

    async def context(self, execution, scope, *, response_offset=0):
        if type(response_offset) is not int or not 0 <= response_offset <= 200:
            raise ValueError("Invalid response offset")
        async with self._sf() as session, session.begin():
            parent, row, attempt = await self._current(session, execution, scope)
            request = await session.scalar(select(HumanInputRequestRow).where(HumanInputRequestRow.work_id == row.id, HumanInputRequestRow.state != "closed"))
            replies = []
            if request:
                replies = (
                    await session.scalars(select(HumanInputResponseRow).where(HumanInputResponseRow.request_id == request.id).order_by(HumanInputResponseRow.created_at, HumanInputResponseRow.id).offset(response_offset).limit(9))
                ).all()
            last = await session.scalar(
                select(AgentWorkEventRow).where(AgentWorkEventRow.work_id == row.id, AgentWorkEventRow.action.in_(("changes_requested", "accept", "cancel", "reopen"))).order_by(AgentWorkEventRow.revision.desc()).limit(1)
            )
            # Bound each model projection; assessment still requires the full exact set.
            return {
                "work": await self._told(session, execution, parent, self.work._snapshot(row)),
                "candidate": attempt.candidate,
                "changes_requested": {"note": (last.request or {}).get("note"), "actor_id": last.actor_id, "at": _date(last.created_at)} if last is not None and last.action == "changes_requested" else None,
                "request": {"id": request.id, "revision": request.revision, "request_revision": request.request_revision, "purpose": request.purpose} if request else None,
                "responses": [{"id": r.id, "actor_kind": "human", "actor_id": r.actor_id, "text": r.text, "choice": r.choice, "disposition": r.disposition, "sources": r.sources} for r in replies[:8]],
                "next_response_offset": response_offset + 8 if len(replies) > 8 else None,
            }

    async def report(self, execution, scope, request: ReportWork):
        request = ReportWork.model_validate(request.model_dump(exclude_unset=True))
        await execution.authority.validate(execution)

        async def perform():
            async with self._sf() as session, session.begin():
                parent, row, attempt = await self._current(session, execution, scope, extra_sources=request.sources)
                event = await session.scalar(select(AgentWorkEventRow).where(AgentWorkEventRow.instance_id == parent.id, AgentWorkEventRow.operation_id == request.operation_id))
                body = request.model_dump(mode="json", exclude_unset=True)
                if event:
                    if event.actor_kind != "nonhuman" or event.actor_id != parent.principal_id or event.work_id != row.id or event.request != {**body, "attempt_id": attempt.id}:
                        raise AgentConflict("Report operation belongs to another intent")
                    return await self._told(session, execution, parent, event.result)
                if row.revision != request.expected_revision:
                    raise AgentConflict("Work changed; read the current context before reporting")
                if request.action == "progress":
                    row.progress = request.statement
                    if request.next_action is not None:
                        row.next_action = request.next_action
                elif request.action == "outcome":
                    if row.status != "open":
                        raise AgentConflict("Resolve the current blocker before reporting completion")
                    await self.work._admit_sources(session, execution.requester, parent, request.sources, at_work=row.id)
                    attempt.candidate = {
                        "id": uuid4().hex,
                        "attempt_id": attempt.id,
                        "assignment_revision": row.assignment_revision,
                        "statement": request.statement,
                        "evidence_revision": 1,
                        "sources": [s.model_dump() for s in request.sources],
                    }
                elif request.action in {"request_input", "revise_input"}:
                    await self.work._admit_sources(session, execution.requester, parent, request.sources, at_work=row.id)
                    if request.action == "revise_input":
                        await self._assess(session, parent, row, request, revise=True)
                    await self._request(session, parent, row, request, creator=parent.principal_id)
                    attempt.candidate = None
                elif request.action == "assess_input":
                    await self._assess(session, parent, row, request)
                elif request.action in {"suggest", "derive"}:
                    await self._followup(session, execution, parent, row, attempt, request)
                self._advance(row)
                await self._event(session, parent, row, request.operation_id, request.action, {**body, "attempt_id": attempt.id})
                return await self._told(session, execution, parent, self.work._snapshot(row))

        return await await_drained(perform())

    async def _event(self, session, parent, row, operation_id, action, request):
        await session.flush()
        session.add(
            AgentWorkEventRow(
                id=uuid4().hex,
                instance_id=parent.id,
                work_id=row.id,
                actor_id=parent.principal_id,
                actor_kind="nonhuman",
                operation_id=operation_id,
                action=action,
                revision=row.revision,
                assignment_revision=row.assignment_revision,
                request=request,
                result=self.work._snapshot(row),
            )
        )
        await session.flush()

    async def _request(self, session, parent, row, request, *, creator, review=False):
        if await session.scalar(select(HumanInputRequestRow.id).where(HumanInputRequestRow.work_id == row.id, HumanInputRequestRow.state != "closed")):
            raise AgentConflict("Work already has a live request")
        if not review and row.status != "open":
            raise AgentConflict("Only open Work can raise a new blocker")
        purpose = "review" if review else request.purpose
        sources = (row.outcome or {}).get("sources", []) if review else [s.model_dump() for s in request.sources]
        basis_id = row.outcome_id if review else uuid4().hex
        question = "Review the synth's reported outcome." if review else request.statement
        if not review:
            row.blocker = {"id": basis_id, "revision": 1, "assignment_revision": row.assignment_revision, "kind": purpose, "question": question, "sources": sources, "resolution": None}
            row.status = "blocked"
            row.next_action = "Await an authorized human response, then explicitly resume."
        req = HumanInputRequestRow(
            id=uuid4().hex,
            source_kind="work",
            instance_id=parent.id,
            work_id=row.id,
            assignment_revision=row.assignment_revision,
            basis_id=basis_id,
            basis_revision=(row.outcome["evidence_revision"] if review else 1),
            creator_id=creator,
            creator_kind="nonhuman",
            revision=1,
            request_revision=1,
            purpose=purpose,
            question=question,
            reason="The adopted policy requires human review." if review else request.reason,
            expected_response="Review the exact outcome statement." if review else request.expected_response,
            choices=[] if review else request.choices,
            sources=sources,
            state="pending",
        )
        session.add(req)
        await session.flush()
        session.add(
            HumanInputEventRow(
                id=uuid4().hex,
                instance_id=parent.id,
                request_id=req.id,
                actor_id=creator,
                actor_kind="nonhuman",
                operation_id=uuid4().hex,
                action="create",
                revision=1,
                request={"question": question},
                receipt={"request_id": req.id, "actor_kind": "nonhuman", "actor_id": creator},
            )
        )

    async def _assess(self, session, parent, row, request, *, revise=False):
        basis = request.request_basis
        req = await session.get(HumanInputRequestRow, basis.id)
        human_input = HumanInput(self.work)
        if (
            not req
            or req.work_id != row.id
            or req.purpose != "information"
            or req.state not in (("pending", "answered") if revise else ("answered",))
            or not human_input._source_current(req, row)
            or (req.revision, req.request_revision) != (basis.revision, basis.request_revision)
        ):
            raise AgentConflict("Only exact answered factual requests may be assessed")
        ids = set((await session.scalars(select(HumanInputResponseRow.id).where(HumanInputResponseRow.request_id == req.id))).all())
        if set(basis.response_ids) != ids or len(basis.response_ids) != len(ids):
            raise AgentConflict("The response set changed; assess all current responses")
        row.status, row.blocker = "open", None
        row.progress = request.statement
        human_input._advance(req)
        req.state, req.closed_reason = "closed", "superseded" if revise else "resolved"
        session.add(
            HumanInputEventRow(
                id=uuid4().hex,
                instance_id=parent.id,
                request_id=req.id,
                actor_id=parent.principal_id,
                actor_kind="nonhuman",
                operation_id=uuid4().hex,
                action="assess",
                revision=req.revision,
                request=request.model_dump(mode="json"),
                receipt={"actor_kind": "nonhuman", "actor_id": parent.principal_id},
            )
        )

    async def _followup(self, session, execution, parent, row, attempt, request):
        # Suggestions are attributed, bounded events; derived Work uses policy defaults.
        if request.action == "suggest":
            row.next_action = "Suggested follow-up: " + request.statement[:4075]
            return
        policy = await self.work._policy(session, parent)
        if not policy.allow_derived:
            raise AgentDenied("The adopted mandate permits suggestions only")
        count = await session.scalar(select(func.count()).select_from(AgentWorkEventRow).where(AgentWorkEventRow.work_id == row.id, AgentWorkEventRow.action == "derive", AgentWorkEventRow.request["attempt_id"].as_string() == attempt.id))
        if count >= policy.max_derived_per_activation:
            raise AgentConflict("Derived Work limit reached for this activation")
        self.work._responsibility(policy, request.responsibility)
        # It goes back to whoever has the work it came from, and is as open as that is now.
        held = await task_access.standing(session, row.id)
        child = AgentWorkRow(
            id=uuid4().hex,
            instance_id=parent.id,
            creator_id=parent.principal_id,
            giver_id=held.giver_id or held.holder_id,
            open_to_everyone=self.work.opened(parent, held.open),
            news_from=datetime.now(UTC),
            # Its words come out of this conversation: it is as old as that is.
            began_at=await conversation_began(session, execution.thread_id),
            objective=request.statement,
            success_criteria=request.success_criteria,
            responsibility=request.responsibility,
            priority=policy.default_priority,
            definition_revision=parent.definition_revision,
            assignment_revision=1,
            revision=1,
            status="open",
            sources=[],
            review_required=policy.review_required,
            review_state="none",
        )
        session.add(child)
        await self._event(session, parent, child, uuid4().hex, "derived", {"source_work_id": row.id, "attempt_id": attempt.id})
        row.next_action = "A follow-up task was created and has not been started: " + child.id

    async def finish(self, execution, scope, record, *, settled):
        """Only the owning worker calls after host cleanup; crashes remain uncertain."""

        async def perform():
            async with self._sf() as session, session.begin():
                await self.agents._reserve_writer(session)
                from deerflow.persistence.agent_instances.model import AgentInstanceRow
                from deerflow.persistence.spaces.model import SpaceRow

                initial = await self.work._row(session, execution.instance.id, scope.work_id, reader=None)
                sources = await self._sources(session, initial)
                for space_id in sorted({execution.instance.home_id} | {s["space_id"] for s in sources}):
                    await session.execute(select(SpaceRow).where(SpaceRow.id == space_id).with_for_update())
                thread = await session.scalar(select(ThreadMetaRow).where(ThreadMetaRow.thread_id == execution.thread_id).with_for_update())
                parent = await session.scalar(select(AgentInstanceRow).where(AgentInstanceRow.id == execution.instance.id).with_for_update())
                if parent is None:
                    return
                row = await self.work._row(session, parent.id, scope.work_id, reader=None, lock=True)
                attempt = await session.get(AgentWorkAttemptRow, scope.attempt_id)
                if not attempt or attempt.work_id != row.id or attempt.run_id != record.run_id or attempt.thread_id != record.thread_id:
                    return
                if attempt.status not in UNRESOLVED:
                    return attempt.status
                status = getattr(record.status, "value", record.status)
                if not settled or record.ownership_lost or status not in {"success", "error", "timeout", "interrupted"}:
                    attempt.status = "uncertain"
                else:
                    lifecycle_stale = parent.generation != attempt.instance_generation or parent.definition_revision != attempt.definition_revision
                    if self.agents.residents is not None and attempt.attachment_id is None and lifecycle_stale:
                        # Preparation executed no model/tool. Only qualified
                        # host settlement may resolve withdrawn lifecycle scope.
                        return attempt.status
                    stale = row.assignment_revision != attempt.assignment_revision or lifecycle_stale
                    # A successful run can deliver an interruption notice after
                    # an earlier report. Keep that candidate as attempt evidence.
                    succeeded = status == "success" and getattr(record, "stop_reason", None) != MODEL_STREAM_INTERRUPTED_STOP_REASON
                    cancelled = stale or status == "interrupted" or (attempt.status == "stopping" and not succeeded)
                    attempt.status = "cancelled" if cancelled else "succeeded" if succeeded else "failed"
                    if await timed_tasks.settles(session, attempt, parent):
                        # The limit was written first, so it decides whatever the run made of its stop.
                        attempt.status, attempt.contained_reason = "failed", TIME_LIMIT
                    attempt.settled_at = datetime.now(UTC)
                    await timed_tasks.note_end(session, attempt)
                    promote = attempt.status == "succeeded" and attempt.candidate and row.status == "open"
                    if promote:
                        try:
                            # Terminal bookkeeping survives revoked rights; publishing does not.
                            await self.work._parent(session, execution.requester, parent.id)
                            home = await session.get(SpaceRow, execution.instance.home_id)
                            binding = await session.get(AgentConversationRow, execution.thread_id)
                            if (
                                home is None
                                or home.status != "active"
                                or home.generation != execution.home_generation
                                or thread is None
                                or thread.incarnation != execution.thread_incarnation
                                or binding is None
                                or binding.instance_id != parent.id
                            ):
                                raise AgentDenied("Work destination changed")
                            # Include the candidate explicitly: this attempt is now terminal.
                            if sources != list(row.sources) + (row.blocker or {}).get("sources", []) + await HumanInput.decision_sources(session, row) + (attempt.candidate or {}).get("sources", []):
                                raise AgentConflict("Work sources changed")
                            await self._admit(session, execution, parent, row)
                            await self.work._admit_sources(session, execution.requester, parent, [WorkSource.model_validate(s) for s in attempt.candidate.get("sources", [])], at_work=row.id)
                        except (AgentDenied, AgentConflict) as error:
                            logger.info("agents: Work outcome stays a candidate attempt=%s reason=%s", attempt.id, type(error).__name__)
                            promote = False
                    if promote:
                        row.outcome = attempt.candidate
                        row.outcome_id = attempt.candidate["id"]
                        row.outcome_assignment_revision = row.assignment_revision
                        row.status = "submitted" if row.review_required else "completed"
                        row.review_state = "pending" if row.review_required else "reported"
                        row.next_action = "Human review required." if row.review_required else "The synth reported complete."
                        if row.review_required:
                            await self._request(session, parent, row, None, creator=parent.principal_id, review=True)
                self._advance(row)
                await self._event(session, parent, row, uuid4().hex, "attempt_settled" if attempt.settled_at else "attempt_uncertain", {"attempt_id": attempt.id, "run_id": record.run_id, "status": attempt.status})
                return attempt.status

        return await run_capture_io(lambda: await_drained(perform()))
