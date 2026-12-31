"""Read projections for the screens of a synth."""

import logging
from dataclasses import asdict
from datetime import UTC

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from sqlalchemy import func, select
from sqlalchemy.orm import aliased

from deerflow.access import synths as agent_access
from deerflow.access import tasks as task_access
from deerflow.agent_instances import conversation_people, jobs, upgrade_move
from deerflow.config import synth_start
from deerflow.mcp.service_catalog import current_service_catalog
from deerflow.persistence.agent_instances.model import AgentConversationRow, AgentDefinitionRevisionRow, AgentInstanceRow
from deerflow.persistence.spaces.model import SpaceRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.spaces.backings import BackingUnavailable

logger = logging.getLogger(__name__)
THREAD_BINDING_HEADER_NAME = "X-DeerFlow-Require-Thread-Binding"


async def thread_bindings(app, thread_ids, *, require_authority: bool = False):
    authority = getattr(app.state, "agent_conversations", None)
    if authority is None and require_authority:
        raise HTTPException(status_code=503, detail="Thread binding authority unavailable")
    return await authority.bindings(thread_ids) if authority is not None else {}


def _date(value):
    return (value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)).isoformat() if value is not None else None


def _conversations(instance_id):
    # The authority clause owns its binding subquery. Keep this projection's
    # binding distinct so SQL correlation never consumes the authority's FROM.
    binding = aliased(AgentConversationRow)
    return select(ThreadMetaRow, binding.requester_id).join(binding, binding.thread_id == ThreadMetaRow.thread_id).where(binding.instance_id == instance_id)


async def conversations(app, service, instance, *, actor, limit, offset):
    authority = app.state.agent_conversations
    query = _conversations(instance.id).where(await authority.clause(actor.subject_id, assignments=False)).order_by(ThreadMetaRow.updated_at.desc(), ThreadMetaRow.thread_id).limit(limit).offset(offset)
    async with service._sf() as session:
        rows = (await session.execute(query)).all()
        people = await conversation_people.current_by_thread(session, [row.thread_id for row, _ in rows])
    return [
        {
            "thread_id": row.thread_id,
            "requester_id": requester,
            "title": row.display_name,
            "updated_at": _date(row.updated_at),
            "running": await app.state.run_manager.has_inflight(row.thread_id),
            "participant_count": len(people[row.thread_id]),
            "participant_ids": people[row.thread_id][:3],
        }
        for row, requester in rows
    ]


async def _home(service, instance, actor):
    from deerflow.agent_instances.resident_preparation import home_is_full

    if instance.home_id is None:
        return None
    host = agent_access.area(instance, actor)
    from deerflow.persistence.spaces.lifecycle import SpaceAttachmentRow, SpaceMountRow
    from deerflow.spaces.attachments import AttachmentPending
    from deerflow.spaces.contract import SpaceDenied
    from deerflow.spaces.service import SpaceOperationPending

    try:
        await service.files.registry.get(actor=host, space_id=instance.home_id)
        async with service._sf() as session:
            phases = set((await session.execute(select(SpaceAttachmentRow.phase).join(SpaceMountRow, SpaceMountRow.attachment_id == SpaceAttachmentRow.id).where(SpaceMountRow.space_id == instance.home_id))).scalars())
        workspace = "running" if "active" in phases else "starting" if phases & {"pending", "fence_pending"} else "absent"
        capacity = {}
        try:
            quota = await service.files.quota(actor=host, space_id=instance.home_id)
            if "available_bytes" in quota and "available_inodes" in quota:
                capacity["files_full"] = home_is_full(quota)
            state = "available" if await upgrade_move.record(service.files, instance.home_id) is not None else "moving"
        except SpaceOperationPending:
            state = "busy"
        except BackingUnavailable:
            state = "unverified"
        except AttachmentPending:
            state, workspace = "available", "starting"
    except SpaceDenied:
        return None
    return {"state": state, "workspace": workspace, **capacity}


def working(service, instance) -> bool:
    """Whether the synth is doing anything now; never for whom, or what."""
    residents = getattr(service, "residents", None)
    return residents is not None and bool(residents.in_flight(instance.id))


async def _memory_switches(session, instances) -> dict[str, bool]:
    """Whether memory is on, by each current definition revision, read together."""
    row = AgentDefinitionRevisionRow
    found = await session.execute(select(row.revision, row.config).where(row.revision.in_({instance.definition_revision for instance in instances})))
    return {revision: config.get("memory_enabled", True) is not False for revision, config in found}


