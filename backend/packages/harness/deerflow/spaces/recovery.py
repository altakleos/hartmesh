"""Explicit quiesced resource lifecycle; current grants are never restored."""

import re
from contextlib import AsyncExitStack
from dataclasses import asdict, dataclass
from datetime import UTC, datetime

from sqlalchemy import select

from deerflow.persistence.spaces.files import SpaceFileOperationRow
from deerflow.persistence.spaces.lifecycle import SpaceBackupRow
from deerflow.persistence.spaces.model import SpaceEventRow
from deerflow.spaces import snapshots
from deerflow.spaces.contract import MutationMode, Permission, SpaceConflict, SpaceDenied, SpaceNotFound, validate_generation
from deerflow.spaces.file_import import visible_source
from deerflow.spaces.filesystem import FileConflict
from deerflow.spaces.service import SpaceOperationPending, _reservation
from deerflow.spaces.trees import stage_name
from deerflow.utils.file_io import await_drained, run_file_io


@dataclass(frozen=True)
class Backup:
    id: str
    space_id: str
    generation: int
    size_bytes: int
    sha256: str
    consistency: str = "quiesced-filesystem"


class SpaceRecovery:
    def __init__(self, files, *, attachments=None):
        self.files, self.registry = files, files.registry
        self.attachments = attachments or getattr(files, "attachments", None)

    async def host_release(self, space_id, *, admission=None, publication=None, lock_admission=None, retain_unverified=False, before_publication=None):
        """Trusted deletion cleanup; domain containment stays with its caller."""
        from deerflow.spaces.host_release import host_release

        return await host_release(self, space_id, admission=admission, publication=publication, lock_admission=lock_admission, retain_unverified=retain_unverified, before_publication=before_publication)

    async def release(self, *, actor, space_id, expected_generation, operation_id):
        """Explicit current ADMIN cleanup of a deleted native Space."""
        from deerflow.spaces.caller_release import release

        validate_generation(expected_generation)
        self.files._operation_id(operation_id)
        return await release(self, actor=actor, space_id=space_id, expected_generation=expected_generation, operation_id=operation_id)

    async def _quiesce(self, actor, space_id, generation, operation_id=None, attachment_ids=None):
        # Lifecycle actions explicitly close RO handles as well as writers.
        # Ordinary ADMIN admission no longer proves writer exclusion.
        if self.attachments is not None and attachment_ids != []:
            await self.attachments.retire(reason="storage-recovery", actor=actor, space_id=space_id, expected_generation=generation, operation_id=operation_id, attachment_ids=attachment_ids)

    @staticmethod
    async def _require_fenced(session, space_id):
        from deerflow.spaces.attachments import SpaceAttachments

        if await SpaceAttachments._current(session, [space_id], lock=True):
            raise SpaceConflict("The storage attachment must be fenced before this operation")

    @staticmethod
    def _advance(session, row, actor, action, details):
        if row.generation >= 2**31 - 1:
            raise SpaceConflict("Resource generation is exhausted")
        row.generation += 1
        row.updated_at = datetime.now(UTC)
        session.add(SpaceEventRow(space_id=row.id, generation=row.generation, action=action, actor_kind=actor.kind, actor_id=actor.subject_id, details=details))

    async def _run(self, *, actor, space_id, expected_generation, operation_id, request, execute):
        validate_generation(expected_generation)
        self.files._operation_id(operation_id)
        requests = {space_id: (Permission.ADMIN, expected_generation)}

        async def perform():
            view = await self.registry.get(actor=actor, space_id=space_id, permission=Permission.ADMIN, expected_generation=expected_generation)
            if view.mode != MutationMode.NATIVE:
                raise SpaceDenied("A mediated resource requires its bound recovery controller")
            # A retry/conflicting ID must not stop an environment created
            # after the original outcome. Check it before external effects.
            async with self.registry._sf() as session:
                existing = await session.get(SpaceFileOperationRow, (space_id, operation_id))
                if existing is not None:
                    self.files._same_operation(existing, actor, expected_generation, request)
                    if request["action"] == "backup" and existing.phase == "complete":
                        return Backup(**existing.result["value"])
                    raise SpaceOperationPending("Lifecycle operation already has a durable outcome; inspect it before continuing")
            token = _reservation.set(space_id)
            try:
                async with self.registry.admitted(actor=actor, requests=requests, operation_id=(space_id, operation_id)) as (session, rows):
                    row, _ = rows[space_id]
                    if row.mode != MutationMode.NATIVE:
                        raise SpaceDenied("A mediated resource requires its bound recovery controller")
                    if row.generation >= 2**31 - 1:
                        raise SpaceConflict("Resource generation is exhausted")
                    existing = await session.get(SpaceFileOperationRow, (space_id, operation_id))
                    if existing is not None:
                        self.files._same_operation(existing, actor, expected_generation, request)
                        if request["action"] == "backup" and existing.phase == "complete":
                            return Backup(**existing.result["value"])
                        raise SpaceOperationPending("Lifecycle operation already has a durable outcome; inspect it before continuing")
                    await self.files._volume(session, row)
                    from deerflow.spaces.attachments import SpaceAttachments

                    attachment_ids = sorted({a.id for a, _ in await SpaceAttachments._current(session, [space_id], lock=True)})
                    session.add(
                        SpaceFileOperationRow(
                            space_id=space_id, operation_id=operation_id, actor_kind=actor.kind, actor_id=actor.subject_id, generation=expected_generation, phase="pending", request=request, result={"attachment_ids": attachment_ids}
                        )
                    )
            finally:
                _reservation.reset(token)
            try:
                await self._quiesce(actor, space_id, expected_generation, operation_id, attachment_ids)
                async with self.registry.admitted(actor=actor, requests=requests, operation_id=(space_id, operation_id)) as (session, rows):
                    row, grant = rows[space_id]
                    volume = await self.files._volume(session, row)
                    operation = await session.get(SpaceFileOperationRow, (space_id, operation_id))
                    self.files._same_operation(operation, actor, expected_generation, request)
                    await self._require_fenced(session, space_id)
                    result = await execute(session, row, grant, volume)
                    operation.phase = "complete"
                    operation.result = {**(operation.result or {}), "value": asdict(result)}
                    if request["action"] == "restore":
                        operation.result["cleanup"] = "pending"
            except FileConflict:
                # Snapshot rejection precedes public namespace mutation.
                async with self.registry.admitted(actor=actor, requests=requests, operation_id=(space_id, operation_id)) as (session, _):
                    operation = await session.get(SpaceFileOperationRow, (space_id, operation_id))
                    operation.phase = "failed"
                raise
            except Exception as exc:
                raise SpaceOperationPending("Lifecycle outcome remains pending; preserve private recovery state") from exc
            if request["action"] == "restore":
                await self._cleanup_restore(actor, space_id, operation_id)
            return result

        return await await_drained(perform())

    async def backup(self, *, actor, space_id, expected_generation, operation_id):
        backup_id = operation_id

        async def execute(session, row, _grant, volume):
            checksum, size = await run_file_io(snapshots.backup, volume, backup_id)
            record = SpaceBackupRow(space_id=space_id, id=backup_id, generation=row.generation, size_bytes=size, sha256=checksum, consistency="quiesced-filesystem", actor_kind=actor.kind, actor_id=actor.subject_id)
            session.add(record)
            return Backup(backup_id, space_id, row.generation, size, checksum)

        return await self._run(actor=actor, space_id=space_id, expected_generation=expected_generation, operation_id=operation_id, request={"action": "backup", "backup_id": backup_id}, execute=execute)

    async def _synth_home(self, session, space_id) -> bool:
        lookup = getattr(self.files, "home_lookup", None)
        return lookup is not None and space_id in await lookup(session, [space_id])

    async def restore(self, *, actor, space_id, expected_generation, operation_id, backup_id):
        if not isinstance(backup_id, str) or not re.fullmatch(r"[0-9a-f]{32}", backup_id):
            raise ValueError("A durable resource backup identity is required")
        # A synth's files were moved into a new layout, whose record a restore
        # would leave in place over the old folders. Nobody restores one, the host included.
        async with self.registry._sf() as session:
            if await self._synth_home(session, space_id):
                raise SpaceDenied("A synth's files are never restored")

        async def execute(session, row, grant, volume):
            backup = await session.get(SpaceBackupRow, (space_id, backup_id))
            if backup is None or backup.consistency != "quiesced-filesystem":
                raise FileConflict("Qualified resource backup is unavailable")
            await run_file_io(snapshots.restore, volume, backup_id, backup.sha256, backup.size_bytes, operation_id)
            self._advance(session, row, actor, "restore", {"backup_id": backup_id})
            return self.registry._view(row, grant.permissions)

        return await self._run(actor=actor, space_id=space_id, expected_generation=expected_generation, operation_id=operation_id, request={"action": "restore", "backup_id": backup_id}, execute=execute)

    async def archive(self, *, actor, space_id, expected_generation, operation_id):
        async def execute(session, row, grant, _volume):
            if row.status != "active":
                raise FileConflict("Resource is already archived")
            row.status = "archived"
            self._advance(session, row, actor, "archive", {})
            return self.registry._view(row, grant.permissions)

        return await self._run(actor=actor, space_id=space_id, expected_generation=expected_generation, operation_id=operation_id, request={"action": "archive"}, execute=execute)

    async def _cleanup_restore(self, actor, space_id, operation_id):
        try:
            async with self.registry.admitted(actor=actor, requests={space_id: (Permission.ADMIN, None)}) as (session, rows):
                operation = await session.get(SpaceFileOperationRow, (space_id, operation_id))
                if operation.phase != "complete" or operation.result.get("cleanup") != "pending":
                    return
                await self._require_fenced(session, space_id)
                volume = await self.files._volume(session, rows[space_id][0])
                await run_file_io(snapshots.cleanup_restore, volume, operation_id)
                operation.result = {**operation.result, "cleanup": "complete"}
        except Exception:
            # Main restore committed. Failed reclamation retains an explicit
            # cleanup fact and consumes capacity; never replay public restore.
            return

    async def delete(self, *, actor, space_id, expected_generation, operation_id):
        async def execute(session, row, grant, volume):
            await run_file_io(snapshots.delete_visible, volume)
            row.status = "deleted"
            self._advance(session, row, actor, "delete", {"retained_backups": True, "retained_binding": True})
            return self.registry._view(row, grant.permissions)

        return await self._run(actor=actor, space_id=space_id, expected_generation=expected_generation, operation_id=operation_id, request={"action": "delete"}, execute=execute)

    async def status(self, *, actor, space_id):
        # Reading durable recovery facts must work while file access is pending.
        space = await self.registry.get(actor=actor, space_id=space_id, permission=Permission.ADMIN)
        async with self.registry._sf() as session:
            operations = (
                (await session.execute(select(SpaceFileOperationRow).where(SpaceFileOperationRow.space_id == space_id).order_by((SpaceFileOperationRow.phase == "pending").desc(), SpaceFileOperationRow.created_at.desc()).limit(200)))
                .scalars()
                .all()
            )
            backups = (await session.execute(select(SpaceBackupRow).where(SpaceBackupRow.space_id == space_id).order_by(SpaceBackupRow.created_at.desc()).limit(200))).scalars().all()
            from deerflow.spaces.attachments import SpaceAttachments

            attachments = {a.id: a for a, _ in await SpaceAttachments._current(session, [space_id])}
            listing = {
                "operations": [self._operation_view(op) for op in operations],
                "backups": [asdict(Backup(b.id, b.space_id, b.generation, b.size_bytes, b.sha256, b.consistency)) for b in backups],
                "attachments": [{"id": a.id, "incarnation": a.incarnation, "phase": a.phase, "actor_kind": a.actor_kind, "actor_id": a.actor_id} for a in attachments.values()],
                "can_fence": self.attachments is not None,
            }
        await self.registry.get(actor=actor, space_id=space_id, permission=Permission.ADMIN, expected_generation=space.generation)
        return listing

    @staticmethod
    def _operation_view(op):
        # SQLite returns stored UTC datetimes without their timezone.
        created = op.created_at if op.created_at.tzinfo else op.created_at.replace(tzinfo=UTC)
        result = None if op.phase == "pending" and stage_name(op.request, op.operation_id) is not None else op.result
        request = op.request
        if isinstance(request, dict) and request.get("action") == "put" and ("source" in request or "import_binding" in request):
            request = {key: value for key, value in request.items() if key not in {"source", "import_binding"}}
            if (source := visible_source(op.request.get("source"))) is not None:
                request["source"] = source
        return {"operation_id": op.operation_id, "generation": op.generation, "phase": op.phase, "request": request, "result": result, "created_at": created.isoformat()}

    async def operation(self, *, actor, space_id, expected_generation, operation_id):
        self.files._operation_id(operation_id)
        validate_generation(expected_generation)
        await self.registry.get(actor=actor, space_id=space_id, permission=Permission.ADMIN, expected_generation=expected_generation)
        async with self.registry._sf() as session:
            row = await session.get(SpaceFileOperationRow, (space_id, operation_id))
            if row is None or row.generation != expected_generation:
                raise SpaceNotFound("Recovery operation is unavailable")
            result = self._operation_view(row)
        await self.registry.get(actor=actor, space_id=space_id, permission=Permission.ADMIN, expected_generation=expected_generation)
        return result

    async def accept_current_state(self, *, actor, space_id, expected_generation, operation_id, acknowledge_uncertain_outcome, file_change_only=False):
        """Owner accepts observed bytes, without asserting or replaying an intent.

        Recovery of partial restore/delete advances the lifecycle generation.
        Private displaced trees are retained for deliberate operator inspection.
        """
        if acknowledge_uncertain_outcome is not True:
            raise ValueError("Explicit acknowledgement of uncertain file state is required")
        self.files._operation_id(operation_id)
        validate_generation(expected_generation)
        requests = {space_id: (Permission.ADMIN, expected_generation)}

        original = None

        async def pending(session):
            nonlocal original
            operation = await session.get(SpaceFileOperationRow, (space_id, operation_id), with_for_update=True)
            if operation is None or operation.phase != "pending":
                raise SpaceConflict("No matching pending operation exists")
            if file_change_only and (operation.generation != expected_generation or not isinstance(operation.request, dict) or operation.request.get("action") not in ("put", "write", "mkdir", "rename", "remove", "copy")):
                raise SpaceConflict("This file change cannot be accepted for the current generation")
            if file_change_only:
                identity = (operation.actor_kind, operation.actor_id, operation.request, operation.created_at)
                if original is not None and original != identity:
                    raise SpaceConflict("The pending file change has changed")
                original = identity
            return operation

        async def accept(locks):
            from deerflow.spaces.workflows import _owner, acquire, close

            token = _reservation.set(space_id)
            try:
                async with self.registry.admitted(actor=actor, requests=requests, operation_id=(space_id, operation_id)) as (session, rows):
                    operation = await pending(session)
                    if rows[space_id][0].mode != MutationMode.NATIVE:
                        raise SpaceDenied("Required mediated recovery controller is unavailable")
                    from deerflow.spaces.attachments import SpaceAttachments

                    attachment_ids = sorted({a.id for a, _ in await SpaceAttachments._current(session, [space_id], lock=True)})
                    if file_change_only:
                        volume = await self.files._volume(session, rows[space_id][0])
                        descriptors = await run_file_io(acquire, {space_id: volume})
                        locks.push_async_callback(run_file_io, close, descriptors)
                        locks.callback(_owner.reset, _owner.set((self.files, frozenset((space_id,)))))
            finally:
                _reservation.reset(token)
            if file_change_only and self.attachments is not None and attachment_ids:

                async def current(session, _attachments):
                    await pending(session)

                await self.attachments.retire(reason="storage-recovery", actor=actor, space_id=space_id, expected_generation=expected_generation, operation_id=operation_id, attachment_ids=attachment_ids, admission=current)
            else:
                await self._quiesce(actor, space_id, expected_generation, operation_id, attachment_ids)
            async with self.registry.admitted(actor=actor, requests=requests, operation_id=(space_id, operation_id)) as (session, rows):
                row, _grant = rows[space_id]
                if row.mode != MutationMode.NATIVE:
                    raise SpaceDenied("Required mediated recovery controller is unavailable")
                operation = await pending(session)
                await self._require_fenced(session, space_id)
                await self.files._volume(session, row)
                if operation.request.get("action") in ("restore", "delete", "archive"):
                    self._advance(session, row, actor, "recovery", {"operation_id": operation_id, "resolution": "owner-accepted-current-state"})
                operation.phase = "failed"
                operation.result = {"resolution": "owner-accepted-current-state", "actor_kind": actor.kind, "actor_id": actor.subject_id}

        async def perform():
            async with AsyncExitStack() as locks:
                await accept(locks)

        await await_drained(perform())
