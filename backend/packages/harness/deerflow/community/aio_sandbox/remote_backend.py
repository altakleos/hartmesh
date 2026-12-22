"""Remote sandbox backend — delegates Pod lifecycle to the provisioner service.

The provisioner dynamically creates per-sandbox-id Pods + NodePort Services
in k3s.  The backend accesses sandbox pods directly via ``k3s:{NodePort}``.

Architecture:
    ┌────────────┐  HTTP   ┌─────────────┐  K8s API  ┌──────────┐
    │ this file  │ ──────▸ │ provisioner │ ────────▸ │   k3s    │
    │ (backend)  │         │ :8002       │           │ :6443    │
    └────────────┘         └─────────────┘           └─────┬────┘
                                                           │ creates
                           ┌─────────────┐           ┌─────▼──────┐
                           │   backend   │ ────────▸ │  sandbox   │
                           │             │  direct   │  Pod(s)    │
                           └─────────────┘ k3s:NPort └────────────┘
"""

from __future__ import annotations

import ipaddress
import logging
import posixpath
import re
from collections.abc import Mapping
from pathlib import PurePosixPath
from urllib.parse import unquote, urlsplit

import httpx
import requests

from deerflow.community.provider_credentials import redact_secret
from deerflow.config.paths import sandbox_data_thread_id
from deerflow.constants import DEFAULT_SKILLS_CONTAINER_PATH
from deerflow.integrations.lark_cli import (
    PROVISIONER_CAPABILITY_REFRESH_HEADER,
    PROVISIONER_CAPABILITY_REFRESH_LARK_BROKER,
    invalidate_cached_lark_broker_mode,
)
from deerflow.runtime.user_context import get_effective_user_id
from deerflow.skills.storage import user_should_see_legacy_skills
from deerflow.utils.thread_id import thread_storage_name

from .backend import DestroyOutcome, SandboxBackend, SandboxCreationError
from .sandbox_info import PROVENANCE_CREATED, PROVENANCE_REDISCOVERED, SandboxInfo

logger = logging.getLogger(__name__)


class RemoteSandboxIncarnationGone(RuntimeError):
    """The provisioner confirms that the observed Pod is no longer current."""


class RemoteSandboxRuntimeEnded(RuntimeError):
    """The attested Pod still exists but can never serve again."""


_LARK_CLI_RUNTIME_CONTAINER_PATH = "/mnt/integrations/lark-cli/runtime"
_PROVISIONER_EXTRA_MOUNT_PATHS = {
    "/mnt/acp-workspace",
    "/mnt/integrations/lark-cli/config",
    "/mnt/integrations/lark-cli/config/locks",
    "/mnt/integrations/lark-cli/data",
    _LARK_CLI_RUNTIME_CONTAINER_PATH,
}
_MANAGED_SKILL_CATEGORY_NAMES = (
    "public",
    "custom",
    "legacy",
    "integrations",
)
_RESERVED_SANDBOX_MOUNT_PATHS = (
    "/mnt/user-data",
    "/mnt/acp-workspace",
    "/mnt/integrations/lark-cli",
)

_AIO_DEFAULT_MAX_SHELL_SESSIONS = 10
# ``sandbox.environment`` keys the provider composes itself and forwards through
# dedicated request fields. Sending them in the operator map as well would spend
# the provisioner's entry budget on values it already owns, so the map trimmed
# here leaves the published 32-entry limit entirely to the operator.
PROVISIONER_OWNED_ENVIRONMENT_KEYS = frozenset({"AIO_BASH_MAX_SESSIONS", "MAX_SHELL_SESSIONS", "DEERFLOW_LARK_BROKER_URL"})
# The provisioner's own limits for the forwarded map. Checked here so a config
# that cannot be delivered fails at Gateway start-up with the setting named,
# instead of surfacing later as a bare 422 on every sandbox create.
_PROVISIONER_ENVIRONMENT_KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
_PROVISIONER_MAX_ENVIRONMENT_ENTRIES = 32
_PROVISIONER_MAX_ENVIRONMENT_VALUE_CHARS = 1024


