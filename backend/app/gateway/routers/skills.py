import asyncio
import json
import logging
import tempfile
import threading
from collections.abc import AsyncGenerator, Callable, Coroutine, Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any, BinaryIO, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from starlette.datastructures import FormData, Headers, UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from app.gateway.auth_disabled import AUTH_SOURCE_SESSION
from app.gateway.authz import (
    _AuthorizationUnavailable,
    _is_internal_caller,
    resolve_skill_authorization,
)
from app.gateway.customer_administration import require_customer_management_for_request, require_private_skill_owner, require_provider_operation, resolve_customer_management_actor
from app.gateway.deps import get_config, get_optional_user_from_request, require_admin_user
from app.gateway.path_utils import resolve_thread_virtual_path
from app.gateway.skill_export import ExportClientDisconnected, ExportLease, SkillExportManifestResponse, SkillExportResponse, export_http_error, run_export_work
from deerflow.agents.lead_agent.prompt import (
    SkillCacheResetPublishError,
    publish_skills_cache_reset,
    refresh_skills_system_prompt_cache_async,
    refresh_user_skills_system_prompt_cache_async,
)
from deerflow.config.app_config import AppConfig
from deerflow.config.extensions_config import (
    ExtensionsConfig,
    _describe_load_failure,
    atomic_write_extensions_config,
    extensions_config_file_lock,
    extensions_config_write_lock,
    get_extensions_config,
    read_raw_extensions_config,
    reload_extensions_config,
    set_raw_skill_enabled,
    validate_raw_extensions_config,
)
from deerflow.runtime.user_context import get_effective_user_id
from deerflow.skills import Skill
from deerflow.skills.diagnostics import SkillLoadDiagnostic
from deerflow.skills.export import SkillExportError, build_skill_export, export_manifest
from deerflow.skills.installer import SkillAlreadyExistsError, SkillSecurityScanError
from deerflow.skills.projection import load_public_skills
from deerflow.skills.security_scanner import scan_skill_content
from deerflow.skills.security_static_scanner import (
    StaticFinding,
    StaticScanBlockedError,
    StaticScannerError,
    enforce_static_scan,
)
from deerflow.skills.storage import SkillStorage, get_or_new_skill_storage, get_or_new_user_skill_storage
from deerflow.skills.types import SKILL_MD_FILE, SkillCategory
from deerflow.utils.atomic_write import cleanup_failed_atomic_write
from deerflow.utils.file_io import await_drained
from deerflow.utils.thread_id import ThreadId

logger = logging.getLogger(__name__)

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None  # type: ignore[assignment]
    import msvcrt

router = APIRouter(prefix="/api", tags=["skills"])

_ADMIN_REQUIRED_DETAIL = "Admin privileges required to manage skills."
_MAX_SKILL_ARCHIVE_UPLOAD_BYTES = 100 * 1024 * 1024
_MAX_SKILL_ARCHIVE_MULTIPART_OVERHEAD_BYTES = 1024 * 1024
_UPLOAD_COPY_CHUNK_BYTES = 1024 * 1024


class _SkillArchiveUploadTooLargeError(MultiPartException):
    """Abort multipart parsing while Starlette can still close spool files."""


class _BoundedSkillArchiveMultiPartParser(MultiPartParser):
    """Apply a byte limit to file parts before Starlette writes them to disk."""

    def __init__(self, headers: Headers, stream: AsyncGenerator[bytes, None], *, max_file_bytes: int) -> None:
        super().__init__(headers, stream, max_files=1, max_fields=1)
        self._max_file_bytes = max_file_bytes
        self._current_file_bytes = 0

    def on_part_begin(self) -> None:
        super().on_part_begin()
        self._current_file_bytes = 0

    def on_part_data(self, data: bytes, start: int, end: int) -> None:
        if self._current_part.file is not None:
            self._current_file_bytes += end - start
            if self._current_file_bytes > self._max_file_bytes:
                raise _SkillArchiveUploadTooLargeError(_skill_archive_upload_limit_message())
        super().on_part_data(data, start, end)


class SkillResponse(BaseModel):
    """Response model for skill information."""

    name: str = Field(..., description="Name of the skill")
    description: str = Field(..., description="Description of what the skill does")
    license: str | None = Field(None, description="License information")
    category: SkillCategory = Field(..., description="Category of the skill (public, custom, or legacy)")
    enabled: bool = Field(default=True, description="Whether this skill is enabled")
    editable: bool = Field(default=False, description="Whether this skill can be edited/deleted (true only for custom)")
    origin: dict[str, str] | None = None
    overrides_baseline: bool = False


class SkillsListResponse(BaseModel):
    """Response model for listing all skills."""

    skills: list[SkillResponse]


class SkillDiagnosticsResponse(BaseModel):
    diagnostics: list[SkillLoadDiagnostic]


class SkillUpdateRequest(BaseModel):
    """Request model for updating a skill."""

    enabled: bool = Field(..., description="Whether to enable or disable the skill")


class SkillInstallRequest(BaseModel):
    """Request model for installing a skill from a .skill file."""

    thread_id: ThreadId = Field(..., description="The thread ID where the .skill file is located")
    path: str = Field(..., description="Virtual path to the .skill file (e.g., mnt/user-data/outputs/my-skill.skill)")
    allow_baseline_override: StrictBool = False


class SkillInstallResponse(BaseModel):
    """Response model for skill installation."""

    success: bool = Field(..., description="Whether the installation was successful")
    skill_name: str = Field(..., description="Name of the installed skill")
    message: str = Field(..., description="Installation result message")


class SkillCloneSourceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_id: str = Field(min_length=1, max_length=256)


class SkillCloneRequest(SkillCloneSourceRequest):
    expected_revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    name: str | None = Field(default=None, max_length=64)
    allow_baseline_override: StrictBool = False


class SkillReloadResponse(BaseModel):
    """Response model for skill cache invalidation."""

    success: bool = Field(..., description="Whether the skill caches were invalidated")
    scope: Literal["shared_config", "process"] = Field(
        ...,
        description="Whether the reset was published through the shared extensions-config directory (every Gateway process mounting it rescans on its next prompt build) or only reached this process",
    )
    message: str = Field(..., description="Human-readable reload status")


class CustomSkillContentResponse(SkillResponse):
    content: str = Field(..., description="Raw SKILL.md content")


class CustomSkillUpdateRequest(BaseModel):
    content: str = Field(..., description="Replacement SKILL.md content")


class CustomSkillHistoryResponse(BaseModel):
    history: list[dict]


class SkillRollbackRequest(BaseModel):
    history_index: int = Field(default=-1, description="History entry index to restore from, defaulting to the latest change.")


