"""The switch of a task: whether only whoever gave it reads it, or everybody who can use the synth.

Whoever has the task in hand (``task_access.standing``) turns it, at any time
and as often as they like. It is no change of the task: its revision and its
history stay as they are, and work that is going on goes on.
"""

from deerflow.agent_instances import task_access
from deerflow.agent_instances.contract import PRIVATE, AgentDenied, Refusal
from deerflow.agent_instances.work import AgentWork
from deerflow.persistence.scheduled_task_details.model import ScheduledTaskDetailsRow
from deerflow.utils.file_io import await_drained


class TaskSwitch:
    def __init__(self, work: AgentWork) -> None:
        self.work, self._sf = work, work._sf

    async def of_work(self, *, actor, instance_id: str, work_id: str, opened: bool) -> dict:
        async def turned() -> dict:
            async with self._sf() as session, session.begin():
                await self.work.agents._reserve_writer(session)
                parent, _view = await self.work._parent(session, actor, instance_id, lock=True)
                row = await self.work._row(session, instance_id, work_id, reader=actor, lock=True)
                before = await task_access.standing(session, work_id)
                self._require_own(parent, before, actor)
                if before.task_id is not None:
                    raise Refusal("This was made at a set time. The task it belongs to has the switch.", reason="timed-task", task_id=before.task_id)
                row.open_to_everyone = opened
                await session.flush()
                return {"id": work_id, "instance_id": instance_id, **(await task_access.standing(session, work_id)).seen_by(actor.subject_id)}

        return await await_drained(turned())

    async def of_task(self, *, actor, task_id: str, opened: bool) -> dict:
        async def turned() -> dict:
            async with self._sf() as session, session.begin():
                await self.work.agents._reserve_writer(session)
                found = await session.get(ScheduledTaskDetailsRow, task_id)
                if found is None or found.instance_id is None:
                    raise AgentDenied("Task is unavailable")
                parent, _view = await self.work._parent(session, actor, found.instance_id, lock=True)
                details = await session.get(ScheduledTaskDetailsRow, task_id, with_for_update=True, populate_existing=True)
                if not await task_access.may_read_task(session, task_id, actor.subject_id):
                    raise AgentDenied("Task is unavailable")
                self._require_own(parent, task_access.standing_of_task(details, parent), actor)
                details.open_to_everyone = opened
                await session.flush()
                return {"id": task_id, "instance_id": parent.id, **task_access.standing_of_task(details, parent).seen_by(actor.subject_id)}

        return await await_drained(turned())

    @staticmethod
    def _require_own(parent, standing, actor) -> None:
        if standing.holder_id != actor.subject_id:
            raise Refusal("Only whoever gave the task decides who sees it.", status=403, reason="not-giver")
        if parent.sharing == PRIVATE:
            raise Refusal("Nobody else can use this synth, so its tasks have no switch.", reason="private-synth")
