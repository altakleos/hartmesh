"""Shared API: what anyone at the company published, readable by everyone.

``/api/shared`` lists and streams the company's Shared area; it lives under
``{base_dir}/shared`` and every sandbox of every person mounts it read-only at
``/mnt/user-data/shared``. ``POST /api/shared/publish`` copies the exact bytes
of something the caller already has -- one of their own files, or one of a
conversation's uploads or outputs -- into Shared and records who published
it, when, and from where. The same bytes already in that folder of Shared
are not copied again: the route answers with what is there, so a second
click, a second tab or a colleague's identical file lands once. A changed
personal source replaces its earlier copies. Other name collisions keep both.
``DELETE`` is the publisher's or an admin's, and leaves the record with who
removed it and when. The routes carry the same ``threads:*``
authorities as the person's own files, for the same reason: the authority
universe is capped, and a role that names threads names what is theirs to
read, keep and hand out.
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.gateway.authz import require_permission
from app.gateway.deps import get_shared_publications_repo, get_thread_store, get_user_repo, is_admin_user
from app.gateway.routers._file_http import DescriptorFileResponse, acting_user_id, existing_regular_file
from app.gateway.routers.files import _keepable_source
from app.gateway.storage_features import current_feature_service, storage_feature
from deerflow.config.paths import USER_FILES_VIRTUAL_PREFIX, VIRTUAL_PATH_PREFIX
from deerflow.files import SharedFile, SharedFileError, digest_of, list_shared_files, normalize_relative_path, publish_file, remove_shared_file, resolve_shared_file, resolve_user_file, shared_file_holding
from deerflow.files.shared import shared_mutation_state
from deerflow.files.shared_attribution import SharedPublicationChanged, observed_file, stage_observed, visible_records
from deerflow.files.shared_removals import SharedMutationBusy
from deerflow.files.store import DescriptorSource, SafeFileAccessUnavailable
from deerflow.spaces.workflows import caller_retries_storage_locks
from deerflow.utils.file_io import await_drained
from deerflow.utils.thread_id import validate_thread_id

logger = logging.getLogger(__name__)

router = APIRouter(tags=["shared"])

_CONVERSATION_PREFIXES = (f"{VIRTUAL_PATH_PREFIX}/uploads/", f"{VIRTUAL_PATH_PREFIX}/outputs/")

__all__ = ["router"]

#: One mutation at a time per Gateway, from the "is it there already?" check
#: to the record of the copy: two requests carrying the same bytes at once
#: (two tabs, a retried request) would otherwise both find nothing and both
#: copy. Publishing is a person's click, so serialising it costs nothing.
_publish_lock = asyncio.Lock()


async def _recover_removals(repo, state) -> None:
    from deerflow.features.publications import recover_removals

    await recover_removals(repo, state)


@asynccontextmanager
async def _shared_mutation(repo):
    retry = caller_retries_storage_locks.get()
    busy = HTTPException(409, {"code": "storage-busy", "message": "Company shared is busy"})
    try:
        # With an outer budget, acquire immediately or let the caller retry.
        # Cancelling a queued lock waiter cannot interrupt an admitted write.
        async with asyncio.timeout(0 if retry else None):
            await _publish_lock.acquire()
    except TimeoutError:
        raise busy from None
    try:
        state = await asyncio.to_thread(shared_mutation_state)
        try:
            try:
                await await_drained(asyncio.to_thread(state.acquire, blocking=not retry))
                await await_drained(_recover_removals(repo, state))
            except SharedMutationBusy:
                raise busy from None
            except SafeFileAccessUnavailable as exc:
                raise HTTPException(status_code=501, detail=str(exc)) from None
            except Exception:
                logger.exception("Shared removal recovery could not settle; mutation refused")
                raise HTTPException(status_code=503, detail="Removal recovery for Company shared is unavailable. Try again after the storage service recovers.") from None
            yield state
        finally:
            await await_drained(asyncio.to_thread(state.close))
    finally:
        _publish_lock.release()


class SharedFileInfo(BaseModel):
    """One published file, with who put it there."""

    path: str
    name: str
    size: int
    modified: float
    virtual_path: str
    url: str
    # The publication record, when there is one: a file an operator placed by
    # hand is listed with no publisher rather than hidden.
    # Who put it here, as a colleague would recognise them. Null when the
    # record does not know (a file placed on the disk by hand) or when the
    # account behind the record is gone.
    published_by: str | None = None
    published_by_id: str | None = None
    published_at: datetime | None = None
    from_thread_id: str | None = None
    # Whether the caller may take this one out: its publisher, or an admin.
    # Decided here, per caller, so the page never reasons about roles.
    can_remove: bool = False
    # A stale Remove/Undo must not act on a newer publication of the same path.
    publication_id: str | None = None
    snapshot_publication_id: str | None = None
    revision: str | None = None  # Present only on an observed new managed publication.
    replaced_publication_id: str | None = Field(default=None, exclude_if=lambda value: value is None)

    @classmethod
    def of(cls, entry: SharedFile, record: dict | None, *, can_remove: bool = False, publisher: str | None = None) -> SharedFileInfo:
        return cls(
            path=entry.path,
            name=entry.name,
            size=entry.size,
            modified=entry.modified,
            virtual_path=entry.virtual_path,
            url=entry.url,
            published_by=publisher,
            published_by_id=None if record is None else record["published_by"],
            published_at=None if record is None else record.get("published_at"),
            from_thread_id=None if record is None else record.get("from_thread_id"),
            can_remove=can_remove,
            publication_id=None if record is None else record["publication_id"],
            replaced_publication_id=None if record is None else record.get("replaced_publication_id"),
        )


class SharedFileListResponse(BaseModel):
    files: list[SharedFileInfo]
    count: int
    truncated: bool = False


class PublishRequest(BaseModel):
    """Publish one of the caller's files, or one of a conversation's, to Shared."""

    # The virtual path as the sandbox sees it: under the person's files, or
    # under a conversation's uploads or outputs (then ``thread_id`` names it).
    path: str = Field(min_length=1, max_length=4096)
    thread_id: str | None = Field(default=None, max_length=128)
    # A folder in Shared to put it in; the root when omitted.
    folder: str | None = Field(default=None, max_length=1024)


class RemoveSharedFileResponse(BaseModel):
    success: bool
    message: str


def _published_file(path: str) -> Path:
    """Worker-thread body: the host path of one published file, or the HTTP reason it is not."""
    return existing_regular_file(lambda: resolve_shared_file(path), label=path)


async def _publisher_names(records: list[dict | None]) -> dict[str, str]:
    """A recognisable name for each distinct publisher in *records*.

    The record stores the user id, which means nothing to the colleague
    reading the page. Released or missing people have no display address,
    while the publication still attributes their user ID.
    """
    ids = {record["published_by"] for record in records if record and record.get("published_by")}
    if not ids:
        return {}
    repo = get_user_repo()
    if repo is None:
        return {}
    names: dict[str, str] = {}
    for user_id in ids:
        try:
            user = await repo.get_user_by_id(user_id)
        except Exception:
            logger.warning("Could not look up the publisher %s for the Shared listing", user_id, exc_info=True)
            continue
        if user is not None and user.released_at is None:
            names[user_id] = user.email
    return names


async def private_snapshot_origins(request, origins):
    """Only the durable publication record needs the bound conversation's ID."""
    possible = {thread for path, thread in origins if thread and path.startswith("Conversations/")}
    if not possible:
        return set()
    from app.gateway.agent_conversations import _authority
    from deerflow.agent_instances.conversations import AgentConversations

    authority = _authority(request)
    if not isinstance(authority, AgentConversations):
        return possible
    # Bindings survive conversation deletion. Query the distinct sources once
    # per page and retain provenance for ordinary conversations.
    return set(await authority.bindings(sorted(possible)))