# Custom-skill mutations (edit, delete, rollback) each span three steps —
# read the content being replaced, write the new content, append the history
# entry. Those steps must not interleave between two requests: a request that
# reads its predecessor, loses the CPU, and writes later silently overwrites
# the winner's revision while recording the stale predecessor in history,
# making the overwritten revision unreachable by rollback. Running each
# mutation's steps inside one worker-thread function does not make them a
# critical section — two requests can both be inside their own workers — so
# the cooperating mutation paths share a lock around the whole sequence.
#
# The lock is scoped to the owning user's storage: the
# critical section includes write_custom_skill's projection rebuild, which
# copies that user's whole skill tree (including a large linked package) and
# waits on the user's projection lock. A process-wide lock would therefore
# queue every other user's edit, rollback, and delete behind one user's slow
# filesystem work, even though their skill trees, histories, and projection
# roots are disjoint. Keying on the resolved root — not the user_id string,
# and not one lock per storage instance — keeps a single lock per user when a
# hot-reloaded config or a later request builds a fresh storage object.
_custom_skill_mutation_locks: dict[str, threading.Lock] = {}
_custom_skill_mutation_locks_guard = threading.Lock()


def _custom_skill_mutation_lock(storage: SkillStorage) -> threading.Lock:
    """Return the process-local part of the owning user's mutation lock."""
    scope = _custom_skill_mutation_scope(storage)
    with _custom_skill_mutation_locks_guard:
        return _custom_skill_mutation_locks.setdefault(scope, threading.Lock())


def _custom_skill_mutation_scope(storage: SkillStorage) -> str:
    """The storage scope whose custom-skill mutations must serialize together.

    User-scoped storage reports the canonical root its mutations touch, so two
    users never share a lock while two storage objects for one user always do.
    Legacy local storage uses its global custom root. Non-filesystem test
    doubles have one process-local scope.
    """
    get_user_custom_root = getattr(storage, "get_user_custom_root", None)
    if callable(get_user_custom_root):
        return str(Path(get_user_custom_root()).resolve())
    get_skills_root_path = getattr(storage, "get_skills_root_path", None)
    if callable(get_skills_root_path):
        return str((Path(get_skills_root_path()) / SkillCategory.CUSTOM.value).resolve())
    return "global"


@contextmanager
def _custom_skill_mutation(storage: SkillStorage) -> Iterator[None]:
    """Hold read → write → history across threads and peer Gateway processes.

    Use a stable sidecar outside the skill tree, distinct from projection's
    lock: write/delete acquire the projection lock while this one is held.
    Acquiring that same file lock twice would deadlock on POSIX. Both locks
    are acquired and released in the drained mutation worker, off the loop.
    """
    with _custom_skill_mutation_lock(storage):
        scope = _custom_skill_mutation_scope(storage)
        if scope == "global":
            yield
            return
        root = Path(scope)
        lock_path = root.parent / f".{root.name}.mutation.lock"
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        with lock_path.open("a", encoding="utf-8") as lock_file:
            if fcntl is not None:
                fcntl.flock(lock_file, fcntl.LOCK_EX)
            else:  # pragma: no cover - Windows
                lock_file.seek(0)
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                if fcntl is not None:
                    fcntl.flock(lock_file, fcntl.LOCK_UN)
                else:  # pragma: no cover - Windows
                    lock_file.seek(0)
                    msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)


def _skill_to_response(skill: Skill) -> SkillResponse:
    """Convert a Skill object to a SkillResponse."""
    return SkillResponse(
        name=skill.name,
        origin=getattr(skill, "origin", None),
        overrides_baseline=getattr(skill, "overrides_baseline", False),
        description=skill.description,
        license=skill.license,
        category=skill.category,
        enabled=skill.enabled,
        editable=skill.category == SkillCategory.CUSTOM,
    )


def _static_scan_http_detail(error: StaticScanBlockedError) -> dict:
    return {
        "message": str(error),
        "skill_name": error.skill_name,
        "findings": error.findings,
    }


async def _scan_static_skill_markdown_or_raise(skill_name: str, content: str, *, app_config: AppConfig) -> list[StaticFinding]:
    def _scan_markdown() -> list[StaticFinding]:
        with tempfile.TemporaryDirectory() as tmp:
            skill_dir = Path(tmp) / skill_name
            skill_dir.mkdir(parents=True)
            # The static scan must see the bytes the caller submitted: on
            # Windows a default text write stores CRLF, so the scan would judge
            # text that never reaches the skill file.
            (skill_dir / SKILL_MD_FILE).write_text(content, encoding="utf-8", newline="")
            return enforce_static_scan(skill_dir, skill_name=skill_name, app_config=app_config)

    try:
        return await asyncio.to_thread(_scan_markdown)
    except StaticScanBlockedError as e:
        raise HTTPException(status_code=400, detail=_static_scan_http_detail(e)) from e
    except StaticScannerError as e:
        raise HTTPException(status_code=400, detail=f"Static security scan failed for skill '{skill_name}': {e}") from e


def _get_user_skill_storage(config: AppConfig) -> SkillStorage:
    """Return a user-scoped skill storage for custom skill operations.

    Uses the effective user_id from the request context (set by auth middleware).
    For public skill reads, the global singleton storage is still used.
    """
    return get_or_new_user_skill_storage(get_effective_user_id(), app_config=config)


def _get_owned_private_skill_storage(config: AppConfig, *, storage: SkillStorage | None = None) -> SkillStorage:
    from deerflow.config.paths import make_safe_user_id
    from deerflow.runtime.customer_administration import current_customer_management_actor
    from deerflow.skills.storage.user_scoped_skill_storage import UserScopedSkillStorage

    owner = current_customer_management_actor().owner_id
    if not owner or owner != get_effective_user_id():
        raise HTTPException(501, "Private skill management requires an attributed owner-scoped runtime.")
    if storage is None:
        storage = _get_user_skill_storage(config)
    if not isinstance(storage, UserScopedSkillStorage) or storage.user_id != make_safe_user_id(owner):
        raise HTTPException(501, "Private skill management requires owner-scoped storage.")
    return storage


async def _drain_skill_mutation[T](op: str, persist: Callable[[], Coroutine[Any, Any, T]]) -> T:
    """Run one skill mutation tail drained, logging failures cancellation would swallow.

    ``await_drained`` consumes the drained task's exception before re-raising a
    caller cancellation, which would make a cancelled-then-failed mutation
    silent (the managed-models precedent). Skill archives and history records
    carry user data, so only the exception type is logged — full detail is
    re-raised to the endpoint handlers for connected callers. Caller-facing
    4xx ``HTTPException`` contracts stay unlogged.
    """
    try:
        return await persist()
    except HTTPException as exc:
        if exc.status_code >= 500:
            logger.error("Skills %s failed inside the drained mutation tail (HTTP %d)", op, exc.status_code)
        raise
    except Exception as exc:
        logger.error("Skills %s failed inside the drained mutation tail (%s)", op, type(exc).__name__)
        raise


