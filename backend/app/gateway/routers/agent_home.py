"""Direct, attributed host writes for composer uploads and agent Home files."""

import hmac
import io
import json
import tempfile
import unicodedata
from contextlib import asynccontextmanager
from dataclasses import asdict
from typing import Literal

from fastapi import APIRouter, HTTPException, Path, Query, Request, Response
from fastapi.routing import APIRoute
from pydantic import Field, model_validator
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from app.gateway.agent_conversations import execution_for_run, refuse_typing
from app.gateway.auth.config import existing_signing_key, get_auth_config
from app.gateway.authz import require_permission
from app.gateway.conversation_file_import import PresentedFileSelection, SharedPublicationSource, capture_source
from app.gateway.conversation_file_upload import record_source
from app.gateway.refusals import SynthUnavailable, unavailable_response
from app.gateway.routers.agent_instances import _service
from app.gateway.routers.spaces import StrictRequest, _actor
from app.gateway.storage_spaces import require_execution
from app.gateway.synth_files import open_area
from deerflow.access import synths as agent_access
from deerflow.agent_instances import areas, upgrade_move
from deerflow.agent_instances.agent_files import AgentFileRefusal
from deerflow.agent_instances.contract import AgentConflict, AgentDenied
from deerflow.spaces.contract import InvalidPrincipal, Permission, SpaceConflict, SpaceDenied, SpaceNotFound
from deerflow.spaces.file_import import FileImport
from deerflow.spaces.filesystem import FilesystemUnavailable, UnsafeSpacePath
from deerflow.spaces.service import MAX_TRANSFER_BYTES
from deerflow.utils.file_io import await_drained, run_file_io
from deerflow.utils.thread_id import ThreadId


class AgentHomeRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def admitted(request):
            try:
                return await handler(request)
            except (AgentDenied, SynthUnavailable, SpaceNotFound):
                return unavailable_response()
            except InvalidPrincipal:
                raise HTTPException(401, "A current host identity is required") from None
            except SpaceDenied:
                raise HTTPException(403, "You do not have permission to change these files.") from None
            except (AgentConflict, SpaceConflict):
                raise HTTPException(409, "This file request conflicts with the current state.") from None
            except FilesystemUnavailable:
                raise HTTPException(501, "File access is unavailable on this host.") from None
            except ValueError:
                raise HTTPException(400, "The file request is invalid.") from None
            except OSError:
                raise AgentFileRefusal("file-write-failed") from None

        return admitted


router = APIRouter(prefix="/api/agent-instances", tags=["agent-instances"], route_class=AgentHomeRoute)


async def _receipt_id(instance, actor, nonce, *, conversation=None, read_only=False):
    secret = await run_file_io(existing_signing_key) if read_only else (await run_file_io(get_auth_config)).jwt_secret
    return _scoped_receipt(instance, actor, nonce, conversation=conversation, secret=secret) if secret else None


def _scoped_receipt(instance, actor, nonce, *, conversation, secret):
    # The public handle must never be a raw storage ID: a legacy writer can
    # choose its own ID. Bind the original authenticated write to its surface.
    scope = ["agent-file-operation-v1", instance.id, instance.home_id, actor.subject_id, nonce]
    if conversation is not None:
        scope.extend(["conversation", conversation.thread_id, conversation.thread_incarnation])
    else:
        scope.append("home")
    message = json.dumps(scope, separators=(",", ":")).encode()
    return hmac.digest(secret.encode(), message, "sha256").hex()[:32]


def _filename(value):
    if not isinstance(value, str):
        raise AgentFileRefusal("invalid-name")
    name = value.replace("\\", "/").rsplit("/", 1)[-1]
    try:
        length = len(name.encode("utf-8", errors="strict"))
    except UnicodeError:
        raise AgentFileRefusal("invalid-name") from None
    if not 1 <= length <= 255 or name in (".", "..") or any(unicodedata.category(char) == "Cc" for char in name):
        raise AgentFileRefusal("invalid-name")
    return name


class _DrainedUploadFile(UploadFile):
    async def write(self, data):
        if self.size is not None:
            self.size += len(data)
        await await_drained(run_file_io(self.file.write, data))

    async def seek(self, offset):
        await await_drained(run_file_io(self.file.seek, offset))


