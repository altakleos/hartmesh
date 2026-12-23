"""What turning an account off, on and releasing its seat do to the synths a person owns or uses."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import pytest_asyncio
from _storage_spaces_test_support import operation
from sqlalchemy import func, select
from test_agent_conversations import join
from test_agent_kind_release import agents
from test_compose_user_assignment import account_storage as account_storage
from test_compose_user_assignment import seated_accounts as seated_accounts

from app.gateway import storage_spaces as ss
from app.gateway.auth.account_acts import OPERATOR
from app.gateway.auth.accounts import AccountsCommand
from app.gateway.auth.models import User
from deerflow.agent_instances import company, ownership
from deerflow.agent_instances.contract import AgentDenied, DefinitionSnapshot, Ownerless
from deerflow.agent_instances.conversations import AgentConversations
from deerflow.agent_instances.lifecycle import InstanceLifecycle
from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER
from deerflow.persistence.agent_instances.model import (
    AgentConversationParticipantRow,
    AgentConversationRow,
    AgentDefinitionRevisionRow,
    AgentInstanceGrantRow,
    AgentInstanceRow,
    AgentLifecycleRow,
    AgentMemoryRow,
    SynthLibraryEntryRow,
)
from deerflow.persistence.spaces.model import SpaceRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.persistence.user.model import UserRow
from deerflow.spaces.contract import PrincipalRef

ISSUER = "https://identity.example.com"


class World:
    """The synths of a person and what the commands leave of them."""

    def __init__(self, storage, person, create, colleague):
        self.app, self.repo, self.sf, self.files, self.catalog, _company = storage
        self.person, self.colleague, self._create = person, colleague, create
        self.owner, self.peer = str(person.id), str(colleague.id)
        self.service = self.app.state.agent_instances
        self.authority = self.app.state.agent_conversations = AgentConversations(self.service)
        self.command = AccountsCommand(self.repo, tokens=None, schedules=None)

    async def synth(self, sharing="shared", *people, owner=None):
        agent = await self._create("company" if sharing == "shared" else "personal")
        async with self.sf() as session, session.begin():
            if owner is not None:
                (await session.get(AgentInstanceRow, agent.id)).owner_id = owner
            for user_id in people:
                session.add(AgentInstanceGrantRow(instance_id=agent.id, user_id=user_id, shared_by=owner or self.owner))
        return agent

    async def bare(self, sharing="shared", *, status="provisioning", owner=None, home=None):
        """A row of a synth without its own slot: the fixture prepares only a few."""
        key, now = operation(), datetime.now(UTC)
        async with self.sf() as session, session.begin():
            snapshot = DefinitionSnapshot.capture(owner_id=self.owner, config={"name": "bare"}, soul="")
            if await session.get(AgentDefinitionRevisionRow, snapshot.revision) is None:
                session.add(AgentDefinitionRevisionRow(revision=snapshot.revision, owner_id=snapshot.owner_id, config=snapshot.config, soul=snapshot.soul))
                await session.flush()
            session.add(
                AgentInstanceRow(
                    id=key,
                    principal_id="agent:" + key,
                    name="Bare",
                    owner_id=owner or self.owner,
                    creator_id=owner or self.owner,
                    definition_revision=snapshot.revision,
                    home_id=home,
                    status=status,
                    generation=1,
                    creation_id=operation(),
                    creation_request={"custody": "personal"},
                    sharing=sharing,
                    owner_since=now,
                    owner_set_how="created",
                    owner_seen_at=now,
                )
            )
        return SimpleNamespace(id=key, home_id=home)

    async def row(self, agent):
        async with self.sf() as session:
            return await session.get(AgentInstanceRow, agent.id)

    async def owners(self, agent):
        row = await self.row(agent)
        return row.owner_id, row.previous_owner_id, row.ownerless_reason

    async def pending(self, agent, actor_id, *, prior="active", status="suspended"):
        key = operation()
        async with self.sf() as session, session.begin():
            row = await session.get(AgentInstanceRow, agent.id)
            row.status = status
            row.generation += 1
            session.add(
                AgentLifecycleRow(
                    instance_id=agent.id, operation_id=key, actor_id=actor_id, generation=row.generation - 1, home_generation=1, home_id=row.home_id, request={"action": "suspend"}, attachment_ids=[], phase="pending", prior_status=prior
                )
            )
        return key

    async def phase(self, agent, key):
        async with self.sf() as session:
            operation_row = await session.get(AgentLifecycleRow, (agent.id, key))
            return operation_row.phase, operation_row.resolved_by

    async def disable(self):
        return await self.command.run("disable", account_id=self.owner)

    async def enable(self):
        return await self.command.run("enable", account_id=self.owner)

    async def release(self):
        return await self.command.run("release-seat", account_id=self.owner)


@pytest_asyncio.fixture
async def world(account_storage, monkeypatch):  # noqa: F811 (shared fixture)
    person, create = await agents(account_storage, monkeypatch)
    # Every slot but the company's takes a synth of either kind.
    for spec in list(account_storage[4].volumes.values())[:3]:
        spec.kind = None
    colleague = await account_storage[1].create_user(User(email="colleague@example.com", password_hash="fixture"))
    return World(account_storage, person, create, colleague)


pytestmark = pytest.mark.asyncio


async def test_turning_a_person_off_takes_their_shared_synths_owner_and_leaves_their_private_one(world):
    """A shared synth nobody was added to loses its owner like any other."""
    used, unused, private = await world.synth("shared", world.peer), await world.synth(), await world.synth("private")
    before = datetime.now(UTC)
    document = await world.disable()
    assert document["verdict"] == "disabled" and document["synths"] == {"ownerless": 2, "operations_abandoned": 0}
    for agent in (used, unused):
        assert await world.owners(agent) == (None, world.owner, "account-off")
        row = await world.row(agent)
        assert row.status == "active" and row.generation == agent.generation and row.sharing == "shared"
        since = row.ownerless_since if row.ownerless_since.tzinfo else row.ownerless_since.replace(tzinfo=UTC)
        assert before - timedelta(seconds=1) <= since <= datetime.now(UTC)
        # How its last owner was set is kept, and read only while it has an owner.
        assert (row.owner_set_how, row.owner_set_by) == ("created", world.owner)
    assert await world.owners(private) == (world.owner, None, None)

    # The shared one keeps answering its people; the private one is usable by nobody and on no list.
    peer = PrincipalRef("human", world.peer)
    assert (await world.service.get(actor=peer, instance_id=used.id)).access == "shared"
    assert (await world.service.directory.lookup(used.principal)).reference == used.principal
    assert [agent.id for agent in await world.service.list(actor=peer)] == [used.id]
    assert await world.service.directory.lookup(private.principal) is None
    for person in (peer, PrincipalRef("human", world.owner)):
        with pytest.raises(AgentDenied):
            await world.service.get(actor=person, instance_id=private.id)

    # A repeat reads the same and changes nothing more.
    stamps = {agent.id: ((await world.row(agent)).ownerless_since, (await world.row(agent)).updated_at) for agent in (used, unused, private)}
    again = await world.disable()
    assert again["verdict"] == "already_disabled" and again["synths"] == {"ownerless": 2, "operations_abandoned": 0}
    assert stamps == {agent.id: ((await world.row(agent)).ownerless_since, (await world.row(agent)).updated_at) for agent in (used, unused, private)}


async def test_the_owner_change_and_the_refusal_commit_together_or_not_at_all(world, monkeypatch):
    shared = await world.synth("shared", world.peer)
    original = ownership.accounts_turned_off

    async def interrupted(*args, **kwargs):
        await original(*args, **kwargs)
        raise RuntimeError("interrupted after the owner change")

    with monkeypatch.context() as patch:
        patch.setattr(ownership, "accounts_turned_off", interrupted)
        with pytest.raises(RuntimeError, match="interrupted"):
            await world.repo.disable_identity(LOCAL_ACCOUNT_ISSUER, world.owner, actor=OPERATOR)
    assert not await world.repo.is_identity_disabled(LOCAL_ACCOUNT_ISSUER, world.owner)
    assert await world.owners(shared) == (world.owner, None, None)

    assert await world.repo.disable_identity(LOCAL_ACCOUNT_ISSUER, world.owner, actor=OPERATOR)
    returned = ownership.accounts_turned_on

    async def stopped(*args, **kwargs):
        await returned(*args, **kwargs)
        raise RuntimeError("interrupted after the return")

    with monkeypatch.context() as patch:
        patch.setattr(ownership, "accounts_turned_on", stopped)
        with pytest.raises(RuntimeError, match="interrupted"):
            await world.repo.enable_identity(LOCAL_ACCOUNT_ISSUER, world.owner, actor=OPERATOR)
    assert await world.repo.is_identity_disabled(LOCAL_ACCOUNT_ISSUER, world.owner)
    assert await world.owners(shared) == (None, world.owner, "account-off")


async def test_every_account_the_identity_covers_loses_and_regains_its_synths(world):
    first, second = [str((await world.repo.create_user(User(email=f"{name}@example.com", oauth_provider=name, oauth_id="one-person", oauth_issuer=ISSUER))).id) for name in ("sso", "other-sso")]
    one, two, unrelated = await world.synth("shared", owner=first), await world.synth("shared", owner=second), await world.synth()
    change = await world.repo.disable_identity(ISSUER, "one-person", actor=OPERATOR)
    assert change and (change.ownerless, change.operations_abandoned) == (2, 0)
    assert [await world.owners(agent) for agent in (one, two, unrelated)] == [(None, first, "account-off"), (None, second, "account-off"), (world.owner, None, None)]
    assert (await world.repo.enable_identity(ISSUER, "one-person", actor=OPERATOR)).owner_again == 2
    assert [await world.owners(agent) for agent in (one, two)] == [(first, None, None), (second, None, None)]


async def test_an_identity_with_no_account_changes_no_synth(world):
    shared = await world.synth("shared", world.peer)
    command = await world.command.run("disable", issuer=ISSUER, subject="nobody-yet")
    assert command["synths"] == {"ownerless": 0, "operations_abandoned": 0}
    assert await world.owners(shared) == (world.owner, None, None)
    assert (await world.command.run("enable", issuer=ISSUER, subject="nobody-yet"))["synths"] == {"owner_again": 0}


async def test_a_synth_that_loses_its_owner_keeps_no_pending_operation_whoever_began_it(world):
    """Nobody could end the pause; the person's own operations on other synths are given up too."""
    managed, own, others = await world.synth("shared", world.peer), await world.synth("private"), await world.synth("shared", owner=world.peer)
    # A manager who was not the owner left one pending before the upgrade.
    left = await world.pending(managed, world.peer)
    mine = await world.pending(own, world.owner, prior="suspended")
    elsewhere = await world.pending(others, world.owner)
    document = await world.disable()
    assert document["synths"] == {"ownerless": 1, "operations_abandoned": 3}
    for agent, key, status in ((managed, left, "active"), (own, mine, "suspended"), (others, elsewhere, "active")):
        assert await world.phase(agent, key) == ("abandoned", "host:accounts")
        assert (await world.row(agent)).status == status
    assert await world.owners(managed) == (None, world.owner, "account-off")
    assert await world.owners(others) == (world.peer, None, None)
    assert (await world.service.directory.lookup(managed.principal)).reference == managed.principal
    assert (await world.disable())["synths"]["operations_abandoned"] == 0


