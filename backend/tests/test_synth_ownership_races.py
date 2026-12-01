"""Two changes of who owns or uses a synth at the same moment, on PostgreSQL, in both orders.

The one that commits second finds what the first one set. Sharing and handing over
are played here by transactions that take the locks such a change takes.
"""

import asyncio
from contextvars import ContextVar
from datetime import UTC, datetime

import pytest
import pytest_asyncio
from _storage_spaces_test_support import operation
from sqlalchemy import select
from test_compose_user_assignment import account_storage as account_storage
from test_compose_user_assignment import seated_accounts as seated_accounts
from test_synth_account_commands import world as any_world  # noqa: F401 (fixture)

from app.gateway.auth.models import User
from deerflow.agent_instances import company, ownership
from deerflow.agent_instances.contract import AgentDenied
from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER
from deerflow.persistence.agent_instances.model import AgentInstanceGrantRow, AgentInstanceRow
from deerflow.spaces.contract import InvalidPrincipal, PrincipalRef

pytestmark = pytest.mark.asyncio
WAIT = 60


@pytest_asyncio.fixture
async def world(any_world):  # noqa: F811 (shared fixture)
    if any_world.sf.kw["bind"].dialect.name != "postgresql":
        pytest.skip("SQLite has one writer at a time")
    return any_world


class Gate:
    """Stops the one task that runs inside ``through`` at a patched function, until it is opened."""

    def __init__(self):
        self.entered, self.opened, self._mine = asyncio.Event(), asyncio.Event(), ContextVar("gate", default=False)

    def after(self, monkeypatch, owner, name, *, before=False):
        original = getattr(owner, name)

        async def stopped(*args, **kwargs):
            if before:
                await self._stop()
            result = await original(*args, **kwargs)
            if not before:
                await self._stop()
            return result

        monkeypatch.setattr(owner, name, stopped)
        return self

    async def _stop(self):
        if self._mine.get() and not self.entered.is_set():
            self.entered.set()
            await self.opened.wait()

    async def through(self, work):
        self._mine.set(True)
        return await work


async def in_order(gate, first, second):
    """``first`` reaches the gate, ``second`` waits for its locks, then both finish. Returns both outcomes."""
    one = asyncio.create_task(gate.through(first))
    two = None
    try:
        await asyncio.wait_for(gate.entered.wait(), WAIT)
        two = asyncio.create_task(second)
        done, _waiting = await asyncio.wait({two}, timeout=1)
        assert not done, two.result()
    finally:
        gate.opened.set()
        outcomes = await asyncio.wait_for(asyncio.gather(one, *([two] if two is not None else []), return_exceptions=True), WAIT)
    return outcomes


def turn_off(world, user_id):
    return world.repo.disable_identity(LOCAL_ACCOUNT_ISSUER, user_id)


async def share(world, agent, user_id, gate=None):
    """What the owner's share does: the person's key, the synth's row, then everything is read again."""
    async with world.sf() as session, session.begin():
        await ownership.hold_people(session, [user_id])
        row = await session.get(AgentInstanceRow, agent.id, with_for_update=True, populate_existing=True)
        if row.owner_id != world.owner:
            return "not-owner"
        if row.sharing != "shared":
            return "synth-private"
        for person in (user_id, world.owner):
            if await world.service.directory.departed(PrincipalRef("human", person), session):
                return "person-unavailable"
        session.add(AgentInstanceGrantRow(instance_id=agent.id, user_id=user_id, shared_by=world.owner))
        await session.flush()
        if gate is not None:
            await gate._stop()
        return "done"


async def hand_over(world, agent, receiver, gate=None):
    """What the owner's hand-over does."""
    async with world.sf() as session, session.begin():
        await ownership.hold_people(session, [world.owner, receiver])
        row = await session.get(AgentInstanceRow, agent.id, with_for_update=True, populate_existing=True)
        if row.owner_id != world.owner:
            return "not-owner"
        now = datetime.now(UTC)
        await ownership.set_owner(session, row, receiver, how="hand-over", by=world.owner, seen=None, now=now)
        await ownership.keep_access(session, row, world.owner, by=world.owner, now=now)
        await session.flush()
        if gate is not None:
            await gate._stop()
        return "done"


async def grants(world, agent):
    async with world.sf() as session:
        return set(await session.scalars(select(AgentInstanceGrantRow.user_id).where(AgentInstanceGrantRow.instance_id == agent.id)))


@pytest_asyncio.fixture
async def admin(world):
    return PrincipalRef("human", str((await world.repo.create_user(User(email="admin@example.com", password_hash="fixture", system_role="admin"))).id))