class _BoundedMultipart(MultiPartParser):
    """Limit each streamed file before spooling; the route owns all closure.

    Starlette's max_part_size limits text fields only. Its raw spool list is
    transferred here so error and cancellation cleanup can drain off-loop too.
    """

    spool_max_size = 1 << 20

    def __init__(self, request):
        super().__init__(request.headers, request.stream(), max_files=1, max_fields=0)
        self.owned_files, self.file_bytes, self.header_bytes = [], 0, 0

    def _header_limit(self, start, end):
        self.header_bytes += end - start
        if self.header_bytes > 16 * 1024:
            raise AgentFileRefusal("invalid-name")

    def on_header_field(self, data, start, end):
        self._header_limit(start, end)
        super().on_header_field(data, start, end)

    def on_header_value(self, data, start, end):
        self._header_limit(start, end)
        super().on_header_value(data, start, end)

    def on_headers_finished(self):
        super().on_headers_finished()
        upload = self._current_part.file
        if upload is not None:
            self.owned_files.append(upload.file)
            self._files_to_close_on_error.remove(upload.file)
            self._current_part.file = _DrainedUploadFile(file=upload.file, size=upload.size, filename=upload.filename, headers=upload.headers)
            _filename(upload.filename)
        if self._current_part.field_name != "file":
            raise AgentFileRefusal("invalid-name")

    def on_part_data(self, data, start, end):
        if self._current_part.file is not None:
            self.file_bytes += end - start
            if self.file_bytes > MAX_TRANSFER_BYTES:
                raise AgentFileRefusal("file-too-large")
        super().on_part_data(data, start, end)


def _close(files):
    for file in files:
        file.close()


@asynccontextmanager
async def _body(request, *, multipart=False):
    parser, spool = None, None
    try:
        if multipart:
            parser = _BoundedMultipart(request)
            try:
                form = await parser.parse()
            except (MultiPartException, ValueError, KeyError):
                raise AgentFileRefusal("invalid-name") from None
            upload = form.get("file")
            if len(form.multi_items()) != 1 or upload is None or not hasattr(upload, "file"):
                raise AgentFileRefusal("invalid-name")
            yield upload.file, parser.file_bytes, _filename(upload.filename)
        else:
            spool = tempfile.SpooledTemporaryFile(max_size=1 << 20, mode="w+b")
            size = 0
            async for chunk in request.stream():
                size += len(chunk)
                if size > MAX_TRANSFER_BYTES:
                    raise AgentFileRefusal("file-too-large")
                await await_drained(run_file_io(spool.write, chunk))
            yield spool, size, None
    except PermissionError:
        raise
    except OSError:
        raise AgentFileRefusal("file-write-failed") from None
    finally:
        owned = parser.owned_files if parser is not None else [spool] if spool is not None else []
        await await_drained(run_file_io(_close, owned))


async def _may_change(request, instance_id, kind, key=None):
    """One place, for a person who may change it now. The change itself asks again."""
    area = await open_area(request, instance_id, kind, key)
    if kind == areas.CONVERSATION:
        # Nothing is added to or taken from an assignment's conversation by hand.
        await refuse_typing(request, key)
    async with area.agents._sf() as session, session.begin():
        await area.admit(session, change=True)
    await require_execution(request.app, instance_id)
    return area


async def _conversation(request, instance_id, thread_id):
    await _may_change(request, instance_id, areas.CONVERSATION, thread_id)
    execution = await execution_for_run(request, thread_id)
    if execution is None or execution.instance.id != instance_id:
        raise SynthUnavailable()
    return execution


def _conversation_admission(execution, operation_id):
    place = areas.Area(execution.authority, execution.instance, execution.requester, execution.home_generation, areas.CONVERSATION, execution.thread_id, execution.thread_incarnation)

    async def admit(session, rows):
        await execution.authority.instances.files.registry.admit_in_session(
            session, actor=execution.instance.principal, requests={execution.instance.home_id: (Permission.READ, execution.home_generation)}, operation_id=(execution.instance.home_id, operation_id)
        )
        await execution.authority.context_admission_in_session(session, execution)
        await place.admission(change=True)(session, rows)

    return admit


def _named(area, path):
    """A path a request names inside a place, as a path of the Home."""
    try:
        return area.inside(path)
    except UnsafeSpacePath:
        raise AgentFileRefusal("invalid-name") from None


