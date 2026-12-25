"""Tasks a synth does at set times. While they are closed no address here matches, so that each answers as one that does not exist."""

import asyncio
from functools import partial
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from starlette.routing import Match

from app.gateway.authz import require_permission
from app.gateway.deps import get_config, get_run_manager, get_scheduled_task_repo, is_scheduler_running
from app.gateway.routers.agent_instances import InstanceRoute, _service
from app.gateway.routers.human_input import can_write
from app.gateway.routers.scheduled_tasks import _with_run_state
from app.gateway.routers.spaces import _actor
from app.gateway.scheduled_task_errors import scheduler_error
from app.gateway.scheduled_task_validation import _validate_schedule, prepare_resume_updates, validate_scheduled_task_update
from app.gateway.storable_text import storable_text
from app.gateway.stored_sources import with_sources
from app.gateway.synth_worker import with_rights
from app.gateway.work_execution import dispatch_work_stop, make_and_start, run_cancel_allowed
from deerflow.agent_instances import timed_tasks
from deerflow.agent_instances.attention import Attention
from deerflow.agent_instances.contract import AgentDenied
from deerflow.agent_instances.others_tasks import OthersTasks
from deerflow.agent_instances.task_switch import TaskSwitch
from deerflow.agent_instances.timed_acts import Schedules, TimedTasks
from deerflow.agent_instances.timed_task_contract import ChangeTask, MakeAndStart, MakeTask, OpenedTask, StopOthers, TaskAct, TurnSwitch
from deerflow.agent_instances.timed_task_views import TimedTaskViews, of_person
from deerflow.agent_instances.work import AgentWork
from deerflow.agent_instances.work_states import InvalidPosition


class SynthTaskRoute(InstanceRoute):
    @property
    def include_in_schema(self):
        return timed_tasks.SYNTH_TASKS_READY

    @include_in_schema.setter
    def include_in_schema(self, _value):
        """Each route is given one when it is made."""

    def matches(self, scope):
        return super().matches(scope) if timed_tasks.SYNTH_TASKS_READY else (Match.NONE, {})

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def answered(request):
            try:
                return await handler(request)
            except RequestValidationError as exc:
                # Without what was sent: a character or number no answer can hold would make this one a 500.
                told = [{key: error[key] for key in ("type", "loc", "msg")} for error in exc.errors()]
                raise RequestValidationError(told) from None

        return answered


_text = Depends(storable_text("objective", "success_criteria", "name"))
router = APIRouter(prefix="/api/synth-tasks", tags=["synth-tasks"], route_class=SynthTaskRoute, dependencies=[_text])
lists = APIRouter(tags=["synth-tasks"], route_class=SynthTaskRoute, dependencies=[_text])


async def _tasks(request: Request) -> TimedTasks:
    config = (await asyncio.to_thread(get_config)).scheduler

    async def changed(existing, fields, *, now):
        return await validate_scheduled_task_update(existing, fields, user_id=existing["user_id"], thread_store=None, scheduler_config=config, assistant_resolver=None, used=0, now=now)

    schedules = Schedules(
        first=partial(asyncio.to_thread, _validate_schedule, scheduler_config=config),
        changed=changed,
        resumed=partial(asyncio.to_thread, prepare_resume_updates, renewal={}, used=0),
    )
    return TimedTasks(AgentWork(await _service(request)), get_scheduled_task_repo(request), schedules)


def _require_scheduler(request: Request) -> None:
    if not is_scheduler_running(request):
        raise scheduler_error(409, "scheduler_not_running", "The scheduler is not running in this Gateway process, so the task would not run. Check the scheduler configuration and Gateway logs.")


@router.post("", status_code=201)
@require_permission("agents", "write")
@require_permission("agents", "read")
@require_permission("runs", "create")
async def make_synth_task(body: MakeTask, request: Request):
    _require_scheduler(request)
    return await (await _tasks(request)).make(actor=await _actor(request), body=body)


@router.get("/{task_id}")
@require_permission("agents", "read")
@with_sources
async def get_synth_task(task_id: str, request: Request):
    """Its words, times, state and newest piece."""
    (task,) = await with_rights([await TimedTaskViews(AgentWork(await _service(request))).get(actor=await _actor(request), task_id=task_id)])
    return task


