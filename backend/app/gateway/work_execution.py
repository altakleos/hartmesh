"""Gateway adapter: existing run admission and cancellation own all execution."""

import asyncio
import logging
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal

from sqlalchemy import select

from app.gateway.authz import get_auth_context, resolve_route_permissions_for_request
from app.gateway.deps import get_current_user_from_request, get_run_manager
from deerflow.agent_instances.contract import AgentDenied
from deerflow.utils.file_io import await_drained

logger = logging.getLogger(__name__)

ACTIVATION_MESSAGE = "Work on the explicitly activated task. Read current Work context, follow the adopted mandate, and report progress, blockers or an outcome."
NOT_STARTED = "The work could not be started."


async def activate_work(request, *, instance_id, work_id, body, admission=None):
    """Activate as the request's human owner through the shared run path.

    HTTP callers retain their route ceilings; trusted in-process callers must
    check their owner's ceilings before calling. Instance and conversation
    authority remain mandatory here, including on exact replay.

    The attempt runs in the assignment's own conversation, which its first
    activation starts. Only a saved Telegram act still names another one.
    """
    from app.gateway.agent_conversations import execution_for_run
    from app.gateway.routers.agent_instances import _service
    from app.gateway.routers.spaces import _actor
    from deerflow.agent_instances.work import AgentWork
    from deerflow.agent_instances.work_execution import WorkExecution

    work = AgentWork(await _service(request))
    service = WorkExecution(work)
    replay = await service.activation_exists(work_id, body.operation_id)
    thread_id = getattr(body, "thread_id", None)
    if thread_id is None:
        actor = await _actor(request)
        await service.require_startable(actor=actor, instance_id=instance_id, work_id=work_id, request=None if replay else body)
        thread_id = (await request.app.state.agent_conversations.assignment(actor=actor, instance_id=instance_id, work_id=work_id))["thread_id"]
    execution = await execution_for_run(request, thread_id, require_ready=not replay)
    if execution is None or execution.instance.id != instance_id:
        raise AgentDenied("Activation requires this synth's bound conversation")
    scope = await activate_work_run(request, service, execution, work_id, body, admission=admission)
    record = await work.get(actor=execution.requester, instance_id=instance_id, work_id=work_id, started=scope.attempt_id)
    return {**record, "thread_id": thread_id, "activation_receipt": {"operation_id": body.operation_id, "attempt_id": scope.attempt_id}}


async def make_and_start(request, *, instance_id, body):
    """Make an assignment and start it. Both are known by the request's ``operation_id``, so a repeated request finds them.

    What is refused before the assignment is there is raised, and nothing is
    kept. After that the answer always holds the assignment, and beside it why
    it was not started, if so.
    """
    from app.gateway.routers.agent_instances import _service
    from app.gateway.routers.spaces import _actor
    from deerflow.agent_instances.work import UNRESOLVED, AgentWork
    from deerflow.agent_instances.work_contract import DelegateWork
    from deerflow.agent_instances.work_execution import WorkExecution
    from deerflow.agent_instances.work_execution_contract import ActivateWork
    from deerflow.agent_instances.work_files import derived

    work, actor = AgentWork(await _service(request)), await _actor(request)
    given = DelegateWork.model_validate(body.model_dump(exclude_unset=True, exclude={"open_to_everyone"}))

    async def perform():
        made = await work.delegate(actor=actor, instance_id=instance_id, request=given, open_to_everyone=body.open_to_everyone)
        work_id = made["id"]
        start = ActivateWork(operation_id=derived("make-and-start", work_id), expected_revision=made["revision"], expected_assignment_revision=made["assignment_revision"])
        refused = None
        for again in (False, True):
            try:
                await activate_work(request, instance_id=instance_id, work_id=work_id, body=start)
                refused = None
                break
            except Exception as exc:
                refused = await _told(request, exc)
                # The same request may have started it a moment ago. Asked for once more, that start is the answer.
                if again or not await WorkExecution(work).activation_exists(work_id, start.operation_id):
                    break
        record = await work.get(actor=actor, instance_id=instance_id, work_id=work_id)
        attempt = record["attempt"]
        if refused is not None and attempt and attempt["activation_id"] != start.operation_id and (attempt["run_id"] or attempt["status"] in UNRESOLVED):
            # Refused once, and then somebody started it where it stands.
            refused = None
        if refused is None and attempt and (attempt["activation_id"], attempt["status"], attempt["run_id"]) == (start.operation_id, "failed", None):
            # An earlier request got as far as the attempt, and nothing ever ran.
            refused = {"status": 409, "detail": NOT_STARTED, "reason": (attempt["contained"] or {}).get("reason") or "start-failed"}
        return {"work": record, "refused": refused}

    # Whoever pressed may be gone before the answer: it is not left between the two.
    return await await_drained(perform())