@pytest.mark.parametrize(("prior", "status", "expected"), [("deleted", "suspended", "suspended"), ("active", "deleted", "deleted")])
async def test_an_abandoned_operation_never_deletes_a_synth_and_never_brings_one_back(world, prior, status, expected):
    agent = await world.synth("shared", owner=world.peer)
    key = await world.pending(agent, world.owner, prior=prior, status=status)
    assert (await world.disable())["synths"]["operations_abandoned"] == 1
    assert (await world.row(agent)).status == expected and await world.phase(agent, key) == ("abandoned", "host:accounts")


async def test_another_persons_operation_on_their_own_synth_is_left_alone(world):
    agent = await world.synth("shared", owner=world.peer)
    key = await world.pending(agent, world.peer)
    assert (await world.disable())["synths"]["operations_abandoned"] == 0
    assert await world.phase(agent, key) == ("pending", None) and (await world.row(agent)).status == "suspended"


async def test_a_synth_still_being_created_keeps_its_owner_and_the_24_hour_removal_takes_it(world):
    pending = [await world.bare("shared"), await world.bare("private")]
    assert (await world.disable())["synths"] == {"ownerless": 0, "operations_abandoned": 0}
    for agent in pending:
        assert await world.owners(agent) == (world.owner, None, None) and (await world.row(agent)).status == "provisioning"
    async with world.sf() as session, session.begin():
        for row in await session.scalars(select(AgentInstanceRow)):
            row.created_at = datetime.now(UTC) - timedelta(days=2)
    assert await ss.abandon_unfinished(world.app) == 2
    assert [await world.row(agent) for agent in pending] == [None, None]