async def _publish_skills_cache_reset(user_id: str | None) -> str | None:
    """Publish the shared skills cache reset marker off the event loop.

    Every caller runs this at the end of a tail wrapped in
    ``await_drained(_drain_skill_mutation(...))`` -- the install, edit, delete,
    rollback and toggle tails, and the ``/skills/reload`` refresh -- after the
    change is durable on disk and this process has refreshed its own prompt
    caches. The drain is what keeps a cancelled caller from skipping this step
    and leaving peer Gateway processes serving the previous skill set; a call
    outside such a tail would not have that guarantee. ``user_id`` scopes the
    reset to one user's custom skills; ``None`` retires every user's caches
    (public-skill state and whole-catalog reloads). Path resolution, the
    sidecar lock and the atomic replace are filesystem work.

    Failures surface as :class:`SkillCacheResetPublishError` (never an
    ``OSError``), so the handlers' ``FileNotFoundError -> 404`` and
    ``ValueError -> 400`` mappings cannot claim a successfully applied change
    was not found; every handler reports it through its generic 500 branch.
    """
    return await asyncio.to_thread(publish_skills_cache_reset, user_id=user_id)


def _assert_extensions_config_readable() -> None:
    """Raise when the extensions config exists but cannot be read.

    The storage layer fails closed on an unreadable config (every skill stays
    listed, none is enabled), which keeps the runtime activation gate safe
    without taking the listing down. The read surface must stay loud instead:
    the ``enabled`` column it reports is derived from this config, so serving
    a degraded list would present a broken deployment as a legitimately empty
    one. The raised error reaches each handler's generic 500 branch, which
    keeps the host path in the server log and out of the response body.
    Validation may include resolved credentials, so replace its message and
    suppress its exception chain before a handler logs the failure.
    """
    config_path = ExtensionsConfig.resolve_config_path()
    if config_path is None:
        return
    try:
        ExtensionsConfig.from_file(str(config_path))
    except Exception as e:
        raise RuntimeError(f"Failed to load extensions config from {config_path} ({_describe_load_failure(e)})") from None


def _shared_skill_error(detail: str, exc: Exception) -> HTTPException:
    # Validation errors can contain resolved operator environment variables.
    # Keep their failure types for diagnostics without the message or traceback.
    logger.error("%s (%s)", detail, _describe_load_failure(exc))
    return HTTPException(status_code=500, detail=detail)


def _load_user_skills(config: AppConfig, *, include_public_baselines: bool = False) -> list[Skill]:
    """Load every skill visible to the caller's storage, enabled or not.

    Blocking filesystem IO: always call this via ``asyncio.to_thread``.
    Resolving the user-scoped storage builds absolute paths, and
    ``load_skills`` walks every public and custom skill directory and parses
    each ``SKILL.md`` -- work that scales with the number of installed skills
    (#5747 moved the same call off the loop for ``get_custom_skill``).
    """
    _assert_extensions_config_readable()
    skills = _get_user_skill_storage(config).load_skills(enabled_only=False)
    if not include_public_baselines:
        return skills
    public = load_public_skills(get_or_new_skill_storage(app_config=config), enabled_only=False)
    rows = {(skill.name, skill.category): skill for skill in [*skills, *public]}
    return sorted(rows.values(), key=lambda skill: skill.name)


def _copy_uploaded_skill_archive(source: BinaryIO) -> Path:
    """Copy an uploaded archive to a bounded temporary file off the event loop.

    A size-limit or read failure is the error the caller sees. Removing the
    partial temporary is best-effort and must not replace that error.
    """
    destination: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(prefix="deerflow-skill-", suffix=".skill", delete=False) as target:
            destination = Path(target.name)
            total = 0
            while chunk := source.read(_UPLOAD_COPY_CHUNK_BYTES):
                total += len(chunk)
                if total > _MAX_SKILL_ARCHIVE_UPLOAD_BYTES:
                    raise _SkillArchiveUploadTooLargeError(_skill_archive_upload_limit_message())
                target.write(chunk)
        return destination
    except Exception:
        if destination is not None:
            cleanup_failed_atomic_write(destination)
        raise


def _skill_archive_upload_limit_message() -> str:
    return f"Skill archive exceeds the {_MAX_SKILL_ARCHIVE_UPLOAD_BYTES // (1024 * 1024)} MiB upload limit"


async def _bounded_skill_archive_request_stream(request: Request) -> AsyncGenerator[bytes, None]:
    """Reject oversized multipart bodies while they are still being received."""
    request_limit = _MAX_SKILL_ARCHIVE_UPLOAD_BYTES + _MAX_SKILL_ARCHIVE_MULTIPART_OVERHEAD_BYTES
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            declared_length = int(content_length)
        except ValueError:
            declared_length = None
        if declared_length is not None and declared_length > request_limit:
            raise _SkillArchiveUploadTooLargeError(_skill_archive_upload_limit_message())

    received = 0
    async for chunk in request.stream():
        received += len(chunk)
        if received > request_limit:
            raise _SkillArchiveUploadTooLargeError(_skill_archive_upload_limit_message())
        yield chunk


async def _parse_skill_archive_form(request: Request) -> FormData:
    content_type = request.headers.get("content-type", "")
    media_type = content_type.partition(";")[0].strip().casefold()
    if media_type != "multipart/form-data":
        raise HTTPException(status_code=422, detail="Expected a multipart form upload")

    parser = _BoundedSkillArchiveMultiPartParser(
        request.headers,
        _bounded_skill_archive_request_stream(request),
        max_file_bytes=_MAX_SKILL_ARCHIVE_UPLOAD_BYTES,
    )
    return await parser.parse()


