"""A synth's files for people: one conversation's, one assignment's, and what each person may take back.

Every route names one place, meets its rule and is confined to it. Accepting an
interrupted change works by the same rules, whoever began the change.
"""

import io
import logging
import stat
from pathlib import PurePosixPath

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import Field

from app.gateway.authz import require_permission
from app.gateway.conversation_file_import import SynthFileSource
from app.gateway.refusals import SynthUnavailable
from app.gateway.routers._file_http import acting_user_id
from app.gateway.routers.agent_home import AgentHomeRoute, _conversation, _conversation_admission, _filename, _may_change, _named, _receipt_id
from app.gateway.routers.files import UserFileInfo
from app.gateway.routers.spaces import StrictRequest, _actor
from app.gateway.storage_features import current_feature_service, storage_feature
from app.gateway.storage_spaces import require_execution
from app.gateway.synth_files import AreaFileResponse, authority_of, list_area, open_area, pinned_file, read_area, stat_area
from deerflow.access import files as files_access
from deerflow.agent_instances import areas, file_recovery, library, library_save
from deerflow.agent_instances.agent_files import AgentFileRefusal
from deerflow.files import UserFileError, keep_file
from deerflow.files.store import DescriptorSource
from deerflow.spaces.contract import SpaceDenied
from deerflow.spaces.filesystem import UnsafeSpacePath
from deerflow.utils.file_io import await_drained, run_file_io
from deerflow.utils.thread_id import ThreadId

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/agent-instances", tags=["agent-instances"], route_class=AgentHomeRoute)

OPERATION = r"^[0-9a-f]{32}$"


class FileName(StrictRequest):
    operation_id: str = Field(pattern=OPERATION)
    path: str = Field(min_length=1, max_length=4096)


async def _listing(response, area, path, limit):
    response.headers["cache-control"] = "private, no-store"
    files, truncated = await list_area(area, path, limit)
    return {"files": files, "truncated": truncated}


async def _receipt(area, operation_id):
    return await _receipt_id(area.instance, area.person, operation_id, conversation=area if area.kind == areas.CONVERSATION else None)


@router.get("/{instance_id}/conversations/{thread_id}/files")
@require_permission("threads", "read")
@require_permission("agents", "read")
async def conversation_files(instance_id: str, thread_id: ThreadId, request: Request, response: Response, path: str = "", limit: int = Query(200, ge=1, le=500)):
    return await _listing(response, await open_area(request, instance_id, areas.CONVERSATION, thread_id), path, limit)


@router.get("/{instance_id}/conversations/{thread_id}/files/content")
@require_permission("threads", "read")
@require_permission("agents", "read")
async def conversation_file_content(instance_id: str, thread_id: ThreadId, path: str, request: Request, download: bool = False):
    return AreaFileResponse(await open_area(request, instance_id, areas.CONVERSATION, thread_id), path, download)


@router.post("/{instance_id}/conversations/{thread_id}/files/remove")
@require_permission("agents", "write")
@require_permission("threads", "write")
@require_permission("agents", "read")
async def remove_conversation_file(instance_id: str, thread_id: ThreadId, body: FileName, request: Request):
    area = await _may_change(request, instance_id, areas.CONVERSATION, thread_id)
    receipt = await _receipt(area, body.operation_id)
    result = await area.agents.agent_files.apply(instance=area.instance, requester=area.person, operation_id=receipt, action="remove", path=_named(area, body.path), admission=area.admission(change=True))
    return {"complete": True, "path": area.relative(result.path)}


@router.post("/{instance_id}/conversations/{thread_id}/files/from-library", status_code=201)
@require_permission("agents", "write")
@require_permission("threads", "write")
@require_permission("agents", "read")
async def copy_from_library(instance_id: str, thread_id: ThreadId, body: FileName, request: Request):
    execution = await _conversation(request, instance_id, thread_id)
    source = await open_area(request, instance_id, areas.LIBRARY)
    name = _filename(PurePosixPath(body.path).name)
    payload, _ = await read_area(source, body.path)
    receipt = await _receipt_id(execution.instance, execution.requester, body.operation_id, conversation=execution)
    result = await source.agents.agent_files.apply(
        instance=execution.instance,
        requester=execution.requester,
        operation_id=receipt,
        action="put",
        path=f"{areas.root_of(areas.CONVERSATION, thread_id)}/uploads/{name}",
        content=io.BytesIO(payload),
        size=len(payload),
        admission=_conversation_admission(execution, receipt),
    )
    return {"filename": PurePosixPath(result.path).name, "size": result.size, "sha256": result.sha256, "virtual_path": f"{areas.HOME_ROOT}/{result.path}"}