async def test_a_synth_without_an_owner_keeps_its_conversations_and_refuses_every_change(world):
    shared = await world.synth("shared", world.peer)
    peer = PrincipalRef("human", world.peer)
    chat = await world.authority.create(actor=peer, instance_id=shared.id, creation_id=operation())
    await world.disable()
    execution = await world.authority.execution(actor=peer, thread_id=chat["thread_id"])
    await execution.validate()
    # It opens its files for the people it is shared with.
    from deerflow.agent_instances import agent_access

    assert (await world.files.registry.get(actor=agent_access.area(await world.service.get(actor=peer, instance_id=shared.id), peer), space_id=shared.home_id)).id == shared.home_id
    # Its people are told it has no owner; the person who had it no longer has access.
    for person, refusal in ((peer, Ownerless), (PrincipalRef("human", world.owner), AgentDenied)):
        with pytest.raises(refusal):
            await world.service.rename(actor=person, instance_id=shared.id, expected_generation=shared.generation, name="Changed")
        for action in ("suspend", "delete"):
            with pytest.raises(refusal):
                await InstanceLifecycle(world.service).change(actor=person, instance_id=shared.id, expected_generation=shared.generation, operation_id=operation(), action=action)
    assert (await world.row(shared)).name == shared.name


async def test_turning_a_person_off_deletes_none_of_their_conversations(world):
    shared, private = await world.synth("shared", world.peer), await world.synth("private")
    owner = PrincipalRef("human", world.owner)
    chats = [(await world.authority.create(actor=owner, instance_id=agent.id, creation_id=operation()))["thread_id"] for agent in (shared, private)]
    await world.disable()
    async with world.sf() as session:
        assert set(await session.scalars(select(ThreadMetaRow.thread_id))) == set(chats)
        assert {(row.thread_id, row.user_id, row.left_at) for row in await session.scalars(select(AgentConversationParticipantRow))} == {(chat, world.owner, None) for chat in chats}
    await world.enable()
    for chat in chats:
        assert await world.authority.allowed(actor=owner, thread_id=chat)


