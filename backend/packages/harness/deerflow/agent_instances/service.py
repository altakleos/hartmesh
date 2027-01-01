"""Durable synth creation consuming the host Storage Spaces boundary.

Enrollment, atomic home binding and the principal's own grant are separately
recoverable. The same creation identity resumes a pending intent; it never
allocates another home after a recorded binding or repairs a ready synth's
revoked grant. An instance cannot execute while provisioning is incomplete.
"""

import logging
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import IntegrityError

from deerflow.access import synths as agent_access
from deerflow.agent_instances import jobs, ownership
from deerflow.agent_instances.brief import first_revision
from deerflow.agent_instances.contract import (
    PRIVATE,
    SHARED,
    AgentConflict,
    AgentDenied,
    AgentInstance,
    DefinitionSnapshot,
    HumanIdentityUnavailable,
    InstanceIdentity,
    LifecyclePending,
    NotOwner,
    Ownerless,
    Refusal,
    SynthLimit,
    SynthNoneFree,
)
from deerflow.agent_instances.directory import InstanceDirectory
from deerflow.config.agents_api_config import company_synth_limit, per_person_synth_limit
from deerflow.persistence.agent_instances.model import AgentDefinitionRevisionRow, AgentInstanceGrantRow, AgentInstanceJobRow, AgentInstanceRow, AgentLifecycleRow
from deerflow.persistence.readers import lent_or_own, reader_session
from deerflow.persistence.spaces.model import SpaceGrantRow, SpaceRow
from deerflow.spaces.contract import Custody, MutationMode, Permission, PrincipalRef, SpaceConflict, validate_generation, validate_name
from deerflow.spaces.service import SpaceCapacityExhausted, SpaceFiles
from deerflow.utils.file_io import await_drained

HOME_WORKER_ACCESS = Permission.READ | Permission.WRITE | Permission.EXPORT
NOT_DELETED = ("provisioning", "active", "suspended")


class _BoundHome(Exception):
    """Rollback an unused allocation after another creator bound the home."""


class _ReadyInstance(Exception):
    """Stop stale initialization without changing a ready instance's grants."""

    def __init__(self, instance):
        self.instance = instance


