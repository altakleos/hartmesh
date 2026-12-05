"""Regression anchor: uploads router must not block the event loop."""

from __future__ import annotations

import asyncio
from io import BytesIO
from pathlib import Path, PurePosixPath
from types import SimpleNamespace

import pytest
from _router_auth_helpers import call_unwrapped
from fastapi import HTTPException, UploadFile

from app.gateway.routers import uploads
from deerflow.runtime.user_context import get_effective_user_id
from deerflow.uploads.manager import ensure_uploads_dir, get_uploads_dir

pytestmark = pytest.mark.asyncio


class _SandboxRecorder:
    def __init__(self) -> None:
        self.updates: list[tuple[str, bytes]] = []

    def update_file(self, path: str, content: bytes) -> None:
        self.updates.append((path, content))


class _MountedProvider:
    uses_thread_data_mounts = True

    def acquire(self, thread_id: str | None = None, *, user_id: str | None = None) -> str:
        raise AssertionError("mounted upload path must not acquire a sandbox")

    async def acquire_async(self, thread_id: str | None = None, *, user_id: str | None = None) -> str:
        raise AssertionError("mounted upload path must not acquire a sandbox")

    def get(self, sandbox_id: str):
        raise AssertionError("mounted upload path must not read a sandbox")


class _RemoteProvider:
    uses_thread_data_mounts = False

    def __init__(self) -> None:
        self.sandbox = _SandboxRecorder()
        self.acquire_async_calls: list[tuple[str | None, str | None]] = []

    def acquire(self, thread_id: str | None = None, *, user_id: str | None = None) -> str:
        raise AssertionError("upload route should use acquire_async")

    async def acquire_async(self, thread_id: str | None = None, *, user_id: str | None = None) -> str:
        self.acquire_async_calls.append((thread_id, user_id))
        return "remote-sandbox"

    def get(self, sandbox_id: str):
        if sandbox_id == "remote-sandbox":
            return self.sandbox
        return None


def _reset_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEER_FLOW_HOME", str(tmp_path))

    import deerflow.config.paths as paths_mod

    monkeypatch.setattr(paths_mod, "_paths", None)


async def _thread_uploads_dir(thread_id: str, *, user_id: str | None = None) -> Path:
    user_id = user_id or get_effective_user_id()
    return await asyncio.to_thread(ensure_uploads_dir, thread_id, user_id=user_id)


async def test_upload_endpoint_mounted_provider_does_not_block_event_loop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _reset_paths(tmp_path, monkeypatch)
    provider = _MountedProvider()
    monkeypatch.setattr(uploads, "get_sandbox_provider", lambda: provider)

    result = await call_unwrapped(
        uploads.upload_files,
        "t-mounted",
        request=None,
        files=[UploadFile(filename="notes.txt", file=BytesIO(b"hello uploads"))],
        config=SimpleNamespace(),
    )

    user_id = get_effective_user_id()
    target = await asyncio.to_thread(lambda: get_uploads_dir("t-mounted", user_id=user_id) / "notes.txt")
    assert result.success is True
    assert result.files[0].filename == "notes.txt"
    assert await asyncio.to_thread(target.read_bytes) == b"hello uploads"