async def _install_skill_archive(archive_path: Path, config: AppConfig, *, allow_baseline_override: bool = False, request: Request | None = None) -> SkillInstallResponse:
    async def _persist_install() -> SkillInstallResponse:
        # A cold user-scoped storage resolves the project root and builds
        # absolute paths on construction: blocking filesystem IO.
        storage = await asyncio.to_thread(_get_owned_private_skill_storage, config)
        options = {}
        if allow_baseline_override is True:
            options["allow_baseline_override"] = True
        if request is not None:
            options["name_check"] = lambda name: _require_private_skill_visibility(request, config, name)
        result = await storage.ainstall_skill_from_archive(archive_path, **options)
        # The install, its prompt-cache refresh and the shared reset marker
        # settle as one drained unit: a cancelled caller must not leave the
        # freshly installed skill absent from (or a stale one still present in)
        # the skills prompt cache of this or any peer Gateway process.
        user_id = get_effective_user_id()
        await refresh_user_skills_system_prompt_cache_async(user_id)
        await _publish_skills_cache_reset(user_id)
        return SkillInstallResponse(**result)

    try:
        return await await_drained(_drain_skill_mutation("install", _persist_install))
    except SkillCacheResetPublishError as e:
        # The skill is installed; only the cross-replica publication failed.
        # Not an OSError, so it would reach the generic 500 below anyway; the
        # explicit clause pins that contract next to the 404/400 mappings and
        # records that the install itself succeeded.
        logger.error("Skill installed but the shared cache reset could not be published", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to install skill: {str(e)}") from e
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except SkillAlreadyExistsError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    except SkillSecurityScanError as e:
        if e.findings:
            raise HTTPException(
                status_code=400,
                detail={
                    "message": str(e),
                    "skill_name": e.skill_name,
                    "findings": e.findings,
                },
            ) from e
        raise HTTPException(status_code=400, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Failed to install skill: %s", e, exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to install skill: {str(e)}") from e


async def _filter_visible_skills(
    request: Request,
    config: AppConfig,
    skills: list[Skill],
) -> list[Skill]:
    """Apply the per-caller skill visibility filter (mirrors ``list_models``).

    Anonymous callers are not filtered. Provider resolution or decision
    errors follow ``authorization.fail_closed``: fail-closed returns an
    empty list (nothing visible), fail-open returns the unfiltered input.
    """
    fail_closed = config.authorization.fail_closed

    user = await get_optional_user_from_request(request)
    if user is None:
        return skills

    try:
        provider, principal = await asyncio.to_thread(resolve_skill_authorization, user, is_internal=_is_internal_caller(request, user))
    except _AuthorizationUnavailable as exc:
        return [] if exc.fail_closed else skills

    if provider is None or principal is None:
        return skills

    try:
        allowed_names = await asyncio.to_thread(provider.filter_resources, principal, "skill", [skill.name for skill in skills])
        if not isinstance(allowed_names, list) or any(not isinstance(name, str) for name in allowed_names):
            raise TypeError("AuthorizationProvider.filter_resources must return list[str]")
        allowed_set = set(allowed_names)
        return [skill for skill in skills if skill.name in allowed_set]
    except Exception:
        logger.warning("Authorization provider failed while filtering skills", exc_info=True)
        return [] if fail_closed else skills


async def _require_private_skill_visibility(request: Request, config: AppConfig, name: str) -> None:
    """Reuse normal resource visibility before reading or changing private data."""
    candidate = Skill(name=name, description="", license=None, skill_dir=Path("."), skill_file=Path(SKILL_MD_FILE), relative_path=Path(name), category=SkillCategory.CUSTOM)
    if not await _filter_visible_skills(request, config, [candidate]):
        raise HTTPException(404, "Private skill not found.")


@router.get(
    "/skills",
    response_model=SkillsListResponse,
    summary="List All Skills",
    description=("Retrieve a list of all available skills from both public and custom directories. When authorization is enabled, only skills visible to the caller's role are returned."),
)
async def list_skills(request: Request, config: AppConfig = Depends(get_config), include_public_baselines: bool = False) -> SkillsListResponse:
    """List all skills visible to the caller.

    Uses user-scoped storage: loads public (global) + custom (user-level +
    fallback) skills.

    When ``authorization.enabled`` is true, only skills the caller's role may
    see are returned (filtered via ``provider.filter_resources`` with
    ``resource_type="skill"``, mirroring ``list_models``). A provider error
    yields an empty list (fail-closed) or all skills (fail-open).
    """
    try:
        skills = await asyncio.to_thread(_load_user_skills, config, include_public_baselines=include_public_baselines)
    except Exception as e:
        if include_public_baselines:
            raise _shared_skill_error("Failed to load skills.", e) from None
        logger.error(f"Failed to load skills: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Failed to load skills.") from e

    visible_skills = await _filter_visible_skills(request, config, skills)

    return SkillsListResponse(skills=[_skill_to_response(skill) for skill in visible_skills])


async def _visible_provider_sources(request: Request, storage, config: AppConfig):
    from deerflow.skills.private_variants import provider_skill_sources

    sources = await asyncio.to_thread(provider_skill_sources, storage)
    candidates = [Skill(name=item["name"], description="", license=None, skill_dir=Path("."), skill_file=Path(SKILL_MD_FILE), relative_path=Path(item["name"]), category=SkillCategory(item["category"])) for item in sources]
    visible = {skill.name for skill in await _filter_visible_skills(request, config, candidates)}
    return [item for item in sources if item["name"] in visible]


async def _visible_clone_source(request: Request, storage, config: AppConfig, source_id: str):
    sources = await _visible_provider_sources(request, storage, config)
    source = next((item for item in sources if item["source_id"] == source_id), None)
    if source is None:
        raise HTTPException(404, "Provider skill source not found.")
    return source


@router.get("/skills/clone-sources", summary="List Provider Skill Sources")
async def list_skill_clone_sources(request: Request, config: AppConfig = Depends(get_config)):
    await require_private_skill_owner(request)
    storage = await asyncio.to_thread(_get_owned_private_skill_storage, config)
    return {"sources": await _visible_provider_sources(request, storage, config)}


@router.post("/skills/clone-preview", summary="Preview Private Skill Copy")
async def preview_skill_clone(request: Request, body: SkillCloneSourceRequest, config: AppConfig = Depends(get_config)):
    from deerflow.skills.private_variants import source_manifest

    await require_private_skill_owner(request)
    storage = await asyncio.to_thread(_get_owned_private_skill_storage, config)
    await _visible_clone_source(request, storage, config, body.source_id)
    try:
        manifest, lease = await run_export_work(lambda cancel: source_manifest(storage, body.source_id, cancel), request)
    except ExportClientDisconnected:
        return Response(status_code=204)
    except SkillExportError as error:
        raise export_http_error(error) from error
    try:
        return manifest
    finally:
        lease.release()


@router.post("/skills/clone", response_model=SkillInstallResponse, summary="Create Private Skill Copy")
async def clone_skill(request: Request, body: SkillCloneRequest, config: AppConfig = Depends(get_config)):
    from deerflow.skills.private_variants import clone_provider_skill

    require_customer_management_for_request(request, "local_skill_management")
    await require_private_skill_owner(request)
    storage = await asyncio.to_thread(_get_owned_private_skill_storage, config)
    source = await _visible_clone_source(request, storage, config, body.source_id)
    target_name = body.name or source["name"][:56].rstrip("-") + "-private"
    await _require_private_skill_visibility(request, config, target_name)

    async def persist():
        lease = ExportLease.acquire()
        try:
            result = await clone_provider_skill(storage, body.source_id, expected_revision=body.expected_revision, name=body.name, allow_baseline_override=body.allow_baseline_override)
            user_id = get_effective_user_id()
            await refresh_user_skills_system_prompt_cache_async(user_id)
            await _publish_skills_cache_reset(user_id)
            return SkillInstallResponse(**result)
        finally:
            lease.release()

    try:
        return await await_drained(_drain_skill_mutation("clone", persist))
    except SkillExportError as error:
        raise export_http_error(error) from error
    except SkillAlreadyExistsError as error:
        raise HTTPException(409, str(error)) from error
    except SkillSecurityScanError as error:
        detail = {"message": str(error), "skill_name": error.skill_name, "findings": error.findings} if error.findings else str(error)
        raise HTTPException(400, detail) from error
    except ValueError as error:
        raise HTTPException(400, str(error)) from error


@router.post(
    "/skills/install",
    response_model=SkillInstallResponse,
    summary="Install Skill",
    description="Install a skill from a .skill file (ZIP archive) located in the thread's user-data directory.",
)
async def install_skill(request: Request, body: SkillInstallRequest, config: AppConfig = Depends(get_config)) -> SkillInstallResponse:
    require_customer_management_for_request(request, "local_skill_management")
    await require_private_skill_owner(request)
    if getattr(request.app.state, "storage_spaces_enabled", False) is True:
        from app.gateway.native_skill_install import install_native_skill

        return await install_native_skill(request, body, config)
    from app.gateway.chat_files import require_legacy_file_operation

    await require_legacy_file_operation(request, body.thread_id)
    try:
        skill_file_path = resolve_thread_virtual_path(body.thread_id, body.path)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return await _install_skill_archive(skill_file_path, config, allow_baseline_override=body.allow_baseline_override, request=request)


@router.post(
    "/skills/install/upload",
    response_model=SkillInstallResponse,
    summary="Upload and Install Skill",
    description="Upload a local .skill archive and install it for the current user.",
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "multipart/form-data": {
                    "schema": {
                        "type": "object",
                        "required": ["archive"],
                        "properties": {"archive": {"type": "string", "format": "binary"}},
                    }
                }
            },
        }
    },
)
async def upload_and_install_skill(
    request: Request,
    config: AppConfig = Depends(get_config),
) -> SkillInstallResponse:
    require_customer_management_for_request(request, "local_skill_management")
    await require_private_skill_owner(request)

    form: FormData | None = None
    temporary_path: Path | None = None
    try:
        form = await _parse_skill_archive_form(request)
        override = form.get("allow_baseline_override", "false")
        if override not in {"true", "false"}:
            raise HTTPException(422, "Override consent must be true or false.")
        archive = form.get("archive")
        if not isinstance(archive, UploadFile):
            raise HTTPException(status_code=422, detail="Multipart field 'archive' must contain a file")

        filename = archive.filename or ""
        if not filename.casefold().endswith(".skill"):
            raise HTTPException(status_code=400, detail="Skill archive filename must end with .skill")

        await archive.seek(0)
        temporary_path = await asyncio.to_thread(_copy_uploaded_skill_archive, archive.file)
        return await _install_skill_archive(temporary_path, config, allow_baseline_override=override == "true", request=request)
    except _SkillArchiveUploadTooLargeError as e:
        raise HTTPException(status_code=413, detail=e.message) from e
    except MultiPartException as e:
        raise HTTPException(status_code=400, detail=e.message) from e
    finally:
        # Discard before close. SpooledTemporaryFile.close can raise while
        # flushing, which would mask the install outcome and skip the discard.
        if temporary_path is not None:
            await asyncio.to_thread(cleanup_failed_atomic_write, temporary_path)
        if form is not None:
            with suppress(Exception):
                await form.close()