class AgentInstances:
    def __init__(self, files: SpaceFiles, directory: InstanceDirectory):
        self.files = files
        self.directory = directory
        self._sf = directory.session_factory
        if files is not None:
            from deerflow.agent_instances import library

            files.home_lookup = self._bound_home_ids
            files.operation_confirmed = library.confirmed
        self.execution_probe = None
        self.operator_hold = None
        self.allowance_of = None
        self.residents = None
        self.files_moving = self._files_moving
        from deerflow.agent_instances.agent_files import AgentFiles

        self.agent_files = AgentFiles(self)

    async def _files_moving(self, instance) -> bool:
        """Whether the synth's earlier files are still being moved, so that nothing may use its files."""
        from deerflow.agent_instances import upgrade_move

        return await upgrade_move.record(self.files, instance.home_id) is None

    @staticmethod
    async def _bound_home_ids(session, space_ids):
        return set(await session.scalars(select(AgentInstanceRow.home_id).where(AgentInstanceRow.home_id.in_(space_ids))))

    async def _human(self, actor, *, session=None):
        if not isinstance(actor, PrincipalRef) or actor.kind != "human":
            raise AgentDenied("Agent management requires a current human identity")
        borrowed = getattr(self.directory.human, "in_session", None)
        resolved = await borrowed(actor, session) if session is not None and callable(borrowed) else await self.directory.human(actor)
        if resolved is None or resolved.reference != actor:
            raise HumanIdentityUnavailable("Agent management requires a current human identity")
        return resolved

    async def space_owner(self, space_id):
        """Host-only ownership metadata; grants are admitted by the caller."""
        async with self._sf() as session:
            return await session.scalar(select(AgentInstanceRow).where(AgentInstanceRow.home_id == space_id))

    def space_audience_admission(self, home_id, subject, *, expected_instance=None):
        """Borrow the Home transaction before granting a human its files."""
        from deerflow.spaces.contract import SpaceDenied

        async def admission(session):
            message = "The agent's files require access to the agent"
            try:
                await self._human(subject, session=session)
            except AgentDenied as exc:
                raise SpaceDenied(message) from exc
            row = await session.scalar(select(AgentInstanceRow).where(AgentInstanceRow.home_id == home_id).with_for_update())
            if expected_instance is not None and (row is None or row.id != expected_instance.id or row.generation != expected_instance.generation or row.status not in {"active", "suspended"}):
                raise SpaceDenied("This agent Home changed; refresh the conversation or Files tab")
            if row is None or await agent_access.access(session, row.id, subject.subject_id) is None:
                raise SpaceDenied(message)

        return admission

    async def _company_counts(self, session):
        """How many synths the company may have, the value of its key, and how many it has. With them, whether a place is prepared.

        An installation above the key keeps every synth, so the allowance itself
        is never below the number in use and cannot tell the two apart.
        """
        allowance = await self.allowance_of("synth", session=session) if self.allowance_of is not None else None
        if allowance is not None:
            return {"allowed": allowance.allowed_key, "in_use": allowance.in_use}, allowance.free > 0
        in_use = await session.scalar(select(func.count()).select_from(AgentInstanceRow).where(AgentInstanceRow.status != "deleted"))
        return {"allowed": company_synth_limit(), "in_use": in_use}, True

    async def _admit_creation_count(self, session, actor, resolved):
        """Refuse a creation over the company's limit or the creator's; the caller holds both keys."""
        counts, prepared = await self._company_counts(session)
        mine = await ownership.owned_count(session, actor.subject_id)
        if counts["in_use"] >= counts["allowed"]:
            raise SynthLimit(**counts, mine=mine, administrator=resolved.can_provision_company is True)
        await ownership.require_room(self, session, actor.subject_id, named=False)
        if not prepared:
            raise SynthNoneFree(**counts)

    @staticmethod
    def _view(row, held):
        return AgentInstance(**vars(InstanceIdentity.from_row(row)), access=held)

    async def get(self, *, actor, instance_id, owner=False, include_deleted=False):
        """The synth as this person sees it, or AgentDenied without access.

        ``owner`` refuses a person with access who does not own it, too: a first
        answer only, which ``owned`` decides again in the transaction that changes it.
        """
        await self._human(actor)
        person = agent_access.people()
        async with reader_session(self._sf) as session:
            result = (
                await session.execute(
                    select(AgentInstanceRow, person.c.access)
                    .join(person, person.c.instance_id == AgentInstanceRow.id)
                    .where(AgentInstanceRow.id == instance_id, True if include_deleted else AgentInstanceRow.status != "deleted", agent_access.granted_to(person.c, actor.subject_id))
                )
            ).one_or_none()
        if result is None:
            raise AgentDenied("Agent instance is unavailable")
        view = self._view(*result)
        if owner and not agent_access.manages(view.access):
            if view.status == "deleted":
                raise AgentDenied("Agent instance is unavailable")
            await self.require_owner(view, view.access)
        return view

    async def require_owner(self, instance, held, session=None):
        """Refuse a person with access who is not the owner, or anybody while there is none."""
        if instance.owner_id is None:
            raise Ownerless(instance.name)
        if not agent_access.manages(held):
            raise NotOwner(instance.name, instance.owner_id, owner=await self.directory.person_name(instance.owner_id, session))

    async def owned(self, session, actor, instance_id):
        """The synth's row, locked, and its view, for its current owner.

        Every action that is the owner's alone decides here, in its own transaction.
        Without access the synth does not exist; that answer comes before the others.
        """
        row = (await session.execute(select(AgentInstanceRow).where(AgentInstanceRow.id == instance_id).with_for_update())).scalar_one_or_none()
        held = await agent_access.access(session, instance_id, actor.subject_id) if row is not None else None
        if held is None:
            raise AgentDenied("Agent instance is unavailable")
        await self._human(actor, session=session)
        await self.require_owner(row, held, session)
        return row, self._view(row, held)

    @staticmethod
    async def require_settled(session, row):
        """Refuse while an operation on this synth is pending; the caller holds the synth's row."""
        pending = await session.scalar(select(AgentLifecycleRow.operation_id).where(AgentLifecycleRow.instance_id == row.id, AgentLifecycleRow.phase == "pending"))
        if pending is not None:
            raise LifecyclePending(row.name, pending)

    async def creator_or_owner(self, *, actor, instance_id):
        """Who may remove a synth that is still being set up: its owner, or the person who began it."""
        await self._human(actor)
        async with self._sf() as session:
            row = await session.get(AgentInstanceRow, instance_id)
            if row is not None and row.status == "provisioning" and row.creator_id == actor.subject_id:
                return
            held = await agent_access.access(session, instance_id, actor.subject_id)
            if row is None or held is None:
                raise AgentDenied("Agent instance is unavailable")
            await self.require_owner(row, held, session)

    async def list(self, *, actor, limit=100, offset=0, relation=None, include_provisioning=True, session=None):
        """The synths this person owns (``mine``), those shared with them (``shared``), or both, owned first."""
        await self._human(actor, session=session)
        if type(limit) is not int or not 1 <= limit <= 500 or type(offset) is not int or offset < 0 or relation not in {None, "mine", "shared"}:
            raise ValueError("Invalid instance pagination")
        person = agent_access.people()
        async with lent_or_own(session, self._sf) as session:
            results = (
                await session.execute(
                    select(AgentInstanceRow, person.c.access)
                    .join(person, person.c.instance_id == AgentInstanceRow.id)
                    .where(
                        agent_access.granted_to(person.c, actor.subject_id),
                        AgentInstanceRow.status != "deleted",
                        True if include_provisioning else AgentInstanceRow.status != "provisioning",
                        True if relation is None else person.c.access == (agent_access.OWNER if relation == "mine" else agent_access.SHARED),
                    )
                    .order_by((person.c.access == agent_access.OWNER).desc(), AgentInstanceRow.created_at, AgentInstanceRow.id)
                    .limit(limit)
                    .offset(offset)
                    .execution_options(populate_existing=True)
                )
            ).all()
        return [self._view(*value) for value in results]

    async def unfinished(self, *, actor):
        """The creator's incomplete intents, independent of the normal page."""
        await self._human(actor)
        async with self._sf() as session:
            rows = (await session.scalars(select(AgentInstanceRow).where(AgentInstanceRow.creator_id == actor.subject_id, AgentInstanceRow.status == "provisioning").order_by(AgentInstanceRow.created_at, AgentInstanceRow.id))).all()
        return [{"id": row.id, "name": row.name, "created_at": row.created_at.replace(tzinfo=UTC) if row.created_at.tzinfo is None else row.created_at.astimezone(UTC)} for row in rows]

    async def counts(self, *, actor):
        """The company's synths against its limit, and this person's own against theirs."""
        await self._human(actor)
        async with self._sf() as session, session.begin():
            counts, _prepared = await self._company_counts(session)
            return {**counts, "per_user": per_person_synth_limit(), "mine": await ownership.owned_count(session, actor.subject_id)}

    async def definition(self, *, actor, instance_id):
        view = await self.get(actor=actor, instance_id=instance_id)
        async with self._sf() as session:
            return await self._stored_definition(session, view.definition_revision)

    @staticmethod
    async def _stored_definition(session, revision):
        row = await session.get(AgentDefinitionRevisionRow, revision)
        if row is None:
            raise AgentConflict("The adopted definition is unavailable")
        try:
            snapshot = DefinitionSnapshot.capture(owner_id=row.owner_id, config=row.config, soul=row.soul)
        except ValueError:
            raise AgentConflict("The adopted definition is invalid") from None
        if snapshot.revision != revision:
            raise AgentConflict("The adopted definition no longer matches its revision")
        return snapshot

    @staticmethod
    async def _reserve_writer(session):
        if session.bind.dialect.name == "sqlite":
            await session.execute(text("BEGIN IMMEDIATE"))

    async def abandon_creation(self, instance_id: str, *, on_behalf_of: str | None = None) -> str | None:
        """Host cleanup of an unfinished intent; release alone owns its files."""
        from deerflow.persistence.spaces.model import SpaceRow
        from deerflow.spaces.recovery import SpaceRecovery

        def removable(row):
            if row is None:
                raise AgentDenied("Agent instance is unavailable")
            if row.status != "provisioning":
                raise Refusal("Only a synth whose setting up did not finish can be removed this way.", reason="not-removable")

        async def perform():
            for _ in range(3):
                async with self._sf() as session:
                    original = await session.get(AgentInstanceRow, instance_id)
                    if original is None:
                        raise AgentDenied("Agent instance is unavailable")
                    home_id = original.home_id
                if home_id is None:
                    async with self._sf() as session, session.begin():
                        await self._reserve_writer(session)
                        row = (await session.execute(select(AgentInstanceRow).where(AgentInstanceRow.id == instance_id).with_for_update())).scalar_one_or_none()
                        removable(row)
                        if row.home_id is not None:
                            continue
                        await session.execute(delete(AgentInstanceGrantRow).where(AgentInstanceGrantRow.instance_id == instance_id))
                        await jobs.forget(session, [instance_id])
                        await session.delete(row)
                        return None
                async with self.files.registry.host_locked([home_id]) as (session, homes):
                    row = (await session.execute(select(AgentInstanceRow).where(AgentInstanceRow.id == instance_id).with_for_update())).scalar_one_or_none()
                    removable(row)
                    if row.home_id != home_id:
                        continue
                    home = homes.get(home_id)
                    if home is None or not isinstance(home, SpaceRow):
                        raise AgentConflict("The unfinished agent's Home is unavailable")
                    if row.generation >= 2**31 - 1:
                        raise AgentConflict("The generation is exhausted; the agent cannot be removed")
                    actor = PrincipalRef("human", on_behalf_of or row.creator_id)
                    SpaceRecovery._advance(session, home, actor, "delete", {"retained_backups": False, "retained_binding": True, "by": "host", "cause": "creation-abandoned"})
                    home.status = row.status = "deleted"
                    row.generation += 1
                    row.updated_at = datetime.now(UTC)
                    await jobs.forget(session, [row.id])
                    return home_id
            raise AgentConflict("The unfinished agent's Home changed; retry the removal")

        return await await_drained(perform())

    async def host_delete(self, instance_id: str, *, host_id: str, dry_run: bool = False, memory_left: Callable[[Sequence], None] | None = None) -> str | None:
        """*memory_left* is told which names a memory service may still keep something under, if there are any."""
        from deerflow.agent_instances.host_operations import host_delete
        from deerflow.agents.memory.reach import remove_names

        async def perform():
            home_id, names = await host_delete(self, instance_id, host_id=host_id, dry_run=dry_run)
            # The names are gone with the memory's row, and a command that is stopped now is not told again.
            if (left := await remove_names(names, announced=logging.WARNING)) and memory_left is not None:
                memory_left(left)
            return home_id

        return await await_drained(perform())

    async def _enroll(self, actor, request, definition, creation_id, begun=None):
        for attempt in range(3):
            try:
                async with self._sf() as session, session.begin():
                    await self._reserve_writer(session)
                    # Share pool serialization with Home binding and account
                    # release before counts or mutable identity snapshots, then
                    # hold both counts: the company's and the creator's.
                    await self.files._serialize_allocation(session)
                    if session.bind.dialect.name == "postgresql":
                        await session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": "agent-count:synth"})
                    await ownership.hold_people(session, (actor.subject_id,))
                    resolved = await self._human(actor, session=session)
                    row = (await session.execute(select(AgentInstanceRow).where(AgentInstanceRow.creator_id == actor.subject_id, AgentInstanceRow.creation_id == creation_id).with_for_update())).scalar_one_or_none()
                    if row is not None:
                        # The same name, choice, brief and job are the same request, which no
                        # count refuses; its settings stay those it was first sent with.
                        if row.creation_request != request:
                            raise AgentConflict("Creation identity belongs to another agent request")
                        if row.status not in {"provisioning", "active"}:
                            raise AgentConflict("Creation retry cannot reactivate an agent")
                        held = await agent_access.access(session, row.id, actor.subject_id)
                        if held is None or (row.status == "provisioning" and not agent_access.manages(held)):
                            raise AgentDenied("Creation retry requires access to the synth")
                        await self._stored_definition(session, row.definition_revision)
                        return self._view(row, held)
                    if begun is not None and begun.refused is not None:
                        raise begun.refused
                    await self._admit_creation_count(session, actor, resolved)
                    revision = await session.get(AgentDefinitionRevisionRow, definition.revision)
                    if revision is None:
                        session.add(AgentDefinitionRevisionRow(revision=definition.revision, owner_id=definition.owner_id, config=definition.config, soul=definition.soul))
                        await session.flush()
                    else:
                        stored = await self._stored_definition(session, definition.revision)
                        if stored != definition:
                            raise AgentConflict("The adopted definition does not match its captured document")
                    key, now = uuid4().hex, datetime.now(UTC)
                    row = AgentInstanceRow(
                        id=key,
                        principal_id="agent:" + key,
                        name=request["name"],
                        owner_id=actor.subject_id,
                        creator_id=actor.subject_id,
                        # The creator's choice, written here and never again.
                        sharing=request["sharing"],
                        owner_since=now,
                        owner_set_by=actor.subject_id,
                        owner_set_how="created",
                        owner_seen_at=now,
                        definition_revision=definition.revision,
                        status="provisioning",
                        generation=1,
                        creation_id=creation_id,
                        creation_request=request,
                        created_at=now,
                        updated_at=now,
                    )
                    session.add(row)
                    await session.flush()
                    if begun is not None and begun.row:
                        session.add(AgentInstanceJobRow(instance_id=key, **begun.row))
                        await session.flush()
                    return self._view(row, agent_access.OWNER)
            except IntegrityError:
                # Only concurrent enrollment/revision deduplication is retried;
                # a persistent constraint error still fails, preserving intent.
                if attempt == 2:
                    raise

    async def _bind_home(self, actor, instance):
        if instance.home_id is not None:
            return instance
        for attempt in range(len(self.files.catalog.volumes) + 1):
            try:

                async def admission(session):
                    await self._human(actor, session=session)
                    row = await session.get(AgentInstanceRow, instance.id, populate_existing=True)
                    if row is None or row.status not in {"provisioning", "active"} or row.creator_id != actor.subject_id or not agent_access.owned_by(row, actor.subject_id):
                        raise AgentDenied("Home binding requires the current owner")
                    if row.home_id is not None:
                        raise _BoundHome()

                # The host creates it: a Home belongs to the company and gives no
                # person a right, so it stays as it is whoever owns the synth.
                async with self.files.provisioning(
                    actor=None,
                    name=instance.name,
                    custody=Custody.company(),
                    mode=MutationMode.NATIVE,
                    kind="synth",
                    admission=admission,
                ) as (session, home):
                    row = (await session.execute(select(AgentInstanceRow).where(AgentInstanceRow.id == instance.id).with_for_update())).scalar_one()
                    if row.home_id is not None:
                        raise _BoundHome()
                    if row.status != "provisioning" or row.creator_id != actor.subject_id:
                        raise AgentConflict("Agent enrollment changed before home binding")
                    await self._human(actor, session=session)
                    row.home_id = home.id
                    row.updated_at = datetime.now(UTC)
                    await session.flush()
                return await self.get(actor=actor, instance_id=instance.id, owner=True)
            except _BoundHome:
                return await self.get(actor=actor, instance_id=instance.id, owner=True)
            except SpaceCapacityExhausted:
                # Definite allocation refusal is effect-free. A peer may have
                # consumed the final slot for this exact intent; re-read its
                # binding after the rolled-back resource transaction closes.
                current = await self.get(actor=actor, instance_id=instance.id, owner=True)
                if current.home_id is not None:
                    return current
                if self.allowance_of is None:
                    raise
                async with self._sf() as session, session.begin():
                    counts, _prepared = await self._company_counts(session)
                raise SynthNoneFree(**counts) from None
            except IntegrityError:
                if attempt == len(self.files.catalog.volumes):
                    raise

    async def _ensure_home_grant(self, actor, instance, subject, permissions):
        async def admission(session):
            await self._creation_admission(session, actor, instance)

        host = agent_access.area(instance, actor, admitted=agent_access.home_rights(agent_access.OWNER))
        for _ in range(4):
            home = await self.files.registry.get(actor=host, space_id=instance.home_id, permission=Permission.ADMIN)
            async with self._sf() as session:
                existing = await session.get(SpaceGrantRow, (home.id, subject.kind, subject.subject_id))
            if existing is not None and existing.permissions == int(permissions):
                return
            try:
                await self.files.registry.set_grant(actor=host, space_id=home.id, expected_generation=home.generation, subject=subject, permissions=permissions, acknowledge_existing_data=True, admission=admission)
                return
            except SpaceConflict:
                # Never retry unknown filesystem/containment outcomes. Only
                # a fresh metadata read can resolve a stale concurrent grant.
                current = await self.files.registry.get(actor=host, space_id=home.id, permission=Permission.ADMIN)
                if current.generation == home.generation:
                    raise
        raise AgentConflict("Concurrent home grants require retrying the same creation identity")

    async def _creation_admission(self, session, actor, instance):
        """Caller holds the storage parent; only pending enrollment may grant."""
        row = (await session.execute(select(AgentInstanceRow).where(AgentInstanceRow.id == instance.id).with_for_update())).scalar_one_or_none()
        if row is None or not agent_access.owned_by(row, actor.subject_id) or row.creator_id != actor.subject_id or row.home_id != instance.home_id:
            raise AgentDenied("Creation requires the current owner")
        view = self._view(row, agent_access.OWNER)
        await self._human(actor, session=session)
        if row.status == "active":
            raise _ReadyInstance(view)
        if row.status != "provisioning":
            raise AgentConflict("Agent lifecycle changed during creation")
        return row

    async def _finish(self, actor, instance):
        # Nobody holds a right on the Home, so the host locks it. The Home's row
        # precedes the instance's, and the one grant creation recorded is verified
        # in that transaction before publishing an executable identity. The creator's
        # key comes first: turning their account off either commits before the account
        # is read again here, or finds the synth finished and takes its owner.
        async with self.files.registry.host_locked([instance.home_id], _before_lock=lambda session: ownership.hold_people(session, [actor.subject_id])) as (session, homes):
            row = await self._creation_admission(session, actor, instance)
            home, principal = homes.get(instance.home_id), instance.principal
            if not isinstance(home, SpaceRow) or home.status != "active":
                raise AgentConflict("The Home of this creation is unavailable")
            await self.files.registry._actor(principal, session=session)
            grant = await session.get(SpaceGrantRow, (row.home_id, principal.kind, principal.subject_id))
            if grant is None or grant.permissions != int(HOME_WORKER_ACCESS):
                raise AgentConflict("Initial home access has not been confirmed")
            row.status = "active"
            row.generation += 1
            row.updated_at = datetime.now(UTC)
            await session.flush()
            return self._view(row, agent_access.OWNER)

    async def create(self, *, actor, creation_id, name, sharing, brief, settings=None, job=None, needs=None, copy_of=None):
        """Make a synth that this person owns, private or shared for good.

        The same creation id with the same name, choice and brief resumes or
        repeats the first request. The brief is stored exactly as it is sent.

        ``job`` names a job of the list and the digest it was read with, ``needs``
        is what the person's own words named. Either belongs to the request, and a
        setting that is sent counts before the job's. ``copy_of`` is a private synth
        of this person's; what is stored does not say so.
        """
        validate_name(name)
        SpaceFiles._operation_id(creation_id)
        if sharing not in {PRIVATE, SHARED}:
            raise ValueError("A synth is created private or shared")
        await self._human(actor)
        begun = await (jobs.beginning_of_copy(self, actor, copy_of) if copy_of is not None else jobs.beginning(job, needs))
        definition = first_revision(author=actor, creation_id=creation_id, brief=brief, settings={**(begun.settings if begun else {}), **(settings or {})})
        request = {"name": name, "sharing": sharing, "brief": brief}
        if begun is not None and begun.digest is not None:
            # Only then: a creation from before knows no such key and must stay recognised.
            request["job"] = begun.digest

        async def perform():
            instance = await self._enroll(actor, request, definition, creation_id, begun)
            if instance.status == "active":
                return instance
            instance = await self._bind_home(actor, instance)
            if instance.status == "active":
                return instance
            try:
                with self.directory.provisioning(instance.principal):
                    await self._ensure_home_grant(actor, instance, instance.principal, HOME_WORKER_ACCESS)
                    return await self._finish(actor, instance)
            except _ReadyInstance as ready:
                return ready.instance

        return await await_drained(perform())

    async def rename(self, *, actor, instance_id, expected_generation, name):
        validate_name(name)
        validate_generation(expected_generation)
        await self._human(actor)

        async def perform():
            async with self._sf() as session, session.begin():
                await self._reserve_writer(session)
                row, _view = await self.owned(session, actor, instance_id)
                await self.require_settled(session, row)
                if row.generation != expected_generation or row.generation >= 2**31 - 1 or row.status == "provisioning":
                    raise AgentConflict("Stale generation or incomplete agent provisioning")
                row.name = name
                row.generation += 1
                row.updated_at = datetime.now(UTC)
                await session.flush()
                return self._view(row, agent_access.OWNER)

        return await await_drained(perform())
