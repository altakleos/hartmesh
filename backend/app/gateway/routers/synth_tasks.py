"""Tasks a synth does at set times. While they are closed no address here matches, so that each answers as one that does not exist."""

import asyncio
from functools import partial

from fastapi import APIRouter, Request
from starlette.routing import Match

from app.gateway.authz import require_permission
from app.gateway.deps import get_config, get_run_manager, get_scheduled_task_repo, is_scheduler_running
from app.gateway.routers.agent_instances import InstanceRoute, _service
from app.gateway.routers.spaces import _actor
from app.gateway.scheduled_task_errors import scheduler_error
from app.gateway.scheduled_task_validation import _validate_schedule, prepare_resume_updates, validate_scheduled_task_update
from deerflow.agent_instances import timed_tasks
from deerflow.agent_instances.timed_acts import Schedules, TimedTasks
from deerflow.agent_instances.timed_task_contract import ChangeTask, MakeTask, TaskAct
from deerflow.agent_instances.work import AgentWork


class SynthTaskRoute(InstanceRoute):
    @property
    def include_in_schema(self):
        return timed_tasks.SYNTH_TASKS_READY

    @include_in_schema.setter
    def include_in_schema(self, _value):
        """Each route is given one when it is made."""

    def matches(self, scope):
        return super().matches(scope) if timed_tasks.SYNTH_TASKS_READY else (Match.NONE, {})


router = APIRouter(prefix="/api/synth-tasks", tags=["synth-tasks"], route_class=SynthTaskRoute)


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