async def test_unsafe_filename_is_reported_as_skipped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A rejected filename must reach the caller in ``skipped_files`` (#7160)."""
    _reset_paths(tmp_path, monkeypatch)
    monkeypatch.setattr(uploads, "get_sandbox_provider", lambda: _MountedProvider())

    result = await call_unwrapped(
        uploads.upload_files,
        "t-unsafe-mixed",
        request=None,
        files=[
            UploadFile(filename="ok.txt", file=BytesIO(b"kept document")),
            UploadFile(filename="bad\x00name.txt", file=BytesIO(b"dropped document")),
        ],
        config=SimpleNamespace(),
    )

    # A mixed batch still succeeds because a file was stored; the dropped name
    # is visible in skipped_files instead of disappearing.
    assert result.success is True
    assert [item.filename for item in result.files] == ["ok.txt"]
    assert result.skipped_files == ["bad\x00name.txt"]
    assert "skipped 1 unsafe file(s)" in result.message
    user_id = get_effective_user_id()
    listing = await asyncio.to_thread(lambda: sorted(path.name for path in get_uploads_dir("t-unsafe-mixed", user_id=user_id).iterdir()))
    assert listing == ["ok.txt"]


async def test_all_unsafe_filenames_report_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every file rejected means ``success: false``: the #7122 frontend gate
    blocks the chat send on that, so a silent ``success: true`` here let a
    message go out without any of the requested attachments."""
    _reset_paths(tmp_path, monkeypatch)
    monkeypatch.setattr(uploads, "get_sandbox_provider", lambda: _MountedProvider())

    result = await call_unwrapped(
        uploads.upload_files,
        "t-unsafe-all",
        request=None,
        files=[
            UploadFile(filename="bad\x00one.txt", file=BytesIO(b"dropped one")),
            UploadFile(filename="bad\x00two.txt", file=BytesIO(b"dropped two")),
        ],
        config=SimpleNamespace(),
    )

    assert result.success is False
    assert result.files == []
    assert result.skipped_files == ["bad\x00one.txt", "bad\x00two.txt"]


async def test_unnamed_part_is_reported_as_skipped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A multipart part with an empty filename must not vanish silently (#7160)."""
    _reset_paths(tmp_path, monkeypatch)
    monkeypatch.setattr(uploads, "get_sandbox_provider", lambda: _MountedProvider())

    result = await call_unwrapped(
        uploads.upload_files,
        "t-unnamed-part",
        request=None,
        files=[
            UploadFile(filename="", file=BytesIO(b"dropped part")),
            UploadFile(filename="ok.txt", file=BytesIO(b"kept document")),
        ],
        config=SimpleNamespace(),
    )

    assert result.success is True
    assert [item.filename for item in result.files] == ["ok.txt"]
    assert result.skipped_files == ["(unnamed file)"]


@pytest.mark.parametrize(
    "filename", [".upload-notes.part", r"folder\.upload-notes.part", r"C:\users\.upload-notes.part", ".upload-notes.part.", ".upload-notes.part ", r"folder\.upload-notes.part. ", ".UPLOAD-NOTES.PART", r"folder\.Upload-NoTeS.Part ."]
)
async def test_reserved_name_rejects_batch_without_blocking_or_writing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, filename: str) -> None:
    # Emulate Linux parsing of the multipart name while keeping disk paths native.
    monkeypatch.setattr(uploads, "Path", lambda value: PurePosixPath(value) if value == filename else Path(value))
    _reset_paths(tmp_path, monkeypatch)
    uploads_dir = await _thread_uploads_dir("t-reserved")
    existing = uploads_dir / "existing.txt"
    await asyncio.to_thread(existing.write_bytes, b"existing document")
    monkeypatch.setattr(uploads, "get_sandbox_provider", lambda: _MountedProvider())

    with pytest.raises(HTTPException) as exc_info:
        await call_unwrapped(
            uploads.upload_files,
            "t-reserved",
            request=None,
            files=[
                UploadFile(filename="normal.txt", file=BytesIO(b"normal document")),
                UploadFile(filename=filename, file=BytesIO(b"reserved document")),
            ],
            config=SimpleNamespace(),
        )

    assert exc_info.value.status_code == 400
    assert "reserved upload staging" in exc_info.value.detail
    assert await asyncio.to_thread(lambda: sorted(path.name for path in uploads_dir.iterdir())) == ["existing.txt"]
    assert await asyncio.to_thread(existing.read_bytes) == b"existing document"