@router.post(
    "/skills/reload",
    response_model=SkillReloadResponse,
    summary="Reload Skills",
    description=(
        "Invalidate skill prompt caches for all users, then publish a reset marker beside the shared extensions config so every Gateway process "
        "mounting that directory rescans the configured skill directories before its next prompt build. Running tasks are unaffected."
    ),
)
async def reload_skills(request: Request) -> SkillReloadResponse:
    """Invalidate skill prompt caches after external file changes.

    The local refresh runs first; the shared marker is published only once it
    succeeded, and a publication failure is a server error. A ``200`` therefore
    never means that only the handling process was refreshed. The refresh and
    the publication run as one drained tail, like every other mutation in this
    router: a caller that disconnects between the two cannot leave peer
    processes serving the old skill set -- the one outcome this operator hook
    for external mount writes exists to prevent. Without a resolvable
    extensions config path there is no shared directory to publish into and
    the response reports ``scope="process"``.
    """
    require_provider_operation()
    await require_admin_user(request, detail=_ADMIN_REQUIRED_DETAIL)

    async def _refresh_and_publish() -> str | None:
        await refresh_skills_system_prompt_cache_async()
        return await _publish_skills_cache_reset(None)

    try:
        generation = await await_drained(_drain_skill_mutation("reload", _refresh_and_publish))
    except Exception as exc:
        logger.exception("Failed to invalidate skills cache")
        raise HTTPException(status_code=500, detail="Failed to invalidate skills cache.") from exc

    if generation is None:
        return SkillReloadResponse(
            success=True,
            scope="process",
            message="Skill caches invalidated; subsequent runs in this Gateway process will rescan the latest skills.",
        )
    return SkillReloadResponse(
        success=True,
        scope="shared_config",
        message="Skill cache reset published through the shared config directory; subsequent runs in every Gateway process sharing it will rescan the latest skills.",
    )


@router.get(
    "/skills/custom",
    response_model=SkillsListResponse,
    summary="List Custom Skills",
    description=("Retrieve the caller's user-owned custom skills. When authorization is enabled, only skills visible to the caller's role are returned."),
)
async def list_custom_skills(request: Request, config: AppConfig = Depends(get_config)) -> SkillsListResponse:
    """List only user-owned custom skills (SkillCategory.CUSTOM).

    Legacy shared skills (SkillCategory.LEGACY) are NOT included here —
    they are read-only and appear in the full ``list_skills`` endpoint.
    The frontend should use ``list_skills`` to display all available
    skills including legacy ones.

    When ``authorization.enabled`` is true, the same per-caller visibility
    filter as ``list_skills`` applies — without it this endpoint would
    surface names the main listing hides.
    """
    await require_private_skill_owner(request)

    def _load_custom_skills() -> list[Skill]:
        storage = _get_owned_private_skill_storage(config)
        _assert_extensions_config_readable()
        return [skill for skill in storage.load_skills(enabled_only=False) if skill.category == SkillCategory.CUSTOM]

    try:
        skills = await asyncio.to_thread(_load_custom_skills)
        visible_skills = await _filter_visible_skills(request, config, skills)
        return SkillsListResponse(skills=[_skill_to_response(skill) for skill in visible_skills])
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Failed to list custom skills: %s", e, exc_info=True)
        raise HTTPException(status_code=500, detail="Failed to list custom skills.") from e


@router.get("/skills/diagnostics/custom", response_model=SkillDiagnosticsResponse, summary="List Owned Custom Skill YAML Errors")
async def list_custom_skill_diagnostics(request: Request, response: Response, config: AppConfig = Depends(get_config)) -> SkillDiagnosticsResponse:
    # Same reader as list_custom_skills: the owner's private skills, not an
    # administrator-only view of the caller's storage.
    await require_private_skill_owner(request)
    response.headers["Cache-Control"] = "no-store"

    def scan() -> list[SkillLoadDiagnostic]:
        return _get_owned_private_skill_storage(config).load_custom_skill_diagnostics()

    try:
        return SkillDiagnosticsResponse(diagnostics=await asyncio.to_thread(scan))
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Failed to load custom skill diagnostics (%s)", type(exc).__name__)
        raise HTTPException(status_code=500, detail="Failed to load custom skill diagnostics.") from exc


@router.get("/skills/custom/{skill_name}/export-manifest", response_model=SkillExportManifestResponse, response_model_exclude_unset=True, summary="Preview Custom Skill Export")
async def preview_custom_skill_export(skill_name: str, request: Request, response: Response, config: AppConfig = Depends(get_config)) -> SkillExportManifestResponse | Response:
    await require_private_skill_owner(request)
    await _require_private_skill_visibility(request, config, skill_name)
    try:
        result, lease = await run_export_work(lambda cancel: export_manifest(_get_owned_private_skill_storage(config), skill_name, cancel), request)
    except ExportClientDisconnected:
        return Response(status_code=204)
    except SkillExportError as error:
        raise export_http_error(error) from error
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(500, detail={"code": "skill_export_failed", "message": "Could not prepare the skill export."}) from None
    try:
        response.headers["Cache-Control"] = "private, no-store"
        return SkillExportManifestResponse.model_validate(result)
    finally:
        lease.release()