def _may_remove(record: dict | None, *, user_id: str, admin: bool) -> bool:
    """The publisher may take it back, and an admin may take anything back; a file with no record is an admin's."""
    if admin:
        return True
    return record is not None and record.get("published_by") == user_id


def _own_file_source(user_id: str, virtual_path: str) -> Path:
    """Worker-thread body: the host path of one of the caller's own files, or the HTTP reason it is not."""
    relative = virtual_path[len(USER_FILES_VIRTUAL_PREFIX) :].lstrip("/")
    # A folder offered as the source of a publish is a bad request, not a miss.
    return existing_regular_file(lambda: resolve_user_file(user_id, relative), label=virtual_path, non_regular_is_missing=False)


@router.get("/api/shared", response_model=SharedFileListResponse, summary="List Shared Files")
@require_permission("threads", "read")
@storage_feature("hm.shared", write=False)
async def list_shared(request: Request) -> SharedFileListResponse:
    """Everything anyone at the company published, with who and when."""
    repo = get_shared_publications_repo(request)
    user_id = acting_user_id(request)
    admin = await is_admin_user(request)
    service = current_feature_service(request, "hm.shared")
    if service:
        entries, truncated, records = await service.execute("list", repo=repo)
    else:
        async with _shared_mutation(repo) as state:
            entries, truncated = await asyncio.to_thread(list_shared_files)
            records = await asyncio.to_thread(visible_records, state, entries, await repo.live_publications())
    names = await _publisher_names([records.get(entry.path) for entry in entries])
    files = []
    for entry in entries:
        record = records.get(entry.path)
        publisher = None if record is None else names.get(record.get("published_by", ""))
        files.append(SharedFileInfo.of(entry, record, can_remove=_may_remove(record, user_id=user_id, admin=admin), publisher=publisher))
    from app.gateway.conversation_snapshots import snapshot_memberships

    marks = await snapshot_memberships(repo, records)
    private = await private_snapshot_origins(request, ((item.path, item.from_thread_id) for item in files))
    for item in files:
        item.snapshot_publication_id = marks.get(item.path)
        if item.from_thread_id in private:
            item.from_thread_id = None
    return SharedFileListResponse(files=files, count=len(entries), truncated=truncated)