async def test_upload_endpoint_remote_provider_syncs_without_blocking_event_loop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _reset_paths(tmp_path, monkeypatch)
    provider = _RemoteProvider()
    monkeypatch.setattr(uploads, "get_sandbox_provider", lambda: provider)
    monkeypatch.setattr(uploads, "get_effective_user_id", lambda: "owner-upload")

    result = await call_unwrapped(
        uploads.upload_files,
        "t-remote",
        request=None,
        files=[UploadFile(filename="report.txt", file=BytesIO(b"remote bytes"))],
        config=SimpleNamespace(),
    )

    assert result.success is True
    assert provider.acquire_async_calls == [("t-remote", "owner-upload")]
    assert provider.sandbox.updates == [("/mnt/user-data/uploads/report.txt", b"remote bytes")]


async def test_list_uploaded_files_does_not_block_event_loop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _reset_paths(tmp_path, monkeypatch)
    uploads_dir = await _thread_uploads_dir("t-list")
    await asyncio.to_thread((uploads_dir / "notes.txt").write_bytes, b"hello")

    result = await call_unwrapped(uploads.list_uploaded_files, "t-list", request=None)

    assert result.count == 1
    assert result.files[0].filename == "notes.txt"
    assert result.files[0].size == len(b"hello")


async def test_delete_uploaded_file_does_not_block_event_loop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _reset_paths(tmp_path, monkeypatch)
    uploads_dir = await _thread_uploads_dir("t-delete")
    target = uploads_dir / "notes.txt"
    await asyncio.to_thread(target.write_bytes, b"delete me")

    result = await call_unwrapped(uploads.delete_uploaded_file, "t-delete", "notes.txt", request=None)

    assert result == {"success": True, "message": "Deleted notes.txt"}
    assert not await asyncio.to_thread(target.exists)


@pytest.mark.parametrize("malformed", [True, False])
async def test_queue_parser_enforces_limits_and_closes_partial_spools_off_loop(monkeypatch, malformed):
    import tempfile
    import threading

    from fastapi import Request
    from starlette import formparsers

    from app.gateway.run_inputs import _queue_form

    closed = []

    class Spool(tempfile.SpooledTemporaryFile):
        def close(self):
            closed.append(threading.get_ident())
            return super().close()

    monkeypatch.setattr(formparsers, "SpooledTemporaryFile", Spool)
    loop_thread = threading.get_ident()
    boundary = b'--queue\r\nContent-Disposition: form-data; name="files"; filename="a.txt"\r\n\r\n'
    packet = boundary + (b"ok\r\n" + boundary if malformed else b"oversized")
    sent = False

    async def receive():
        nonlocal sent
        assert not sent, "Refuse the oversized part before reading the rest of the request"
        sent = True
        return {"type": "http.request", "body": packet, "more_body": True}

    req = Request({"type": "http", "headers": [(b"content-type", b"multipart/form-data; boundary=queue")]}, receive=receive)
    with pytest.raises(HTTPException) as error:
        async with _queue_form(req, SimpleNamespace(max_files=1, max_total_size=100, max_file_size=4)):
            pytest.fail("Invalid queue data reached file ingestion")
    assert error.value.status_code == 413
    assert closed and loop_thread not in closed


async def test_incomplete_queue_form_cannot_submit_only_its_first_file():
    from fastapi import Request

    from app.gateway.run_inputs import _queue_form

    async def receive():
        packet = b'--queue\r\nContent-Disposition: form-data; name="files"; filename="first"\r\n\r\na\r\n--queue\r\nContent-Disposition: form-data; name="files"; filename="last"\r\n\r\nb'
        return {"type": "http.request", "body": packet, "more_body": False}

    request = Request({"type": "http", "headers": [(b"content-type", b"multipart/form-data; boundary=queue")]}, receive=receive)
    with pytest.raises(HTTPException) as error:
        async with _queue_form(request, SimpleNamespace(max_files=2, max_total_size=10, max_file_size=5)):
            pytest.fail("Incomplete multipart input must never reach staging")
    assert error.value.status_code == 422