async def _told(request, exc) -> dict:
    """A refused start as the route that only starts would answer it."""
    import json

    from fastapi import HTTPException

    from app.gateway.refusals import UNAVAILABLE, refusal_handler
    from app.gateway.routers.spaces import _ERRORS, _http_error
    from deerflow.agent_instances.contract import AgentConflict, Refusal

    if isinstance(exc, Refusal):
        response = await refusal_handler(request, exc)
        return {**json.loads(response.body), "status": response.status_code}
    if isinstance(exc, AgentConflict):
        return {"status": 409, "detail": str(exc), "reason": exc.reason}
    if isinstance(exc, AgentDenied):
        return {"status": 404, **UNAVAILABLE}
    if isinstance(exc, _ERRORS):
        exc = _http_error(exc)
    if isinstance(exc, HTTPException):
        coded = exc.detail if isinstance(exc.detail, dict) else {}
        return {"status": exc.status_code, "detail": coded.get("message") or str(exc.detail), "reason": coded.get("code")}
    logger.exception("An assignment was made and its start failed", exc_info=exc)
    return {"status": 500, "detail": NOT_STARTED, "reason": "start-failed"}


class _NewActivationRequired(Exception):
    """Private authoritative preflight: no new durable attempt is permitted."""


async def activate_work_run(request, service, execution, work_id, body, *, admission=None):
    """Own capacity, durable reservation, run launch and observation together."""
    from app.gateway.run_models import RunCreateRequest
    from app.gateway.services import _resolve_scheduler_recursion_limit, start_run
    from deerflow.agent_instances.contract import Refusal
    from deerflow.agent_instances.resident_preparation import require_free_room
    from deerflow.agent_instances.runtime import admit_storage

    residents = service.agents.residents

    def replay_only(_attempt_id):
        raise _NewActivationRequired

    async def exact_replay():
        return await admit_storage(service.agents, execution.instance, lambda: service.reserve(execution=execution, work_id=work_id, request=body, before_admit=replay_only, admission=admission))

    async def perform():
        reservation = None
        promises = []
        owner = asyncio.current_task()

        def retain(promise):
            residents.retain_launch(promise, owner)
            if promise not in promises:
                promises.append(promise)

        def bind(attempt_id):
            residents.bind(reservation, attempt_id, owner=owner)

        try:
            if not await service.activation_exists(work_id, body.operation_id):
                await execution.authority.require_ready(execution)
            if residents is None:
                scope = await admit_storage(service.agents, execution.instance, lambda: service.reserve(execution=execution, work_id=work_id, request=body, admission=admission))
            else:
                try:
                    scope = await exact_replay()
                except _NewActivationRequired:
                    await execution.authority.require_ready(execution)
                    try:
                        async with residents.entry(execution.instance).lock:
                            await require_free_room(service.agents.files, execution.instance, execution.requester.subject_id)
                            reservation = await residents.admit(execution.instance, work=True)
                    except Refusal as refusal:
                        # Capacity may have yielded while a peer committed this
                        # request. Revalidate every replay grant and field.
                        try:
                            scope = await exact_replay()
                        except _NewActivationRequired:
                            raise refusal
                    else:
                        retain(reservation)
                        await execution.authority.require_ready(execution)
                        scope = await admit_storage(
                            service.agents,
                            execution.instance,
                            lambda: service.reserve(
                                execution=execution,
                                work_id=work_id,
                                request=body,
                                before_admit=bind,
                                on_rollback=lambda: residents.cancel(reservation),
                                admission=admission,
                            ),
                        )
                        if reservation.attempt_id != scope.attempt_id:
                            residents.cancel(reservation)
                            reservation = None
                if not scope.retired and scope.run_id is None:
                    # An unresolved replay without a run still needs a launch
                    # promise. Reuse its exact retained one or recover it.
                    async with residents.entry(execution.instance).lock:
                        promise = residents.reservation_for(execution.instance, scope.attempt_id)
                        if promise is None:
                            # A worker can consume the promise between the
                            # replay read and this lock. Recover only if the
                            # exact attempt still needs a launch.
                            scope = await exact_replay()
                            if not scope.retired and scope.run_id is None:
                                reservation = await residents.admit(execution.instance, work=True)
                                retain(reservation)
                                residents.bind(reservation, scope.attempt_id, owner=owner)
                        else:
                            retain(promise)
            if not scope.retired:
                # Work nobody types into has the step budget of a scheduled run.
                config = {"recursion_limit": await asyncio.to_thread(_resolve_scheduler_recursion_limit)}
                record = await start_run(
                    RunCreateRequest(input={"messages": [{"role": "user", "content": ACTIVATION_MESSAGE}]}, config=config),
                    execution.thread_id,
                    request,
                    idempotency_key="agent-work:" + scope.attempt_id,
                    require_existing_thread=True,
                    work_attempt=scope,
                )
                await scope.observe_run(execution, record)
            elif residents is not None and reservation is not None:
                residents.cancel(reservation)
            return scope
        except BaseException:
            # A bound promise belongs to a possibly committed attempt. Only a
            # confirmed rollback or the worker's exact handoff can release it.
            if residents is not None and reservation is not None and reservation.attempt_id is None:
                residents.cancel(reservation)
            raise
        finally:
            for promise in promises:
                residents.release_launch(promise, owner)

    runtime = getattr(request.app.state, "resident_runtime", None)
    return await (runtime.own_operation(perform()) if runtime is not None else await_drained(perform()))