def give(world, admin, agent, owner_id):
    return company.give_owner(world.service, admin, instance_id=agent.id, owner_id=owner_id, operation_id=operation())


@pytest.mark.parametrize("first", ["creation", "turning off"])
async def test_a_creation_that_races_its_creator_being_turned_off_is_ownerless_or_unfinished(world, monkeypatch, first):
    gate = Gate()
    if first == "creation":
        gate.after(monkeypatch, world.service, "_creation_admission")
        original = world.service._finish

        async def finish(*args):
            # Only the last transaction stops at the gate.
            return await gate.through(original(*args))

        monkeypatch.setattr(world.service, "_finish", finish)
        one = asyncio.create_task(world.synth())
        await asyncio.wait_for(gate.entered.wait(), WAIT)
        two = asyncio.create_task(turn_off(world, world.owner))
        done, _ = await asyncio.wait({two}, timeout=1)
        assert not done
        gate.opened.set()
        agent, change = await asyncio.wait_for(asyncio.gather(one, two), WAIT)
        assert change.ownerless == 1
        assert await world.owners(agent) == (None, world.owner, "account-off") and (await world.row(agent)).status == "active"
        return
    reached, proceed = asyncio.Event(), asyncio.Event()
    original = world.service._finish

    async def finish(*args):
        reached.set()
        await proceed.wait()
        return await original(*args)

    monkeypatch.setattr(world.service, "_finish", finish)
    gate.after(monkeypatch, ownership, "accounts_turned_off")
    creation = asyncio.create_task(world.synth())
    await asyncio.wait_for(reached.wait(), WAIT)
    turning = asyncio.create_task(gate.through(turn_off(world, world.owner)))
    await asyncio.wait_for(gate.entered.wait(), WAIT)
    proceed.set()
    done, _ = await asyncio.wait({creation}, timeout=1)
    assert not done
    gate.opened.set()
    outcomes = await asyncio.wait_for(asyncio.gather(creation, turning, return_exceptions=True), WAIT)
    assert isinstance(outcomes[0], (AgentDenied, InvalidPrincipal)) and outcomes[1].ownerless == 0
    async with world.sf() as session:
        [row] = (await session.scalars(select(AgentInstanceRow))).all()
    assert (row.status, row.owner_id) == ("provisioning", world.owner)


@pytest.mark.parametrize("first", ["share", "turning off"])
async def test_a_share_that_races_the_owner_being_turned_off_never_leaves_them_the_owner(world, monkeypatch, first):
    agent, gate = await world.synth(), Gate()
    if first == "share":
        outcomes = await in_order(gate, share(world, agent, world.peer, gate), turn_off(world, world.owner))
        assert outcomes[0] == "done" and await grants(world, agent) == {world.peer}
    else:
        gate.after(monkeypatch, ownership, "accounts_turned_off")
        outcomes = await in_order(gate, turn_off(world, world.owner), share(world, agent, world.peer))
        assert outcomes[1] == "not-owner" and await grants(world, agent) == set()
    assert await world.owners(agent) == (None, world.owner, "account-off")


async def test_a_private_synth_whose_owner_is_turned_off_during_a_share_keeps_its_owner_and_no_row(world, monkeypatch):
    agent, gate = await world.synth("private"), Gate()
    gate.after(monkeypatch, ownership, "accounts_turned_off")
    outcomes = await in_order(gate, turn_off(world, world.owner), share(world, agent, world.peer))
    assert outcomes[1] == "synth-private"
    assert await world.owners(agent) == (world.owner, None, None) and await grants(world, agent) == set()


@pytest.mark.parametrize("first", ["change", "turning off"])
async def test_a_change_of_owner_that_races_the_owner_being_turned_off(world, admin, monkeypatch, first):
    agent, gate = await world.synth("shared", world.peer), Gate()
    if first == "change":
        gate.after(monkeypatch, ownership, "keep_access")
        outcomes = await in_order(gate, give(world, admin, agent, world.peer), turn_off(world, world.owner))
        assert outcomes[0] is None and outcomes[1].ownerless == 0
        expected = "changed"
    else:
        gate.after(monkeypatch, ownership, "accounts_turned_off")
        outcomes = await in_order(gate, turn_off(world, world.owner), give(world, admin, agent, world.peer))
        assert outcomes[0].ownerless == 1 and outcomes[1] is None
        expected = "assigned"
    assert await world.owners(agent) == (world.peer, None, None) and (await world.row(agent)).owner_set_how == expected
    assert await grants(world, agent) == {world.owner}


