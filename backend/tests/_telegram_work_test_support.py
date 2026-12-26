"""Real account, instance and Work services without a filesystem effect fixture."""

from contextlib import asynccontextmanager

from _storage_spaces_test_support import task_tables
from test_telegram_instance import instance_environment

from deerflow.agent_instances.contract import DefinitionSnapshot
from deerflow.agent_instances.human_input import HumanInput
from deerflow.agent_instances.human_input_contract import CreateRequest
from deerflow.agent_instances.work import AgentWork
from deerflow.agent_instances.work_contract import DelegateWork
from deerflow.features.resources import StorageFeatureLinkRow
from deerflow.persistence.agent_instances.human_input import HumanInputEventRow, HumanInputReadRow, HumanInputRequestRow, HumanInputResponseRow
from deerflow.persistence.agent_instances.model import AgentDefinitionRevisionRow, AgentInstanceRow, AgentLifecycleRow
from deerflow.persistence.agent_instances.work import AgentWorkEventRow, AgentWorkRow
from deerflow.persistence.base import Base
from deerflow.spaces.contract import PrincipalRef


@asynccontextmanager
async def previous_owner(e, person):
    """Let ``person`` own the synth inside the block; the actor owns it again after, and ``person`` keeps access.

    What ``person`` does in the block is what an owner did before handing the
    synth over, so a decision they ask for there is for the next owner.
    """
    if person == e.actor:
        yield
        return
    eligible = e.human._eligible

    async def next_owner(session, parent, user_id, *, owner=False):
        return await eligible(session, parent, user_id, owner=owner and user_id != e.actor.subject_id)

    async with e.db.sessions.begin() as writer:
        await e.db.hold(writer, e.link.agent_ref, e.actor.subject_id, "shared")
        await e.db.hold(writer, e.link.agent_ref, person.subject_id, "owner")
    e.human._eligible = next_owner
    try:
        yield
    finally:
        del e.human._eligible
        async with e.db.sessions.begin() as writer:
            await e.db.hold(writer, e.link.agent_ref, e.actor.subject_id, "owner")
            await e.db.hold(writer, e.link.agent_ref, person.subject_id, "shared")


async def other_space(e, *people):
    """The linked Company shared Space with grants for the supplied people."""
    from uuid import uuid4

    from deerflow.persistence.spaces.model import SpaceGrantRow, SpaceRow

    identity = uuid4().hex
    async with e.db.sessions.begin() as writer:
        home = await writer.get(SpaceRow, e.instance.home_id)
        values = {column.name: getattr(home, column.name) for column in SpaceRow.__table__.columns}
        writer.add(SpaceRow(**{**values, "id": identity, "backing_handle": uuid4().hex, "name": "Evidence", "custody_kind": "company", "custodian_id": None, "custodian_kind": None}))
        await writer.flush()
        writer.add(StorageFeatureLinkRow(namespace="hm.company-space", key="company", space_id=identity))
        for person in people:
            writer.add(SpaceGrantRow(space_id=identity, principal_kind="human", subject_id=person, permissions=1))
    return identity


async def work_environment(db, monkeypatch):
    from uuid import uuid4

    e = await instance_environment(db, monkeypatch)
    from deerflow.config import app_config

    monkeypatch.setattr(app_config, "peek_loaded_app_config", lambda: e.live.config)
    models = (AgentLifecycleRow, AgentWorkRow, AgentWorkEventRow, HumanInputRequestRow, HumanInputResponseRow, HumanInputEventRow, HumanInputReadRow, StorageFeatureLinkRow, *task_tables())
    async with db.engine.begin() as connection:
        await connection.run_sync(lambda sync: Base.metadata.create_all(sync, tables=[model.__table__ for model in models]))
    snapshot = DefinitionSnapshot.capture(owner_id=e.live.id, config={"name": "analyst", "work_policy": {"enabled": True}}, soul="Review documentation.")
    async with db.sessions.begin() as writer:
        writer.add(AgentDefinitionRevisionRow(revision=snapshot.revision, owner_id=snapshot.owner_id, config=snapshot.config, soul=snapshot.soul))
        await writer.flush()
        (await writer.get(AgentInstanceRow, e.link.agent_ref)).definition_revision = snapshot.revision
    e.actor = PrincipalRef("human", e.live.id)
    e.instance = await e.http_app.state.agent_instances.get(actor=e.actor, instance_id=e.link.agent_ref)
    e.human = HumanInput(AgentWork(e.http_app.state.agent_instances))
    e.work = await e.human.work.delegate(actor=e.actor, instance_id=e.instance.id, request=DelegateWork(operation_id=uuid4().hex, objective="Review the guide", success_criteria="Explain verified gaps"))
    e.request = await e.human.create(
        actor=e.actor,
        instance_id=e.instance.id,
        work_id=e.work["id"],
        request=CreateRequest(operation_id=uuid4().hex, expected_work_revision=1, expected_assignment_revision=1, purpose="information", question="Which guide?", reason="The source is missing", expected_response="A reference"),
    )
    e.db = db
    return e


async def look_again(e):
    """Make the further claims that a source found gone gets before its message ends."""
    from datetime import timedelta

    from app.telegram_bots.producer import SOURCE_LOOKS

    outbox, clock = e.sender.outbox, e.sender.outbox.clock
    try:
        for look in range(1, SOURCE_LOOKS):
            if e.sender._looks:
                outbox.clock = lambda later=timedelta(seconds=3**look): clock() + later
                await e.sender.tick()
                await e.sender.drain()
    finally:
        outbox.clock = clock
