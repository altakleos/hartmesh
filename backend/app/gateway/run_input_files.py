"""Private, quota-counted attachments for a single queued web input."""

import errno
import hashlib
import io
import json
import logging
import os
import re
import stat
from contextlib import ExitStack, asynccontextmanager, contextmanager
from dataclasses import dataclass
from uuid import NAMESPACE_URL, uuid4, uuid5

from fastapi import HTTPException

from app.gateway.authz import require_permission
from app.gateway.chat_files import prepare_chat_files
from app.gateway.conversation_file_import import CapturedUpload, conversation_scope
from app.gateway.routers import agent_home, uploads
from deerflow.agent_instances import areas
from deerflow.config.paths import get_paths
from deerflow.files.store import SafeFileAccessUnavailable, StoreError, open_directory_source
from deerflow.spaces.chat_paths import ChatFilesFull
from deerflow.spaces.contract import Permission
from deerflow.spaces.file_import import NumberedUpload
from deerflow.spaces.filesystem import UnsafeSpacePath
from deerflow.spaces.incarnations import verify_bound
from deerflow.spaces.provision import HOST_WRITE_MARGIN_BYTES, HOST_WRITE_MIN_INODES
from deerflow.spaces.service import MAX_TRANSFER_BYTES
from deerflow.uploads.manager import normalize_filename
from deerflow.utils.file_io import await_drained, run_file_io

logger = logging.getLogger(__name__)


@require_permission("agents", "write")
@require_permission("agents", "read")
async def _synth_target(request, instance_id, thread_id):
    return await agent_home._conversation(request, instance_id, thread_id)


@dataclass
class _Target:
    scope: tuple
    volume: object | None
    execution: object | None = None
    paths: object | None = None

    def backing(self):
        if self.volume is None:
            return None
        return {"slot": self.volume.spec.slot_id, "filesystem": self.volume.spec.filesystem_uuid, "handle": self.volume.backing_handle}


@require_permission("threads", "write")
async def _target(request, thread_id, user_id):
    scope = await conversation_scope(request, thread_id)
    if scope[0] == "ordinary":
        access = await prepare_chat_files(request, thread_id)
        if scope[1] != user_id or (access and access.prepared.mounts.user_id != user_id):
            raise HTTPException(404, "Conversation is unavailable")
        if access is not None:
            return _Target((*scope, *access.prepared.paths._chat_user_reference), access.prepared.mounts.user, paths=access.prepared.paths)
        return _Target(scope, None)
    execution = await _synth_target(request, scope[1], thread_id)
    if execution.requester.subject_id != user_id or (execution.thread_incarnation, execution.instance.home_id, execution.instance.generation, execution.home_generation) != scope[2:]:
        raise HTTPException(404, "Conversation is unavailable")
    home = execution.instance.home_id
    files = execution.authority.instances.files
    async with files.registry.admitted(actor=execution.instance.principal, requests={home: (Permission.READ | Permission.WRITE, execution.home_generation)}) as (session, rows):
        await execution.authority.context_admission_in_session(session, execution)
        volume = await files._volume(session, rows[home][0])
    return _Target(scope, volume, execution)


def _marker(stage_id):
    if not isinstance(stage_id, str) or not re.fullmatch(r"[0-9a-f]{32}", stage_id):
        raise ValueError("Invalid queue stage")
    return get_paths().base_dir / "queued-inputs" / f"{stage_id}.json"


def _remember(stage_id, manifest):
    # This index contains routing facts only. Persist it before creating bytes
    # so a crash can never strand an unindexed file in a Space's control area.
    marker = _marker(stage_id)
    marker.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with marker.open("x", encoding="utf-8") as stream:
        json.dump(manifest, stream, separators=(",", ":"))
        stream.flush()
        os.fsync(stream.fileno())
    if os.name != "nt":
        for folder in (marker.parent, marker.parent.parent):
            fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)