@router.get("/skills/custom/{skill_name}/export", summary="Download Custom Skill Archive")
async def download_custom_skill_export(
    skill_name: str,
    request: Request,
    expected_revision: str = Query(..., pattern=r"^[a-f0-9]{64}$"),
    config: AppConfig = Depends(get_config),
) -> Response:
    await require_private_skill_owner(request)
    await _require_private_skill_visibility(request, config, skill_name)
    try:
        archive, lease = await run_export_work(lambda cancel: build_skill_export(_get_owned_private_skill_storage(config), skill_name, expected_revision, cancel), request)
    except ExportClientDisconnected:
        return Response(status_code=204)
    except SkillExportError as error:
        raise export_http_error(error) from error
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(500, detail={"code": "skill_export_failed", "message": "Could not prepare the skill export."}) from None
    return SkillExportResponse(archive, skill_name, lease)


@router.get("/skills/custom/{skill_name}", response_model=CustomSkillContentResponse, summary="Get Custom Skill Content")
async def get_custom_skill(skill_name: str, request: Request, config: AppConfig = Depends(get_config)) -> CustomSkillContentResponse:
    await require_private_skill_owner(request)
    await _require_private_skill_visibility(request, config, skill_name)
    return await _read_custom_skill_response(skill_name, config)


async def _read_custom_skill_response(skill_name: str, config: AppConfig) -> CustomSkillContentResponse:
    try:
        skill_name = skill_name.replace("\r\n", "").replace("\n", "")

        def _load_response_parts() -> tuple[Skill | None, str | None]:
            # Worker thread: load_skills walks every skill directory and
            # read_custom_skill opens SKILL.md — blocking filesystem IO that
            # scales with the number of installed skills (#5747).
            storage = _get_owned_private_skill_storage(config)
            skills = storage.load_skills(enabled_only=False)
            skill = next((s for s in skills if s.name == skill_name and s.category == SkillCategory.CUSTOM), None)
            if skill is None:
                return None, None
            return skill, storage.read_custom_skill(skill_name)

        skill, content = await asyncio.to_thread(_load_response_parts)
        if skill is None:
            raise HTTPException(status_code=404, detail=f"Custom skill '{skill_name}' not found")
        return CustomSkillContentResponse(**_skill_to_response(skill).model_dump(), content=content)
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Failed to get custom skill %s: %s", skill_name, e, exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to get custom skill: {str(e)}")


@router.put("/skills/custom/{skill_name}", response_model=CustomSkillContentResponse, summary="Edit Custom Skill")
async def update_custom_skill(skill_name: str, body: CustomSkillUpdateRequest, request: Request, config: AppConfig = Depends(get_config)) -> CustomSkillContentResponse:
    require_customer_management_for_request(request, "local_skill_management")
    await require_private_skill_owner(request)
    await _require_private_skill_visibility(request, config, skill_name)
    try:
        skill_name = skill_name.replace("\r\n", "").replace("\n", "")

        def _check_editable_content() -> SkillStorage:
            # Worker thread: storage construction, the editability probes, and
            # the frontmatter validation (which round-trips the draft through a
            # temporary directory) are blocking filesystem IO — the same rule
            # rollback_custom_skill applies before its scan.
            storage = _get_owned_private_skill_storage(config)
            storage.ensure_custom_skill_is_editable(skill_name)
            storage.validate_skill_markdown_content(skill_name, body.content)
            return storage

        storage = await asyncio.to_thread(_check_editable_content)
        static_findings = await _scan_static_skill_markdown_or_raise(skill_name, body.content, app_config=config)
        scan = await scan_skill_content(body.content, executable=False, location=f"{skill_name}/{SKILL_MD_FILE}", app_config=config, static_findings=static_findings)
        if scan.decision == "block":
            raise HTTPException(status_code=400, detail=f"Security scan blocked the edit: {scan.reason}")

        async def _persist_edit() -> None:
            def _write_and_record() -> None:
                # The write and its history entry must settle together, and the
                # prompt cache must not stay stale behind them: a cancelled caller
                # drains the whole mutation tail instead of cutting it mid-sequence.
                # The read → write → append sequence runs under the owning
                # user's mutation lock so a concurrent edit cannot land between
                # the predecessor read and the write: prev_content must record
                # what this mutation actually overwrites, or the overwritten
                # revision silently drops out of the history chain and becomes
                # unreachable by rollback.
                with _custom_skill_mutation(storage):
                    prev_content = storage.read_custom_skill(skill_name)
                    storage.write_custom_skill(skill_name, SKILL_MD_FILE, body.content)
                    storage.append_history(
                        skill_name,
                        {
                            "action": "human_edit",
                            "author": "human",
                            "thread_id": None,
                            "file_path": SKILL_MD_FILE,
                            "prev_content": prev_content,
                            "new_content": body.content,
                            "scanner": {"decision": scan.decision, "reason": scan.reason, "static_findings": static_findings},
                        },
                    )

            await asyncio.to_thread(_write_and_record)
            user_id = get_effective_user_id()
            await refresh_user_skills_system_prompt_cache_async(user_id)
            await _publish_skills_cache_reset(user_id)

        await await_drained(_drain_skill_mutation("edit", _persist_edit))
        return await _read_custom_skill_response(skill_name, config)
    except HTTPException:
        raise
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error("Failed to update custom skill %s: %s", skill_name, e, exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to update custom skill: {str(e)}")


@router.delete("/skills/custom/{skill_name}", summary="Delete Custom Skill")
async def delete_custom_skill(skill_name: str, request: Request, config: AppConfig = Depends(get_config)) -> dict[str, bool]:
    require_customer_management_for_request(request, "local_skill_management")
    await require_private_skill_owner(request)
    await _require_private_skill_visibility(request, config, skill_name)
    try:
        skill_name = skill_name.replace("\r\n", "").replace("\n", "")
        # Reject a malformed name (400 below) before the drained tail: failing
        # there first takes the owner's mutation lock and logs a caller error.
        SkillStorage.validate_skill_name(skill_name)
        # A cold user-scoped storage resolves the project root and builds
        # absolute paths on construction: blocking filesystem IO.
        storage = await asyncio.to_thread(_get_owned_private_skill_storage, config)

        async def _persist_delete() -> None:
            # Same cancellation contract as the edit and rollback tails: the
            # deletion and its history record settle before a cancelled caller
            # unwinds, and the prompt cache reflects the removal. The deletion
            # joins the owning user's mutation lock so it cannot interleave with
            # a concurrent edit or rollback's read → write → append sequence.
            def _delete_and_record() -> None:
                with _custom_skill_mutation(storage):
                    storage.delete_custom_skill(
                        skill_name,
                        history_meta={
                            "action": "human_delete",
                            "author": "human",
                            "thread_id": None,
                            "file_path": SKILL_MD_FILE,
                            "prev_content": None,
                            "new_content": None,
                            "scanner": {"decision": "allow", "reason": "Deletion requested."},
                        },
                    )

            await asyncio.to_thread(_delete_and_record)
            user_id = get_effective_user_id()
            await refresh_user_skills_system_prompt_cache_async(user_id)
            await _publish_skills_cache_reset(user_id)

        await await_drained(_drain_skill_mutation("delete", _persist_delete))
        return {"success": True}
    except HTTPException:
        raise
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error("Failed to delete custom skill %s: %s", skill_name, e, exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to delete custom skill: {str(e)}")


@router.get("/skills/custom/{skill_name}/history", response_model=CustomSkillHistoryResponse, summary="Get Custom Skill History")
async def get_custom_skill_history(skill_name: str, request: Request, config: AppConfig = Depends(get_config)) -> CustomSkillHistoryResponse:
    await require_private_skill_owner(request)
    await _require_private_skill_visibility(request, config, skill_name)
    try:
        skill_name = skill_name.replace("\r\n", "").replace("\n", "")
        # A malformed name is a client error (400, as delete and rollback
        # answer). Validate it here rather than with a handler-wide
        # ``except ValueError``: a corrupt history file raises
        # ``json.JSONDecodeError`` or ``UnicodeDecodeError``, both ValueErrors,
        # and must stay a 500.
        try:
            SkillStorage.validate_skill_name(skill_name)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))

        def _read_history() -> list[dict] | None:
            # Worker thread: storage construction, the existence probes, and the
            # history-file read are blocking filesystem IO that must stay off the
            # event loop. None signals 404 to the caller.
            storage = _get_owned_private_skill_storage(config)
            if not storage.custom_skill_exists(skill_name) and not storage.get_skill_history_file(skill_name).exists():
                return None
            return storage.read_history(skill_name)

        history = await asyncio.to_thread(_read_history)
        if history is None:
            raise HTTPException(status_code=404, detail=f"Custom skill '{skill_name}' not found")
        return CustomSkillHistoryResponse(history=history)
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Failed to read history for %s: %s", skill_name, e, exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to read history: {str(e)}")


