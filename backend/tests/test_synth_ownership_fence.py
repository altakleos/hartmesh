"""An operation given up while its workspace is still being closed starts no second one beside it.

Real SQL and the real preparation of a run; injected containers, so no native proof.
"""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from _sandbox_provider_fakes import _make_provider
from _storage_spaces_test_support import ALICE, BOB, operation
from sqlalchemy import select
from test_agent_instances import create
from test_agent_instances import instances as instances
from test_agent_lifecycle import lifecycle_fixture

from deerflow.agent_instances import ownership, resident_preparation
from deerflow.agent_instances.contract import ResidentStartFailed
from deerflow.agent_instances.residents import ResidentRegistry
from deerflow.persistence.agent_instances.model import AgentInstanceRow, AgentLifecycleRow
from deerflow.persistence.spaces.lifecycle import SpaceAttachmentRow
from deerflow.spaces.attachments import ResourceMount


async def make_ownerless(sf, how):
    async with sf() as session, session.begin():
        now = datetime.now(UTC)
        if how == "turned off":
            assert await ownership.accounts_turned_off(session, ["alice"], now=now) == ownership.OwnersLost(1, 1)
        else:
            assert await ownership.seat_released(session, await ownership.lock_synths_of(session, "alice"), "alice", now=now) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("how", ["turned off", "released"])
async def test_a_run_after_an_abandoned_operation_waits_for_the_workspace_still_being_closed(instances, tmp_path, monkeypatch, how):
    agents, authority, sf, lifecycle, mounts, provider, _memory = await lifecycle_fixture(instances)
    monkeypatch.setattr(resident_preparation, "RESUME_RETRY_SECONDS", 0)
    agent = await create(agents, custody="company", shared_with=BOB)
    chat = await authority.create(actor=BOB, instance_id=agent.id)
    home = await agents.files.registry.get(actor=agent.principal, space_id=agent.home_id)
    closing = await mounts.attach(actor=agent.principal, incarnation=operation(), resources=[ResourceMount(home.id, home.generation, "home", writable=True)])
    provider.uncertain = True
    pending = await lifecycle.change(actor=ALICE, instance_id=agent.id, expected_generation=agent.generation, operation_id=operation(), action="suspend")
    assert pending["complete"] is False

    await make_ownerless(sf, how)
    async with sf() as session:
        row = await session.get(AgentInstanceRow, agent.id)
        assert (row.owner_id, row.previous_owner_id, row.status) == (None, "alice", "active")
        [given_up] = (await session.scalars(select(AgentLifecycleRow))).all()
        assert (given_up.phase, given_up.resolved_by) == ("abandoned", "host:accounts")
        assert (await session.get(SpaceAttachmentRow, closing.id)).phase == "fence_pending"

    execution = await authority.execution(actor=BOB, thread_id=chat["thread_id"])
    sandboxes, _backend = _make_provider(tmp_path, monkeypatch)
    residents = ResidentRegistry(attachments=mounts, provider=sandboxes, run_manager=SimpleNamespace(task_runs=Mock(return_value={})), settle=AsyncMock(return_value=[]), owner_of=AsyncMock(return_value=None), replicas=2, idle_timeout=600)
    mounts.on_contained = residents.contained
    from deerflow.agent_instances.runtime import ExecutionEnvironment

    environment = ExecutionEnvironment(execution)
    # The host does not confirm that the old workspace can no longer write: nothing starts.
    with pytest.raises(ResidentStartFailed):
        await resident_preparation._attachment(execution, environment, residents, mounts, "run")
    assert list(provider.containers) == [closing.container_id]
    async with sf() as session:
        assert [row.id for row in (await session.scalars(select(SpaceAttachmentRow))).all()] == [closing.id]

    provider.uncertain = False
    started = await resident_preparation._attachment(execution, environment, residents, mounts, "run")
    assert started.id != closing.id and list(provider.containers) == [started.container_id]
    async with sf() as session:
        assert (await session.get(SpaceAttachmentRow, closing.id)).phase == "fenced"
