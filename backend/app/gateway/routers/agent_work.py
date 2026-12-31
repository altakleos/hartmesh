"""Authenticated human Work management and explicit host run activation."""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.gateway import answer_starts
from app.gateway.authz import require_permission
from app.gateway.routers.agent_instances import InstanceRoute, _service
from app.gateway.routers.spaces import _actor
from app.gateway.storable_text import storable_text
from app.gateway.stored_sources import with_sources
from deerflow.agent_instances.contract import AgentConflict
from deerflow.agent_instances.work import AgentWork, WorkRevisionConflict
from deerflow.agent_instances.work_contract import DelegateWork, WorkCommand
from deerflow.agent_instances.work_execution_contract import ActivateWork
from deerflow.utils.file_io import run_file_io

router = APIRouter(prefix="/api/agent-instances", tags=["agent-work"], route_class=InstanceRoute, dependencies=[Depends(storable_text("objective", "success_criteria", "note"))])


async def _work_capacity(agents, actor):
    from sqlalchemy import case, or_, select

    from deerflow.access import synths as agent_access
    from deerflow.access import tasks as task_access
    from deerflow.persistence.agent_instances.model import AgentInstanceRow
    from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkRow

    residents = agents.residents
    if residents is None:
        from app.gateway.deps import get_config
        from deerflow.community.warm_pool_lifecycle import DEFAULT_REPLICAS

        replicas = (await run_file_io(get_config)).sandbox.replicas
        return {"max": max(1, (replicas or DEFAULT_REPLICAS) - 1), "in_use": 0, "running": []}
    attempts = residents.attempts_in_flight()
    capacity = {"max": residents.work_max(), "in_use": len(attempts), "running": []}
    if not attempts:
        return capacity
    attempt_ids = {item["attempt_id"] for item in attempts if item.get("attempt_id") is not None}
    work_ids = {item["work_id"] for item in attempts if item.get("work_id") is not None}
    async with agents._sf() as session:
        rows = (
            await session.execute(
                select(
                    AgentWorkRow.id,
                    AgentWorkRow.instance_id,
                    AgentInstanceRow.name,
                    AgentWorkRow.objective,
                    AgentWorkAttemptRow.id,
                    AgentWorkAttemptRow.requester_id,
                    AgentWorkAttemptRow.created_at,
                    case((task_access.reads(actor.subject_id), True), else_=False),
                )
                .join(AgentInstanceRow, AgentInstanceRow.id == AgentWorkRow.instance_id)
                .outerjoin(AgentWorkAttemptRow, AgentWorkAttemptRow.work_id == AgentWorkRow.id)
                .where(
                    agent_access.has_access(actor.subject_id),
                    or_(AgentWorkRow.id.in_(work_ids), AgentWorkAttemptRow.id.in_(attempt_ids)),
                )
            )
        ).all()
    by_attempt = {row[4]: row for row in rows if row[4] is not None}
    by_work = {row[0]: row for row in rows}
    for item in attempts:
        row = by_attempt.get(item.get("attempt_id")) if item.get("attempt_id") is not None else by_work.get(item.get("work_id"))
        if row is None or row[1] != item.get("instance_id"):
            continue
        # Task facts are authoritative, even when missing or falsey. A bound
        # launch reservation may fill facts only from its exact attempt.
        reservation = item.get("run_id") is None and item.get("attempt_id") is not None
        facts = {"work_id": row[0], "objective": row[3], "started_at": row[6] if reservation else item.get("started_at"), "requester_id": row[5] if reservation else item.get("requester_id")}
        # Of a task the reader does not read only the synth at work is named.
        capacity["running"].append({"instance_id": row[1], "instance_name": row[2], **(facts if row[7] else dict.fromkeys(facts))})
    return capacity


