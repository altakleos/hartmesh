"""Download all my data: the caller's own export, from their own browser session.

There is no user id anywhere in these routes: every one acts for the person
the session belongs to, so an administrator, a personal access token or an
internal caller cannot start, follow or download anyone's export
(``require_session_source``), and a person turned off cannot start one.
The archive and its limits are ``app.gateway.account_export``.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse, StreamingResponse

from app.gateway.account_export import AccountExportService, ExportAccessChanged, ExportRefused
from app.gateway.auth.mode import require_live_account
from app.gateway.routers.auth import require_session_source
from deerflow.utils.file_io import await_drained, run_file_io

router = APIRouter(prefix="/api/account/export", tags=["account-export"], dependencies=[Depends(require_session_source)])

_CHUNK_BYTES = 1024 * 1024


def _service(request: Request) -> AccountExportService:
    service = getattr(request.app.state, "account_export", None)
    if service is None:
        # More than one Gateway process serves this deployment (``runs_in_this_process``).
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Downloading all your data is not available on this deployment")
    return service


def _person(request: Request) -> Any:
    user = getattr(request.state, "user", None)
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required")
    require_live_account(user)
    return user


@router.post("", status_code=status.HTTP_202_ACCEPTED)
async def start_export(request: Request) -> Any:
    """Start preparing the caller's export, or answer with the one they already have."""
    person = _person(request)
    from app.gateway.native_file_sources import NativeFileSources
    from app.gateway.routers.spaces import _ERRORS, _http_error
    from deerflow.spaces.contract import PrincipalRef
    from deerflow.spaces.facade import storage_actor_scope

    sources = None
    if getattr(request.app.state, "storage_spaces_enabled", False) is True:
        actor = PrincipalRef("human", str(person.id))
        try:
            with storage_actor_scope(actor):
                sources = await NativeFileSources.prepare(request, actor)
        except _ERRORS as exc:
            raise _http_error(exc) from None
    service = _service(request)
    try:
        for _ in range(2):
            job = service.start(person, native_sources=sources)
            document = job.document()
            if await service.retain_synth_access(job):
                return document
    except ExportRefused as exc:
        return JSONResponse(status_code=status.HTTP_429_TOO_MANY_REQUESTS, content={"detail": exc.detail, "code": exc.code}, headers={"Retry-After": "60"})
    raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=ExportAccessChanged().detail)


@router.get("")
async def export_status(request: Request) -> Any:
    """How the caller's export is going, and its parts once ready."""
    person = _person(request)
    service = _service(request)
    job = service.status(str(person.id))
    if job is not None:
        document = job.document()
        if await service.retain_synth_access(job):
            return document
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No export in progress")


class _PartResponse(StreamingResponse):
    """A part's download, which ends the download however the response ends, even before its first byte."""

    def __init__(self, content: Any, *, finish, validate, **kwargs: Any) -> None:
        super().__init__(content, **kwargs)
        self._finish = finish
        self._validate = validate

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        try:
            await self._validate()
            await super().__call__(scope, receive, send)
        finally:
            await self._finish()


@router.get("/parts/{number}")
async def download_part(number: int, request: Request) -> StreamingResponse:
    """One part of the caller's prepared export; it can be downloaded again until the export is deleted."""
    person = _person(request)
    service = _service(request)
    download = service.open_part(str(person.id), number)
    if download is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No such part to download")
    handle = None
    complete = finished = False

    async def validate():
        from app.gateway.chat_files import files_unavailable
        from app.gateway.routers.spaces import _ERRORS, _http_error
        from deerflow.spaces.backings import BackingUnavailable

        try:
            await service.validate_download(download.job)
        except ExportAccessChanged as exc:
            raise HTTPException(status_code=409, detail=exc.detail) from None
        except BackingUnavailable:
            raise files_unavailable("space-unverified") from None
        except _ERRORS as exc:
            raise _http_error(exc) from None

    def open_owned():
        nonlocal handle
        handle = download.path.open("rb")

    async def finish():
        nonlocal finished
        if not finished:
            finished = True
            try:
                if handle is not None:
                    await await_drained(run_file_io(handle.close))
            finally:
                service.close_part(download, complete=complete)

    try:
        await validate()
        await await_drained(run_file_io(open_owned))
        await validate()
    except BaseException as exc:
        await finish()
        if isinstance(exc, FileNotFoundError):
            # Deleted since it was found: discarded, or its time ran out.
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No such part to download") from None
        raise

    async def _stream():
        nonlocal complete

        def current():
            job = download.job
            enabled = getattr(request.app.state, "storage_spaces_enabled", False) is True
            return service.status(job.user_id) is job and not job.cancel.is_set() and enabled == (job.native_sources is not None)

        while current():
            chunk = await await_drained(run_file_io(handle.read, _CHUNK_BYTES))
            if not current():
                return
            if not chunk:
                complete = True
                return
            if not await service.retain_synth_access(download.job) or not current():
                return
            yield chunk

    count = len(download.job.parts)
    stamp = datetime.now(UTC).strftime("%Y-%m-%d")
    suffix = f"-part-{number}-of-{count}" if count > 1 else ""
    return _PartResponse(
        _stream(),
        finish=finish,
        validate=validate,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="account-export-{stamp}{suffix}.zip"',
            "Content-Length": str(download.size),
            "Cache-Control": "no-store",
        },
    )


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
async def discard_export(request: Request) -> Response:
    """Stop the caller's export if it is being prepared, and delete it."""
    person = _person(request)
    _service(request).discard(str(person.id))
    return Response(status_code=status.HTTP_204_NO_CONTENT)