@router.get("/{instance_id}/work/{work_id}/files")
@require_permission("agents", "read")
async def assignment_files(instance_id: str, work_id: str, request: Request, response: Response, path: str = "", limit: int = Query(200, ge=1, le=500)):
    return await _listing(response, await open_area(request, instance_id, areas.ASSIGNMENT, work_id), path, limit)


@router.get("/{instance_id}/work/{work_id}/files/content")
@require_permission("agents", "read")
async def assignment_file_content(instance_id: str, work_id: str, path: str, request: Request, download: bool = False):
    return AreaFileResponse(await open_area(request, instance_id, areas.ASSIGNMENT, work_id), path, download)


@router.get("/{instance_id}/before-upgrade/files")
@require_permission("agents", "read")
async def earlier_files(instance_id: str, request: Request, response: Response, path: str = "", limit: int = Query(200, ge=1, le=500)):
    return await _listing(response, await open_area(request, instance_id, areas.BEFORE_UPGRADE), path, limit)


@router.get("/{instance_id}/before-upgrade/files/content")
@require_permission("agents", "read")
async def earlier_file_content(instance_id: str, path: str, request: Request, download: bool = False):
    return AreaFileResponse(await open_area(request, instance_id, areas.BEFORE_UPGRADE), path, download)


@router.post("/{instance_id}/before-upgrade/files/remove")
@require_permission("agents", "write")
@require_permission("agents", "read")
async def remove_earlier_file(instance_id: str, body: FileName, request: Request):
    """Take one earlier file away, or a folder of them with everything in it."""
    area = await _may_change(request, instance_id, areas.BEFORE_UPGRADE)
    target, receipt = _named(area, body.path), await _receipt(area, body.operation_id)
    result = await area.agents.agent_files.apply(instance=area.instance, requester=area.person, operation_id=receipt, action="remove", path=target, tree=True, admission=area.admission(change=True))
    return {"complete": True, "path": area.relative(result.path)}


@router.post("/{instance_id}/library/remove-mine")
@require_permission("agents", "write")
@require_permission("agents", "read")
async def remove_mine(instance_id: str, body: FileName, request: Request):
    """A person takes back a library file they saved, whoever owns the synth, and if nobody does."""
    area = (await open_area(request, instance_id, areas.LIBRARY)).member()
    target, receipt = _named(area, body.path), await _receipt(area, body.operation_id)
    async with area.agents._sf() as session, session.begin():
        await area.admit(session, change=True)
    if not await area.agents.agent_files.recorded(area.instance, receipt):
        metadata = await stat_area(area, body.path)
        # A folder can hold files that others saved.
        if not stat.S_ISREG(metadata.st_mode):
            raise areas.not_yours(body.path)

    async def mine(session):
        record = await library.own(session, area.instance.id, body.path)
        if not files_access.saved_by(record, area.person.subject_id):
            raise areas.not_yours(body.path)

    result = await area.agents.agent_files.apply(instance=area.instance, requester=area.person, operation_id=receipt, action="remove", path=target, admission=area.admission(change=True), guard=mine)
    return {"complete": True, "path": area.relative(result.path)}


class SaveToLibrary(FileName):
    library_path: str | None = Field(default=None, min_length=1, max_length=1024)


async def _may_save(area, session):
    row = await area.admit(session)
    if row.status != "active":
        raise await areas.paused(session, row)


def _saving(area):
    """The rule of the place a file is saved from, for every transaction of the save, and the synth active."""

    async def admit(session, rows):
        home = rows.get(area.instance.home_id)
        if home is None or home[0].generation != area.home_generation:
            raise SpaceDenied("These files changed place; open them again")
        await _may_save(area, session)

    return admit


async def _save(request, area, body, record):
    """One host save into the library from the place a route names."""
    try:
        source = area.inside(body.path)
    except UnsafeSpacePath:
        raise areas.not_in_folder(area.instance.name, body.path) from None
    async with area.agents._sf() as session, session.begin():
        await _may_save(area, session)
    await require_execution(request.app, area.instance.id)
    receipt = await _receipt(area, body.operation_id)
    saved = await library_save.save(area.agents, instance=area.instance, requester=area.person, operation_id=receipt, source=source, record=record, admission=_saving(area), library_path=body.library_path, reader=area.reader)
    logger.info("A file of synth %s was saved to its library", area.instance.id)
    return saved.answer()


