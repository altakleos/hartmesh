"""Read the current shares of files a person can see in one conversation."""

from __future__ import annotations

import os
from collections import defaultdict

from fastapi import HTTPException, Request

from app.gateway.authz import get_auth_context
from app.gateway.conversation_file_import import _output_relative, admit_presented_source, conversation_scope, receipt_paths, require_scope
from app.gateway.deps import get_run_manager, get_shared_publications_repo, is_admin_user
from app.gateway.native_file_sources import NativeFileSources
from app.gateway.routers._file_http import acting_user_id
from app.gateway.routers.shared import _may_remove, _shared_mutation
from app.gateway.routers.spaces import _ERRORS, _actor, _http_error
from app.gateway.storage_features import current_feature_service, storage_feature
from deerflow.access import conversations as conversations_access
from deerflow.access import files as files_access
from deerflow.config.paths import get_paths
from deerflow.files.shared_attribution import observed_descriptor, observed_file
from deerflow.files.store import StoreError, open_regular_source, selected_revision
from deerflow.runtime.runs.schemas import RunStatus
from deerflow.runtime.runs.store.base import format_run_cursor_created_at
from deerflow.spaces.contract import Permission
from deerflow.spaces.facade import storage_actor_scope
from deerflow.utils.file_io import await_drained, run_file_io

_TERMINAL = frozenset({RunStatus.success, RunStatus.error, RunStatus.timeout, RunStatus.interrupted})
_PAGE = 50


def _matching_proof(descriptor, sizes):
    metadata = os.fstat(descriptor)
    if metadata.st_size not in sizes:
        return None
    return observed_descriptor(descriptor, use_cache=True)


async def _presented_proof(request, thread_id, path, scope, sizes):
    if scope[0] == "agent":
        from app.gateway.conversation_file_home import _shown
        from app.gateway.synth_files import pinned_file
        from deerflow.agent_instances.agent_files import AgentFileRefusal

        try:
            area, relative = await _shown(request, thread_id, path)
            async with pinned_file(area, relative) as source:
                return await await_drained(run_file_io(_matching_proof, source.descriptor, sizes))
        except AgentFileRefusal as exc:
            if exc.reason == "not-found":
                return None
            raise
    relative = _output_relative(path)
    if relative is None:
        return None
    if getattr(request.app.state, "storage_spaces_enabled", False):
        actor = await _actor(request)
        with storage_actor_scope(actor):
            try:
                sources = await NativeFileSources.prepare(request, actor, required=Permission.READ)
                async with sources.open_file(f"conversations/{thread_id}/user-data/outputs/{relative}") as source:
                    proof = await await_drained(run_file_io(_matching_proof, source.descriptor, sizes))
                await sources.refresh()
                return proof
            except (FileNotFoundError, StoreError):
                return None
            except _ERRORS as exc:
                raise _http_error(exc) from None
    root = get_paths().sandbox_outputs_dir(thread_id, user_id=acting_user_id(request))

    def read():
        fd = open_regular_source(root / relative)
        try:
            return _matching_proof(fd, sizes)
        finally:
            os.close(fd)

    try:
        return await await_drained(run_file_io(read))
    except (FileNotFoundError, PermissionError, StoreError):
        return None


async def _presented_paths(request, thread_id, scope):
    user_id = None if scope[0] == "agent" else scope[1]
    before = before_run = None
    paths = {}
    while True:
        try:
            records = await get_run_manager(request).list_by_thread(
                thread_id,
                user_id=user_id,
                limit=_PAGE + 1,
                before_created_at=before,
                before_run_id=before_run,
                require_store=True,
                raise_on_store_error=True,
            )
        except Exception:
            raise HTTPException(503, "Conversation files are temporarily unavailable") from None
        for run in records[:_PAGE]:
            if not conversations_access.run_in(run, thread_id, user_id) or run.status not in _TERMINAL or getattr(run, "operation_kind", "run") != "run":
                continue
            paths.update(dict.fromkeys(await receipt_paths(request, thread_id, run.run_id, scope)))
        if len(records) <= _PAGE:
            return paths
        last = records[_PAGE - 1]
        cursor = format_run_cursor_created_at(last.created_at), last.run_id
        if cursor == (before, before_run):
            raise HTTPException(503, "Conversation sharing details are temporarily unavailable")
        before, before_run = cursor


@storage_feature("hm.shared")
async def verified_conversation_publications(request: Request, thread_id: str, paths: list[str]):
    """Observe the bytes currently held by each authorized Shared publication."""
    repo = get_shared_publications_repo(request)
    service = current_feature_service(request, "hm.shared")
    if service:
        space = await service.resource()
        may_remove = files_access.withdrawal_available(space)
    else:
        may_remove = True
    auth = get_auth_context(request)
    user_id = acting_user_id(request)
    admin = await is_admin_user(request)
    may_remove = may_remove and bool(auth and auth.has_permission("threads", "delete"))

    def observe_legacy(root, path):
        return observed_file(root / path, use_cache=True)

    def observe_managed(filesystem, path):
        fd = filesystem.open_regular("shared/" + path, follow_symlinks=False)
        try:
            return observed_descriptor(fd, use_cache=True)
        finally:
            os.close(fd)

    async def collect(observe):
        result = []
        for i in range(0, len(paths), _PAGE):
            current = await repo.live_publications(paths=paths[i : i + _PAGE])
            for path, record in current.items():
                if record["from_thread_id"] != thread_id:
                    continue
                try:
                    proof = await await_drained(run_file_io(observe, path))
                except (FileNotFoundError, StoreError):
                    continue
                if not proof.matches(record):
                    continue
                result.append(
                    (
                        record,
                        {
                            "path": path,
                            "name": path.rsplit("/", 1)[-1],
                            "publication_id": record["publication_id"],
                            "published_at": record["published_at"],
                            "can_remove": may_remove and _may_remove(record, user_id=user_id, admin=admin),
                            "revision": selected_revision(path, proof.metadata) if service else None,
                        },
                    )
                )
        return result

    if service:
        volume = get_paths()._volume("hm.shared")
        with volume.filesystem() as filesystem:
            return await collect(lambda path: observe_managed(filesystem, path))
    async with _shared_mutation(repo) as state:
        return await collect(lambda path: observe_legacy(state.root, path))


async def conversation_shared_files(request, thread_id):
    scope = await conversation_scope(request, thread_id)
    await admit_presented_source(request, thread_id, scope)
    repo = get_shared_publications_repo(request)
    records = await repo.live_publications(from_thread_id=thread_id)
    if not records:
        await require_scope(request, thread_id, scope)
        await admit_presented_source(request, thread_id, scope)
        return []
    sizes = {record["size"] for record in records.values()}
    paths = await _presented_paths(request, thread_id, scope)
    matched = defaultdict(list)
    for path in paths:
        try:
            proof = await _presented_proof(request, thread_id, path, scope, sizes)
        except HTTPException as exc:
            if exc.status_code == 404:
                continue
            raise
        if proof:
            matched[proof.size, proof.digest].append(path)
    result = []
    # This read must observe each live publication and its selection against
    # the current Shared backing under admission before associating its paths.
    current = await verified_conversation_publications(request, thread_id, list(records))
    for record, publication in current:
        for path in matched[record["size"], record["sha256"]]:
            result.append({"path": path, "publication": publication})
    await require_scope(request, thread_id, scope)
    await admit_presented_source(request, thread_id, scope)
    return result
