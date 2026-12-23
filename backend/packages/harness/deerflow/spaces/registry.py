"""Host-only resource access independent of optional route authorization.

Mutations lock the parent before reading grants. SQLite reserves its writer
before the first read; Postgres uses FOR UPDATE. All changes require the
caller's current lifecycle generation. Files and writer retirement are
deliberately separate capabilities, not inferred from these metadata rows.
Actor arguments must originate from authenticated host context/adapters;
directory existence does not authenticate an arbitrary caller-supplied ID.
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from deerflow.persistence.spaces.model import SpaceEventRow, SpaceGrantRow, SpaceRow
from deerflow.spaces.contract import Custody, FeatureBinding, HostActor, InvalidPrincipal, MutationMode, Permission, PrincipalRef, ResolvedPrincipal, Space, SpaceConflict, SpaceDenied, SpaceNotFound, validate_name, validate_permissions
from deerflow.spaces.principals import PrincipalResolver


def _stored_permissions(value: int, mode: MutationMode, *, allow_empty: bool = False) -> Permission:
    # IntFlag normalizes negative values into positive named flags. Check the
    # stored integer first so malformed rows cannot acquire valid authority.
    if type(value) is not int or not (0 if allow_empty else 1) <= value <= 31:
        raise ValueError("Invalid persisted space permissions")
    return validate_permissions(Permission(value), mode)


class SpaceRegistry:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession], resolver: PrincipalResolver) -> None:
        self._sf = session_factory
        self._resolver = resolver
        # Installed only by the host's file/attachment service. The abstract
        # registry can still be used before a filesystem adapter is available.
        self.operation_guard = None
        self.files = None

    async def _actor(self, actor: PrincipalRef, *, session=None) -> ResolvedPrincipal:
        if not isinstance(actor, PrincipalRef):
            raise InvalidPrincipal("Storage requires a host-validated principal")
        if isinstance(actor, HostActor):
            actor = actor.subject
        borrowed = getattr(self._resolver, "resolve_in_session", None)
        resolved = await borrowed(actor, session) if session is not None and callable(borrowed) else await self._resolver.resolve(actor)
        if not isinstance(resolved, ResolvedPrincipal) or resolved.reference != actor or type(resolved.can_provision_company) is not bool:
            raise InvalidPrincipal("Host identity resolution did not match the requested subject")
        return resolved

    @staticmethod
    def _view(row: SpaceRow, permissions: int, *, allow_empty: bool = False) -> Space:
        if row.custody_kind == "company" and (row.custodian_kind is not None or row.custodian_id is not None):
            raise ValueError("Invalid persisted company custody")
        custody = Custody(row.custody_kind, PrincipalRef(row.custodian_kind, row.custodian_id) if row.custody_kind == "personal" else None)
        feature_fields = (row.feature_namespace, row.feature_controller, row.feature_metadata_version)
        if any(value is None for value in feature_fields) and not all(value is None for value in feature_fields):
            raise ValueError("Incomplete persisted feature binding")
        feature = FeatureBinding(row.feature_namespace, row.feature_controller, row.feature_metadata_version) if row.feature_namespace is not None else None
        mode = MutationMode(row.mode)
        permissions = _stored_permissions(permissions, mode, allow_empty=allow_empty)
        if row.status == "archived":
            permissions &= ~(Permission.WRITE | Permission.OPERATE)
        return Space(row.id, row.backing_handle, row.name, custody, mode, row.generation, row.status, permissions, feature)

    @staticmethod
    async def _grant(session: AsyncSession, row: SpaceRow, actor: PrincipalRef) -> SpaceGrantRow | None:
        return await session.get(SpaceGrantRow, (row.id, actor.kind, actor.subject_id))

    @staticmethod
    async def _host_grant(session: AsyncSession, row: SpaceRow, actor: HostActor) -> SpaceGrantRow | None:
        """What the host's own rule gives on this Space; never stored."""
        permissions = await actor.rights(session) if actor.space_id == row.id else Permission(0)
        return SpaceGrantRow(space_id=row.id, principal_kind=actor.kind, subject_id=actor.subject_id, permissions=int(permissions)) if permissions else None

    async def _closed(self, session: AsyncSession, space_ids, actor: PrincipalRef) -> set[str]:
        """The Spaces no person reaches by a grant: a synth's Home is an unknown Space to them.

        The host acts on a Home for a person under a rule of its own, and only then.
        """
        lookup = getattr(self.files, "home_lookup", None)
        if lookup is None or actor.kind != "human" or isinstance(actor, HostActor):
            return set()
        return await lookup(session, list(space_ids))

    @asynccontextmanager
    async def admitted(self, *, actor: PrincipalRef, requests: dict[str, tuple[Permission, int | None]], operation_id: tuple[str, str] | None = None, confirmation_pending: set[str] | None = None, read_later=()):
        """Serialize current authority across resources in deterministic order.

        Keep this transaction open through owned I/O and drain cancellation
        before releasing it. Native writer containment is the adapter's guard,
        not a property of SQL locks or a lifecycle generation.
        """
        await self._actor(actor)
        if not requests:
            raise ValueError("Resource admission requires an explicit scope")
        for permission, generation in requests.values():
            if not isinstance(permission, Permission) or not permission or int(permission) & ~31:
                raise ValueError("Resource admission requires valid permissions")
            if generation is not None and (type(generation) is not int or generation < 1):
                raise ValueError("Expected generation must be a positive integer")
        async with self._sf() as session:
            async with session.begin():
                if session.bind.dialect.name == "sqlite":
                    await session.execute(text("BEGIN IMMEDIATE"))
                admitted = await self.admit_in_session(session, actor=actor, requests=requests, operation_id=operation_id, confirmation_pending=confirmation_pending, read_later=read_later)
                yield session, admitted

    async def admit_in_session(self, session, *, actor, requests, operation_id=None, confirmation_pending=None, read_later=()):
        """Borrow an active host transaction without starting or committing SQL.

        The owner supplies its writer transaction and drains its file effect
        before releasing it. This preserves the same resource/operation guards
        when a domain repository must publish file-before-row under its lock.

        ``read_later`` names Spaces the caller judges itself further on. Nothing
        is admitted for them here: they are only locked in their turn, because no
        Space may be locked once a conversation, an account or a synth is.
        """
        if not session.in_transaction() or not session.is_active or not requests:
            raise ValueError("Borrowed resource admission requires an active transaction and explicit scope")
        admitted = {}
        for space_id in sorted({*requests, *read_later}):
            if space_id not in requests:
                await session.execute(select(SpaceRow.id).where(SpaceRow.id == space_id).with_for_update(read=True))
                continue
            required, generation = requests[space_id]
            if not isinstance(required, Permission) or not required or int(required) & ~31:
                raise ValueError("Resource admission requires valid permissions")
            if generation is not None and (type(generation) is not int or generation < 1):
                raise ValueError("Expected generation must be a positive integer")
            row = (await session.execute(select(SpaceRow).where(SpaceRow.id == space_id).with_for_update().execution_options(populate_existing=True))).scalar_one_or_none()
            if row is None or row.status not in ("active", "archived") or await self._closed(session, (space_id,), actor):
                raise SpaceNotFound("Space is unavailable")
            if isinstance(actor, HostActor):
                grant = await self._host_grant(session, row, actor)
            else:
                grant = await session.get(SpaceGrantRow, (row.id, actor.kind, actor.subject_id), populate_existing=True)
            if grant is None:
                raise SpaceNotFound("Space is unavailable")
            view = self._view(row, grant.permissions)
            if view.permissions & required != required:
                raise SpaceDenied("Space operation is not granted")
            if generation is not None and row.generation != generation:
                raise SpaceConflict("Stale space generation")
            admitted[space_id] = (row, grant)
        await self._actor(actor, session=session)
        if self.operation_guard is not None:
            if confirmation_pending is None:
                await self.operation_guard(session, admitted, requests, operation_id)
            else:
                await self.operation_guard(session, admitted, requests, operation_id, confirmation_pending=confirmation_pending)
        return admitted

    @asynccontextmanager
    async def admitted_deleted(self, *, actor: PrincipalRef, space_id: str, operation_id: tuple[str, str] | None = None):
        """Admit explicit release with fresh stored ADMIN on one tombstone."""
        await self._actor(actor)
        async with self.host_locked([space_id]) as (session, rows):
            row = rows.get(space_id)
            closed = await self._closed(session, (space_id,), actor)
            grant = await self._grant(session, row, actor) if row is not None and not closed else None
            if row is None or row.status != "deleted" or grant is None:
                raise SpaceNotFound("Space is unavailable")
            if not _stored_permissions(grant.permissions, MutationMode(row.mode)) & Permission.ADMIN:
                raise SpaceDenied("Space operation is not granted")
            await self._actor(actor, session=session)
            if self.operation_guard is not None:
                await self.operation_guard(session, {space_id: (row, grant)}, {space_id: (Permission.ADMIN, None)}, operation_id)
            from deerflow.spaces.attachments import SpaceAttachments

            if await SpaceAttachments._current(session, [space_id], lock=True):
                raise SpaceConflict("The storage attachment must be fenced before this operation")
            yield session, row, grant

    @asynccontextmanager
    async def _mutation(self, *, actor: PrincipalRef, space_id: str, expected_generation: int, action: str, details: dict):
        async with self.admitted(actor=actor, requests={space_id: (Permission.ADMIN, expected_generation)}) as (session, admitted):
            row, grant = admitted[space_id]
            if row.generation >= 2**31 - 1:
                raise SpaceConflict("Space generation is exhausted; preserve the resource for provider recovery")
            yield session, row, grant
            row.generation += 1
            row.updated_at = datetime.now(UTC)
            session.add(SpaceEventRow(space_id=row.id, generation=row.generation, action=action, actor_kind=actor.kind, actor_id=actor.subject_id, details=details))

    @asynccontextmanager
    async def creating(self, *, actor: PrincipalRef, name: str, custody: Custody, mode: MutationMode, feature: FeatureBinding | None = None, _allocation=None):
        async with self._creating(actor=actor, name=name, custody=custody, mode=mode, feature=feature, _allocation=_allocation) as value:
            yield value

    @asynccontextmanager
    async def _host_creating(self, *, name: str, custody: Custody, mode: MutationMode, feature: FeatureBinding | None = None, _allocation=None):
        async with self._creating(actor=None, name=name, custody=custody, mode=mode, feature=feature, _host=True, _allocation=_allocation) as value:
            yield value

    @asynccontextmanager
    async def _creating(self, *, actor: PrincipalRef, name: str, custody: Custody, mode: MutationMode, feature: FeatureBinding | None = None, _host=False, _allocation=None):
        resolved = None if _host else await self._actor(actor)
        name = validate_name(name)
        if not isinstance(custody, Custody) or not isinstance(mode, MutationMode) or (feature is not None and not isinstance(feature, FeatureBinding)):
            raise ValueError("Invalid space resource definition")
        if custody.kind == "personal" and custody.principal != actor:
            raise SpaceDenied("Personal custody cannot claim another principal")
        if custody.kind == "company" and not _host and not resolved.can_provision_company:
            raise SpaceDenied("Company provisioning requires host authority")
        if mode == MutationMode.MEDIATED and feature is None:
            raise ValueError("Mediated resources require a bound controller")
        permissions = Permission(0) if _host else Permission.READ | Permission.EXPORT | Permission.ADMIN | (Permission.WRITE if mode == MutationMode.NATIVE else Permission.OPERATE)
        row = SpaceRow(
            id=uuid.uuid4().hex,
            backing_handle=uuid.uuid4().hex,
            name=name,
            custody_kind=custody.kind,
            custodian_kind=custody.principal.kind if custody.principal else None,
            custodian_id=custody.principal.subject_id if custody.principal else None,
            mode=mode.value,
            status="active",
            generation=1,
            feature_namespace=feature.namespace if feature else None,
            feature_controller=feature.controller if feature else None,
            feature_metadata_version=feature.metadata_version if feature else None,
        )
        async with self._sf() as session:
            async with session.begin():
                if session.bind.dialect.name == "sqlite":
                    await session.execute(text("BEGIN IMMEDIATE"))
                if _allocation is not None:
                    await _allocation(session)
                if not _host:
                    current = await self._actor(actor, session=session)
                    if custody.kind == "company" and not current.can_provision_company:
                        raise SpaceDenied("Company provisioning requires current host authority")
                session.add(row)
                await session.flush()
                if not _host:
                    session.add(SpaceGrantRow(space_id=row.id, principal_kind=actor.kind, subject_id=actor.subject_id, permissions=int(permissions)))
                    session.add(SpaceEventRow(space_id=row.id, generation=1, action="create", actor_kind=actor.kind, actor_id=actor.subject_id, details={"mode": mode.value, "custody": custody.kind}))
                yield session, row, permissions

    @asynccontextmanager
    async def host_locked(self, space_ids, *, _before_lock=None):
        """Trusted host transaction; no principal, grant or operation admission."""
        if isinstance(space_ids, str):
            raise ValueError("Resource admission requires an explicit scope")
        identifiers = sorted(set(space_ids))
        if not identifiers:
            raise ValueError("Resource admission requires an explicit scope")
        async with self._sf() as session:
            async with session.begin():
                if session.bind.dialect.name == "sqlite":
                    await session.execute(text("BEGIN IMMEDIATE"))
                if _before_lock is not None:
                    # Trusted prerequisite locks, using only this transaction.
                    await _before_lock(session)
                rows = {}
                for identifier in identifiers:
                    row = (await session.execute(select(SpaceRow).where(SpaceRow.id == identifier).with_for_update())).scalar_one_or_none()
                    if row is not None:
                        rows[identifier] = row
                yield session, rows

    async def host_create(self, *, name, custody, mode, feature, kind, admission=None):
        """Allocate by host authority without an ambient human grant or event."""
        if self.files is None:
            raise SpaceConflict("Host storage allocation is unavailable")
        return await self.files.assign(kind=kind, actor=None, name=name, custody=custody, mode=mode, feature=feature, admission=admission)

    async def host_grant(self, space_id, subject, permissions, *, host_id=None, admission=None):
        """Grant under the host row lock; return whether the committed grant changed."""
        from deerflow.spaces.attachments import SpaceAttachments

        if not isinstance(subject, PrincipalRef) or subject.kind != "human":
            raise InvalidPrincipal("Host grants require a resolving human subject")
        if not isinstance(permissions, Permission) or not permissions:
            raise ValueError("Host grants require nonzero typed permissions")
        await self._actor(subject)
        async with self.host_locked([space_id]) as (session, rows):
            row = rows.get(space_id)
            if row is None:
                raise SpaceNotFound("Space is unavailable")
            await self._actor(subject, session=session)
            permissions = validate_permissions(permissions, MutationMode(row.mode))
            if await SpaceAttachments._current(session, [space_id], lock=True):
                raise SpaceConflict("The storage attachment must be fenced before this operation")
            if admission is not None:
                await admission(session)
            existing = await self._grant(session, row, subject)
            if existing is not None:
                _stored_permissions(existing.permissions, MutationMode(row.mode))
                if existing.permissions == int(permissions):
                    return False
            if row.generation >= 2**31 - 1:
                raise SpaceConflict("Space generation is exhausted; preserve the resource for provider recovery")
            if existing is None:
                session.add(SpaceGrantRow(space_id=space_id, principal_kind="human", subject_id=subject.subject_id, permissions=int(permissions)))
            else:
                existing.permissions = int(permissions)
            row.generation += 1
            row.updated_at = datetime.now(UTC)
            details = {"subject_kind": "human", "subject_id": subject.subject_id, "permissions": int(permissions), "by": "host"}
            if host_id is not None:
                details["operator_host_id"] = host_id
            session.add(SpaceEventRow(space_id=space_id, generation=row.generation, action="grant", actor_kind="human", actor_id=subject.subject_id, details=details))
        return True

    async def create(self, *, actor: PrincipalRef, name: str, custody: Custody, mode: MutationMode, feature: FeatureBinding | None = None) -> Space:
        async with self.creating(actor=actor, name=name, custody=custody, mode=mode, feature=feature) as (_, row, permissions):
            pass
        return self._view(row, int(permissions))

    async def get(self, *, actor: PrincipalRef, space_id: str, permission: Permission = Permission.READ, expected_generation: int | None = None) -> Space:
        await self._actor(actor)
        if not isinstance(permission, Permission) or not permission or int(permission) & ~31:
            raise ValueError("A valid nonempty permission is required")
        if expected_generation is not None and (type(expected_generation) is not int or expected_generation < 1):
            raise ValueError("Expected generation must be a positive integer")
        async with self._sf() as session:
            if await self._closed(session, (space_id,), actor):
                raise SpaceNotFound("Space is unavailable")
            if isinstance(actor, HostActor):
                row = await session.scalar(select(SpaceRow).where(SpaceRow.id == space_id, SpaceRow.status.in_(("active", "archived"))))
                grant = await self._host_grant(session, row, actor) if row is not None else None
                result = (row, grant.permissions) if grant is not None else None
            else:
                result = (
                    await session.execute(
                        select(SpaceRow, SpaceGrantRow.permissions)
                        .join(SpaceGrantRow, SpaceGrantRow.space_id == SpaceRow.id)
                        .where(SpaceRow.id == space_id, SpaceRow.status.in_(("active", "archived")), SpaceGrantRow.principal_kind == actor.kind, SpaceGrantRow.subject_id == actor.subject_id)
                    )
                ).one_or_none()
            if result is None:
                raise SpaceNotFound("Space is unavailable")
            row, permissions = result
            if permissions & permission != permission or (row.status == "archived" and permission & (Permission.WRITE | Permission.OPERATE)):
                raise SpaceDenied("Space operation is not granted")
            if expected_generation is not None and row.generation != expected_generation:
                raise SpaceConflict("Stale space generation")
            return self._view(row, permissions)

    async def list(self, *, actor: PrincipalRef, limit: int = 100, offset: int = 0) -> list[Space]:
        await self._actor(actor)
        if type(limit) is not int or not 1 <= limit <= 500 or type(offset) is not int or offset < 0:
            raise ValueError("Invalid space pagination")
        async with self._sf() as session:
            rows = await session.execute(
                select(SpaceRow, SpaceGrantRow.permissions)
                .join(SpaceGrantRow, SpaceGrantRow.space_id == SpaceRow.id)
                .where(SpaceGrantRow.principal_kind == actor.kind, SpaceGrantRow.subject_id == actor.subject_id, SpaceGrantRow.permissions.op("&")(int(Permission.READ)) != 0, SpaceRow.status.in_(("active", "archived")))
                .order_by(SpaceRow.created_at, SpaceRow.id)
                .limit(limit)
                .offset(offset)
            )
            found = rows.all()
            closed = await self._closed(session, [row.id for row, _ in found], actor)
            return [self._view(row, permissions) for row, permissions in found if row.id not in closed]

    async def rename(self, *, actor: PrincipalRef, space_id: str, name: str, expected_generation: int) -> Space:
        name = validate_name(name)
        async with self._mutation(actor=actor, space_id=space_id, expected_generation=expected_generation, action="rename", details={"name": name}) as (_, row, grant):
            row.name = name
        return self._view(row, grant.permissions)

    async def set_grant(self, *, actor: PrincipalRef, space_id: str, subject: PrincipalRef, permissions: Permission, expected_generation: int, acknowledge_existing_data: bool = False, admission=None) -> Space:
        if not isinstance(subject, PrincipalRef):
            raise InvalidPrincipal("Membership requires a typed principal")
        if not isinstance(permissions, Permission):
            raise ValueError("Invalid space permissions")
        # Retired members must remain removable. Only positive authority grants
        # require a currently resolvable recipient; revocation creates no rights.
        if permissions:
            await self._actor(subject)
        details = {"subject_kind": subject.kind, "subject_id": subject.subject_id, "permissions": int(permissions)}
        async with self._mutation(actor=actor, space_id=space_id, expected_generation=expected_generation, action="grant" if permissions else "revoke", details=details) as (session, row, actor_grant):
            if permissions:
                await self._actor(subject, session=session)
            # A host domain condition may fence stale workflows under this
            # resource lock. It never replaces mandatory authority and is not
            # exposed through the public storage/HTTP contract.
            if admission is not None:
                await admission(session)
            permissions = validate_permissions(permissions, MutationMode(row.mode))
            existing = await self._grant(session, row, subject)
            previous = _stored_permissions(existing.permissions, MutationMode(row.mode)) if existing else Permission(0)
            if permissions & (Permission.READ | Permission.EXPORT) & ~previous and acknowledge_existing_data is not True:
                raise SpaceDenied("Granting access to existing data requires explicit acknowledgement")
            if previous & Permission.ADMIN and not permissions & Permission.ADMIN:
                grants = (await session.execute(select(SpaceGrantRow).where(SpaceGrantRow.space_id == row.id, SpaceGrantRow.permissions.op("&")(int(Permission.ADMIN)) != 0))).scalars().all()
                active_other_admin = False
                for admin in grants:
                    _stored_permissions(admin.permissions, MutationMode(row.mode))
                    reference = PrincipalRef(admin.principal_kind, admin.subject_id)
                    if reference == subject:
                        continue
                    try:
                        await self._actor(reference, session=session)
                    except InvalidPrincipal:
                        continue
                    active_other_admin = True
                if not active_other_admin:
                    raise SpaceConflict("A space must retain an administrator")
            if not permissions:
                if existing is not None:
                    await session.delete(existing)
            elif existing is not None:
                existing.permissions = int(permissions)
            else:
                session.add(SpaceGrantRow(space_id=row.id, principal_kind=subject.kind, subject_id=subject.subject_id, permissions=int(permissions)))
        return self._view(row, int(permissions) if subject == actor else actor_grant.permissions, allow_empty=subject == actor and not permissions)
