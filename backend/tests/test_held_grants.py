"""The connections a person switched on for synths wait while their account is off, and return only where they still may."""

from datetime import UTC, datetime

import pytest
from sqlalchemy import delete, select, update
from test_compose_user_assignment import account_storage as account_storage
from test_compose_user_assignment import seated_accounts as seated_accounts
from test_synth_account_commands import ISSUER
from test_synth_account_commands import world as world
from test_synth_personal_grant_lifecycle import save, switch_on

from app.gateway.auth.account_acts import OPERATOR
from app.gateway.auth.models import User
from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER
from deerflow.persistence.agent_instances.model import AgentInstanceGrantRow, AgentInstanceRow
from deerflow.persistence.service_connections.model import ServiceConnectionRow, SynthConnectionGrantRow
from deerflow.persistence.user.access import AccountReturnedWorkRow, HeldConnectionGrantRow

pytestmark = pytest.mark.asyncio
THEN = datetime(2026, 11, 3, 8, 30, tzinfo=UTC)


async def _switched_on(world, synth, user=None):
    """A connection of this person's, switched on for the synth some weeks ago."""
    user = user or world.owner
    await switch_on(world.sf, synth, user)
    async with world.sf.begin() as session:
        await session.execute(update(SynthConnectionGrantRow).where(SynthConnectionGrantRow.agent_instance_id == synth.id, SynthConnectionGrantRow.user_id == user).values(granted_at=THEN))


async def _grants(world, synth, user=None):
    async with world.sf() as session:
        found = await session.scalars(select(SynthConnectionGrantRow.granted_at).where(SynthConnectionGrantRow.agent_instance_id == synth.id, SynthConnectionGrantRow.user_id == (user or world.owner)))
        return [at.replace(tzinfo=UTC) for at in found]


async def _all(world, model):
    async with world.sf() as session:
        return list(await session.scalars(select(model)))


def _back(world):
    return world.command.run("enable", account_id=world.owner, restore_held=True)


async def test_a_private_and_a_shared_synth_get_their_connections_back_with_the_old_date(world):
    private, shared = await world.synth("private"), await world.synth("shared", world.peer)
    for synth in (private, shared):
        await _switched_on(world, synth)
    await _switched_on(world, shared, world.peer)

    await world.repo.disable_identity(LOCAL_ACCOUNT_ISSUER, world.owner, actor=OPERATOR)
    assert [await _grants(world, synth) for synth in (private, shared)] == [[], []]
    assert await _grants(world, shared, world.peer) == [THEN]
    held = await _all(world, HeldConnectionGrantRow)
    assert {(row.issuer, row.subject, row.account_id, row.instance_id) for row in held} == {(LOCAL_ACCOUNT_ISSUER, world.owner, world.owner, synth.id) for synth in (private, shared)}

    document = await _back(world)
    assert document["synth_connections"] == {"returned": 2} and document["synths"] == {"owner_again": 1}
    assert [await _grants(world, synth) for synth in (private, shared)] == [[THEN], [THEN]]
    assert await _all(world, HeldConnectionGrantRow) == []
    (work,) = await _all(world, AccountReturnedWorkRow)
    assert work.items == {"connections": sorted({row.connection_id for row in held})}, "one connection for two synths"


@pytest.mark.parametrize("shared", [True, False], ids=["and is shared with them", "and is not"])
async def test_a_synth_that_has_a_new_owner_gives_the_connection_back_only_with_access(world, shared):
    synth = await world.synth("shared", world.peer)
    await _switched_on(world, synth)
    await world.disable()
    async with world.sf.begin() as session:
        await session.execute(delete(AgentInstanceGrantRow).where(AgentInstanceGrantRow.instance_id == synth.id))
        await session.execute(update(AgentInstanceRow).where(AgentInstanceRow.id == synth.id).values(owner_id=world.peer, previous_owner_id=None, ownerless_since=None, ownerless_reason=None))
        if shared:
            session.add(AgentInstanceGrantRow(instance_id=synth.id, user_id=world.owner, shared_by=world.peer))
    assert (await _back(world))["synth_connections"] == {"returned": int(shared)}
    assert await _grants(world, synth) == ([THEN] if shared else [])
    assert await _all(world, HeldConnectionGrantRow) == [], "what may not return is not kept for later"


