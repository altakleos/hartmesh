"""What a message about an assignment is written from and can move, to tell a source that moved from one that is gone."""

from sqlalchemy import func, select

from deerflow.access import tasks as task_access
from deerflow.agent_instances import timed_tasks
from deerflow.persistence.agent_instances.human_input import HumanInputRequestRow
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkRow
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.spaces.model import SpaceGrantRow
from deerflow.persistence.telegram_bots.model import TelegramInstancePolicyRow, TelegramPersonSettingsRow
from deerflow.persistence.user.model import UserRow


async def source_state(session, link, item):
    """A summary or a digest shows several assignments, so every one of the synth's counts. Equal before and after a read: nothing moved meanwhile."""
    if link is None or link.agent_kind != "instance":
        return ()
    synth, person, attempt = link.agent_ref, link.owner_user_id, AgentWorkAttemptRow
    queries = [
        select(AgentInstanceRow.name, AgentInstanceRow.owner_id, AgentInstanceRow.status, AgentInstanceRow.generation, AgentInstanceRow.definition_revision).where(AgentInstanceRow.id == synth),
        select(TelegramPersonSettingsRow.__table__).where(TelegramPersonSettingsRow.owner_user_id == person),
        select(TelegramInstancePolicyRow.policy).where(TelegramInstancePolicyRow.instance_id == synth),
        select(func.count(), func.sum(AgentWorkRow.revision)).where(AgentWorkRow.instance_id == synth),
        select(func.count(), func.sum(HumanInputRequestRow.revision)).where(HumanInputRequestRow.instance_id == synth),
        select(SpaceGrantRow.space_id, SpaceGrantRow.permissions).where(SpaceGrantRow.principal_kind == "human", SpaceGrantRow.subject_id == person).order_by(SpaceGrantRow.space_id),
    ]
    if item.work_id is not None:
        # A run ends, and a workspace gets ready, without a new revision of the assignment.
        queries.append(select(attempt.id, attempt.status, attempt.workspace_ready_at, RunRow.status).outerjoin(RunRow, RunRow.run_id == attempt.run_id).where(attempt.work_id == item.work_id).order_by(attempt.id))
    if timed_tasks.SYNTH_TASKS_READY:
        # Who reads an assignment, has it in hand and is named for it follows a switch, an account and a name, none of which gives it a new revision.
        about = [AgentWorkRow.id == item.work_id] if item.work_id is not None else []
        held = select(AgentWorkRow.id, task_access.relation(person), task_access.who_else(person, UserRow.display_name)).select_from(AgentWorkRow).join(AgentInstanceRow, AgentInstanceRow.id == AgentWorkRow.instance_id)
        queries.append(held.where(AgentWorkRow.instance_id == synth, *about).order_by(AgentWorkRow.id))
    return tuple([tuple(map(tuple, await session.execute(query))) for query in queries])
