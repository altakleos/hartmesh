"""Sharing a synth is one row beside it, and no right on its Home."""

import pytest
from _storage_spaces_test_support import ALICE, BOB, operation
from test_agent_instances import create, definition, host
from test_agent_instances import instances as instances
from test_agent_lifecycle import lifecycle_fixture
from test_compose_owned_space_routes import metadata

from deerflow.agent_instances.contract import AgentConflict, Refusal
from deerflow.persistence.agent_instances.model import AgentInstanceGrantRow, AgentInstanceRow, AgentLifecycleRow
from deerflow.persistence.spaces.model import SpaceGrantRow


@pytest.mark.asyncio
@pytest.mark.parametrize("permissions", [0, 1, 4, 7])
async def test_the_owner_cannot_be_put_on_the_list_of_people_or_taken_off_it(instances, permissions):
    agents, _authority, sf, lifecycle, _attachments, _provider, _memory = await lifecycle_fixture(instances)
    agent = await create(agents)
    home = await agents.files.registry.get(actor=host(agent), space_id=agent.home_id)
    before = await metadata(sf, home)
    key = operation()
    with pytest.raises(AgentConflict):
        await lifecycle.change(actor=ALICE, instance_id=agent.id, expected_generation=agent.generation, operation_id=key, action="grant", member=ALICE, permissions=permissions)
    assert await metadata(sf, home) == before
    async with sf() as session:
        assert await session.get(AgentLifecycleRow, (agent.id, key)) is None
        assert await session.get(AgentInstanceGrantRow, (agent.id, "alice")) is None
        assert (await session.get(AgentInstanceRow, agent.id)).status == "active"


@pytest.mark.asyncio
@pytest.mark.parametrize("permissions", range(8))
async def test_any_level_sent_gives_the_same_access_and_no_right_on_the_home(instances, permissions, monkeypatch):
    agents, _authority, sf, lifecycle, _attachments, _provider, _memory = await lifecycle_fixture(instances)
    agent = await create(agents)
    home = await agents.files.registry.get(actor=host(agent), space_id=agent.home_id)
    before = await metadata(sf, home)

    async def forbidden(**_kwargs):
        raise AssertionError("Sharing a synth writes no right on its Home")

    monkeypatch.setattr(agents.files.registry, "set_grant", forbidden)
    for _again in range(2):
        agent = (await lifecycle.change(actor=ALICE, instance_id=agent.id, expected_generation=agent.generation, operation_id=operation(), action="grant", member=BOB, permissions=permissions))["instance"]
    assert (await metadata(sf, home)) == before
    async with sf() as session:
        assert (await session.get(AgentInstanceGrantRow, (agent.id, "bob")) is not None) is bool(permissions)
        resident = await session.get(SpaceGrantRow, (agent.home_id, agent.principal.kind, agent.principal.subject_id))
        assert resident.permissions == 19


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["grant", "adopt"])
async def test_only_if_idle_checks_real_run_ids_before_withdrawing_any_state(instances, action):
    agents, _authority, sf, lifecycle, _attachments, _provider, _memory = await lifecycle_fixture(instances)
    agent = await create(agents)
    key = operation()
    fields = {"grant": {"member": BOB, "permissions": 1}, "adopt": {"definition": definition(soul="Revised")}}[action]
    with pytest.raises(Refusal) as caught:
        await lifecycle.change(actor=ALICE, instance_id=agent.id, expected_generation=agent.generation, operation_id=key, action=action, only_if_idle=True, runs_in_flight=lambda: ["actual-run"], **fields)
    assert caught.value.reason == "work-in-flight" and caught.value.extra["run_ids"] == ["actual-run"]
    async with sf() as session:
        assert await session.get(AgentLifecycleRow, (agent.id, key)) is None
        assert (await session.get(AgentInstanceRow, agent.id)).status == "active"
    result = await lifecycle.change(actor=ALICE, instance_id=agent.id, expected_generation=agent.generation, operation_id=key, action=action, only_if_idle=True, runs_in_flight=lambda: [], **fields)
    assert result["complete"]
    async with sf() as session:
        request = (await session.get(AgentLifecycleRow, (agent.id, key))).request
        assert "only_if_idle" not in request and "runs_in_flight" not in request
    assert (await lifecycle.change(actor=ALICE, instance_id=agent.id, expected_generation=agent.generation, operation_id=key, action=action, **fields))["complete"]


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["normal", "stale", "person-gone"])
async def test_abandoned_sharing_leaves_the_people_as_they_were(instances, monkeypatch, outcome):
    agents, _authority, sf, lifecycle, _attachments, _provider, _memory = await lifecycle_fixture(instances)
    agent = await create(agents)
    home = await agents.files.registry.get(actor=host(agent), space_id=agent.home_id)
    key = operation()
    original = lifecycle._grant_ready
    calls = 0

    async def stop(session, *args):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise AgentConflict("injected finalize refusal")
        await original(session, *args)

    monkeypatch.setattr(lifecycle, "_grant_ready", stop)
    with pytest.raises(AgentConflict, match="injected"):
        await lifecycle.change(actor=ALICE, instance_id=agent.id, expected_generation=agent.generation, operation_id=key, action="grant", member=BOB, permissions=1)
    async with sf() as session:
        assert (await session.get(AgentLifecycleRow, (agent.id, key))).phase == "pending"
        assert await session.get(AgentInstanceGrantRow, (agent.id, "bob")) is None
    before = await metadata(sf, home)
    if outcome == "stale":
        with pytest.raises(AgentConflict):
            await lifecycle.abandon(actor=ALICE, instance_id=agent.id, expected_generation=agent.generation, operation_id=key)
        assert await metadata(sf, home) == before
        return
    if outcome == "person-gone":
        lookup = agents.directory.human

        async def departed(reference):
            return None if reference == BOB else await lookup(reference)

        monkeypatch.setattr(agents.directory, "human", departed)
        monkeypatch.setattr(agents.files.registry._resolver, "_human", departed)
    result = await lifecycle.abandon(actor=ALICE, instance_id=agent.id, expected_generation=agent.generation + 1, operation_id=key)
    assert result["abandoned"] and result["instance"].status == "suspended"
    async with sf() as session:
        assert await session.get(SpaceGrantRow, (agent.home_id, "human", "bob")) is None
        assert await session.get(AgentInstanceGrantRow, (agent.id, "bob")) is None
