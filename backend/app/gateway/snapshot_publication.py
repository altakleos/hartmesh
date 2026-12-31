"""Publish and remove independently recoverable Shared files for one snapshot."""

import asyncio
import hashlib
import hmac
import json
import logging
import os
import tempfile
import time

from fastapi import HTTPException, Request, Response

from app.gateway.auth.config import get_auth_config
from app.gateway.authz import get_auth_context, require_permission
from app.gateway.conversation_file_import import conversation_scope, read_presented, receipt_paths, require_scope
from app.gateway.conversation_snapshots import _manifest_document, _open_shared, may_remove_snapshot, read_snapshot
from app.gateway.deps import get_run_manager, get_run_store, get_shared_publications_repo, get_thread_store
from app.gateway.routers._file_http import acting_user_id
from app.gateway.routers.shared import PublishRequest, _publisher_names, publish_snapshot_file, remove_shared
from app.gateway.snapshot_manifest import FILE_LIMIT, MANIFEST_SOURCE, TOTAL_LIMIT, TRANSCRIPT_SOURCE, Digest, SnapshotLimit, SnapshotMember, SnapshotModel, digest_of_bytes, freeze_manifest, generated_name
from app.gateway.storage_features import storage_feature
from app.gateway.transcript import read_conversation
from deerflow.access import conversations as conversations_access
from deerflow.access import files as files_access
from deerflow.files.store import MAX_PATH_DEPTH, DescriptorSource
from deerflow.runtime import ThreadOperationKind
from deerflow.runtime.runs.manager import ConflictError
from deerflow.spaces.workflows import try_storage_locks_once
from deerflow.utils.file_io import await_drained, run_file_io
from deerflow.utils.thread_id import ThreadId

logger = logging.getLogger(__name__)


class ShareRequest(SnapshotModel):
    thread_id: ThreadId
    snapshot: Digest


def _refuse(code, status=409, **details):
    return HTTPException(status, {"code": code, **details})


async def share_scope(request, thread_id):
    """The conversation as its owner may share it; one with a synth is not shared, by anybody in it."""
    scope = await conversation_scope(request, thread_id)
    if scope[0] != "ordinary":
        raise _refuse("conversation-unavailable", 404)
    return scope


@require_permission("threads", "write")
@storage_feature("hm.shared", export=True)
async def inspect_destination(request: Request, plans: list[str], *, preflight: bool = False):
    repo = get_shared_publications_repo(request)
    records = await repo.live_publications(paths=plans)

    def check():
        for path in plans:
            try:
                fd = _open_shared(path)
            except FileNotFoundError:
                continue
            os.close(fd)
            if not records.get(path):
                raise _refuse("unrecorded-file", path=path)

    if preflight:
        await run_file_io(check)
    return records


async def _read_output(request, thread_id, path, limit, *, changed=False):
    try:
        data, _ = await read_presented(request, thread_id, path, maximum_bytes=limit)
    except HTTPException as exc:
        if exc.status_code in {404, 409} or (changed and exc.status_code == 413):
            raise _refuse("snapshot-file-changed") from None
        if exc.status_code == 413:
            raise _refuse("snapshot-total-limit" if limit < FILE_LIMIT else "snapshot-file-limit", 413) from None
        raise
    return data


async def prepare(request, thread_id, scope):
    owner = scope[1]
    record = await get_thread_store(request).get(thread_id, user_id=acting_user_id(request))
    if record is None:
        raise _refuse("conversation-unavailable", 404)
    runs = set()
    conversation = await read_conversation(request, thread_id, record, user_id=owner, visible_runs=runs)
    if conversation is None:
        raise _refuse("conversation-empty")
    paths = set()
    for run in sorted(runs):
        row = await get_run_store(request).get(run, user_id=owner)
        if not row or row.get("thread_id") != thread_id or not conversations_access.record_of(row, owner) or row.get("operation_kind", "run") != "run" or row.get("status") not in {"success", "error", "timeout", "interrupted"}:
            continue
        paths.update(await receipt_paths(request, thread_id, run, scope))
        if len(paths) > 64:
            raise _refuse("snapshot-file-count", 413)
    files = []
    total = 0
    for path in sorted(paths):
        if len(path) > 4096:
            raise _refuse("snapshot-source-path-limit", 413)
        content = await _read_output(request, thread_id, path, min(FILE_LIMIT, TOTAL_LIMIT - total))
        total += len(content)
        files.append(SnapshotMember(path="files/" + path.removeprefix("/mnt/user-data/outputs/"), size=len(content), sha256=await run_file_io(digest_of_bytes, content)))
    await require_scope(request, thread_id, scope)
    try:
        snapshot = await run_file_io(freeze_manifest, conversation.title, conversation.messages, files)
    except SnapshotLimit as exc:
        raise _refuse(str(exc), 413) from None
    except ValueError:
        raise _refuse("snapshot-limit", 413) from None
    if any(len((snapshot.folder + "/" + entry.path).rsplit("/", 1)[0]) > 1024 for entry in snapshot.manifest.files):
        raise _refuse("snapshot-path-limit", 413)
    if any((snapshot.folder + "/" + entry.path).count("/") >= MAX_PATH_DEPTH for entry in snapshot.manifest.files):
        raise _refuse("snapshot-path-depth", 413)
    return snapshot


