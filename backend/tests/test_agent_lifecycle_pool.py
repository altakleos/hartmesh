"""Lifecycle borrows identity reads while holding a one-connection SQL pool."""

import pytest
from _storage_spaces_test_support import ALICE, BOB, operation
from sqlalchemy import select
from test_agent_instances import create, definition
from test_agent_instances import instances as instances
from test_agent_lifecycle import lifecycle_fixture

from deerflow.agent_instances.contract import AgentConflict
from deerflow.agent_instances.sharing import change_person


@pytest.fixture(autouse=True)
def one_connection(monkeypatch):
    import _storage_spaces_test_support as support

    original = support.create_async_engine

    def limited(*args, **kwargs):
        return original(*args, **kwargs, pool_size=1, max_overflow=0, pool_timeout=0.2)

    monkeypatch.setattr(support, "create_async_engine", limited)


def install_human_reads(agents, sf, monkeypatch):
    original = agents.directory.human
    borrowed = []

    async def human(reference):
        async with sf() as session:
            await session.execute(select(1))
            return await original(reference)

    async def in_session(reference, session):
        await session.execute(select(1))
        borrowed.append(reference)
        return await original(reference)

    human.in_session = in_session
    monkeypatch.setattr(agents.directory, "human", human)
    monkeypatch.setattr(agents.files.registry._resolver, "_human", human)
    return borrowed


@pytest.mark.asyncio
async def test_lifecycle_sequence_never_checks_out_a_second_connection_for_human_reads(instances, monkeypatch):
    agents, _authority, sf, lifecycle, _attachments, _provider, _memory = await lifecycle_fixture(instances)
    agent = await create(agents)
    borrowed = install_human_reads(agents, sf, monkeypatch)
    for share in (True, False):
        assert await change_person(agents, actor=ALICE, instance_id=agent.id, user_id="bob", share=share) == "done"
    actions = [("suspend", {}), ("restore", {}), ("adopt", {"definition": definition(soul="Revised")})]
    for action, fields in actions:
        answer = await lifecycle.change(actor=ALICE, instance_id=agent.id, expected_generation=agent.generation, operation_id=operation(), action=action, **fields)
        assert answer["complete"]
        agent = answer["instance"]
    assert ALICE in borrowed and BOB in borrowed


@pytest.mark.asyncio
async def test_pending_resume_abandon_and_terminal_replay_borrow_one_connection(instances, monkeypatch):
    agents, _authority, sf, lifecycle, _attachments, _provider, _memory = await lifecycle_fixture(instances)
    agent = await create(agents)
    agent = (await lifecycle.change(actor=ALICE, instance_id=agent.id, expected_generation=agent.generation, operation_id=operation(), action="suspend"))["instance"]
    install_human_reads(agents, sf, monkeypatch)
    key = operation()
    original = lifecycle._restore_ready
    calls = 0

    async def stop(session, *args):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise AgentConflict("injected finalize refusal")
        await original(session, *args)

    monkeypatch.setattr(lifecycle, "_restore_ready", stop)
    with pytest.raises(AgentConflict, match="injected"):
        await lifecycle.change(actor=ALICE, instance_id=agent.id, expected_generation=agent.generation, operation_id=key, action="restore")
    for _retry in range(2):
        assert (await lifecycle.abandon(actor=ALICE, instance_id=agent.id, expected_generation=agent.generation + 1, operation_id=key))["abandoned"]
