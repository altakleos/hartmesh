"""Every path that withdraws access removes only that person's switches."""

from datetime import UTC, datetime

import pytest
from _storage_spaces_test_support import ALICE, BOB, operation
from sqlalchemy import select
from test_agent_instances import create
from test_agent_instances import instances as instances
from test_agent_lifecycle import lifecycle_fixture
from test_agent_operator_commands import operator as operator
from test_compose_user_assignment import account_storage as account_storage
from test_compose_user_assignment import seated_accounts as seated_accounts
from test_synth_account_commands import ISSUER
from test_synth_account_commands import world as world
from test_synth_company import admin as admin
from test_synth_operator_commands import ownerless
from test_synth_ownership import client_for
from test_synth_ownership import room as room

from app.gateway.auth.account_acts import OPERATOR
from app.gateway.auth.models import User
from deerflow.agent_instances.conversations import AgentConversations
from deerflow.agent_instances.ownership import hand_over
from deerflow.persistence.service_connections.model import ServiceConnectionRow, SynthConnectionGrantRow
from deerflow.persistence.service_connections.sql import ServiceConnectionRepository

pytestmark = pytest.mark.asyncio


def save(db, user):
    now = datetime.now(UTC)
    return ServiceConnectionRepository(db).save_connection(
        service_id="sample-mail",
        scope="personal",
        owner_user_id=user,
        method="sign-in",
        client_id="client",
        connected_by=user,
        connected_at=now,
        account_label=None,
        scopes_granted=[],
        access_expires_at=None,
        wrap_for_id=lambda key: ("wrapped-" + key, None),
    )


async def switch_on(sf, synth, *users):
    async with sf.begin() as session:
        for user in users:
            row_id, _ = await session.run_sync(save, user)
            session.add(SynthConnectionGrantRow(agent_instance_id=synth.id, connection_id=row_id, user_id=user, granted_at=datetime.now(UTC), choice="with"))


async def given(sf, synth):
    async with sf() as session:
        return set(await session.scalars(select(SynthConnectionGrantRow.user_id).where(SynthConnectionGrantRow.agent_instance_id == synth.id)))


@pytest.mark.parametrize("bulk", [False, True])
async def test_each_sharing_route_takes_only_the_departed_persons_switches(instances, monkeypatch, bulk):
    agents, _, sf, _ = instances
    agent = await create(agents, shared_with=BOB)
    await switch_on(sf, agent, "alice", "bob")
    async with client_for(agents, AgentConversations(agents), sf, monkeypatch, ALICE) as client:
        if bulk:
            response = await client.post("/api/agent-instances/sharing", json={"instance_ids": [agent.id], "remove": ["bob"]})
        else:
            response = await client.delete(f"/api/agent-instances/{agent.id}/sharing/bob")
        assert response.status_code == 200
        given_after_restore = (await client.put(f"/api/agent-instances/{agent.id}/sharing/bob")).json()
        assert given_after_restore["outcome"] == "done"
    assert await given(sf, agent) == {"alice"}


async def test_hand_over_and_reconnect_keep_existing_switches_and_disconnect_revokes_them(instances, room):
    agents, _, sf, _ = instances
    agent = await create(agents, shared_with=BOB)
    await switch_on(sf, agent, "alice", "bob")
    await hand_over(agents, actor=ALICE, instance_id=agent.id, operation_id=operation(), owner_id="bob")
    async with sf.begin() as session:
        row_id, reconnected = await session.run_sync(save, "alice")
        assert reconnected
    assert await given(sf, agent) == {"alice", "bob"}
    async with sf.begin() as session:
        await session.delete(await session.get(ServiceConnectionRow, row_id))
    assert await given(sf, agent) == {"bob"}


async def test_lifecycle_delete_removes_all_people_from_a_retained_synth(instances):
    agents, _, sf, lifecycle, *_ = await lifecycle_fixture(instances)
    agent = await create(agents, shared_with=BOB)
    await switch_on(sf, agent, "alice", "bob")
    result = await lifecycle.change(actor=ALICE, instance_id=agent.id, expected_generation=agent.generation, operation_id=operation(), action="delete")
    assert result["instance"].status == "deleted"
    assert await given(sf, agent) == set()


async def test_account_off_and_release_clean_the_person_and_each_synth_that_is_deleted(world):
    first, second = await world.synth("shared", world.peer), await world.synth("private")
    await switch_on(world.sf, first, world.owner, world.peer)
    await switch_on(world.sf, second, world.owner)
    await world.disable()
    assert await given(world.sf, first) == {world.peer}
    assert await given(world.sf, second) == set()
    await world.enable()
    assert await given(world.sf, first) == {world.peer}
    await world.disable()
    # A retained or restored row must also leave when the synth is soft-deleted.
    await switch_on(world.sf, second, world.peer)
    result = await world.release()
    assert result["connections"]["deleted"] == 1
    assert (await world.row(second)).status == "deleted" and await given(world.sf, second) == set()
    assert await given(world.sf, first) == {world.peer}
    await world.service.host_delete(first.id, host_id="host")
    assert (await world.row(first)).status == "deleted" and await given(world.sf, first) == set()


async def test_one_disabled_identity_removes_grants_for_every_covered_account_and_no_other(world):
    users = [str((await world.repo.create_user(User(email=f"{name}@example.com", oauth_provider=name, oauth_id="same-subject", oauth_issuer=ISSUER))).id) for name in ("first", "second")]
    synth = await world.synth("shared", *users, world.peer)
    await switch_on(world.sf, synth, *users, world.peer)
    await world.repo.disable_identity(ISSUER, "same-subject", actor=OPERATOR)
    assert await given(world.sf, synth) == {world.peer}
    await world.repo.enable_identity(ISSUER, "same-subject", actor=OPERATOR)
    assert await given(world.sf, synth) == {world.peer}


async def test_company_and_operator_owner_changes_do_not_transfer_anybodys_connections(world, admin):
    shared = await world.synth("shared", world.peer)
    await switch_on(world.sf, shared, world.owner, world.peer)
    [changed] = await admin.give(world.peer, shared.id)
    assert changed["outcome"] == "done"
    assert await given(world.sf, shared) == {world.owner, world.peer}
    await world.command.run("disable", account_id=world.peer)
    [assigned] = await admin.give(admin.id, shared.id)
    assert assigned["outcome"] == "done"
    assert await given(world.sf, shared) == {world.owner}


async def test_host_assign_owner_does_not_inherit_another_persons_personal_access(operator):
    shared = await ownerless(operator)
    old, new = str(operator.fixture.owner.id), str(operator.fixture.other.id)
    await switch_on(operator.fixture.sf, shared, old)
    result = await operator.run("assign-owner", instance_id=shared.id, email="other@example.com", issuer=None, subject=None)
    assert result["owner"]["id"] == new
    assert await given(operator.fixture.sf, shared) == {old}