@router.get("/{instance_id}/work")
@require_permission("agents", "read")
@with_sources
async def list_work(
    instance_id: str, request: Request, limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0, le=100000), state: Literal["finished", "unfinished"] | None = None, cursor: str | None = Query(None, max_length=200)
):
    agents = await _service(request)
    actor = await _actor(request)
    work = AgentWork(agents)
    if state is None:
        result = {"work": await work.list(actor=actor, instance_id=instance_id, limit=limit, offset=offset)}
    else:
        from deerflow.agent_instances.work_states import InvalidPosition

        try:
            result = await work.list_state(actor=actor, instance_id=instance_id, state=state, limit=limit, cursor=cursor)
        except InvalidPosition as exc:
            raise HTTPException(422, "Invalid position") from exc
        if state == "finished":
            return result
    state = await agents.execution_probe(instance_id) if agents.execution_probe is not None else None
    available = state is None or state.execution == "ready"
    result |= {"availability": "explicit_activation" if available else "unavailable", "execution_available": available, "work_capacity": await _work_capacity(agents, actor)}
    if state is not None:
        result["execution_reason"] = state.reason
    return result


@router.post("/{instance_id}/work", status_code=201)
@require_permission("agents", "write")
@require_permission("agents", "read")
@with_sources
async def delegate_work(instance_id: str, body: DelegateWork, request: Request):
    return await AgentWork(await _service(request)).delegate(actor=await _actor(request), instance_id=instance_id, request=body)


@router.get("/{instance_id}/work/{work_id}")
@require_permission("agents", "read")
@with_sources
async def get_work(instance_id: str, work_id: str, request: Request):
    agents = await _service(request)
    record = await AgentWork(agents).get(actor=await _actor(request), instance_id=instance_id, work_id=work_id, web_detail=True)
    attempt = record.get("attempt")
    if attempt and "started_at" in attempt and attempt["run_id"] and agents.residents is not None:
        for item in agents.residents.attempts_in_flight():
            if item["attempt_id"] == attempt["id"] and item["instance_id"] == instance_id and item["run_id"] == attempt["run_id"] and item["started_at"]:
                attempt["started_at"] = item["started_at"]
                break
    return record


@router.get("/{instance_id}/work/{work_id}/history")
@require_permission("agents", "read")
@with_sources
async def work_history(instance_id: str, work_id: str, request: Request, limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0, le=100000)):
    events = await AgentWork(await _service(request)).history(actor=await _actor(request), instance_id=instance_id, work_id=work_id, limit=limit, offset=offset)
    return {"events": events}


@router.post("/{instance_id}/work/{work_id}/commands")
@require_permission("agents", "write")
@require_permission("agents", "read")
@with_sources
async def command_work(instance_id: str, work_id: str, body: WorkCommand, request: Request):
    from app.gateway.work_execution import dispatch_work_stop, run_cancel_allowed

    work, actor = AgentWork(await _service(request)), await _actor(request)
    can_stop = await run_cancel_allowed(request)

    async def save():
        return await work.command(actor=actor, instance_id=instance_id, work_id=work_id, request=body, can_stop=can_stop)

    try:
        if body.action in {"input", "decide"}:
            return await answer_starts.answer(request, work, actor=actor, instance_id=instance_id, operation_id=body.operation_id, save=save)
        result = await save()
    except WorkRevisionConflict as exc:
        # The web page needs a distinct reason. Other callers retain their conflict recovery semantics.
        raise AgentConflict(str(exc), reason="work-changed") from exc
    if can_stop and body.action in {"stop", "edit", "cancel"}:
        await dispatch_work_stop(request, work, actor=actor, instance_id=instance_id, work_id=work_id, expected_attempt_id=body.attempt_id if body.action == "stop" else None)
    return result


@router.post("/{instance_id}/work/{work_id}/activate")
@require_permission("agents", "write")
@require_permission("agents", "read")
@require_permission("runs", "create")
@with_sources
async def activate_work(instance_id: str, work_id: str, body: ActivateWork, request: Request):
    from app.gateway.work_execution import activate_work as activate

    return await activate(request, instance_id=instance_id, work_id=work_id, body=body)