def _is_usable_sandbox_url(url: str) -> bool:
    """Validate a base URL with both readiness clients before sending a probe."""
    if not isinstance(url, str) or not url or url != url.strip():
        return False
    try:
        parsed = urlsplit(url)
        port = parsed.port  # Validates the digits and the 0-65535 range.
    except ValueError:
        return False
    hostname = parsed.hostname
    if parsed.scheme not in ("http", "https") or not hostname:
        return False
    if any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in hostname):
        return False
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in url):
        return False
    if port == 0 or parsed.username is not None or parsed.query or parsed.fragment or "\\" in url or parsed.netloc.endswith(":"):
        return False
    try:
        ipaddress.ip_address(hostname)
    except ValueError:
        if re.fullmatch(r"[0-9.]+", hostname):
            return False
        try:
            # urllib3 validates the host labels with the "idna" codec only when
            # it opens the connection, after requests' prepare step. Empty or
            # over-long labels raise LocationParseError there, which is not a
            # RequestException and would escape the sync readiness loop.
            # Percent-encoded dots are decoded first so they cannot hide an
            # empty label from the check.
            unquote(hostname).encode("idna")
        except UnicodeError:
            return False
    probe_url = f"{url}/v1/sandbox"
    try:
        httpx.Request("GET", probe_url)
    except (httpx.InvalidURL, UnicodeError, ValueError):
        return False
    try:
        # The sync probe uses requests, whose host parsing is stricter for
        # some forms (for example a leading-dot label). Reject those here
        # rather than stall the readiness budget on an unusable URL.
        requests.Request("GET", probe_url).prepare()
    except (requests.RequestException, UnicodeError, ValueError):
        return False
    return True


def _pod_uid(value: object) -> str | None:
    return value if isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9._-]+", value) else None


def _running(payload: dict) -> bool:
    return payload.get("status") == "Running" and payload.get("sandbox_crash_looping", False) is False


def _ended(payload: dict) -> bool:
    """A final phase or a crash loop, unlike a Pod that is still starting or stopping."""
    phase = payload.get("status")
    return phase in ("Failed", "Succeeded") or (phase == "Running" and payload.get("sandbox_crash_looping") is True)


def operator_provisioner_environment(environment: Mapping[str, str] | None) -> dict[str, str]:
    """Return the ``sandbox.environment`` entries that actually reach the provisioner.

    Keys the provider fills from dedicated request fields are dropped here, so
    the published entry limit counts operator entries only. Gateway start-up
    and ``RemoteSandboxBackend`` both go through this function; a map that one
    of them publishes and the other trims would drift.
    """
    return {name: value for name, value in (environment or {}).items() if name not in PROVISIONER_OWNED_ENVIRONMENT_KEYS}


def check_provisioner_environment(environment: dict[str, str]) -> None:
    """Raise ``ValueError`` when the provisioner would reject ``sandbox.environment``.

    Messages name the setting and the offending key but never echo a value,
    because these entries commonly carry credentials.
    """
    if len(environment) > _PROVISIONER_MAX_ENVIRONMENT_ENTRIES:
        raise ValueError(f"sandbox.environment carries {len(environment)} entries; the provisioner applies at most {_PROVISIONER_MAX_ENVIRONMENT_ENTRIES}")
    for name, value in environment.items():
        if not _PROVISIONER_ENVIRONMENT_KEY.fullmatch(name):
            raise ValueError(f"sandbox.environment key {name!r} must match [A-Za-z_][A-Za-z0-9_]* and be at most 64 characters")
        if "\x00" in value:
            raise ValueError(f"sandbox.environment value for {name!r} contains a NUL byte")
        if len(value) > _PROVISIONER_MAX_ENVIRONMENT_VALUE_CHARS:
            raise ValueError(f"sandbox.environment value for {name!r} exceeds {_PROVISIONER_MAX_ENVIRONMENT_VALUE_CHARS} characters")