def _in_conversation(thread_id, result):
    """A written upload as its conversation's routes name it, and as the synth does."""
    root = areas.root_of(areas.CONVERSATION, thread_id) + "/"
    return {**asdict(result), "path": result.path.removeprefix(root), "sandbox_path": f"{areas.HOME_ROOT}/{result.path}"}


@router.post("/{instance_id}/conversations/{thread_id}/files/operations", status_code=201, name="scoped_conversation_file")
@router.post("/{instance_id}/conversations/{thread_id}/files", status_code=201)
@require_permission("agents", "write")
@require_permission("threads", "write")
@require_permission("agents", "read")
async def conversation_file(instance_id: str, thread_id: ThreadId, request: Request, operation_id: str = Query(pattern=r"^[0-9a-f]{32}$")):
    service = await _service(request)
    await _conversation(request, instance_id, thread_id)
    async with _body(request, multipart=True) as (content, size, name):
        execution = await _conversation(request, instance_id, thread_id)
        if request.scope["route"].name == "scoped_conversation_file":
            operation_id = await _receipt_id(execution.instance, execution.requester, operation_id, conversation=execution)
        result = await service.agent_files.apply(
            instance=execution.instance,
            requester=execution.requester,
            operation_id=operation_id,
            action="put",
            path=f"{areas.root_of(areas.CONVERSATION, thread_id)}/uploads/{name}",
            content=content,
            size=size,
            admission=_conversation_admission(execution, operation_id),
        )
        return _in_conversation(thread_id, result)


class HomeFileSelection(PresentedFileSelection):
    acknowledge_disclosure: bool = False


@require_permission("threads", "write")
@require_permission("agents", "read")
async def import_into_home(*, request: Request, instance_id, thread_id, operation_id, source, acknowledge_disclosure=False, capture=None):
    service = await _service(request)
    execution = await _conversation(request, instance_id, thread_id)
    if capture is None:
        captured = await capture_source(request, source, maximum_bytes=MAX_TRANSFER_BYTES, home_destination=instance_id, acknowledge_disclosure=acknowledge_disclosure)
    else:
        captured = await capture(request, source, maximum_bytes=MAX_TRANSFER_BYTES)
    name = _filename(captured.name)
    if name != captured.name:
        raise AgentFileRefusal("invalid-name")
    secret = (await run_file_io(get_auth_config)).jwt_secret
    scoped_id = _scoped_receipt(execution.instance, execution.requester, operation_id, conversation=execution, secret=secret)
    # The destination's administrator may read the request. Only the selecting
    # human knows the origin of a private attachment; keep its identity opaque
    # and unique to this operation even where two imports select the same file.
    secret_input = json.dumps(["home-file-import-v1", scoped_id, source.model_dump(mode="json")], sort_keys=True, separators=(",", ":"))
    origin = FileImport(binding=hmac.digest(secret.encode(), secret_input.encode(), "sha256").hex(), publication_id=source.publication_id if isinstance(source, SharedPublicationSource) else None)
    destination_admission = _conversation_admission(execution, scoped_id)
    await record_source(request, thread_id, source)

    async def admit(session, rows):
        await destination_admission(session, rows)
        await captured.admit_home_publication(session)

    result = await service.agent_files.apply(
        instance=execution.instance,
        requester=execution.requester,
        operation_id=scoped_id,
        action="put",
        path=f"{areas.root_of(areas.CONVERSATION, thread_id)}/uploads/{name}",
        content=io.BytesIO(captured.content),
        size=len(captured.content),
        admission=admit,
        read_later=captured.source_spaces,
        file_import=origin,
    )
    return {"filename": result.path.rsplit("/", 1)[-1], "size": result.size, "sha256": result.sha256, "virtual_path": f"{areas.HOME_ROOT}/{result.path}"}


@router.post("/{instance_id}/conversations/{thread_id}/files/from-conversation", status_code=201)
@require_permission("agents", "write")
@require_permission("threads", "write")
@require_permission("agents", "read")
async def import_conversation_file(instance_id: str, thread_id: ThreadId, body: HomeFileSelection, request: Request, operation_id: str = Query(pattern=r"^[0-9a-f]{32}$")):
    return await import_into_home(request=request, instance_id=instance_id, thread_id=thread_id, operation_id=operation_id, source=body.as_source(), acknowledge_disclosure=body.acknowledge_disclosure)