async def test_a_shared_synth_whose_owner_is_inert_keeps_answering_the_people_it_is_shared_with(world, monkeypatch):
    """Sign-on only, and the owner has no identity at the provider yet: the account is not off."""
    guest = await world.repo.create_user(User(email="guest@example.com", oauth_provider="sso", oauth_id="guest", oauth_issuer=ISSUER))
    shared = await world.synth("shared", str(guest.id))
    actor = PrincipalRef("human", str(guest.id))
    chat = await world.authority.create(actor=actor, instance_id=shared.id, creation_id=operation())
    monkeypatch.setattr("app.gateway.auth.mode.sign_on_only", lambda: True)
    with pytest.raises(AgentDenied):
        await world.service.get(actor=PrincipalRef("human", world.owner), instance_id=shared.id)
    execution = await world.authority.execution(actor=actor, thread_id=chat["thread_id"])
    await execution.validate()
    assert await world.owners(shared) == (world.owner, None, None)


async def test_turning_a_person_on_gives_back_the_synths_still_waiting_and_their_private_ones_work_again(world):
    waiting, private = await world.synth("shared", world.peer), await world.synth("private")
    await world.disable()
    before = datetime.now(UTC)
    document = await world.enable()
    assert document["verdict"] == "enabled" and document["synths"] == {"owner_again": 1}
    row = await world.row(waiting)
    assert (row.owner_id, row.previous_owner_id, row.ownerless_since, row.ownerless_reason) == (world.owner, None, None, None)
    assert (row.owner_set_how, row.owner_set_by) == ("returned", None) and row.owner_since == row.owner_seen_at
    assert row.owner_since.replace(tzinfo=UTC) >= before - timedelta(seconds=1)
    owner = PrincipalRef("human", world.owner)
    assert (await world.service.get(actor=owner, instance_id=waiting.id)).access == "owner"
    assert (await world.service.get(actor=owner, instance_id=private.id)).access == "owner"
    assert (await world.service.directory.lookup(private.principal)).reference == private.principal
    async with world.sf() as session:
        assert list(await session.scalars(select(AgentInstanceGrantRow.user_id))) == [world.peer]
    assert (await world.enable())["synths"] == {"owner_again": 0}


