"""One direct, attributed host write through the durable Space file boundary."""

import hashlib
import re
from dataclasses import asdict, dataclass
from typing import BinaryIO, Literal

from sqlalchemy import select

from deerflow.access import synths as agent_access
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.spaces.files import SpaceFileOperationRow
from deerflow.persistence.spaces.model import SpaceGrantRow, SpaceRow
from deerflow.spaces.backings import BackingUnavailable
from deerflow.spaces.contract import Permission, SpaceConflict
from deerflow.spaces.file_import import NumberedUpload, same_numbered_request
from deerflow.spaces.filesystem import FileConflict, SpaceFull, UnsafeSpacePath, _path
from deerflow.spaces.provision import HOST_WRITE_MARGIN_BYTES, HOST_WRITE_MIN_INODES
from deerflow.spaces.service import MAX_TRANSFER_BYTES, SpaceOperationPending
from deerflow.utils.file_io import await_drained, run_file_io

from . import upgrade_move
from .areas import BEFORE_UPGRADE, CONVERSATION, HOME_ROOT, LIBRARY, files_full, paused, place, root_of
from .contract import InstanceIdentity, Refusal, ResidentFilesBusy
from .library import MAX_PATH, UPLOAD, LibraryFile

AGENT_FILE_REFUSALS = {
    "file-too-large": (413, "The file is larger than 64 MiB, the most one file can be."),
    "files-full": (507, "{name}'s files are full. Delete files or ask for more room."),
    "file-write-failed": (503, "The file could not be saved. Try again."),
    "invalid-name": (400, "That name cannot be used."),
    "reserved-path": (409, "That folder is kept for {name}'s own work."),
    "name-collision": (409, "Something with that name already exists here."),
    "file-changed": (409, "This file changed after it was opened. Reload it before saving."),
    "directory-not-empty": (409, "Empty this folder before deleting it."),
    "synth-paused": (409, "{name} is paused, so nobody can change its files."),
    "not-found": (404, "That file or folder is no longer there."),
}


class AgentFileRefusal(Refusal):
    def __init__(self, reason: str, *, name: str = "", **extra):
        status, template = AGENT_FILE_REFUSALS[reason]
        if reason == "file-write-failed" and extra.get("file_outcome") == "unconfirmed":
            template = "The service could not confirm whether this file change was made."
        super().__init__(template.format(name=name), status=status, reason=reason, **extra)


@dataclass(frozen=True)
class AgentFileResult:
    path: str
    size: int | None
    sha256: str | None
    deduplicated: bool