@router.post(
    "/api/shared/publish",
    response_model=SharedFileInfo,
    status_code=201,
    responses={200: {"model": SharedFileInfo, "description": "The same bytes were already in that folder of Shared; nothing was copied and this is the entry that holds them."}},
    summary="Publish A File To Shared",
)
@require_permission("threads", "write")
@storage_feature("hm.shared", write=True)
async def publish(body: PublishRequest, request: Request, response: Response) -> SharedFileInfo:
    """Copy one of the caller's files, or one of their conversation's, into Shared.

    The exact bytes are copied and the record says who, when and from where.
    The same bytes already published to that folder, and still there, are
    answered with ``200`` and the entry that holds them: nothing is copied
    and no second record is written. A changed personal source replaces its
    earlier copies, with the latest earlier publication identified in the
    response. Other name collisions use the next free ``_N`` suffix.
    """
    result = await _publish(body, request, response)
    if result.from_thread_id in await private_snapshot_origins(request, [(result.path, result.from_thread_id)]):
        result.from_thread_id = None
    return result


@require_permission("threads", "write")
@storage_feature("hm.shared", write=True, workflow_name="publish")
async def publish_snapshot_file(body: PublishRequest, request: Request, response: Response, generated: DescriptorSource) -> SharedFileInfo:
    """Publish a server-owned descriptor with the standard ordered Shared workflow."""
    return await _publish(body, request, response, generated=generated)