@router.get("/{instance_id}/home/operations/{operation_id}")
@require_permission("agents", "write")
@require_permission("agents", "read")
async def home_operation(instance_id: str, request: Request, response: Response, operation_id: str = Path(pattern=r"^[0-9a-f]{32}$")):
    response.headers["Cache-Control"] = "private, no-store"
    service = await _service(request)
    area = await open_area(request, instance_id, areas.LIBRARY)
    if not agent_access.manages(area.instance.access):
        async with service._sf() as session:
            raise await areas.not_owner(session, area.instance)
    receipt_id = await _receipt_id(area.instance, area.person, operation_id, read_only=True)
    if receipt_id is None:
        return {"status": "unknown"}
    return await service.agent_files.status(instance=area.instance, requester=area.person, generation=area.home_generation, operation_id=receipt_id)


@router.get("/{instance_id}/conversations/{thread_id}/files/operations/{operation_id}")
@require_permission("threads", "write")
@require_permission("agents", "read")
async def conversation_file_operation(instance_id: str, thread_id: ThreadId, filename: str, request: Request, response: Response, operation_id: str = Path(pattern=r"^[0-9a-f]{32}$")):
    response.headers["Cache-Control"] = "private, no-store"
    service = await _service(request)
    actor = await _actor(request)
    authority = getattr(request.app.state, "agent_conversations", None)
    if authority is None or await authority.binding(thread_id) != instance_id:
        raise SynthUnavailable()
    conversation = await authority.inspection(actor=actor, thread_id=thread_id)
    instance = conversation.instance
    if instance.id != instance_id:
        raise SynthUnavailable()
    await upgrade_move.require_moved(service.files, instance)
    if instance.status != "active" or _filename(filename) != filename:
        return {"status": "unknown"}
    receipt_id = await _receipt_id(instance, actor, operation_id, conversation=conversation, read_only=True)
    if receipt_id is None:
        return {"status": "unknown"}
    return await service.agent_files.status(instance=instance, requester=actor, generation=conversation.home_generation, operation_id=receipt_id, upload_name=filename, conversation=conversation)


@router.put("/{instance_id}/home/operations/content", name="scoped_home_content")
@router.put("/{instance_id}/home/content")
@require_permission("agents", "write")
@require_permission("agents", "read")
async def home_content(instance_id: str, request: Request, path: str, operation_id: str = Query(pattern=r"^[0-9a-f]{32}$"), expected_sha256: str | None = Query(default=None, pattern=r"^[0-9a-f]{64}$")):
    await _may_change(request, instance_id, areas.LIBRARY)
    async with _body(request) as (content, size, _name):
        area = await _may_change(request, instance_id, areas.LIBRARY)
        if request.scope["route"].name == "scoped_home_content":
            operation_id = await _receipt_id(area.instance, area.person, operation_id)
        result = await area.agents.agent_files.apply(
            instance=area.instance, requester=area.person, operation_id=operation_id, action="put", path=_named(area, path), content=content, size=size, expected_sha256=expected_sha256, admission=area.admission(change=True)
        )
        return {**asdict(result), "path": area.relative(result.path)}


class FileAction(StrictRequest):
    operation_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    action: Literal["mkdir", "rename", "remove"]
    path: str
    destination: str | None = None

    @model_validator(mode="after")
    def destination_for_rename(self):
        if (self.action == "rename" and self.destination is None) or (self.action != "rename" and "destination" in self.model_fields_set):
            raise ValueError("Only a rename requires a destination")
        return self


@router.post("/{instance_id}/home/operations", name="scoped_home_files")
@router.post("/{instance_id}/home/files")
@require_permission("agents", "write")
@require_permission("agents", "read")
async def home_files(instance_id: str, body: FileAction, request: Request):
    area = await _may_change(request, instance_id, areas.LIBRARY)
    operation_id = await _receipt_id(area.instance, area.person, body.operation_id) if request.scope["route"].name == "scoped_home_files" else body.operation_id
    result = await area.agents.agent_files.apply(
        instance=area.instance,
        requester=area.person,
        admission=area.admission(change=True),
        operation_id=operation_id,
        action=body.action,
        path=_named(area, body.path),
        destination=_named(area, body.destination) if body.destination is not None else None,
    )
    return {"complete": True, "path": area.relative(result.path)}