@router.post("/skills/custom/{skill_name}/rollback", response_model=CustomSkillContentResponse, summary="Rollback Custom Skill")
async def rollback_custom_skill(skill_name: str, body: SkillRollbackRequest, request: Request, config: AppConfig = Depends(get_config)) -> CustomSkillContentResponse:
    require_customer_management_for_request(request, "local_skill_management")
    await require_private_skill_owner(request)
    await _require_private_skill_visibility(request, config, skill_name)
    try:

        def _read_rollback_history() -> tuple[SkillStorage, list[dict] | None]:
            # Worker thread: storage construction, the existence probes, and the
            # history-file read are blocking filesystem IO that must stay off the
            # event loop — the same rule get_custom_skill_history applies above.
            storage = _get_owned_private_skill_storage(config)
            if not storage.custom_skill_exists(skill_name) and not storage.get_skill_history_file(skill_name).exists():
                return storage, None
            return storage, storage.read_history(skill_name)

        storage, history = await asyncio.to_thread(_read_rollback_history)
        if history is None:
            raise HTTPException(status_code=404, detail=f"Custom skill '{skill_name}' not found")
        if not history:
            raise HTTPException(status_code=400, detail=f"Custom skill '{skill_name}' has no history")
        record = history[body.history_index]
        target_content = record.get("prev_content")
        if target_content is None:
            raise HTTPException(status_code=400, detail="Selected history entry has no previous content to roll back to")
        await asyncio.to_thread(storage.validate_skill_markdown_content, skill_name, target_content)
        static_findings = await _scan_static_skill_markdown_or_raise(skill_name, target_content, app_config=config)
        scan = await scan_skill_content(target_content, executable=False, location=f"{skill_name}/{SKILL_MD_FILE}", app_config=config, static_findings=static_findings)
        from deerflow.skills.mutations.guard import read_optional_text

        def _read_current_content() -> str | None:
            # Called off-loop, inside the mutation critical section for writes.
            # Preserve managed-owner readiness and projection-lock admission.
            return read_optional_text(storage, storage.get_custom_skill_file(skill_name))

        if scan.decision == "block":
            # The blocked path overwrites nothing, so the entry is purely
            # informational and an early read is safe here.
            blocked_entry = {
                "action": "rollback",
                "author": "human",
                "thread_id": None,
                "file_path": SKILL_MD_FILE,
                "prev_content": await asyncio.to_thread(_read_current_content),
                "new_content": target_content,
                "rollback_from_ts": record.get("ts"),
                "scanner": {"decision": scan.decision, "reason": scan.reason, "static_findings": static_findings},
            }
            await asyncio.to_thread(storage.append_history, skill_name, blocked_entry)
            raise HTTPException(status_code=400, detail=f"Rollback blocked by security scanner: {scan.reason}")

        async def _persist_rollback() -> None:
            def _restore_and_record() -> None:
                # The restore write and its history entry must settle together, and
                # the prompt cache must reflect the restored content, before a
                # cancelled caller unwinds. The read → write → append sequence runs
                # under the owning user's mutation lock (same contract as the edit
                # path): the recorded prev_content must be what this rollback
                # actually overwrites, which requires that no concurrent mutation
                # can land between the predecessor read and the write.
                with _custom_skill_mutation(storage):
                    current_content = _read_current_content()
                    storage.write_custom_skill(skill_name, SKILL_MD_FILE, target_content)
                    storage.append_history(
                        skill_name,
                        {
                            "action": "rollback",
                            "author": "human",
                            "thread_id": None,
                            "file_path": SKILL_MD_FILE,
                            "prev_content": current_content,
                            "new_content": target_content,
                            "rollback_from_ts": record.get("ts"),
                            "scanner": {"decision": scan.decision, "reason": scan.reason, "static_findings": static_findings},
                        },
                    )

            await asyncio.to_thread(_restore_and_record)
            user_id = get_effective_user_id()
            await refresh_user_skills_system_prompt_cache_async(user_id)
            await _publish_skills_cache_reset(user_id)

        await await_drained(_drain_skill_mutation("rollback", _persist_rollback))
        return await _read_custom_skill_response(skill_name, config)
    except HTTPException:
        raise
    except IndexError:
        raise HTTPException(status_code=400, detail="history_index is out of range")
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        # A corrupt (malformed JSON or non-UTF-8) history file is a server
        # fault, not a bad request; both are ValueErrors, so they must be
        # caught before the 400 mapping below.
        logger.error("Failed to roll back custom skill %s: %s", skill_name, e, exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to roll back custom skill: {str(e)}")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error("Failed to roll back custom skill %s: %s", skill_name, e, exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to roll back custom skill: {str(e)}")