class AgentFiles:
    def __init__(self, agents):
        self.agents = agents

    @staticmethod
    def _hash(content, size):
        content.seek(0)
        digest, count = hashlib.sha256(), 0
        while True:
            block = content.read(min(1 << 20, size - count + 1))
            if not isinstance(block, bytes):
                raise ValueError("File content must be a seekable binary stream")
            if not block:
                break
            count += len(block)
            if count > size:
                raise ValueError("File size does not match its content")
            digest.update(block)
        content.seek(0)
        if count != size:
            raise ValueError("File size does not match its content")
        return digest.hexdigest()

    @staticmethod
    def _payload(content, size, digest):
        payload = content.read(MAX_TRANSFER_BYTES + 1)
        if not isinstance(payload, bytes) or len(payload) != size or hashlib.sha256(payload).hexdigest() != digest:
            raise ValueError("File content changed before writing")
        return payload

    @staticmethod
    def _result(action, request, value):
        if action == "put":
            return AgentFileResult(**value)
        return AgentFileResult(request["destination"] if action == "rename" else request["path"], request["size"], value if action == "write" else None, False)

    @staticmethod
    def _place(instance, path, destination=None, *, source_path=None, removes=False):
        """The one place a change stays in. No other name of a Home is a person's to change."""
        found = []
        for value in (path, destination) if destination is not None else (path,):
            try:
                _path(value)
                if any(len(component.encode("utf-8")) > 255 for component in value.split("/")):
                    raise AgentFileRefusal("invalid-name")
            except (UnsafeSpacePath, UnicodeError):
                raise AgentFileRefusal("invalid-name") from None
            found.append(place(value))
        first = found[0]
        if any(where is None or not where.relative or where.root != first.root for where in found) or (first.kind == BEFORE_UPGRADE and not removes):
            raise AgentFileRefusal("reserved-path", name=instance.name)
        if first.kind == LIBRARY and any(len(where.relative) > MAX_PATH for where in found):
            raise AgentFileRefusal("invalid-name")
        if source_path is not None and (first.kind != LIBRARY or getattr(place(source_path), "kind", None) != BEFORE_UPGRADE):
            raise AgentFileRefusal("reserved-path", name=instance.name)
        return first

    async def recorded(self, instance, operation_id) -> bool:
        """Whether a change was recorded under this operation, whatever became of it."""
        async with self.agents._sf() as session:
            return await session.get(SpaceFileOperationRow, (instance.home_id, operation_id)) is not None

    @staticmethod
    def _folders(where):
        """The folders a file's first arrival makes: a conversation's whole folder, and otherwise its place."""
        if where.kind == CONVERSATION:
            return (where.root + "/uploads", where.root + "/outputs")
        return (where.root,)

    async def status(self, *, instance, requester, generation, operation_id, upload_name=None, conversation=None):
        """Read this writer's durable outcome without admitting a file operation."""
        root = root_of(CONVERSATION, conversation.thread_id) if conversation is not None else root_of(LIBRARY)
        uploads = root + "/uploads/"
        self.agents.files._operation_id(operation_id)
        principal = instance.principal if conversation is not None else requester
        if conversation is not None:
            required = Permission.READ | Permission.WRITE
            writer, target = SpaceGrantRow, SpaceGrantRow.space_id == SpaceRow.id
            may_write = (writer.principal_kind == principal.kind, writer.subject_id == principal.subject_id, writer.permissions.op("&")(int(required)) == int(required))
        else:
            writer = agent_access.people()
            target = writer.c.instance_id == AgentInstanceRow.id
            may_write = (writer.c.user_id == requester.subject_id, writer.c.access == agent_access.OWNER)
        async with self.agents._sf() as session, session.begin():
            await self.agents.files.registry._actor(principal, session=session)
            if conversation is not None:
                await conversation.authority.context_admission_in_session(session, conversation)
            statement = (
                select(SpaceFileOperationRow)
                .join(SpaceRow, SpaceRow.id == SpaceFileOperationRow.space_id)
                .join(AgentInstanceRow, AgentInstanceRow.home_id == SpaceRow.id)
                .join(writer, target)
                .where(
                    SpaceFileOperationRow.space_id == instance.home_id,
                    SpaceFileOperationRow.operation_id == operation_id,
                    SpaceRow.status == "active",
                    SpaceRow.generation == generation,
                    AgentInstanceRow.id == instance.id,
                    AgentInstanceRow.generation == instance.generation,
                    AgentInstanceRow.status == "active",
                    *may_write,
                )
            )
            row = await session.scalar(statement)
        if row is None or (row.actor_kind, row.actor_id, row.generation) != (instance.principal.kind, instance.principal.subject_id, generation):
            return {"status": "unknown"}
        request = row.request
        if not isinstance(request, dict) or request.get("on_behalf_of") != requester.subject_id or request.get("action") not in ("put", "write", "mkdir", "rename", "remove"):
            return {"status": "unknown"}
        original_path = request.get("requested_path") if "import_binding" in request else request.get("path")
        if upload_name is not None and (request["action"] != "put" or original_path != uploads + upload_name):
            return {"status": "unknown"}
        if upload_name is None and (not isinstance(request.get("path"), str) or not request["path"].startswith(root + "/")):
            return {"status": "unknown"}
        if row.phase == "pending":
            return {"status": "pending"}
        if row.phase == "failed":
            return {"status": "nothing-changed" if row.result is None else "unconfirmed"}
        if row.phase != "complete" or not isinstance(row.result, dict) or "value" not in row.result:
            return {"status": "unconfirmed"}
        try:
            value = self._result(request["action"], request, row.result["value"])
            _path(value.path)
        except (KeyError, TypeError, UnsafeSpacePath):
            return {"status": "unconfirmed"}
        result = {**asdict(value), "path": value.path.removeprefix(root + "/")}
        if upload_name is not None:
            stem, dot, extension = upload_name.rpartition(".")
            stem, extension = (stem, dot + extension) if dot and stem else (upload_name, "")
            numbered = rf"{re.escape(uploads)}{re.escape(stem)} \(([2-9]|[1-9][0-9]+)\){re.escape(extension)}"
            if "import_binding" in request and value.path != request["path"]:
                return {"status": "unconfirmed"}
            if value.path != original_path and not re.fullmatch(numbered, value.path):
                return {"status": "unconfirmed"}
            if value.size != request.get("size") or value.sha256 != request.get("sha256") or type(value.deduplicated) is not bool:
                return {"status": "unconfirmed"}
            result["sandbox_path"] = f"{HOME_ROOT}/{value.path}"
        return {"status": "complete", "file": result}

    async def apply(
        self,
        *,
        instance: InstanceIdentity,
        requester,
        operation_id: str,
        action: Literal["put", "mkdir", "rename", "remove", "copy"],
        path: str,
        destination: str | None = None,
        content: BinaryIO | None = None,
        size: int | None = None,
        expected_sha256: str | None = None,
        admission=None,
        file_import: NumberedUpload | None = None,
        library: LibraryFile | None = None,
        source_path: str | None = None,
        tree: bool = False,
        guard=None,
        read_later=(),
    ) -> AgentFileResult:
        """One attributed change inside one place of the Home. Paths are relative to the Home.

        ``admission`` is the rule of that place, for every transaction of the change.
        ``guard`` is a condition only a change not yet recorded has to meet.
        ``read_later`` names the other Spaces ``admission`` looks at: they are locked with the Home.
        """
        if read_later and (action != "put" or expected_sha256 is not None):
            raise ValueError("Only a new file comes from another Space")
        early = {"read_later": tuple(read_later)} if read_later else {}
        if instance.status != "active":
            async with self.agents._sf() as session:
                raise await paused(session, instance)
        if not isinstance(operation_id, str) or not re.fullmatch(r"[0-9a-f]{32}", operation_id):
            raise ValueError("Operation ID must be 32 lower-case hexadecimal characters")
        if action not in ("put", "mkdir", "rename", "remove", "copy") or (action == "rename") != (destination is not None) or (action == "copy") != (source_path is not None):
            raise ValueError("Only a rename requires a destination, and only a copy a source")
        if requester.kind != "human":
            raise ValueError("A file write requires human requester attribution")
        where = self._place(instance, path, destination, source_path=source_path, removes=action == "remove")
        if action == "put":
            if content is None or type(size) is not int or size < 0:
                raise ValueError("An upload requires binary content and its non-negative size")
            if size > MAX_TRANSFER_BYTES:
                raise AgentFileRefusal("file-too-large")
            if expected_sha256 is not None and (not isinstance(expected_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", expected_sha256)):
                raise ValueError("An edit requires a SHA-256 revision")
            digest = await await_drained(run_file_io(self._hash, content, size))
        else:
            if content is not None or size is not None or expected_sha256 is not None:
                raise ValueError("Only a put accepts file content or a revision")
            digest = None
        recorded_action = "write" if action == "put" and expected_sha256 is not None else action
        request = {"action": recorded_action, "path": path, "destination": destination, "sha256": digest, "size": size, "on_behalf_of": requester.subject_id}
        if file_import is not None and (recorded_action != "put" or where.kind != CONVERSATION or not re.fullmatch(r"uploads/[^/]+", where.relative)):
            raise ValueError("An import requires an upload of a conversation as its destination")
        if where.kind == LIBRARY and action in ("put", "copy"):
            library = library or LibraryFile(requester.subject_id, UPLOAD)
        elif library is not None:
            raise ValueError("Only a file of the library records who saved it")
        # The free name of an import and of a library file is chosen before anything is written.
        numbered = file_import or (library if recorded_action in ("put", "copy") else None)
        if numbered is not None:
            request.update(numbered.request_fields(path))
        elif library is not None:
            request["library"] = library.request_fields(path)["library"]
        if source_path is not None:
            request.update(tree=True, source_path=source_path)
        if tree:
            if action != "remove":
                raise ValueError("Only a removal takes everything in a folder with it")
            request["tree"] = True
        files = self.agents.files

        async def change(session, admitted):
            if admission is not None:
                await admission(session, admitted)
            if guard is not None:
                await guard(session)

        try:
            await upgrade_move.require_moved(files, instance)
            async with files.registry.admitted(actor=instance.principal, requests={instance.home_id: (Permission.READ, None)}, operation_id=(instance.home_id, operation_id), **early) as (session, admitted):
                if admission is not None:
                    await admission(session, admitted)
                row = await session.get(SpaceFileOperationRow, (instance.home_id, operation_id))
                if row is None and guard is not None:
                    await guard(session)
                if row is not None:
                    same_request = row.request == request if numbered is None else (row.generation == admitted[instance.home_id][0].generation and same_numbered_request(row.request, request))
                    if not same_request or (row.actor_kind, row.actor_id) != (instance.principal.kind, instance.principal.subject_id):
                        raise SpaceConflict("The operation ID already identifies a different request")
                    if row.phase == "complete":
                        return self._result(recorded_action, row.request, row.result["value"])
                    if row.phase == "failed":
                        reason = row.result.get("reason") if isinstance(row.result, dict) else None
                        raise AgentFileRefusal(reason if reason in AGENT_FILE_REFUSALS else "file-write-failed", name=instance.name, file_outcome="nothing-changed" if row.result is None else "unconfirmed")
                    raise ResidentFilesBusy(instance.name, cause="workflow")
            home = await files.registry.get(actor=instance.principal, space_id=instance.home_id)
            if action in ("put", "mkdir", "copy"):
                quota = await files.quota(actor=instance.principal, space_id=instance.home_id)
                if (size or 0) + HOST_WRITE_MARGIN_BYTES > quota["available_bytes"] or quota["available_inodes"] < HOST_WRITE_MIN_INODES:
                    raise SpaceFull("The Home has no room for this change")
            options = {"actor": instance.principal, "space_id": instance.home_id, "expected_generation": home.generation, "operation_id": operation_id, "path": path, "on_behalf_of": requester.subject_id, "controller_admission": change}
            if action == "put":
                payload = await await_drained(run_file_io(self._payload, content, size, digest))
                if expected_sha256 is None:
                    folders = self._folders(where)
                    if where.kind == LIBRARY and library is not None and library.own_copy and "/" in where.relative:
                        # A save names its place in the library, which it makes when it is new.
                        folders += (path.rpartition("/")[0],)
                    value = await files.put_unique(**options, content=payload, folders=folders, **early, **({"file_import": numbered} if numbered is not None else {}))
                else:
                    value = await files.write(**options, content=payload, expected_sha256=expected_sha256, create=False, record=request.get("library"))
            elif action == "rename":
                value = await files.rename(**options, destination=destination)
            elif action == "copy":
                await files.copy_tree(**options, source_path=source_path, copy=numbered)
                async with self.agents._sf() as session:
                    stored = await session.get(SpaceFileOperationRow, (instance.home_id, operation_id))
                return self._result(action, stored.request, None)
            elif tree:
                value = await files.remove_tree(**options, prune=where.root if where.kind == BEFORE_UPGRADE else None)
            else:
                value = await getattr(files, action)(**options)
            return self._result(recorded_action, request, value)
        except SpaceFull:
            # What frees room, as the person who asked can do it.
            raise await files_full(self.agents._sf, instance, requester.subject_id, AgentFileRefusal("files-full", name=instance.name)) from None
        except FileNotFoundError:
            raise AgentFileRefusal("not-found") from None
        except UnsafeSpacePath:
            raise AgentFileRefusal("invalid-name") from None
        except FileConflict as exc:
            reasons = {"Destination already exists": "name-collision", "File differs from the loaded revision": "file-changed", "File changed before replacement": "file-changed", "Directory is not empty": "directory-not-empty"}
            extra = {"file_outcome": "nothing-changed"} if getattr(exc, "nothing_changed", False) else {}
            raise AgentFileRefusal(reasons.get(str(exc), "file-write-failed"), **extra) from None
        except SpaceOperationPending as exc:
            raise ResidentFilesBusy(instance.name, cause=exc.cause) from None
        except BackingUnavailable:
            raise AgentFileRefusal("file-write-failed") from None
        except SpaceConflict as exc:
            if str(exc) != "Stale space generation":
                raise
            raise AgentFileRefusal("file-write-failed") from None
