"""A lifecycle change stops no work it was asked not to, and is given up without an effect on its Home's grants."""

import pytest
from _storage_spaces_test_support import ALICE, operation
from test_agent_instances import create, definition, host
from test_agent_instances import instances as instances
from test_agent_lifecycle import lifecycle_fixture
from test_compose_owned_space_routes import metadata

from deerflow.agent_instances.contract import AgentConflict, Refusal
from deerflow.persistence.agent_instances.model import AgentInstanceRow, AgentLifecycleRow


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["suspend", "adopt"])
async def test_only_if_idle_checks_real_run_ids_before_withdrawing_any_state(instances, action):
    agents, _authority, sf, lifecycle, _attachments, _provider, _memory = await lifecycle_fixture(instances)
    agent = await create(agents)
    key = operation()
    fields = {"adopt": {"definition": definition(soul="Revised")}}.get(action, {})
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
@pytest.mark.parametrize("outcome", ["normal", "stale"])
async def test_an_abandoned_operation_leaves_the_synth_paused_and_its_home_as_it_was(instances, monkeypatch, outcome):
    agents, _authority, sf, lifecycle, _attachments, _provider, _memory = await lifecycle_fixture(instances)
    agent = await create(agents)
    home = await agents.files.registry.get(actor=host(agent), space_id=agent.home_id)
    key = operation()
    original = lifecycle._parent
    calls = 0

    async def stop(session, *args):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise AgentConflict("injected finalize refusal")
        return await original(session, *args)

    monkeypatch.setattr(lifecycle, "_parent", stop)
    with pytest.raises(AgentConflict, match="injected"):
        await lifecycle.change(actor=ALICE, instance_id=agent.id, expected_generation=agent.generation, operation_id=key, action="adopt", definition=definition(soul="Revised"))
    async with sf() as session:
        assert (await session.get(AgentLifecycleRow, (agent.id, key))).phase == "pending"
    before = await metadata(sf, home)
    if outcome == "stale":
        with pytest.raises(AgentConflict):
            await lifecycle.abandon(actor=ALICE, instance_id=agent.id, expected_generation=agent.generation, operation_id=key)
        assert await metadata(sf, home) == before
        return
    result = await lifecycle.abandon(actor=ALICE, instance_id=agent.id, expected_generation=agent.generation + 1, operation_id=key)
    assert result["abandoned"] and result["instance"].status == "suspended"
    assert result["instance"].definition_revision == agent.definition_revision
    assert await metadata(sf, home) == before