@pytest.mark.parametrize("first", ["change", "turning off"])
async def test_a_person_named_while_they_are_turned_off_is_never_left_the_owner(world, admin, monkeypatch, first):
    agent, gate = await world.synth("shared"), Gate()
    if first == "change":
        gate.after(monkeypatch, ownership, "keep_access")
        outcomes = await in_order(gate, give(world, admin, agent, world.peer), turn_off(world, world.peer))
        assert outcomes[0] is None and outcomes[1].ownerless == 1
        assert await world.owners(agent) == (None, world.peer, "account-off") and await grants(world, agent) == {world.owner}
    else:
        gate.after(monkeypatch, ownership, "accounts_turned_off")
        outcomes = await in_order(gate, turn_off(world, world.peer), give(world, admin, agent, world.peer))
        assert outcomes[1] == "person-unavailable"
        assert await world.owners(agent) == (world.owner, None, None) and await grants(world, agent) == set()


@pytest.mark.parametrize("first", ["change", "hand-over"])
async def test_a_change_of_owner_that_races_a_hand_over(world, admin, monkeypatch, first):
    third = str((await world.repo.create_user(User(email="third@example.com", password_hash="fixture"))).id)
    agent, gate = await world.synth("shared"), Gate()
    if first == "change":
        gate.after(monkeypatch, ownership, "keep_access")
        outcomes = await in_order(gate, give(world, admin, agent, world.peer), hand_over(world, agent, third))
        assert outcomes == [None, "not-owner"]
        assert await world.owners(agent) == (world.peer, None, None) and await grants(world, agent) == {world.owner}
    else:
        outcomes = await in_order(gate, hand_over(world, agent, third, gate), give(world, admin, agent, world.peer))
        assert outcomes == ["done", None]
        assert await world.owners(agent) == (world.peer, None, None) and await grants(world, agent) == {world.owner, third}


@pytest.mark.parametrize("command", ["disable", "enable"])
async def test_a_release_and_the_same_identity_turned_off_or_on_never_wait_for_each_other_in_a_circle(world, monkeypatch, command):
    """Both take the identity before the person's key; a release that took the key first would deadlock."""
    agent, gate = await world.synth("shared", world.peer), Gate()
    await world.disable()
    gate.after(monkeypatch, ownership, "hold_people", before=True)
    work = turn_off(world, world.owner) if command == "disable" else world.repo.enable_identity(LOCAL_ACCOUNT_ISSUER, world.owner)
    outcomes = await in_order(gate, work, world.release())
    assert not any(isinstance(outcome, BaseException) for outcome in outcomes), outcomes
    if command == "disable":
        assert outcomes[1]["released"] == world.owner and await world.owners(agent) == (None, world.owner, "seat-released")
    else:
        assert outcomes[1]["error"] == "not_disabled" and await world.owners(agent) == (world.owner, None, None)


@pytest.mark.parametrize("first", ["share", "release"])
async def test_a_share_that_races_the_release_of_the_person_added_leaves_no_row(world, monkeypatch, first):
    agent, gate = await world.synth("shared"), Gate()
    await world.repo.disable_identity(LOCAL_ACCOUNT_ISSUER, world.peer)
    release = world.command.run("release-seat", account_id=world.peer)
    if first == "share":
        # The share read the account as on just before it was turned off.
        async def on(_person, _session=None):
            return False

        monkeypatch.setattr(world.service.directory, "departed", on)
        outcomes = await in_order(gate, share(world, agent, world.peer, gate), release)
        assert outcomes[0] == "done" and outcomes[1]["synths"]["sharing_removed"] == 1
    else:
        gate.after(monkeypatch, ownership, "remove_sharing")
        outcomes = await in_order(gate, release, share(world, agent, world.peer))
        assert outcomes[1] == "person-unavailable"
    assert await grants(world, agent) == set()


async def test_an_owner_given_while_the_previous_owners_seat_is_released_leaves_them_no_access(world, admin, monkeypatch):
    agent, gate = await world.synth("shared"), Gate()
    await world.disable()
    gate.after(monkeypatch, ownership, "keep_access")
    outcomes = await in_order(gate, give(world, admin, agent, world.peer), world.release())
    assert outcomes[0] is None and outcomes[1]["synths"] == {"deleted": 0, "ownerless_final": 0, "sharing_removed": 1}
    assert await world.owners(agent) == (world.peer, None, None) and await grants(world, agent) == set()