async def test_taken_out_of_a_synth_while_off_the_connection_stays_away_even_when_shared_again(world):
    """As for somebody who is on: whoever is taken out begins anew."""
    from _storage_spaces_test_support import PrincipalRef

    from deerflow.agent_instances.sharing import change_people

    synth = await world.synth("shared", world.owner, owner=world.peer)
    await _switched_on(world, synth)
    await world.disable()
    peer = PrincipalRef("human", world.peer)
    await change_people(world.service, actor=peer, instance_id=synth.id, remove=[world.owner])
    async with world.sf.begin() as session:
        session.add(AgentInstanceGrantRow(instance_id=synth.id, user_id=world.owner, shared_by=world.peer))
    assert (await _back(world))["synth_connections"] == {"returned": 0}
    assert await _grants(world, synth) == []


@pytest.mark.parametrize("change", ["disconnected", "connected anew", "now somebody else's", "now the company's"])
async def test_only_the_very_same_connection_returns(world, change):
    synth = await world.synth("private")
    await _switched_on(world, synth)
    await world.disable()
    async with world.sf.begin() as session:
        row = await session.scalar(select(ServiceConnectionRow).where(ServiceConnectionRow.owner_user_id == world.owner))
        if change == "now somebody else's":
            row.owner_user_id = world.peer
        elif change == "now the company's":
            row.scope, row.owner_user_id = "company", None
        else:
            await session.delete(row)
            await session.flush()
            if change == "connected anew":
                await session.run_sync(save, world.owner)
    assert (await _back(world))["synth_connections"] == {"returned": 0}
    assert await _grants(world, synth) == []


async def test_a_synth_deleted_meanwhile_keeps_nothing_waiting(world):
    synth = await world.synth("shared", world.peer)
    await _switched_on(world, synth)
    await world.disable()
    await world.service.host_delete(synth.id, host_id="host")
    assert await _all(world, HeldConnectionGrantRow) == []
    assert (await _back(world))["synth_connections"] == {"returned": 0}


async def test_turned_on_without_what_was_held_the_record_goes_and_a_later_restore_finds_nothing(world):
    synth = await world.synth("private")
    await _switched_on(world, synth)
    await world.disable()
    assert (await world.enable())["synth_connections"] == {"returned": 0}
    assert await _all(world, HeldConnectionGrantRow) == []
    await world.disable()
    await _back(world)
    assert await _grants(world, synth) == []


async def test_an_account_still_off_under_another_issuer_waits_on(world):
    """An account from before issuers were kept may be off twice: turning on one of them does not give it back yet."""
    account = str((await world.repo.create_user(User(email="legacy@example.com", oauth_provider="sso", oauth_id="legacy"))).id)
    synth = await world.synth("shared", account)
    await _switched_on(world, synth, account)
    second = "https://second.example.com"
    for issuer in (ISSUER, second):
        await world.repo.disable_identity(issuer, "legacy", actor=OPERATOR)
    assert (await world.repo.enable_identity(ISSUER, "legacy", actor=OPERATOR, restore_held=True)).grants_again == 0
    assert len(await _all(world, HeldConnectionGrantRow)) == 1
    assert (await world.repo.enable_identity(second, "legacy", actor=OPERATOR, restore_held=True)).grants_again == 1
    assert await _grants(world, synth, account) == [THEN]


async def test_a_deleted_account_leaves_neither_behind(world):
    synth = await world.synth("private")
    await _switched_on(world, synth)
    await world.disable()
    await _back(world)
    await world.disable()
    async with world.sf.begin() as session:
        session.add(AccountReturnedWorkRow(account_id=world.owner, act_id="1", items={}))
    assert await _all(world, HeldConnectionGrantRow)
    await world.release()
    assert await _all(world, HeldConnectionGrantRow) == [] and await _all(world, AccountReturnedWorkRow) == []


async def test_a_copy_that_can_t_be_written_keeps_the_account_on_and_the_connections_where_they_are(world, monkeypatch):
    from deerflow.agent_instances import ownership

    synth = await world.synth("private")
    await _switched_on(world, synth)

    async def unavailable(*_args, **_kwargs):
        raise ConnectionError("the database went away")

    monkeypatch.setattr(ownership, "keep_connection_grants", unavailable)
    with pytest.raises(ConnectionError):
        await world.repo.disable_identity(LOCAL_ACCOUNT_ISSUER, world.owner, actor=OPERATOR)
    assert (await world.repo.get_user_by_id(world.owner)).disabled_at is None
    assert await _grants(world, synth) == [THEN]