def _load(stage_id, thread_id, user_id):
    manifest = json.loads(_marker(stage_id).read_text(encoding="utf-8"))
    if (manifest["thread_id"], manifest["user_id"]) != (thread_id, user_id):
        raise HTTPException(404, "Queued files are unavailable")
    return manifest


@contextmanager
def _private_directory(volume, manifest, *, create=False):
    if volume is not None:
        with volume.filesystem() as filesystem:
            yield filesystem._control_fd
        return
    # Legacy sandboxes mount user-data. Open its host-owned sibling without
    # following links; the descriptor pins this directory through the effect.
    thread = get_paths().thread_dir(manifest["thread_id"], user_id=manifest["user_id"])
    if create:
        thread.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        parent = open_directory_source(thread)
    except SafeFileAccessUnavailable:
        raise HTTPException(501, "Safe queued file access is unavailable on this host") from None
    try:
        if create:
            try:
                os.mkdir(".queued-uploads", 0o700, dir_fd=parent)
            except FileExistsError:
                pass
            os.fsync(parent)
        private = os.open(".queued-uploads", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
        try:
            info = os.fstat(private)
            if info.st_uid != os.geteuid() or info.st_mode & 0o077:
                raise HTTPException(409, "The queued file directory is unavailable")
            yield private
        finally:
            os.close(private)
    finally:
        os.close(parent)


@contextmanager
def _payload(volume, manifest, stage_id, mode):
    creating = mode == "xb"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL if creating else os.O_RDONLY
    with _private_directory(volume, manifest, create=creating) as parent:
        if creating and volume is not None:
            _space_for(parent, 0, inodes=HOST_WRITE_MIN_INODES)
        fd = os.open("queued-input-" + stage_id, flags | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, 0o600, dir_fd=parent)
        with os.fdopen(fd, mode) as stream:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise HTTPException(409, "The queued file is unavailable")
            yield stream
            if creating:
                stream.flush()
                os.fsync(fd)
                os.fsync(parent)


def _space_for(fd, size, *, inodes=1):
    free = os.fstatvfs(fd)
    if free.f_bavail * free.f_frsize < size + HOST_WRITE_MARGIN_BYTES or free.f_favail < inodes:
        raise ChatFilesFull()


def _capture(target, manifest, stage_id, names, files, limits):
    with _payload(target.volume, manifest, stage_id, "xb") as stream:
        return _fingerprint(names, files, limits, destination=stream, target=target)


def _fingerprint(names, files, limits, *, destination=None, target=None):
    metadata, total = [], 0
    for name, upload in zip(names, files, strict=True):
        upload.file.seek(0)
        size, digest = 0, hashlib.sha256()
        while chunk := upload.file.read(1 << 20):
            total += len(chunk)
            size += len(chunk)
            if size > limits.max_file_size or total > limits.max_total_size or (target is not None and target.execution is not None and size > MAX_TRANSFER_BYTES):
                raise HTTPException(413, "Queued files exceed the upload limit")
            digest.update(chunk)
            if destination is not None:
                if target.volume is not None:
                    _space_for(destination.fileno(), len(chunk))
                destination.write(chunk)
        metadata.append({"filename": name, "size": size, "sha256": digest.hexdigest()})
    return metadata


def _read_file(target, manifest, stage_id, offset, file):
    with _payload(target.volume, manifest, stage_id, "rb") as stream:
        stream.seek(offset)
        content = stream.read(file["size"])
    if len(content) != file["size"] or hashlib.sha256(content).hexdigest() != file["sha256"]:
        raise HTTPException(409, "The queued file has changed")
    return content


def _remove(volume, stage_id, manifest):
    try:
        with _private_directory(volume, manifest) as parent:
            os.unlink("queued-input-" + stage_id, dir_fd=parent)
            os.fsync(parent)
    except FileNotFoundError:
        pass
    _marker(stage_id).unlink(missing_ok=True)


def _file_names(files, limits):
    if not 1 <= len(files) <= limits.max_files:
        raise HTTPException(413, "Too many queued files")
    try:
        return [normalize_filename(file.filename or "") for file in files]
    except ValueError:
        raise HTTPException(400, "Invalid queued filename") from None


async def describe_input_files(files, config):
    """Reconcile a repeated multipart request without charging the destination again."""
    limits = uploads._get_upload_limits(config)
    return await await_drained(run_file_io(_fingerprint, _file_names(files, limits), files, limits))


async def stage_input_files(thread_id, user_id, files, config, *, request, run_id):
    limits = uploads._get_upload_limits(config)
    names = _file_names(files, limits)
    target = await _target(request, thread_id, user_id)
    if target.execution is not None:
        for name in names:
            agent_home._filename(name)
    stage_id = uuid4().hex
    manifest = {"run_id": run_id, "user_id": user_id, "thread_id": thread_id, "scope": list(target.scope), "backing": target.backing()}
    await await_drained(run_file_io(_remember, stage_id, manifest))
    try:
        metadata = await await_drained(run_file_io(_capture, target, manifest, stage_id, names, files, limits))
        await _current(request, manifest)
    except BaseException as exc:
        await await_drained(run_file_io(_remove, target.volume, stage_id, manifest))
        if isinstance(exc, OSError) and exc.errno in (errno.EDQUOT, errno.ENOSPC):
            raise ChatFilesFull() from None
        raise
    return stage_id, metadata


async def _current(request, manifest):
    current = await _target(request, manifest["thread_id"], manifest["user_id"])
    if list(current.scope) != manifest["scope"] or current.backing() != manifest["backing"]:
        raise HTTPException(409, "The conversation's file storage has changed")
    return current


async def discard_input_files(thread_id, user_id, stage_id, *, app):
    """An exact private cleanup also works after the sender loses access."""
    try:
        manifest = await run_file_io(_load, stage_id, thread_id, user_id)
    except FileNotFoundError:
        return
    volume = None
    if backing := manifest["backing"]:
        files = getattr(app.state, "storage_spaces", None)
        if files is None:
            raise HTTPException(503, "Queued file storage is unavailable")
        physical = await run_file_io(files.catalog.verify, backing["slot"])
        if physical.spec.filesystem_uuid != backing["filesystem"]:
            raise HTTPException(409, "The queued file storage has changed")
        volume = await run_file_io(verify_bound, physical, backing["handle"])
    await await_drained(run_file_io(_remove, volume, stage_id, manifest))


@asynccontextmanager
async def _receipt_gate(target, thread_id, user_id):
    """Hold the existing destination writer fence until the SQL receipt is committed."""
    if execution := target.execution:
        from deerflow.spaces.workflows import acquire, close

        descriptors = []

        def own():
            descriptors.extend(acquire({execution.instance.home_id: target.volume}, shared=True))

        try:
            await await_drained(run_file_io(own))
            yield areas.root_of(areas.CONVERSATION, thread_id) + "/uploads"
        finally:
            await await_drained(run_file_io(close, descriptors))
    elif target.volume is not None:
        from deerflow.spaces.chat_gate import conversation_gate

        async with conversation_gate(target.paths, thread_id, user_id=user_id):
            yield f"conversations/{thread_id}/user-data/uploads"
    else:
        from app.gateway.conversation_file_upload import locked_upload_directory

        directory = await run_file_io(uploads.ensure_uploads_dir, thread_id, user_id=user_id)
        async with locked_upload_directory(directory):
            yield directory


def _revision(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _check_saved_batch(volume, directory, saved, files, *, hash_contents):
    """Pin each named inode while hashing, then retain its revision for the final check."""
    changed = HTTPException(409, "A queued file in the conversation has changed")
    with ExitStack() as stack:
        try:
            if volume is None:
                parent = open_directory_source(directory)
            else:
                filesystem = stack.enter_context(volume.filesystem())
                parent = filesystem._open(directory, os.O_RDONLY | os.O_DIRECTORY, follow_symlinks=False)
            stack.callback(os.close, parent)
            info = os.fstat(parent)
            revisions = [(info.st_dev, info.st_ino)]
            for item, file in zip(saved, files, strict=True):
                name = item["filename"]
                if hash_contents:
                    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
                    with os.fdopen(fd, "rb") as stream:
                        initial = os.fstat(fd)
                        if not stat.S_ISREG(initial.st_mode) or initial.st_size != file["size"]:
                            raise changed
                        digest, remaining = hashlib.sha256(), initial.st_size
                        while remaining:
                            chunk = stream.read(min(remaining, 1 << 20))
                            if not chunk:
                                raise changed
                            digest.update(chunk)
                            remaining -= len(chunk)
                        if digest.hexdigest() != file["sha256"]:
                            raise changed
                revision = _revision(os.stat(name, dir_fd=parent, follow_symlinks=False))
                if hash_contents and revision != _revision(initial):
                    raise changed
                revisions.append(revision)
            return revisions
        except (FileNotFoundError, NotADirectoryError, PermissionError, StoreError, UnsafeSpacePath):
            raise changed from None
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                raise changed from None
            raise


async def publish_input_files(thread_id, user_id, stage_id, files, *, request, config, on_published):
    from app.gateway.conversation_file_upload import attach_captured

    manifest = await run_file_io(_load, stage_id, thread_id, user_id)
    limits = uploads._get_upload_limits(config)
    if not 1 <= len(files) <= limits.max_files or any(file["size"] > limits.max_file_size for file in files) or sum(file["size"] for file in files) > limits.max_total_size:
        raise HTTPException(413, "Queued files exceed the upload limit")

    async def recheck():
        await _current(request, manifest)

    result, offset = [], 0
    for index, file in enumerate(files):
        target = await _current(request, manifest)
        content = await await_drained(run_file_io(_read_file, target, manifest, stage_id, offset, file))
        offset += file["size"]
        if (execution := target.execution) is not None:
            # A retry after the write but before the parent receipt borrows the
            # Home writer's durable operation, including the name it chose.
            operation_id = uuid5(NAMESPACE_URL, f"queued-home-file:{stage_id}:{index}").hex
            saved = await execution.authority.instances.agent_files.apply(
                instance=execution.instance,
                requester=execution.requester,
                operation_id=operation_id,
                action="put",
                path=f"{areas.root_of(areas.CONVERSATION, thread_id)}/uploads/{file['filename']}",
                content=io.BytesIO(content),
                size=file["size"],
                file_import=NumberedUpload(),
                admission=agent_home._conversation_admission(execution, operation_id),
            )
            filename, path = saved.path.rsplit("/", 1)[-1], areas.HOME_ROOT + "/" + saved.path
        else:
            captured = CapturedUpload(file["filename"], content, file["sha256"])
            saved = await attach_captured(request, thread_id, user_id, config, captured, recheck=recheck)
            filename, path = saved["filename"], saved["virtual_path"]
        result.append({"filename": filename, "original_filename": file["filename"], "size": file["size"], "path": path, "status": "uploaded"})
    target = await _current(request, manifest)
    async with _receipt_gate(target, thread_id, user_id) as directory:
        await recheck()
        revisions = await await_drained(run_file_io(_check_saved_batch, target.volume, directory, result, files, hash_contents=True))
        await recheck()
        if revisions != await await_drained(run_file_io(_check_saved_batch, target.volume, directory, result, files, hash_contents=False)):
            raise HTTPException(409, "A queued file in the conversation has changed")
        await on_published(result)
    # A committed delivery can survive a private unlink failure. The startup
    # sweep uses the same marker and never removes a published file.
    try:
        await await_drained(run_file_io(_remove, target.volume, stage_id, manifest))
    except Exception:
        logger.warning("Deferred cleanup of published queued files", exc_info=True)
    return result