async def test_a_synth_deleted_or_released_meanwhile_gets_no_owner_when_the_account_is_turned_on(world):
    deleted, final = await world.synth("shared", world.peer), await world.synth("shared", world.peer)
    await world.disable()
    # The operator's delete takes a synth without an owner.
    assert await world.service.host_delete(deleted.id, host_id="fixture-host") == deleted.home_id
    async with world.sf() as session, session.begin():
        (await session.get(AgentInstanceRow, final.id)).ownerless_reason = "seat-released"
    assert (await world.enable())["synths"] == {"owner_again": 0}
    assert await world.owners(deleted) == (None, world.owner, "account-off")
    assert await world.owners(final) == (None, world.owner, "seat-released")


async def test_turning_an_account_on_never_undoes_an_assignment_and_the_person_reads_their_conversations_again(world):
    shared = await world.synth("shared", world.peer)
    owner, admin = PrincipalRef("human", world.owner), await world.repo.create_user(User(email="admin@example.com", password_hash="fixture", system_role="admin"))
    chat = await world.authority.create(actor=owner, instance_id=shared.id, creation_id=operation())
    await world.disable()
    assert await company.give_owner(world.service, PrincipalRef("human", str(admin.id)), instance_id=shared.id, owner_id=world.peer, operation_id=operation()) is None
    assert not await world.authority.allowed(actor=owner, thread_id=chat["thread_id"])
    assert (await world.enable())["synths"] == {"owner_again": 0}
    assert await world.owners(shared) == (world.peer, None, None)
    assert (await world.service.get(actor=owner, instance_id=shared.id)).access == "shared"
    assert await world.authority.allowed(actor=owner, thread_id=chat["thread_id"])


async def test_an_account_still_off_through_another_identity_gets_nothing_back(world):
    """An account linked before its issuer was recorded matches on its subject alone."""
    legacy = str((await world.repo.create_user(User(email="legacy@example.com", oauth_provider="sso", oauth_id="legacy"))).id)
    shared = await world.synth("shared", owner=legacy)
    await world.repo.disable_identity(ISSUER, "legacy", actor=OPERATOR)
    await world.repo.disable_identity("https://second.example.com", "legacy", actor=OPERATOR)
    assert (await world.repo.enable_identity(ISSUER, "legacy", actor=OPERATOR)).owner_again == 0
    assert await world.owners(shared) == (None, legacy, "account-off")
    assert (await world.repo.enable_identity("https://second.example.com", "legacy", actor=OPERATOR)).owner_again == 1
    assert await world.owners(shared) == (legacy, None, None)