async def run_cancel_allowed(request):
    context = get_auth_context(request)
    if context is not None:
        return context.has_permission("runs", "cancel")
    permissions = await resolve_route_permissions_for_request(request, await get_current_user_from_request(request))
    return "runs:cancel" in permissions


@dataclass(frozen=True)
class StopDispatchResult:
    state: Literal["pending", "requested", "settled"]
    attempt_id: str
    thread_id: str | None
    run_id: str | None


async def dispatch_work_stop(request, work, *, actor, instance_id, work_id, expected_attempt_id=None, expected_thread_id=None, expected_run_id=None, before_dispatch=None):
    """Retry the recorded exact stop intent; a cancellation receipt is not settlement."""
    from deerflow.agent_instances.work import UNRESOLVED
    from deerflow.runtime.runs.manager import CancelOutcome

    if not await run_cancel_allowed(request):
        raise AgentDenied("Changing active Work requires the run cancellation capability")
    if expected_attempt_id is None:
        current = await work.get(actor=actor, instance_id=instance_id, work_id=work_id)
        if not current["attempt"] or current["attempt"]["status"] != "stopping":
            return None
        expected_attempt_id = current["attempt"]["id"]

    async def original():
        return await work.attempt_for_stop(actor=actor, instance_id=instance_id, work_id=work_id, attempt_id=expected_attempt_id)

    def result(attempt, state="pending"):
        return StopDispatchResult(state, expected_attempt_id, attempt["thread_id"] if attempt else expected_thread_id, attempt["run_id"] if attempt else expected_run_id)

    def check(attempt):
        if (expected_thread_id is not None and attempt["thread_id"] != expected_thread_id) or (expected_run_id is not None and attempt["run_id"] != expected_run_id):
            raise AgentDenied("Work stop binding is unavailable")

    def settled(attempt):
        return attempt["status"] not in UNRESOLVED and attempt["settled_at"] is not None

    attempt = await original()
    if attempt is None:
        return result(None)
    check(attempt)
    if settled(attempt):
        return result(attempt, "settled")
    if attempt["status"] != "stopping" or not attempt["run_id"]:
        return result(attempt)
    manager = get_run_manager(request)
    record = await manager.get(attempt["run_id"], raise_on_store_error=True)
    if record is None:
        return result(attempt)

    def check_record():
        if record.run_id != attempt["run_id"] or record.thread_id != attempt["thread_id"] or not isinstance(record.metadata, dict) or record.metadata.get("agent_work_attempt_id") != attempt["id"]:
            raise AgentDenied("Work stop binding is unavailable")

    check_record()
    # Host reads may await a store or provider. Recheck the original attempt's
    # grants and binding afterward; a successor must never inherit this intent.
    if not await run_cancel_allowed(request):
        raise AgentDenied("Changing active Work requires the run cancellation capability")
    fresh = await original()
    if fresh is None:
        return result(attempt)
    check(fresh)
    if (fresh["thread_id"], fresh["run_id"]) != (attempt["thread_id"], attempt["run_id"]):
        raise AgentDenied("Work stop binding is unavailable")
    if settled(fresh):
        return result(fresh, "settled")
    if fresh["status"] != "stopping":
        return result(fresh)
    # Trusted callers can compose their original intent/custody into a final
    # snapshot of this same attempt. The guard must never substitute a target.
    if before_dispatch is not None and await before_dispatch(MappingProxyType(dict(fresh))) is not True:
        raise AgentDenied("Work stop admission is no longer current")
    # Request ceilings are an in-memory upper bound. Check that bound without
    # another provider await after the final SQL authority snapshot.
    context = get_auth_context(request)
    if context is not None and not context.has_permission("runs", "cancel"):
        raise AgentDenied("Changing active Work requires the run cancellation capability")
    check_record()
    outcome = await manager.cancel(attempt["run_id"])
    return result(fresh, "requested" if outcome in {CancelOutcome.cancelled, CancelOutcome.requested, CancelOutcome.taken_over} else "pending")