@router.get(
    "/skills/{skill_name}",
    response_model=SkillResponse,
    summary="Get Skill Details",
    description=("Retrieve detailed information about a specific skill by its name. When authorization is enabled, a skill hidden from the caller's role returns 404, indistinguishable from a missing skill."),
)
async def get_skill(skill_name: str, request: Request, config: AppConfig = Depends(get_config)) -> SkillResponse:
    try:
        skill_name = skill_name.replace("\r\n", "").replace("\n", "")
        skills = await asyncio.to_thread(_load_user_skills, config)
        skill = next((s for s in skills if s.name == skill_name), None)

        if skill is None:
            raise HTTPException(status_code=404, detail=f"Skill '{skill_name}' not found")

        # Visibility filter: a skill the caller's role may not see is
        # indistinguishable from a nonexistent one. Unlike ``get_model``
        # (which enforces ``model:use`` and 403s on an execution decision),
        # this layer is listing visibility only — 404 keeps the detail
        # surface from becoming an existence oracle the filtered list closed.
        visible_skills = await _filter_visible_skills(request, config, [skill])
        if not visible_skills:
            raise HTTPException(status_code=404, detail=f"Skill '{skill_name}' not found")

        return _skill_to_response(visible_skills[0])
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get skill {skill_name}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Failed to get skill.") from e


def _write_extensions_skill_state(
    storage: SkillStorage,
    skill_name: str,
    enabled: bool,
    *,
    rebuild_public_projection: bool,
) -> None:
    """Read-modify-write a skill's enabled state in the shared extensions_config.json.

    Blocking filesystem IO: always call this via ``asyncio.to_thread``. It takes
    the same-name mutation fence before the public projection, process-local,
    and cross-process extensions config locks. The projection lock keeps the
    enabled-only view synchronized across workers; the latter two prevent this
    router and the MCP router from interleaving writes to the shared file. All
    locks are held by the worker, so request cancellation cannot release them
    while the write or projection rebuild is still running.
    """
    from contextlib import nullcontext

    from deerflow.skills.projection import skill_projection_mutation
    from deerflow.skills.storage.local_skill_storage import LocalSkillStorage

    removal_names = (skill_name,) if not enabled else ()
    projection_update = skill_projection_mutation(storage, "public", remove_names=removal_names) if rebuild_public_projection and isinstance(storage, LocalSkillStorage) else nullcontext()
    config_path = ExtensionsConfig.resolve_config_path()
    if config_path is None:
        config_path = ExtensionsConfig.default_config_path()
        logger.info("Creating the shared skills configuration")

    from deerflow.skills.mutations.guard import managed_global_state_write

    with managed_global_state_write(storage, skill_name), projection_update:
        with extensions_config_write_lock, extensions_config_file_lock(config_path):
            # The projection lock is cross-process, but the singleton cache is
            # not. Existing files are therefore re-read under the lock, raw, so
            # $VAR placeholders are not persisted as resolved secrets. A new
            # file starts from the cached skill states only: the cached model
            # holds resolved values and must never be serialized.
            if config_path.exists():
                raw_config = read_raw_extensions_config(config_path)
            else:
                raw_config = {"skills": {name: {"enabled": state.enabled} for name, state in get_extensions_config().skills.items()}}
            set_raw_skill_enabled(raw_config, skill_name, enabled)

            validate_raw_extensions_config(raw_config)
            atomic_write_extensions_config(config_path, raw_config)

            logger.info("Updated the shared skills configuration")
            reload_extensions_config()


@router.put(
    "/skills/{skill_name}",
    response_model=SkillResponse,
    summary="Update Skill",
    description="Signed-in administrators can toggle bundled public skills for everyone. Delegated private management updates only the owner's state. Set scope=public to select a bundled skill even when its name is overridden.",
)
async def update_skill(skill_name: str, body: SkillUpdateRequest, request: Request, config: AppConfig = Depends(get_config), scope: Literal["public", "owner"] | None = None) -> SkillResponse:
    public_admin = scope != "owner" and getattr(request.state, "auth_source", None) == AUTH_SOURCE_SESSION and (await resolve_customer_management_actor(request)).administrator
    if not public_admin:
        if scope == "public":
            raise HTTPException(403, _ADMIN_REQUIRED_DETAIL)
        require_customer_management_for_request(request, "local_skill_management")
        await require_private_skill_owner(request)
    skill_name = skill_name.replace("\r\n", "").replace("\n", "")
    await _require_private_skill_visibility(request, config, skill_name)
    # Before category resolution an administrator's unqualified lookup can
    # already be loading the shared configuration.
    public_target = public_admin
    try:

        def _select_skill() -> tuple[SkillStorage, Skill | None]:
            # Existing callers address the effective skill. Settings can select
            # the shared baseline explicitly when a private copy shadows it.
            if scope != "public":
                storage = _get_user_skill_storage(config)
                effective = next((s for s in storage.load_skills(enabled_only=False) if s.name == skill_name), None)
                if not public_admin or effective is None or effective.category != SkillCategory.PUBLIC:
                    return storage, effective
            shared = get_or_new_skill_storage(app_config=config)
            return shared, next((s for s in load_public_skills(shared, enabled_only=False) if s.name == skill_name), None)

        storage, skill = await asyncio.to_thread(_select_skill)

        public_target = scope == "public" or (skill is not None and skill.category == SkillCategory.PUBLIC)
        if public_target and not public_admin:
            raise HTTPException(403, _ADMIN_REQUIRED_DETAIL)
        if not public_target and public_admin:
            require_customer_management_for_request(request, "local_skill_management")
            await require_private_skill_owner(request)
        if skill is None:
            raise HTTPException(status_code=404, detail=f"Skill '{skill_name}' not found")

        if not public_target:
            _get_owned_private_skill_storage(config, storage=storage)

        async def _persist_state() -> None:
            if public_target:
                await asyncio.to_thread(_write_extensions_skill_state, storage, skill_name, body.enabled, rebuild_public_projection=True)
                await refresh_skills_system_prompt_cache_async()
                await _publish_skills_cache_reset(None)
                return
            await asyncio.to_thread(storage.set_skill_enabled_state, skill_name, body.enabled)
            # Owner-scoped state: refresh the caller's cache here and publish
            # the same scope to peer Gateway processes in the drained tail.
            user_id = get_effective_user_id()
            await refresh_user_skills_system_prompt_cache_async(user_id)
            await _publish_skills_cache_reset(user_id)

        await await_drained(_drain_skill_mutation("state update", _persist_state))

        if public_target:
            skills = await asyncio.to_thread(load_public_skills, storage, enabled_only=False)
        else:
            skills = await asyncio.to_thread(_load_user_skills, config)
        updated_skill = next((s for s in skills if s.name == skill_name), None)

        if updated_skill is None:
            raise HTTPException(status_code=500, detail=f"Failed to reload skill '{skill_name}' after update")

        logger.info(f"Skill '{skill_name}' enabled status updated to {body.enabled}")
        return _skill_to_response(updated_skill)

    except HTTPException as e:
        if public_target and e.status_code >= 500:
            raise _shared_skill_error("Failed to update skill.", e) from None
        raise
    except Exception as e:
        if public_target:
            raise _shared_skill_error("Failed to update skill.", e) from None
        logger.error(f"Failed to update skill {skill_name}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to update skill: {str(e)}")