@router.get("/{task_id}/earlier")
@require_permission("agents", "read")
async def list_earlier_times(task_id: str, request: Request, limit: int = Query(20, ge=1, le=100), cursor: str | None = Query(None, max_length=200), time: str | None = Query(None, min_length=1, max_length=64)):
    """Its earlier times in pages, or with ``time`` that one alone."""
    try:
        return await TimedTaskViews(AgentWork(await _service(request))).earlier(actor=await _actor(request), task_id=task_id, limit=limit, cursor=cursor, time_id=time)
    except InvalidPosition as exc:
        raise HTTPException(422, "Invalid position") from exc


@lists.get("/api/tasks/scheduled")
@require_permission("agents", "read")
@require_permission("threads", "read")
async def list_scheduled_tasks_of_a_person(request: Request):
    """The person's own scheduled tasks, as they were released, and those of the synths they own, in one list."""
    actor, repo = await _actor(request), get_scheduled_task_repo(request)
    own = await _with_run_state(request, repo, await repo.list_by_user(actor.subject_id))
    async with repo._sf() as session:
        synths = await of_person(session, actor.subject_id)
    synths = await with_rights(synths)
    return {"tasks": [*({**task, "synth": None, "shared": False} for task in own), *synths]}


@lists.get("/api/agent-instances/{instance_id}/tasks")
@require_permission("agents", "read")
@with_sources
async def list_tasks_of_a_synth(instance_id: str, request: Request, state: Literal["finished", "unfinished"] = "unfinished", limit: int = Query(50, ge=1, le=100), cursor: str | None = Query(None, max_length=200)):
    """Its tasks with set times, each once, and a page of its assignments without one. Later pages have only the latter."""
    actor, work = await _actor(request), AgentWork(await _service(request))
    try:
        page = await work.list_state(actor=actor, instance_id=instance_id, state=state, limit=limit, cursor=cursor, timed=False)
    except InvalidPosition as exc:
        raise HTTPException(422, "Invalid position") from exc
    return page | ({"tasks": await with_rights(await TimedTaskViews(work).of_synth(actor=actor, instance_id=instance_id))} if cursor is None else {})


@lists.post("/api/agent-instances/{instance_id}/work/start", status_code=201)
@require_permission("agents", "write")
@require_permission("agents", "read")
@require_permission("runs", "create")
@with_sources
async def make_and_start_work(instance_id: str, body: MakeAndStart, request: Request):
    """Make an assignment and start it at once. ``refused`` says why it was made and not started."""
    return await make_and_start(request, instance_id=instance_id, body=body)


@lists.get("/api/agent-instances/{instance_id}/others-tasks")
@require_permission("agents", "read")
async def list_others_tasks(instance_id: str, request: Request, limit: int = Query(50, ge=1, le=100), cursor: str | None = Query(None, max_length=400)):
    """For the synth's owner: whose closed tasks there are and how each stands, and nothing of what they say."""
    try:
        return await OthersTasks(AgentWork(await _service(request))).list(actor=await _actor(request), instance_id=instance_id, limit=limit, cursor=cursor)
    except InvalidPosition as exc:
        raise HTTPException(422, "Invalid position") from exc


@lists.post("/api/agent-instances/{instance_id}/others-tasks/{work_id}/stop")
@require_permission("agents", "write")
@require_permission("agents", "read")
async def stop_others_task(instance_id: str, work_id: str, body: StopOthers, request: Request):
    """The synth's owner ends the work they were shown, on a task they cannot read. Whoever gave it can resume it."""
    work, actor = AgentWork(await _service(request)), await _actor(request)
    others, send = OthersTasks(work), partial(dispatch_work_stop, request, work, instance_id=instance_id, work_id=work_id)
    can_stop = await run_cancel_allowed(request)
    told, attempt_id = await others.stop(actor=actor, instance_id=instance_id, work_id=work_id, operation_id=body.operation_id, key=body.attempt, can_stop=can_stop)
    try:
        await send(actor=actor, expected_attempt_id=attempt_id)
    except AgentDenied:
        # The synth changed hands since. What was asked for while it was theirs is sent on as the next owner's.
        owner = await others.owner(instance_id)
        if owner in {None, actor}:
            raise
        await send(actor=owner, expected_attempt_id=attempt_id)
    return told