def _normalize_skills_container_path(container_path: str) -> str:
    """Return a canonical skills root that cannot overlap platform mounts."""
    candidate = container_path
    if not candidate or not candidate.startswith("/") or candidate.startswith("//"):
        raise ValueError("The skills container path must be an absolute non-root path")

    normalized = posixpath.normpath(candidate)
    if normalized != candidate:
        raise ValueError("The skills container path must not contain redundant separators, '.' or '..'")

    root = PurePosixPath(normalized)
    for reserved_path in _RESERVED_SANDBOX_MOUNT_PATHS:
        reserved = PurePosixPath(reserved_path)
        if root == reserved or root.is_relative_to(reserved) or reserved.is_relative_to(root):
            raise ValueError(f"The skills container path {normalized!r} overlaps reserved sandbox path {reserved_path!r}")
    return normalized


def _managed_skill_category_mount_paths(
    skills_container_path: str = DEFAULT_SKILLS_CONTAINER_PATH,
) -> set[str]:
    root = _normalize_skills_container_path(skills_container_path)
    return {posixpath.join(root, category) for category in _MANAGED_SKILL_CATEGORY_NAMES}


def _provisioner_extra_mounts_payload(
    extra_mounts: list[tuple[str, str, bool]] | None,
    *,
    skills_container_path: str = DEFAULT_SKILLS_CONTAINER_PATH,
    provision_lark_cli_runtime: bool = False,
    provision_lark_cli_broker: bool = False,
) -> list[dict[str, object]]:
    """Return only extra mounts the provisioner knows how to recreate safely.

    When ``provision_lark_cli_runtime`` is set, the provisioner supplies the
    lark-cli runtime via an init container + emptyDir, so the runtime extra mount
    is dropped here to avoid a colliding hostPath/PVC mount at the same path. The
    per-user config/locks/data mounts are still forwarded (they are mounted into
    the sandbox in Pattern A). The config root remains read-only while its
    nested locks mount is writable for lark-cli's coordination files.

    When ``provision_lark_cli_broker`` is set (Pattern B, issue #4338), the
    provisioner runs a broker sidecar that holds the credentials, so the
    config/locks/data mounts are **forwarded** (the provisioner wires them into
    the sidecar, not the sandbox) while the runtime mount is dropped. Nothing
    changes in this payload beyond keeping those credential-related mounts
    available for the provisioner to place; the runtime entry is dropped in
    both modes.
    """
    allowed_paths = _PROVISIONER_EXTRA_MOUNT_PATHS | _managed_skill_category_mount_paths(skills_container_path)
    if not extra_mounts:
        return []

    drop_runtime = provision_lark_cli_runtime or provision_lark_cli_broker

    payload: list[dict[str, object]] = []
    for host_path, container_path, read_only in extra_mounts:
        if container_path not in allowed_paths:
            continue
        if drop_runtime and container_path == _LARK_CLI_RUNTIME_CONTAINER_PATH:
            continue
        payload.append(
            {
                "host_path": host_path,
                "container_path": container_path,
                "read_only": read_only,
            }
        )
    return payload