async def test_a_released_seat_deletes_private_synths_and_makes_shared_ones_ownerless_for_good(world):
    private, waiting, theirs = await world.synth("private"), await world.synth("shared", world.peer), await world.synth("shared", world.owner, owner=world.peer)
    async with world.sf() as session, session.begin():
        for agent in (private, waiting):
            session.add(AgentMemoryRow(instance_id=agent.id, epoch=1, document={}))
            session.add(SynthLibraryEntryRow(instance_id=agent.id, path="note.txt", saved_by=world.owner, source_kind="upload"))
    await world.disable()
    document = await world.release()
    assert document["released"] == world.owner and "assistants" not in document
    assert document["synths"] == {"deleted": 1, "ownerless_final": 1, "sharing_removed": 1}
    assert document["conversations"] == {"to_delete": 0}
    assert (await world.row(private)).status == "deleted"
    assert await world.owners(waiting) == (None, world.owner, "seat-released") and (await world.row(waiting)).status == "active"
    assert await world.owners(theirs) == (world.peer, None, None) and (await world.row(theirs)).status == "active"
    async with world.sf() as session:
        assert (await session.get(SpaceRow, private.home_id)).status == "deleted"
        assert [(await session.get(SpaceRow, agent.home_id)).status for agent in (waiting, theirs)] == ["active", "active"]
        assert list(await session.scalars(select(AgentMemoryRow.instance_id))) == [waiting.id]
        assert list(await session.scalars(select(SynthLibraryEntryRow.instance_id))) == [waiting.id]
        assert {(row.instance_id, row.user_id) for row in await session.scalars(select(AgentInstanceGrantRow))} == {(waiting.id, world.peer)}
    again = await world.release()
    assert again["returncode"] == 0 and again["synths"] == {"deleted": 0, "ownerless_final": 0, "sharing_removed": 0}
    assert (await world.enable())["error"] == "released"


async def test_a_released_seat_makes_a_shared_synth_the_person_still_owns_ownerless_and_frees_it(world):
    """Also one with nobody on its list, and with a pending operation that anybody began."""
    owned, unused = await world.synth("shared", world.peer), await world.synth()
    await world.disable()
    async with world.sf() as session, session.begin():
        for agent in (owned, unused):
            row = await session.get(AgentInstanceRow, agent.id)
            row.owner_id, row.previous_owner_id, row.ownerless_since, row.ownerless_reason = world.owner, None, None, None
        (await session.get(AgentInstanceRow, unused.id)).status = "suspended"
    key = await world.pending(owned, world.peer)
    assert (await world.release())["synths"] == {"deleted": 0, "ownerless_final": 2, "sharing_removed": 0}
    for agent, status in ((owned, "active"), (unused, "suspended")):
        assert await world.owners(agent) == (None, world.owner, "seat-released") and (await world.row(agent)).status == status
    assert await world.phase(owned, key) == ("abandoned", "host:accounts")


async def test_a_released_seat_removes_the_synths_nobody_can_finish_creating_and_no_other(world):
    homeless = [await world.bare("private"), await world.bare("shared")]
    finished = await world.synth("shared", world.peer)
    half = await world.synth("shared")
    async with world.sf() as session, session.begin():
        (await session.get(AgentInstanceRow, half.id)).status = "provisioning"
    await world.disable()
    assert (await world.release())["synths"] == {"deleted": 3, "ownerless_final": 1, "sharing_removed": 0}
    assert [await world.row(agent) for agent in homeless] == [None, None]
    assert (await world.row(half)).status == "deleted" and await world.owners(half) == (world.owner, None, None)
    assert (await world.row(finished)).status == "active"
    async with world.sf() as session:
        assert (await session.get(SpaceRow, half.home_id)).status == "deleted"