def _stopping(request):
    flag = getattr(request.app.state, "snapshot_stopping", None)
    return flag is not None and flag.is_set()


class SharedWait:
    def __init__(self, request):
        self.request = request
        self.remaining = 60.0

    async def call(self, operation, **values):
        while not _stopping(self.request):
            started = time.monotonic()
            try:
                with try_storage_locks_once():
                    return await operation(**values)
            except HTTPException as exc:
                if not isinstance(exc.detail, dict) or exc.status_code != 409 or exc.detail.get("code") != "storage-busy":
                    raise
            remaining = self.remaining - (time.monotonic() - started)
            if remaining > 0:
                await asyncio.sleep(min(remaining, 0.25))
            self.remaining -= time.monotonic() - started
            if self.remaining <= 0:
                raise _refuse("shared-busy")
        raise _refuse("gateway-stopping", 503)


@require_permission("threads", "read")
@storage_feature("hm.shared")
async def own_snapshots(request: Request, thread_id: ThreadId | None = None):
    owner = acting_user_id(request)
    rows = await _read_own_snapshot_rows(request, thread_id)
    entries = {}
    can_remove = await may_remove_snapshot(request, owner) if rows else False
    for row in rows:
        source = row["from_thread_id"]
        if source in entries:
            continue
        record = await get_thread_store(request).get(source, user_id=owner)
        if not record or not conversations_access.record_of(record, owner):
            continue
        entries[source] = {
            "thread_id": source,
            "publication_id": row["publication_id"],
            "published_at": row["published_at"],
            "can_remove": can_remove,
        }
        if thread_id is not None:
            entries[source]["current"] = await _matches_current(request, thread_id, row)
    return {"conversations": list(entries.values())}


@storage_feature("hm.shared")
async def _own_snapshot_rows(request: Request, thread_id: ThreadId):
    return await _read_own_snapshot_rows(request, thread_id)


async def _read_own_snapshot_rows(request, thread_id):
    repo = get_shared_publications_repo(request)
    rows = await repo.live_by_publisher(acting_user_id(request), source=MANIFEST_SOURCE, thread_id=thread_id)
    present = []
    for row in rows:
        if await run_file_io(_manifest_document, row):
            current = await repo.live_publication(row["path"])
            if current and current["publication_id"] == row["publication_id"]:
                present.append(row)
    return present


async def _matches_current(request, thread_id, row):
    auth = get_auth_context(request)
    if not auth or not auth.has_permission("runs", "read"):
        return None
    owner = acting_user_id(request)

    async def busy():
        if await get_run_manager(request).has_inflight(thread_id):
            return True
        persisted = getattr(get_run_store(request), "list_active_by_user", None)
        return persisted is not None and any(run["thread_id"] == thread_id for run in await persisted(owner))

    try:
        scope = await share_scope(request, thread_id)
        if await busy():
            return None
        frozen = await prepare(request, thread_id, scope)
        return None if await busy() else frozen.digest == row["sha256"]
    except HTTPException as exc:
        if exc.status_code in (403, 404, 409, 413, 503):
            return None
        raise