async def _publish(body, request, response, *, generated=None):
    repo = get_shared_publications_repo(request)
    user_id = acting_user_id(request)
    normalized = "/" + body.path.lstrip("/")
    from app.gateway.native_file_sources import native_feature_input

    native = native_feature_input()
    thread_id: str | None = None
    name = Path(normalized).name
    if generated is not None:
        from app.gateway.snapshot_manifest import generated_name

        name = generated_name(normalized) or name
        if not isinstance(generated, DescriptorSource) or generated.name != name or body.thread_id is None:
            raise ValueError("Invalid host-generated publication")
    if generated is not None and generated_name(normalized):
        thread_id, source = validate_thread_id(body.thread_id), generated
    elif normalized.startswith(USER_FILES_VIRTUAL_PREFIX + "/"):
        source = native.source if native is not None else await asyncio.to_thread(_own_file_source, user_id, normalized)
    elif normalized.startswith(_CONVERSATION_PREFIXES):
        if body.thread_id is None:
            raise HTTPException(status_code=400, detail="A conversation's file needs its thread_id")
        try:
            thread_id = validate_thread_id(body.thread_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        # The conversation must be the caller's, and must exist: this hands
        # its bytes to everyone at the company. ``get(user_id=...)`` is the
        # owner-filtered read, not ``check_access``, which also admits a row
        # whose owner is null ("shared / pre-auth data"). For a personal copy
        # that permissiveness is harmless; here it would let any signed-in
        # caller publish a legacy conversation's outputs company-wide.
        if await get_thread_store(request).get(thread_id, user_id=user_id) is None:
            raise HTTPException(status_code=404, detail="Thread not found")
        from app.gateway.agent_conversations import reject_legacy_binding

        await reject_legacy_binding(request, thread_id)
        source = native.source if native is not None else await asyncio.to_thread(_keepable_source, thread_id, normalized, user_id)
        if generated is not None:
            source = generated
    else:
        raise HTTPException(status_code=400, detail=f"Only files under {USER_FILES_VIRTUAL_PREFIX}, {' or '.join(prefix.rstrip('/') for prefix in _CONVERSATION_PREFIXES)} can be published")
    service = current_feature_service(request, "hm.shared")
    if service:
        from deerflow.features.publications import PublicationUnavailable

        try:
            published, record, created = await service.execute(
                "publish",
                repo=repo,
                source=source,
                name=name,
                folder=body.folder,
                thread_id=thread_id,
                source_path=normalized,
                **({"copy_async": native.copy_async, "ordered_copy": native.ordered_copy, "holding_async": native.holding_async, "rollback_async": native.rollback_async} if native is not None else {}),
            )
        except SharedFileError as exc:
            raise HTTPException(400, str(exc)) from None
        except PublicationUnavailable as exc:
            raise HTTPException(503, str(exc)) from None
        response.status_code = 201 if created else 200
        return SharedFileInfo.of(published, record, can_remove=_may_remove(record, user_id=user_id, admin=await is_admin_user(request)), publisher=(await _publisher_names([record])).get(record.get("published_by", "")))
    try:
        folder = normalize_relative_path(body.folder or "", allow_empty=True)
        # The source is preflighted above, but the sandbox writes the
        # person's files and can swap one for a link in between; the digest
        # refuses that the way the copy would, and for the same reason.
        sha256 = await asyncio.to_thread(digest_of, source)
    except SharedFileError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    async with _shared_mutation(repo) as state:
        try:
            candidates = await repo.live_publications_holding(sha256, folder=folder)
        except Exception:
            logger.exception("Could not read the publication records; nothing was shared")
            raise HTTPException(status_code=503, detail="Could not read the publication records; nothing was shared") from None
        for already in candidates:
            # The record says the bytes are there; the directory has the last
            # word, so a file an operator took out or replaced by hand does not
            # count, and the next intact copy does.
            held = await asyncio.to_thread(shared_file_holding, already["path"], sha256)
            if held is not None:
                logger.info("%s is already in Shared as %s; nothing copied", normalized, held.path)
                response.status_code = 200
                names = await _publisher_names([already])
                return SharedFileInfo.of(held, already, can_remove=_may_remove(already, user_id=user_id, admin=await is_admin_user(request)), publisher=names.get(already.get("published_by", "")))

        async def copy_and_record() -> tuple[SharedFile, dict]:
            from deerflow.features.publications import PublicationUnavailable, publish_copy

            try:
                return await publish_copy(repo, state, source, digest=sha256, name=name, folder=folder, user_id=user_id, thread_id=thread_id, source_path=normalized, copy=publish_file, remove=remove_shared_file)
            except SharedFileError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from None
            except SharedPublicationChanged as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from None
            except PublicationUnavailable as exc:
                raise HTTPException(status_code=503, detail=str(exc)) from None

        # A cancelled await does not stop its copy worker. Retain the lock
        # until both the copy and its record (or rollback) have settled.
        published, record = await await_drained(copy_and_record())
    logger.info("Published %s to Shared as %s", normalized, published.path)
    return SharedFileInfo.of(published, record, can_remove=True, publisher=(await _publisher_names([record])).get(user_id))


@router.get("/api/shared/{path:path}", summary="Get One Shared File")
@require_permission("threads", "read")
@storage_feature("hm.shared", write=False)
async def get_shared_file(path: str, request: Request, download: bool = False) -> Response:
    """Stream one published file, inline where the browser can show it.

    Active content (HTML, XHTML, SVG) is always a download, as the artifact
    route does, so nothing published runs in the application origin.
    """
    async with _shared_mutation(get_shared_publications_repo(request)):
        actual = await asyncio.to_thread(_published_file, path)
    return DescriptorFileResponse(actual, download=download)


@router.delete("/api/shared/{path:path}", response_model=RemoveSharedFileResponse, summary="Remove One Shared File")
@require_permission("threads", "delete")
@storage_feature("hm.shared", write=True)
async def remove_shared(path: str, request: Request, expected_publication_id: Annotated[str | None, Query(max_length=128)] = None) -> RemoveSharedFileResponse:
    """Take one file out of Shared. The publisher may, and an admin may; the record stays."""
    repo = get_shared_publications_repo(request)
    user_id = acting_user_id(request)
    service = current_feature_service(request, "hm.shared")
    if service:
        relative = await service.execute("remove", repo=repo, path=path, expected_publication_id=expected_publication_id, admin=await is_admin_user(request))
        return RemoveSharedFileResponse(success=True, message=f"Removed {relative}")
    # The record is keyed by the path the store settled on, not the spelling
    # the caller sent: `/Reports//r.pdf` names the same file as `Reports/r.pdf`
    # and must find the same record, or the publisher is refused their own file
    # and an admin's removal leaves the row live forever.
    try:
        relative = normalize_relative_path(path)
    except SharedFileError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    async with _shared_mutation(repo) as state:

        async def remove_and_record():
            source = await asyncio.to_thread(_published_file, path)
            try:
                observed = await asyncio.to_thread(observed_file, source, use_cache=True)
            except FileNotFoundError:
                raise HTTPException(status_code=404, detail="The file in Company shared is unavailable") from None
            except SharedFileError:
                raise HTTPException(status_code=409, detail="The sharing details for this file in Company shared changed. Refresh before removing it.") from None
            except OSError:
                raise HTTPException(status_code=503, detail="Could not verify this file in Company shared. Nothing was removed.") from None
            try:
                record = await repo.live_publication(relative)
            except Exception:
                raise HTTPException(status_code=503, detail="Could not read the publication record; nothing was removed") from None
            if not observed.matches(record):
                record = None
            current_id = "" if record is None else record["publication_id"]
            if expected_publication_id is not None and expected_publication_id != current_id:
                raise HTTPException(status_code=409, detail="The sharing details for this file in Company shared changed. Refresh before removing it.")
            if not _may_remove(record, user_id=user_id, admin=await is_admin_user(request)):
                raise HTTPException(status_code=403, detail="Only the person who published this, or an admin, can remove it")
            try:
                pending = await asyncio.to_thread(stage_observed, state, relative, current_id or None, observed)
            except SharedPublicationChanged as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from None
            except FileNotFoundError:
                raise HTTPException(status_code=404, detail=f"File not found: {path}") from None
            except Exception:
                logger.exception("Could not stage the Shared removal")
                raise HTTPException(status_code=503, detail="Could not prepare the removal; refresh and retry") from None
            try:
                if record is not None:
                    result = await repo.record_removal(current_id, removed_by=user_id)
                    if result is None:
                        raise SharedFileError("The publication record changed during removal")
                else:
                    await asyncio.to_thread(pending.mark_removed)
                await asyncio.to_thread(pending.finish)
            except Exception:
                logger.exception("Could not settle the Shared removal; recovering its staged bytes")
                await asyncio.to_thread(pending.close)
                try:
                    await _recover_removals(repo, state)
                except Exception:
                    logger.exception("Shared removal remains staged for the next recovery attempt")
                raise HTTPException(status_code=503, detail="Could not complete the removal; refresh to check its outcome") from None
            finally:
                await asyncio.to_thread(pending.close)

        await await_drained(remove_and_record())
    logger.info("Removed %s from Shared", relative)
    return RemoveSharedFileResponse(success=True, message=f"Removed {relative}")