@router.post("/{instance_id}/conversations/{thread_id}/files/save-to-library", status_code=201)
@require_permission("agents", "write")
@require_permission("threads", "read")
@require_permission("agents", "read")
async def save_conversation_file(instance_id: str, thread_id: ThreadId, body: SaveToLibrary, request: Request):
    """A participant gives everyone with access a copy of one file of this conversation."""
    area = await open_area(request, instance_id, areas.CONVERSATION, thread_id)
    return await _save(request, area, body, library.LibraryFile(area.person.subject_id, "conversation", thread_id))


@router.post("/{instance_id}/work/{work_id}/files/save-to-library", status_code=201)
@require_permission("agents", "write")
@require_permission("agents", "read")
async def save_assignment_file(instance_id: str, work_id: str, body: SaveToLibrary, request: Request):
    area = await open_area(request, instance_id, areas.ASSIGNMENT, work_id)
    return await _save(request, area, body, library.LibraryFile(area.person.subject_id, "assignment", work_id))


@router.post("/{instance_id}/before-upgrade/files/save-to-library", status_code=201)
@require_permission("agents", "write")
@require_permission("agents", "read")
async def save_earlier_file(instance_id: str, body: SaveToLibrary, request: Request):
    """The owner gives everyone with access a copy of an earlier file or folder; the original stays."""
    area = await open_area(request, instance_id, areas.BEFORE_UPGRADE)
    return await _save(request, area, body, library.LibraryFile(area.person.subject_id, "before-upgrade"))


class CopyToMyFiles(StrictRequest):
    source: SynthFileSource
    folder: str | None = Field(default=None, max_length=1024)


@router.post("/{instance_id}/files/copy-to-my-files", response_model=UserFileInfo, status_code=201)
@require_permission("threads", "write")
@require_permission("threads", "read")
@require_permission("agents", "read")
async def copy_to_my_files(instance_id: str, body: CopyToMyFiles, request: Request) -> UserFileInfo:
    """Copy a file of a synth into the caller's own files. The synth sees nothing of them."""
    if body.source.instance_id != instance_id:
        raise SynthUnavailable()
    kind, key = body.source.place()
    area = await open_area(request, instance_id, kind, key)
    # The caller's rule is met, and the file held, before their own storage is touched.
    async with pinned_file(area, body.source.path) as source:
        kept = await _keep(request=request, source=source, folder=body.folder)
    logger.info("Kept a file of synth %s as %s", instance_id, kept.path)
    return kept


@storage_feature("hm.my-files", write=True)
async def _keep(request: Request, source: DescriptorSource, folder: str | None) -> UserFileInfo:
    try:
        service = current_feature_service(request, "hm.my-files")
        if service:
            return UserFileInfo.of(await service.execute("keep", source=source, name=source.name, folder=folder))
        return UserFileInfo.of(await await_drained(run_file_io(lambda: keep_file(acting_user_id(request), source, name=source.name, folder=folder))))
    except UserFileError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


class AcceptFiles(StrictRequest):
    operation_id: str = Field(pattern=OPERATION)
    generation: int = Field(ge=1)
    acknowledge_uncertain_outcome: bool


@router.get("/{instance_id}/files/recovery")
@require_permission("agents", "read")
async def pending_changes(instance_id: str, request: Request, response: Response):
    response.headers["cache-control"] = "private, no-store"
    authority = await authority_of(request)
    return {"operations": await file_recovery.pending(authority, actor=await _actor(request), instance_id=instance_id)}


@router.post("/{instance_id}/files/recovery")
@require_permission("agents", "write")
@require_permission("agents", "read")
async def accept_change(instance_id: str, body: AcceptFiles, request: Request):
    if body.acknowledge_uncertain_outcome is not True:
        raise HTTPException(400, "Accepting the files as they are must be acknowledged")
    authority = await authority_of(request)
    if not await file_recovery.accept(authority, actor=await _actor(request), instance_id=instance_id, operation_id=body.operation_id, generation=body.generation):
        raise AgentFileRefusal("not-found")
    return {"complete": True, "resolution": "owner-accepted-current-state"}