class RemoteSandboxBackend(SandboxBackend):
    """Backend that delegates sandbox lifecycle to the provisioner service.

    All Pod creation, destruction, and discovery are handled by the
    provisioner.  This backend is a thin HTTP client.

    Typical config.yaml::

        sandbox:
          use: deerflow.community.aio_sandbox:AioSandboxProvider
          provisioner_url: http://provisioner:8002
          provisioner_api_key: $PROVISIONER_API_KEY
    """

    def __init__(
        self,
        provisioner_url: str,
        api_key: str = "",
        max_shell_sessions: int | None = None,
        *,
        required_shell_sessions: int = 0,
        max_bash_sessions: int | None = None,
        environment: dict[str, str] | None = None,
    ):
        """Initialize with the provisioner service URL and optional API key.

        Args:
            provisioner_url: URL of the provisioner service
                             (e.g., ``http://provisioner:8002``).
            api_key: Value sent as ``X-API-Key`` header on every request.
                     Leave empty to send no authentication header.
            max_shell_sessions: Optional AIO shell-session capacity forwarded
                                to each provisioned sandbox Pod.
            required_shell_sessions: Minimum usable capacity, even when new Pods use the image default.
            max_bash_sessions: Bash capacity to provision and attest before admission.
            environment: Operator ``sandbox.environment`` forwarded to the
                sandbox Pod so optional AIO services can be disabled per
                deployment (for example ``DISABLE_JUPYTER``). Keys the
                provider sets from dedicated fields are dropped before the
                request is sent.
        """
        self._provisioner_url = provisioner_url.rstrip("/")
        # The provisioner is a standalone service whose image carries only
        # app.py, so it cannot import provider_credentials: a shared rule that
        # only one side can run would compare asymmetric values. Both sides
        # therefore strip this symmetric secret inline. resolve_api_key would
        # also read the .env.example placeholder as unset, breaking a
        # deployment that configures the same placeholder on both sides.
        # A Secret mounted through envFrom keeps its trailing newline; the raw
        # value would make requests refuse the header with an error that quotes
        # the whole key.
        self._api_key = (api_key or "").strip()
        self._max_shell_sessions = max_shell_sessions
        self._max_bash_sessions = max_bash_sessions
        self._required_shell_sessions = max(required_shell_sessions, max_shell_sessions or 0)
        self._environment = operator_provisioner_environment(environment)
        check_provisioner_environment(self._environment)

    @property
    def provisioner_url(self) -> str:
        return self._provisioner_url

    def _auth_headers(self) -> dict[str, str]:
        return {"X-API-Key": self._api_key} if self._api_key else {}

    def _safe_error_text(self, exc: object) -> str:
        """Error text with the configured key scrubbed out.

        Transport refusals quote the offending header value, and these
        messages reach the error log and the model-visible tool result.
        """
        return redact_secret(exc, self._api_key)

    def _requires_shell_capacity_replacement(self, payload: dict[str, object]) -> bool:
        if self._required_shell_sessions == 0:
            return False
        reported = payload.get("max_shell_sessions", _AIO_DEFAULT_MAX_SHELL_SESSIONS)
        try:
            return int(reported) < self._required_shell_sessions
        except (TypeError, ValueError, OverflowError):
            return True

    def _requires_bash_capacity_replacement(self, payload: dict) -> bool:
        if self._max_bash_sessions is None:
            return False
        reported = payload.get("max_bash_sessions")
        if type(reported) is not int or reported <= 0:
            # Unknown metadata is not proof that a healthy Pod needs deletion.
            raise RuntimeError("Provisioner did not report valid max_bash_sessions; upgrade the provisioner before admitting Bash commands")
        return reported < self._max_bash_sessions

    def _sandbox_info(self, payload: dict, sandbox_id: str, *, check_bash_capacity: bool = True) -> SandboxInfo:
        bash_replacement = check_bash_capacity and self._requires_bash_capacity_replacement(payload)
        broker = payload.get("lark_cli_broker")
        generation = payload.get("container_id")
        directory = payload.get("thread_data_directory")
        directory_owner = payload.get("thread_data_user_id")
        return SandboxInfo(
            sandbox_id=sandbox_id,
            sandbox_url=payload["sandbox_url"],
            container_id=_pod_uid(generation),
            runtime_running=_running(payload),
            runtime_ended=_ended(payload),
            lark_cli_broker=broker if isinstance(broker, bool) else None,
            thread_data_directory=directory if isinstance(directory, str) else None,
            thread_data_user_id=directory_owner if isinstance(directory_owner, str) else None,
            thread_storage_root_qualified=payload.get("thread_storage_root_qualified") is True,
            requires_replacement=self._requires_shell_capacity_replacement(payload) or bash_replacement,
        )

    def require_thread_data_directory(self, thread_id: str, info: SandboxInfo, *, user_id: str, refresh: bool = False) -> str:
        expected = thread_storage_name(sandbox_data_thread_id(thread_id))
        observed = self.discover(info.sandbox_id) if refresh else info
        if refresh and info.container_id:
            if observed is None:
                # Discovery also returns None for transport or Service failures.
                # Use the separate, strict Pod presence API before forgetting it.
                current = self.inspect_runtime(info.sandbox_id)
                gone = current is None or (current.container_id and current.container_id != info.container_id)
            else:
                gone = observed.container_id and observed.container_id != info.container_id
            if gone:
                raise RemoteSandboxIncarnationGone("Provisioner could not attest the original sandbox Pod because its incarnation changed or disappeared")
        if (
            observed is None
            or not info.container_id
            or observed.container_id != info.container_id
            or observed.sandbox_url != info.sandbox_url
            or not observed.thread_storage_root_qualified
            or observed.thread_data_directory != expected
            or observed.thread_data_user_id not in (None, user_id)
        ):
            raise RuntimeError("Provisioner could not attest the expected sandbox thread storage layout; check its version and storage configuration")
        if refresh and observed.runtime_running is not True:
            if observed.runtime_ended:
                raise RemoteSandboxRuntimeEnded("The sandbox Pod has ended")
            raise RuntimeError("Provisioner could not attest that the sandbox Pod is running; retry after it is ready")
        return info.container_id

    def _require_case_safe_provisioner(self) -> None:
        try:
            response = requests.get(f"{self._provisioner_url}/api/capabilities", headers=self._auth_headers(), timeout=10)
            response.raise_for_status()
            payload = response.json()
        except (requests.RequestException, ValueError):
            payload = None
        if not isinstance(payload, dict) or payload.get("case_safe_thread_directories") is not True:
            raise RuntimeError("Provisioner must support case-safe thread storage before starting this sandbox")
        if payload.get("thread_storage_root_qualified") is not True:
            raise RuntimeError("Provisioner sandbox storage is unqualified; check its shared root or qualify its external storage offline")

    # ── SandboxBackend interface ──────────────────────────────────────────

    def create(
        self,
        thread_id: str | None,
        sandbox_id: str,
        extra_mounts: list[tuple[str, str, bool]] | None = None,
        *,
        user_id: str | None = None,
        skills_container_path: str = DEFAULT_SKILLS_CONTAINER_PATH,
        provision_lark_cli_runtime: bool = False,
        provision_lark_cli_broker: bool = False,
    ) -> SandboxInfo:
        """Create a sandbox Pod + Service via the provisioner.

        Calls ``POST /api/qualified-sandboxes`` which creates a dedicated Pod +
        NodePort Service in k3s.
        """
        return self._provisioner_create(
            thread_id,
            sandbox_id,
            extra_mounts,
            user_id=user_id,
            skills_container_path=skills_container_path,
            provision_lark_cli_runtime=provision_lark_cli_runtime,
            provision_lark_cli_broker=provision_lark_cli_broker,
        )

    def destroy(self, info: SandboxInfo) -> DestroyOutcome:
        """Request fenced removal of the attested Pod.

        Answers ``ABSENT`` once the provisioner accepts the deletion. The
        request names the Pod's UID, and Kubernetes never revives a Pod it is
        terminating, so waiting here would only make an eviction look failed
        and cost further sandboxes. Quarantine clears on ``is_absent`` alone.
        """
        uid = _pod_uid(info.container_id)
        if not uid:
            raise RuntimeError("Provisioner destroy requires an attested Pod UID")
        self._provisioner_destroy(info.sandbox_id, uid)
        return DestroyOutcome.ABSENT

    def is_alive(self, info: SandboxInfo) -> bool:
        """Check whether the sandbox Pod is running."""
        return self._provisioner_is_alive(info.sandbox_id, expected=info)

    def is_absent(self, sandbox_id: str) -> bool:
        """Require a Pod-presence attestation independent of Service readiness."""
        return self.inspect_runtime(sandbox_id) is None

    def inspect_runtime(self, sandbox_id: str) -> SandboxInfo | None:
        """Inspect Pod identity even when its Service is missing or unready."""
        try:
            response = requests.get(
                f"{self._provisioner_url}/api/sandboxes/{sandbox_id}/presence",
                headers=self._auth_headers(),
                timeout=10,
            )
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict) or payload.get("sandbox_id") != sandbox_id or not isinstance(payload.get("exists"), bool):
                raise RuntimeError(f"Provisioner did not attest Pod presence for sandbox {sandbox_id}")
            generation = payload.get("container_id")
            if generation is not None and not _pod_uid(generation):
                raise RuntimeError(f"Provisioner did not attest a valid Pod generation for sandbox {sandbox_id}")
            if payload["exists"] is False:
                if generation is not None:
                    raise RuntimeError(f"Provisioner reported a generation for absent sandbox {sandbox_id}")
                return None
            return SandboxInfo(sandbox_id, "", container_id=generation, lark_cli_broker=None)
        except (requests.RequestException, ValueError) as exc:
            # from None: the cause keeps the unredacted transport text, and
            # upstream logger.exception calls print the whole chain.
            raise RuntimeError(f"Could not inspect runtime for sandbox {sandbox_id}: {self._safe_error_text(exc)}") from None

    def discover(self, sandbox_id: str) -> SandboxInfo | None:
        """Discover an existing sandbox via the provisioner.

        Calls ``GET /api/sandboxes/{sandbox_id}`` and returns info if
        the Pod exists.
        """
        return self._provisioner_discover(sandbox_id)

    def list_running(self) -> list[SandboxInfo]:
        """Return all sandboxes currently managed by the provisioner.

        Calls ``GET /api/sandboxes`` so that ``AioSandboxProvider._reconcile_orphans()``
        can adopt pods that were created by a previous process and were never
        explicitly destroyed.
        Without this, a process restart silently orphans all existing k8s Pods —
        they stay running forever because the idle checker only
        tracks in-process state.
        """
        return self._provisioner_list()

    # ── Provisioner API calls ─────────────────────────────────────────────

    def _provisioner_list(self) -> list[SandboxInfo]:
        """GET /api/sandboxes → list all running sandboxes."""
        try:
            resp = requests.get(f"{self._provisioner_url}/api/sandboxes", headers=self._auth_headers(), timeout=10)
            resp.raise_for_status()
            data = resp.json()
            if not isinstance(data, dict):
                logger.warning("Provisioner list_running returned non-dict payload: %r", type(data))
                return []

            sandboxes = data.get("sandboxes", [])
            if not isinstance(sandboxes, list):
                logger.warning("Provisioner list_running returned non-list sandboxes: %r", type(sandboxes))
                return []

            infos: list[SandboxInfo] = []
            for sandbox in sandboxes:
                if not isinstance(sandbox, dict):
                    logger.warning("Provisioner list_running entry is not a dict: %r", type(sandbox))
                    continue

                sandbox_id = sandbox.get("sandbox_id")
                sandbox_url = sandbox.get("sandbox_url")
                if isinstance(sandbox_id, str) and sandbox_id and _is_usable_sandbox_url(sandbox_url):
                    infos.append(self._sandbox_info(sandbox, sandbox_id))

            logger.info("Provisioner list_running: %d sandbox(es) found", len(infos))
            return infos
        except requests.RequestException as exc:
            logger.warning("Provisioner list_running failed: %s", self._safe_error_text(exc))
            return []

    def _provisioner_create(
        self,
        thread_id: str | None,
        sandbox_id: str,
        extra_mounts: list[tuple[str, str, bool]] | None = None,
        *,
        user_id: str | None = None,
        skills_container_path: str = DEFAULT_SKILLS_CONTAINER_PATH,
        provision_lark_cli_runtime: bool = False,
        provision_lark_cli_broker: bool = False,
    ) -> SandboxInfo:
        """POST /api/qualified-sandboxes → create Pod + Service."""
        effective_user_id = user_id or get_effective_user_id()
        data_thread = sandbox_data_thread_id(thread_id) if thread_id is not None else None
        directory = thread_storage_name(data_thread or sandbox_id)
        self._require_case_safe_provisioner()
        include_legacy_skills = user_should_see_legacy_skills(effective_user_id)
        normalized_skills_container_path = _normalize_skills_container_path(skills_container_path)
        payload = {
            "sandbox_id": sandbox_id,
            "thread_id": data_thread,
            "thread_data_directory": directory,
            "user_id": effective_user_id,
            "include_legacy_skills": include_legacy_skills,
            "skills_container_path": normalized_skills_container_path,
            "provision_lark_cli_runtime": provision_lark_cli_runtime,
            "provision_lark_cli_broker": provision_lark_cli_broker,
        }
        if self._max_shell_sessions is not None:
            payload["max_shell_sessions"] = self._max_shell_sessions
        if self._max_bash_sessions is not None:
            payload["max_bash_sessions"] = self._max_bash_sessions
        if self._environment:
            payload["environment"] = dict(self._environment)
        provisioner_extra_mounts = _provisioner_extra_mounts_payload(
            extra_mounts,
            skills_container_path=normalized_skills_container_path,
            provision_lark_cli_runtime=provision_lark_cli_runtime,
            provision_lark_cli_broker=provision_lark_cli_broker,
        )
        if provisioner_extra_mounts:
            payload["extra_mounts"] = provisioner_extra_mounts
        try:
            resp = requests.post(
                f"{self._provisioner_url}/api/qualified-sandboxes",
                json=payload,
                headers=self._auth_headers(),
                timeout=30,
                allow_redirects=False,
            )
            resp.raise_for_status()
            if not 200 <= resp.status_code < 300:
                raise RuntimeError(f"Provisioner create returned unconfirmed HTTP {resp.status_code} for sandbox {sandbox_id}")

            # A successful POST may also have adopted an existing Pod. A
            # malformed body cannot establish ownership by logical name.
            info = SandboxInfo(sandbox_id, "")
            prefix = f"Provisioner returned HTTP {resp.status_code} for sandbox {sandbox_id}"
            try:
                data = resp.json()
            except ValueError:
                raise SandboxCreationError(f"{prefix} with invalid JSON", info=info) from None
            if not isinstance(data, dict):
                raise SandboxCreationError(f"{prefix} with a non-object payload", info=info)
            generation = _pod_uid(data.get("container_id"))
            if data.get("sandbox_id") != sandbox_id or not generation:
                raise SandboxCreationError(f"{prefix} without verified identity", info=info)
            info.container_id = generation
            if data.get("created") is True:
                info.provenance = PROVENANCE_CREATED
            elif data.get("created") is False:
                info.provenance = PROVENANCE_REDISCOVERED
            if not _is_usable_sandbox_url(data.get("sandbox_url")):
                raise SandboxCreationError(f"{prefix} with an invalid sandbox_url", info=info)
            if not _running(data) and not (data.get("status") == "Pending" and data.get("sandbox_crash_looping", False) is False):
                raise SandboxCreationError(f"{prefix} without verified Pod readiness", info=info)
            provenance = info.provenance
            info = self._sandbox_info(data, sandbox_id, check_bash_capacity=False)
            info.provenance = provenance
            try:
                self.require_thread_data_directory(thread_id or sandbox_id, info, user_id=effective_user_id)
                insufficient_bash = self._requires_bash_capacity_replacement(data)
            except RuntimeError as exc:
                raise SandboxCreationError(str(exc), info=info) from exc
            if insufficient_bash:
                raise SandboxCreationError(f"Provisioner returned sandbox {sandbox_id} with insufficient Bash-session capacity", info=info)
            if self._max_shell_sessions is not None and "max_shell_sessions" not in data:
                raise SandboxCreationError("Provisioner did not report max_shell_sessions; Gateway/provisioner version skew prevents shell-capacity validation", info=info)
            if self._requires_shell_capacity_replacement(data):
                raise SandboxCreationError(f"Provisioner returned sandbox {sandbox_id} with insufficient shell-session capacity", info=info)
            if provision_lark_cli_runtime or provision_lark_cli_broker:
                if data.get("lark_cli_broker") is not provision_lark_cli_broker:
                    raise SandboxCreationError(
                        f"Provisioner returned sandbox {sandbox_id} with unverified or incompatible Lark broker mode",
                        info=info,
                    )
            logger.info("Provisioner returned sandbox %s (%s)", sandbox_id, info.provenance)
            return info
        except requests.RequestException as exc:
            self._drop_cached_lark_broker_mode_on_conflict(exc)
            logger.error(f"Provisioner create failed for {sandbox_id}: {self._safe_error_text(exc)}")
            raise RuntimeError(f"Provisioner create failed: {self._safe_error_text(exc)}") from None

    def _drop_cached_lark_broker_mode_on_conflict(self, exc: requests.RequestException) -> None:
        """Honor the provisioner's capability-refresh marker on create conflicts.

        A 409/503 carrying the marker means the requested lark provisioning mode
        conflicts with the provisioner's *current* configuration (e.g. the broker
        image was added or removed after this process cached its capability
        observation). Dropping that observation makes the next acquire re-probe
        instead of repeating the same failure until the cache TTL — up to 300s
        for a confirmed non-broker — expires. Coordination 409s (capacity,
        incompatible existing Pod, still terminating) carry no marker and leave
        the cache untouched.
        """
        response = getattr(exc, "response", None)
        if response is None:
            return
        try:
            marked = response.headers.get(PROVISIONER_CAPABILITY_REFRESH_HEADER) == PROVISIONER_CAPABILITY_REFRESH_LARK_BROKER
        except Exception:
            return
        if marked:
            invalidate_cached_lark_broker_mode(self._provisioner_url, self._api_key)

    def _provisioner_destroy(self, sandbox_id: str, pod_uid: str) -> None:
        """Use a distinct route so older replicas cannot ignore a UID parameter."""
        try:
            resp = requests.delete(
                f"{self._provisioner_url}/api/sandboxes/{sandbox_id}/recovery",
                headers=self._auth_headers(),
                params={"pod_uid": pod_uid},
                timeout=15,
                allow_redirects=False,
            )
            if not 200 <= resp.status_code < 300:
                raise RuntimeError(f"Provisioner destroy failed for {sandbox_id}: HTTP {resp.status_code}")
        except requests.RequestException as exc:
            raise RuntimeError(f"Provisioner destroy failed for {sandbox_id}: {self._safe_error_text(exc)}") from None

    def _provisioner_is_alive(self, sandbox_id: str, *, expected: SandboxInfo | None = None) -> bool:
        """GET /api/sandboxes/{sandbox_id} → check Pod phase."""
        try:
            resp = requests.get(
                f"{self._provisioner_url}/api/sandboxes/{sandbox_id}",
                headers=self._auth_headers(),
                timeout=10,
            )
        except requests.RequestException as exc:
            raise RuntimeError(f"Provisioner health check failed for {sandbox_id}: {self._safe_error_text(exc)}") from None

        if resp.status_code == 404:
            return False
        if not 200 <= resp.status_code < 300:
            # The upstream body can echo request headers or proxy diagnostics,
            # and this error is logged by _check_tracked_sandbox_alive; report
            # the operation and status without copying it.
            raise RuntimeError(f"Provisioner health check failed for {sandbox_id}: HTTP {resp.status_code}")

        data = resp.json()
        if expected is not None and (not isinstance(data, dict) or data.get("sandbox_id") != sandbox_id or not expected.container_id or data.get("container_id") != expected.container_id or data.get("sandbox_url") != expected.sandbox_url):
            raise RuntimeError("Provisioner could not attest the current sandbox endpoint")
        return _running(data)

    def _provisioner_discover(self, sandbox_id: str) -> SandboxInfo | None:
        """GET /api/sandboxes/{sandbox_id} → discover existing sandbox."""
        try:
            resp = requests.get(
                f"{self._provisioner_url}/api/sandboxes/{sandbox_id}",
                headers=self._auth_headers(),
                timeout=10,
            )
            if resp.status_code == 404:
                return None
            resp.raise_for_status()
            data = resp.json()
            if not isinstance(data, dict) or data.get("sandbox_id") != sandbox_id or not _is_usable_sandbox_url(data.get("sandbox_url")):
                raise RuntimeError("Provisioner could not attest the sandbox endpoint")
            return self._sandbox_info(data, sandbox_id)
        except requests.RequestException as exc:
            logger.debug(f"Provisioner discover failed for {sandbox_id}: {self._safe_error_text(exc)}")
            return None