async def contain_orphaned_work(app, recovered_runs):
    """Request an exact attempt recycle; maintenance owns physical closure."""
    from deerflow.persistence.agent_instances.model import AgentInstanceRow
    from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkRow

    runtime = getattr(app.state, "resident_runtime", None)
    if runtime is None:
        return
    for record in recovered_runs:
        try:
            instance_id = (record.metadata or {}).get("agent_instance_id")
            if not isinstance(instance_id, str):
                continue
            attachment_id = None
            async with app.state.agent_instances._sf() as session:
                parent = await session.get(AgentInstanceRow, instance_id)
                if parent is None or parent.home_id is None:
                    continue
                home_id = parent.home_id
                attempt_id = (record.metadata or {}).get("agent_work_attempt_id")
                if attempt_id is not None:
                    bound = (await session.execute(select(AgentWorkAttemptRow, AgentWorkRow.instance_id).join(AgentWorkRow, AgentWorkRow.id == AgentWorkAttemptRow.work_id).where(AgentWorkAttemptRow.id == attempt_id))).one_or_none()
                    if bound is None:
                        continue
                    attempt, owner = bound
                    if (owner, attempt.run_id, attempt.thread_id, attempt.requester_id) != (instance_id, record.run_id, record.thread_id, record.user_id):
                        continue
                    attachment_id = attempt.attachment_id
            rows = await runtime.inventory_runs()
            if any(row["run_id"] in runtime.foreign_run_blocks and row.get("metadata", {}).get("agent_instance_id") == instance_id for row in rows):
                continue
            if attachment_id is not None:
                state = await runtime.attachments.unfenced(home_id)
                if state is not None and state.id == attachment_id:
                    await runtime.registry.request_recycle(instance_id, home_id, attachment_id, "run-orphaned", defer=True)
            await runtime.settle(instance_id=instance_id, reason="run-orphaned", attachment_id=attachment_id)
        except Exception:
            logger.exception("agents: recovered run %s retains its pending Work containment", record.run_id)
    wake = getattr(app.state, "storage_recheck_wake", None)
    if recovered_runs and wake is not None:
        wake.set()