async def test_a_release_counts_the_conversations_nobody_remains_in_and_deletes_none(world):
    """A participant remains while their account is off or their access was removed, and not after they left or were released."""
    third = await world.repo.create_user(User(email="third@example.com", password_hash="fixture"))
    gone = await world.repo.create_user(User(email="gone@example.com", password_hash="fixture"))
    shared, private = await world.synth("shared", world.peer, str(third.id), str(gone.id)), await world.synth("private")
    owner, peer = PrincipalRef("human", world.owner), PrincipalRef("human", world.peer)
    people = {name: PrincipalRef("human", str(account.id)) for name, account in (("off", third), ("released", gone))}

    async def chat(*others, agent=shared, kind="conversation", by=owner):
        made = await world.authority.create(actor=by, instance_id=agent.id, kind=kind, creation_id=operation())
        for person in others:
            await join(world.sf, made, person)
        return made

    alone, telegram, with_released = await chat(), await chat(kind="telegram"), await chat(people["released"])
    after_leaving = await chat(peer)
    await join(world.sf, after_leaving, peer, left=True)
    kept = [await chat(peer), await chat(people["off"])]
    left = await chat(peer)
    await join(world.sf, left, owner, left=True)
    ended, of_deleted, theirs = await chat(), await chat(agent=private), await chat(by=peer)
    async with world.sf() as session, session.begin():
        await session.delete(await session.get(ThreadMetaRow, ended["thread_id"]))
        # Access removed and account off: their conversations come back, so they remain.
        await session.delete(await session.get(AgentInstanceGrantRow, (shared.id, world.peer)))
        (await session.get(UserRow, str(gone.id))).released_at = datetime.now(UTC)
    await world.repo.disable_identity(LOCAL_ACCOUNT_ISSUER, str(third.id), actor=OPERATOR)
    async with world.sf() as session:
        before = set(await session.scalars(select(ThreadMetaRow.thread_id)))
        participants = await session.scalar(select(func.count()).select_from(AgentConversationParticipantRow))

    await world.disable()
    assert (await world.release())["conversations"] == {"to_delete": 4}
    assert {alone["thread_id"], telegram["thread_id"], with_released["thread_id"], after_leaving["thread_id"]} | {item["thread_id"] for item in (*kept, left, of_deleted, theirs)} == before
    async with world.sf() as session:
        assert set(await session.scalars(select(ThreadMetaRow.thread_id))) == before
        assert await session.scalar(select(func.count()).select_from(AgentConversationParticipantRow)) == participants
        assert await session.scalar(select(func.count()).select_from(AgentConversationRow)) == 10
    # A repeat counts those not deleted yet.
    async with world.sf() as session, session.begin():
        await session.delete(await session.get(ThreadMetaRow, alone["thread_id"]))
    assert (await world.release())["conversations"] == {"to_delete": 3}


async def test_a_release_locks_no_thread_row(world):
    """A run admission locks its thread before the synth; a release that locked threads could deadlock with it."""
    shared = await world.synth("shared", world.peer)
    owner = PrincipalRef("human", world.owner)
    await world.authority.create(actor=owner, instance_id=shared.id, creation_id=operation())
    await world.disable()
    from sqlalchemy import event

    statements = []
    engine = world.sf.kw["bind"].sync_engine

    def record(_connection, _cursor, statement, *_args):
        statements.append(" ".join(statement.split()))

    event.listen(engine, "before_cursor_execute", record)
    try:
        await world.release()
    finally:
        event.remove(engine, "before_cursor_execute", record)
    touching = [statement for statement in statements if "threads_meta" in statement]
    assert touching and not any("FOR UPDATE" in statement or statement.startswith(("DELETE", "UPDATE")) and statement.split()[1 if statement.startswith("UPDATE") else 2] == "threads_meta" for statement in touching)


async def test_removing_a_persons_access_deletes_none_of_their_conversations_and_giving_it_back_brings_them_all(world):
    shared = await world.synth("shared", world.peer)
    peer = PrincipalRef("human", world.peer)
    chats = [(await world.authority.create(actor=peer, instance_id=shared.id, creation_id=operation()))["thread_id"] for _ in range(2)]
    async with world.sf() as session, session.begin():
        await session.delete(await session.get(AgentInstanceGrantRow, (shared.id, world.peer)))
    assert not any([await world.authority.allowed(actor=peer, thread_id=chat) for chat in chats])
    async with world.sf() as session, session.begin():
        assert set(await session.scalars(select(ThreadMetaRow.thread_id))) == set(chats)
        session.add(AgentInstanceGrantRow(instance_id=shared.id, user_id=world.peer))
    assert all([await world.authority.allowed(actor=peer, thread_id=chat) for chat in chats])