async def draft(request, thread_id):
    scope = await share_scope(request, thread_id)
    # Apply current Shared publishing permission even when there are no files.
    await inspect_destination(request=request, plans=[])
    frozen = await prepare(request, thread_id, scope)
    path = frozen.folder + "/conversation.json"
    existing = (await inspect_destination(request=request, plans=[path])).get(path)
    shared = existing and existing["from_path"] == MANIFEST_SOURCE and existing["sha256"] == frozen.digest and await exact_manifest(request=request, row=existing)
    earlier = await _own_snapshot_rows(request, thread_id)
    if earlier and not _from_this_conversation(existing, thread_id, scope[1]):
        shared = False
    await require_scope(request, thread_id, scope)
    result = {
        "title": frozen.manifest.title,
        "message_count": len(frozen.manifest.messages),
        "snapshot": frozen.digest,
        "files": frozen.manifest.files,
        "already_shared": bool(shared),
        "publication_id": existing["publication_id"] if shared else None,
    }
    if not shared and earlier:
        result["replaces"] = {"publication_id": earlier[0]["publication_id"], "published_at": earlier[0]["published_at"]}
    return result


@require_permission("threads", "write")
@storage_feature("hm.shared", export=True)
async def exact_manifest(request: Request, row: dict):
    current = await get_shared_publications_repo(request).live_publication(row["path"])
    return bool(current and current["publication_id"] == row["publication_id"] and await run_file_io(_manifest_document, current))


def _undo_mac(key, person, manifest_id, ids):
    content = json.dumps(["conversation-snapshot-undo-v1", person, manifest_id, ids], separators=(",", ":")).encode()
    return hmac.new(key.encode(), content, hashlib.sha256).hexdigest()


async def publish_snapshot(request, body):
    scope = await share_scope(request, body.thread_id)
    wait = SharedWait(request)
    await wait.call(inspect_destination, request=request, plans=[])
    try:
        async with get_run_manager(request).reserve_thread_operation(body.thread_id, kind=ThreadOperationKind.branch, user_id=acting_user_id(request)):
            await require_scope(request, body.thread_id, scope)
            earlier = await wait.call(_own_snapshot_rows, request=request, thread_id=body.thread_id)
            result = await _share(request, body, scope, wait, replacing=bool(earlier))
            if earlier:
                await _retire_earlier_copies(request, body.thread_id, earlier, result)
            return result
    except ConflictError:
        raise _refuse("finish-current-turn") from None


def _from_this_conversation(row, thread_id, owner):
    return conversations_access.published_from(row, thread_id, owner)


async def _retire_earlier_copies(request, thread_id, earlier, result):
    repo = get_shared_publications_repo(request)
    newest = await repo.publication(result["publication_id"])
    if not _from_this_conversation(newest, thread_id, acting_user_id(request)) or newest["removed_at"] is not None:
        return
    old_ids = [row["publication_id"] for row in earlier if row["publication_id"] != newest["publication_id"]]
    if not old_ids:
        return
    result["undo_receipt"] = None
    for identifier in old_ids:
        try:
            await remove_snapshot(request, identifier)
        except Exception:
            logger.warning("Could not remove an earlier shared conversation copy", exc_info=True)
            result["earlier_copy_kept"] = True
        else:
            result.setdefault("replaced_publication_id", identifier)