@lists.post("/api/agent-instances/{instance_id}/work/{work_id}/opened")
@require_permission("agents", "read")
async def open_work(instance_id: str, work_id: str, body: OpenedTask, request: Request):
    """The page of whoever has it in hand showed how it ended, so that does not wait any more."""
    return await Attention(AgentWork(await _service(request))).opened_work(actor=await _actor(request), instance_id=instance_id, work_id=work_id, key=body.key)


@lists.put("/api/agent-instances/{instance_id}/work/{work_id}/open-to-everyone")
@require_permission("agents", "write")
@require_permission("agents", "read")
async def open_work_to_everyone(instance_id: str, work_id: str, body: TurnSwitch, request: Request):
    """Whoever has it in hand opens it to everybody who can use the synth, or closes it."""
    return await TaskSwitch(AgentWork(await _service(request))).of_work(actor=await _actor(request), instance_id=instance_id, work_id=work_id, opened=body.open)


@router.put("/{task_id}/open-to-everyone")
@require_permission("agents", "write")
@require_permission("agents", "read")
async def open_synth_task_to_everyone(task_id: str, body: TurnSwitch, request: Request):
    """As for one assignment. What the task made at its times goes with it."""
    return await TaskSwitch(AgentWork(await _service(request))).of_task(actor=await _actor(request), task_id=task_id, opened=body.open)


@lists.get("/api/attention")
@require_permission("agents", "read")
async def list_attention(request: Request, view: Literal["pending", "answered", "all"] = "pending", limit: int = Query(50, ge=1, le=100), cursor: str | None = Query(None, max_length=200)):
    """Questions, results and failed times in one order. ``/api/human-input`` goes on with the questions alone."""
    attention = Attention(AgentWork(await _service(request)))
    try:
        return await attention.page(actor=await _actor(request), view=view, limit=limit, cursor=cursor, can_write=await can_write(request))
    except InvalidPosition as exc:
        raise HTTPException(422, "Invalid position") from exc


@router.post("/{task_id}/opened")
@require_permission("agents", "read")
async def open_synth_task(task_id: str, body: OpenedTask, request: Request):
    """The owner's page showed this result or failed time, so it does not wait any more."""
    return await Attention(AgentWork(await _service(request))).opened(actor=await _actor(request), task_id=task_id, key=body.key)


@router.patch("/{task_id}")
@require_permission("agents", "write")
@require_permission("agents", "read")
async def change_synth_task(task_id: str, body: ChangeTask, request: Request):
    return await (await _tasks(request)).change(actor=await _actor(request), task_id=task_id, body=body)


@router.post("/{task_id}/pause")
@require_permission("agents", "write")
@require_permission("agents", "read")
async def pause_synth_task(task_id: str, body: TaskAct, request: Request):
    return await (await _tasks(request)).pause(actor=await _actor(request), task_id=task_id, body=body)


@router.post("/{task_id}/resume")
@require_permission("agents", "write")
@require_permission("agents", "read")
async def resume_synth_task(task_id: str, body: TaskAct, request: Request):
    return await (await _tasks(request)).resume(actor=await _actor(request), task_id=task_id, body=body)


@router.post("/{task_id}/run")
@require_permission("agents", "write")
@require_permission("agents", "read")
@require_permission("runs", "create")
async def run_synth_task(task_id: str, body: TaskAct, request: Request):
    """Put one time into the queue; the scheduler starts it at its next look."""
    _require_scheduler(request)
    return await (await _tasks(request)).run_now(actor=await _actor(request), task_id=task_id, body=body)


@router.post("/{task_id}/withdraw")
@require_permission("agents", "write")
@require_permission("agents", "read")
async def withdraw_synth_task(task_id: str, body: TaskAct, request: Request):
    tasks = await _tasks(request)
    answer = await tasks.withdraw(actor=await _actor(request), task_id=task_id, body=body)
    # Also for a repeated request: the first one can have been lost before this.
    for run_id in await tasks.runs_to_stop(task_id):
        await get_run_manager(request).cancel(run_id)
    return answer