async def views(service, actor, instances):
    """Synths as the routes return them to this person, who has access to each."""
    async with service._sf() as session:
        shared = await agent_access.sharing(session, [instance.id for instance in instances], actor.subject_id)
        remembers = await _memory_switches(session, instances)
    return [_view(instance, shared[instance.id], memory=remembers[instance.definition_revision], earlier=await _earlier(service, instance), working=working(service, instance)) for instance in instances]


async def view(service, actor, instance):
    return (await views(service, actor, [instance]))[0]


async def _earlier(service, instance) -> bool:
    """Whether the synth still has files from before the upgrade, which are for its owner only."""
    if not agent_access.manages(instance.access) or instance.home_id is None or instance.status not in ("active", "suspended"):
        return False
    try:
        return await upgrade_move.has_earlier_files(service.files, instance.home_id)
    except Exception as exc:
        # A Home that cannot be read now lists the synth all the same; its Files tab says why.
        if not isinstance(exc, (BackingUnavailable, OSError)):
            logger.warning("agents: earlier files of synth %s could not be looked at (%s)", instance.id, type(exc).__name__)
        return False


def _view(instance, shared, *, memory, earlier, working):
    document = jsonable_encoder(asdict(instance)) | {"memory_enabled": memory, "before_upgrade": earlier, "working": working}
    owns = agent_access.manages(instance.access)
    document |= {
        "shared_count": shared.count,
        "shared_by": shared.by,
        "shared_at": _date(shared.at),
        "is_new": instance.owner_seen_at is None if owns else shared.unseen,
    }
    # Why it has no owner, and who had it, are for the person who gives it one.
    for name in ("previous_owner_id", "ownerless_reason", "owner_seen_at"):
        del document[name]
    if instance.owner_id is None:
        document |= dict.fromkeys(("owner_since", "owner_set_by", "owner_set_how"))
    return document


async def detail(app, service, instance, *, actor):
    authority = app.state.agent_conversations
    readable = _conversations(instance.id).where(await authority.clause(actor.subject_id)).subquery()
    own = _conversations(instance.id).where(await authority.clause(actor.subject_id, assignments=False)).subquery()
    home = await _home(service, instance, actor)
    async with service._sf() as session:
        last_active = await session.scalar(select(func.max(readable.c.updated_at)))
        count = await session.scalar(select(func.count()).select_from(own))
        home_generation = None
        if instance.status == "active":
            home_generation = await session.scalar(select(SpaceRow.generation).where(SpaceRow.id == instance.home_id, SpaceRow.status == "active"))
    registry = service.residents
    assignments = []
    if registry is not None:
        snapshot = registry.run_manager.task_runs("agent_instance_id")
        # Of a reply nothing is said but that the synth is working, also to the people in its conversation.
        attempts = [snapshot[run_id] for run_id in registry.in_flight(instance.id) if run_id in snapshot and snapshot[run_id]["metadata"].get("agent_work_id") is not None]
        objectives = {}
        if attempts:
            from deerflow.persistence.agent_instances.work import AgentWorkRow

            async with service._sf() as session:
                found = select(AgentWorkRow.id, AgentWorkRow.objective).join(AgentInstanceRow, AgentInstanceRow.id == AgentWorkRow.instance_id)
                found = found.where(AgentWorkRow.id.in_({row["metadata"]["agent_work_id"] for row in attempts}), AgentWorkRow.instance_id == instance.id, task_access.reads(actor.subject_id))
                objectives = dict((await session.execute(found)).all())
        for row in attempts:
            work_id = row["metadata"]["agent_work_id"]
            facts = {"work_id": work_id, "objective": objectives.get(work_id), "requester_id": row["metadata"].get("requester_id", row["user_id"]), "started_at": row["created_at"]}
            # Of a task the reader does not read only that the synth works on one.
            assignments.append(facts if work_id in objectives else dict.fromkeys(facts))
    if service.execution_probe is not None:
        state = await service.execution_probe(instance.id)
    else:
        from app.gateway.storage_spaces import execution_state

        state = await execution_state(app, instance.id)
    kept = {}
    if synth_start.SYNTH_START_READY and agent_access.manages(instance.access):
        offered = {entry.id for entry in current_service_catalog().entries()}
        async with service._sf() as session:
            kept["job"] = await jobs.for_owner(session, instance.id, actor.subject_id, offered)
    return {
        **await view(service, actor, instance),
        **kept,
        "home_generation": home_generation,
        "activity": {"assignments": assignments, "last_active_at": _date(last_active), "open_conversations": count},
        "home": home,
        "execution": {"execution": state.execution, "reason": state.reason},
    }