async def _share(request, body, scope, wait, *, replacing):
    frozen = await prepare(request, body.thread_id, scope)
    if frozen.digest != body.snapshot:
        raise _refuse("snapshot-changed")
    docs = frozen.manifest
    files = [(f, "/mnt/user-data/outputs/" + f.path.removeprefix("files/"), None) for f in docs.files]
    files += [(docs.transcript, TRANSCRIPT_SOURCE, frozen.transcript), (SnapshotMember(path="conversation.json", size=len(frozen.document), sha256=frozen.digest), MANIFEST_SOURCE, frozen.document)]
    absolute = [frozen.folder + "/" + file.path for file, _, _ in files]
    manifest = (await wait.call(inspect_destination, request=request, plans=absolute[-1:])).get(absolute[-1])
    if manifest and manifest["sha256"] == frozen.digest and await wait.call(exact_manifest, request=request, row=manifest):
        if replacing and not _from_this_conversation(manifest, body.thread_id, scope[1]):
            names = await _publisher_names([manifest])
            raise _refuse("snapshot-file-conflict", path=manifest["path"], publisher=names.get(manifest["published_by"]))
        await require_scope(request, body.thread_id, scope)
        return {"publication_id": manifest["publication_id"], "created_publication_ids": [], "undo_receipt": None, "already_shared": True}
    await wait.call(inspect_destination, request=request, plans=absolute, preflight=True)
    repo = get_shared_publications_repo(request)
    added = []
    current_id = None
    try:
        for (member, source, content), path in zip(files, absolute, strict=True):
            await require_scope(request, body.thread_id, scope)
            write = PublishRequest(path=source, folder=path.rsplit("/", 1)[0], thread_id=body.thread_id)
            response = Response(status_code=201)
            generated = content is not None
            if not generated:
                content = await _read_output(request, body.thread_id, source, member.size, changed=True)
                if len(content) != member.size or await run_file_io(digest_of_bytes, content) != member.sha256:
                    raise _refuse("snapshot-file-changed")

            # A name in a workspace can be replaced between reads. Only these
            # confirmed bytes may be visible, even if the Gateway stops mid-copy.
            def stage():
                fd = tempfile.TemporaryFile()
                try:
                    fd.write(content)
                    fd.flush()
                    return fd
                except BaseException:
                    fd.close()
                    raise

            with await await_drained(run_file_io(stage)) as fd:
                descriptor = DescriptorSource(fd.fileno(), generated_name(source) if generated else source.rsplit("/", 1)[-1])
                item = await wait.call(publish_snapshot_file, body=write, request=request, response=response, generated=descriptor)
            current_id = item.publication_id
            if response.status_code == 201:
                added.append((item.path, current_id))
            live = await repo.live_publication(item.path)
            if not live or live["publication_id"] != current_id or live["sha256"] != member.sha256 or live["size"] != member.size:
                raise _refuse("snapshot-file-changed")
            if item.path != path or (generated and live["from_path"] != source):
                holder = await repo.live_publication(path) or live
                names = await _publisher_names([holder])
                raise _refuse("snapshot-file-conflict", path=path, publisher=names.get(holder["published_by"]))
    except HTTPException as exc:
        # A busy or stopping host leaves its recorded members for the next
        # press. Roll back only identities newly admitted by this request.
        code = exc.detail.get("code") if isinstance(exc.detail, dict) else None
        if code in {"snapshot-file-conflict", "snapshot-file-changed"}:
            for path, identifier in reversed(added):
                await wait.call(remove_shared, request=request, path=path, expected_publication_id=identifier)
        raise
    await require_scope(request, body.thread_id, scope)
    ids = [identifier for _, identifier in added]
    signing = await run_file_io(get_auth_config)
    return {"publication_id": current_id, "created_publication_ids": ids, "already_shared": not ids, "undo_receipt": _undo_mac(signing.jwt_secret, acting_user_id(request), current_id, ids) if ids else None}


async def remove_snapshot(request, publication_id, *, undo=None):
    wait = SharedWait(request)
    snapshot = await wait.call(read_snapshot, request=request, publication_id=publication_id)
    if not snapshot.can_remove:
        raise _refuse("snapshot-remove-forbidden", 403)
    repo = get_shared_publications_repo(request)
    manifest = await repo.publication(publication_id)
    if not manifest or manifest["removed_at"] is not None:
        raise _refuse("snapshot-unavailable", 404)
    allowed = None
    if undo is not None:
        signing = await run_file_io(get_auth_config)
        expected = _undo_mac(signing.jwt_secret, acting_user_id(request), publication_id, undo.publication_ids)
        if not hmac.compare_digest(expected, undo.undo_receipt):
            raise _refuse("invalid-undo", 409)
        allowed = set(undo.publication_ids)
    removed = []
    retained = []
    for entry in [snapshot.transcript, *snapshot.files, None]:
        identifier = publication_id if entry is None else entry.publication_id
        path = manifest["path"] if entry is None else entry.shared_path
        if not identifier or (allowed is not None and identifier not in allowed):
            continue
        active = await repo.live_publication(manifest["path"])
        if not active or active["publication_id"] != publication_id:
            raise _refuse("snapshot-unavailable", 404)
        row = await repo.live_publication(path)
        if not row or row["publication_id"] != identifier:
            continue
        if not files_access.same_publisher(row, manifest):
            names = await _publisher_names([row])
            retained.append({"path": path, "publisher": names.get(row["published_by"]), "publisher_id": row["published_by"]})
            continue
        await wait.call(remove_shared, request=request, path=path, expected_publication_id=identifier)
        removed.append(identifier)
    return {"removed_publication_ids": removed, "retained": retained}
