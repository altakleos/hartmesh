"""Local container backend for sandbox provisioning.

Manages sandbox containers using Docker or Apple Container on the local machine.
Handles container lifecycle, port allocation, and cross-process container discovery.
"""

from __future__ import annotations

import csv
import dataclasses
import hashlib
import ipaddress
import json
import logging
import os
import platform
import posixpath
import re
import secrets
import shlex
import socket
import subprocess
import threading
import time
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath
from urllib.parse import urlparse

from deerflow.config.paths import is_skill_sandbox_scope, sandbox_data_thread_id
from deerflow.config.sandbox_config import DEFAULT_RUNS_PER_SYNTH_SANDBOX, resident_shell_sessions
from deerflow.spaces.backings import BackingUnavailable
from deerflow.spaces.docker import StorageHostUnqualified
from deerflow.spaces.native_create_evidence import _unique_object
from deerflow.spaces.native_teardown_evidence import NativeTeardownResource
from deerflow.spaces.runtime_owner import StorageRuntimeUnavailable
from deerflow.utils.network import get_free_port, release_port

from .backend import DestroyOutcome, SandboxBackend, wait_for_sandbox_ready
from .native_creation import NATIVE_CREATE_HANDOFF, NativeCreateBridge, NativeCreateUnconfirmed
from .network_proxy import RELAY_AUTH_HEADER, RELAY_TOKEN_ENV
from .sandbox_info import PROVENANCE_CREATED, PROVENANCE_REDISCOVERED, SandboxInfo

logger = logging.getLogger(__name__)

_AIO_DEFAULT_MAX_SHELL_SESSIONS = 10
_START_TOKEN_LABEL = "deerflow.start_token"
_NATIVE_SLOT_INVENTORY_DEADLINE = ContextVar("native_slot_inventory_deadline", default=None)
# How long a stop waits for Docker to finish its own --rm removal, managed or not.
_OPEN_REMOVAL_SECONDS = 2.0
_PARTIAL_SET_PASSES = 3
_PARTIAL_SET_SECONDS = 60


def _native_creation_diagnostic(error: NativeCreateUnconfirmed, *, withdrawn: bool = False) -> str:
    """Log bounded causal locations, never exception text or subprocess payloads."""

    def bounded_name(value):
        return value[:64].encode("ascii", errors="replace").decode("ascii")

    handoff = error.handoff
    attempt_id = getattr(getattr(handoff, "attempt", None), "id", None)
    if not isinstance(attempt_id, str) or re.fullmatch(r"[0-9a-f]{32}", attempt_id) is None:
        attempt_id = None
    causes, seen = [], set()
    current = error
    while current is not None and len(causes) < 8 and id(current) not in seen:
        seen.add(id(current))
        frames, traceback = [], current.__traceback__
        while traceback is not None:
            code = traceback.tb_frame.f_code
            # The frames of a child's wait would push out the step that waited.
            if code.co_filename != subprocess.__file__:
                frames.append({"file": bounded_name(Path(code.co_filename).name), "function": bounded_name(code.co_name), "line": traceback.tb_lineno})
                frames = frames[-3:]
            traceback = traceback.tb_next
        cause = {"type": bounded_name(type(current).__name__), "origin": frames}
        for field in ("errno", "returncode"):
            value = getattr(current, field, None)
            if type(value) is int and -(2**31) <= value < 2**31:
                cause[field] = value
        causes.append(cause)
        current = current.__cause__ or (None if current.__suppress_context__ else current.__context__)
    return json.dumps({"attempt_id": attempt_id, "primary_submitted": getattr(handoff, "submitted", False) is True, "withdrawn": withdrawn, "causes": causes, "truncated": current is not None}, separators=(",", ":"))


class ChatMountMismatch(BackingUnavailable):
    """A known container for this owner requires a different mount profile."""


@dataclass(frozen=True)
class NativeSlotContainer:
    """Actual containment correlation only; never admission or cleanup authority."""

    container_id: str
    container_name: str
    sandbox_id: str
    owner: tuple[str, str]
    slots: tuple[str, ...]
    daemon_id: str
    running: bool
    auto_remove: bool
    created_at: str
    network_mode: str = "open"
    policy_digest: str | None = None
    resources: tuple[NativeTeardownResource, ...] = ()


@dataclass(frozen=True)
class NativeMountlessContainer(NativeSlotContainer):
    """Inspected accounting correlation, never process-created provenance."""

    mountless_binds: tuple[tuple[str, str, bool], ...] = ()


def _native_inspection(entry, identifier, daemon_id, *, slot_id=None, require_open=False, allow_mountless=False):
    prefix = "hartmesh.storage.space."
    name, created = entry.get("Name"), entry.get("Created")
    labels = entry["Config"]["Labels"]
    running, auto_remove = entry["State"]["Running"], entry["HostConfig"]["AutoRemove"]
    if (
        entry.get("Id") != identifier
        or not isinstance(name, str)
        or re.fullmatch(r"/[A-Za-z0-9][A-Za-z0-9_.-]{0,254}", name) is None
        or not isinstance(created, str)
        or len(created) > 128
        or datetime.fromisoformat(created).tzinfo is None
        or not isinstance(labels, dict)
        or any(not isinstance(key, str) or not isinstance(value, str) for key, value in labels.items())
        or type(running) is not bool
        or type(auto_remove) is not bool
        or labels.get("deerflow.role") != "sandbox"
        or labels.get("hartmesh.chat.storage") != "on"
        or (slot_id is not None and labels.get(prefix + slot_id) != "1")
        or any(re.fullmatch(r"[0-9a-f]{32}", key[len(prefix) :]) is None or value != "1" for key, value in labels.items() if key.startswith(prefix))
    ):
        raise ValueError("Slot container lacks exact immutable inspection facts")
    owner, thread, sandbox = (labels.get(key) for key in ("deerflow.owner_user_id", "deerflow.thread_id", "deerflow.sandbox_id"))
    if any(not isinstance(value, str) or not value.strip() or len(value) > 512 for value in (owner, thread, sandbox)):
        raise ValueError("Slot container attribution is unavailable")
    if labels.get("deerflow.network_mode") not in {"open", "blocked", "allowlist"} or (require_open and labels.get("deerflow.network_mode") != "open"):
        # Do not derive another prefix's paired network resources
        # or self-attest a complete restricted resource set.
        raise ValueError("Native slot inventory cannot qualify this restricted resource set")
    slots = tuple(sorted(key[len(prefix) :] for key in labels if key.startswith(prefix)))
    if not slots and not allow_mountless:
        raise ValueError("Native candidate has no exact physical slots")
    return NativeSlotContainer(identifier, name[1:], sandbox, (owner, thread), slots, daemon_id, running, auto_remove, created, labels["deerflow.network_mode"])


def _parse_bash_capacity(config: dict) -> int:
    value = _extract_container_environment(config, "AIO_BASH_MAX_SESSIONS")
    try:
        return max(0, int(value)) if value is not None else 50
    except (TypeError, ValueError):
        return 0


class _ExistingRestrictedSandbox(RuntimeError):
    def __init__(self, info: SandboxInfo):
        super().__init__(f"restricted sandbox {info.sandbox_id} already exists")
        self.info = info


@dataclass(eq=False)
class _RestrictedProxyState:
    """Track this call's proxy boundary, also identifying its cleanup entry."""

    proxy_may_exist: bool = False
    # Labels every resource this attempt creates, so its rollback can tell them
    # from those of a peer that won the same deterministic names.
    start_token: str = dataclasses.field(default_factory=lambda: secrets.token_hex(16))


@dataclass(eq=False)
class _UncertainStart:
    """Identify an open-mode port whose container start outcome is unknown.

    ``start_token`` is also written to the container as a label, so a later
    attempt can prove a leftover came from this exact start rather than from
    an older or newer generation of the same sandbox.
    """

    start_token: str = dataclasses.field(default_factory=lambda: secrets.token_hex(16))


@dataclass(frozen=True)
class _MountInspection:
    type: str
    source: str
    destination: str
    writable: bool
    propagation: str


def _inspect_mounts(entry):
    raw = entry.get("Mounts")
    if not isinstance(raw, list):
        return None
    result = []
    for mount in raw:
        if not isinstance(mount, dict) or type(mount.get("RW")) is not bool or any(not isinstance(mount.get(key), str) for key in ("Type", "Source", "Destination", "Propagation")):
            return None
        result.append(_MountInspection(mount["Type"], mount["Source"], mount["Destination"], mount["RW"], mount["Propagation"]))
    return tuple(result)


@dataclass(frozen=True)
class _ContainerInspection:
    created_at: float
    host_port: int | None
    labels: dict[str, str]
    image: str
    networks: frozenset[str]
    relay_token: str | None = None
    max_shell_sessions: int | None = None
    max_bash_sessions: int | None = None
    container_id: str | None = None
    mounts: tuple[_MountInspection, ...] | None = None


@dataclass(frozen=True)
class _NetworkInspection:
    driver: str
    internal: bool
    labels: dict[str, str]
    options: dict[str, str]


def _parse_docker_timestamp(raw: str) -> float:
    """Parse Docker's ISO 8601 timestamp into a Unix epoch float.

    Docker returns timestamps with nanosecond precision and a trailing ``Z``
    (e.g. ``2026-04-08T01:22:50.123456789Z``).  Python's ``fromisoformat``
    accepts at most microseconds and (pre-3.11) does not accept ``Z``, so the
    string is normalized before parsing.  Returns ``0.0`` on empty input or
    parse failure so callers can use ``0.0`` as a sentinel for "unknown age".
    """
    if not raw:
        return 0.0
    try:
        s = raw.strip()
        if "." in s:
            dot_pos = s.index(".")
            tz_start = dot_pos + 1
            while tz_start < len(s) and s[tz_start].isdigit():
                tz_start += 1
            frac = s[dot_pos + 1 : tz_start][:6]  # truncate to microseconds
            tz_suffix = s[tz_start:]
            s = s[: dot_pos + 1] + frac + tz_suffix
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        return datetime.fromisoformat(s).timestamp()
    except (ValueError, TypeError) as e:
        logger.debug(f"Could not parse docker timestamp {raw!r}: {e}")
        return 0.0


def _extract_host_port(inspect_entry: dict, container_port: int, *, include_stopped: bool = False) -> int | None:
    """Extract the host port mapped to ``container_port/tcp`` from a docker inspect entry.

    Returns None if the container has no port mapping for that port. Teardown
    may use configured bindings after Docker clears a stopped container's
    active mappings; ordinary discovery still requires an active mapping.
    """
    try:
        ports = (inspect_entry.get("NetworkSettings") or {}).get("Ports") or {}
        bindings = ports.get(f"{container_port}/tcp") or []
        if not bindings and include_stopped:
            ports = (inspect_entry.get("HostConfig") or {}).get("PortBindings") or {}
            bindings = ports.get(f"{container_port}/tcp") or []
        if bindings:
            host_port = bindings[0].get("HostPort")
            if host_port:
                parsed = int(host_port)
                return parsed if 0 < parsed <= 65535 else None
    except (ValueError, TypeError, AttributeError):
        pass
    return None


def _extract_container_environment(config: dict, name: str) -> str | None:
    """Read one exact environment value from Docker inspect data."""
    prefix = f"{name}="
    for item in config.get("Env") or []:
        if isinstance(item, str) and item.startswith(prefix):
            value = item[len(prefix) :]
            return value or None
    return None


def _format_container_mount(runtime: str, host_path: str, container_path: str, read_only: bool) -> list[str]:
    """Format a bind-mount argument for the selected runtime.

    Docker's ``-v host:container`` syntax is ambiguous for Windows drive-letter
    paths like ``D:/...`` because ``:`` is both the drive separator and the
    volume separator. Use ``--mount type=bind,...`` for Docker to avoid that
    parsing ambiguity. Apple Container keeps using ``-v``.
    """
    if runtime == "docker":
        mount_spec = f"type=bind,src={host_path},dst={container_path}"
        if read_only:
            mount_spec += ",readonly"
        return ["--mount", mount_spec]

    mount_spec = f"{host_path}:{container_path}"
    if read_only:
        mount_spec += ":ro"
    return ["-v", mount_spec]


def _redact_container_command_for_log(cmd: list[str]) -> list[str]:
    """Return a Docker/Container command with environment values redacted."""
    redacted: list[str] = []
    redact_next_env = False

    for arg in cmd:
        if redact_next_env:
            if "=" in arg:
                key = arg.split("=", 1)[0]
                redacted.append(f"{key}=<redacted>" if key else "<redacted>")
            else:
                redacted.append(arg)
            redact_next_env = False
            continue

        if arg in {"-e", "--env"}:
            redacted.append(arg)
            redact_next_env = True
            continue

        if arg.startswith("--env="):
            value = arg.removeprefix("--env=")
            if "=" in value:
                key = value.split("=", 1)[0]
                redacted.append(f"--env={key}=<redacted>" if key else "--env=<redacted>")
            else:
                redacted.append(arg)
            continue

        redacted.append(arg)

    return redacted


def _format_container_command_for_log(cmd: list[str]) -> str:
    if os.name == "nt":
        return subprocess.list2cmdline(cmd)
    return shlex.join(cmd)


def _normalize_sandbox_host(host: str) -> str:
    return host.strip().lower()


def _is_ipv6_loopback_sandbox_host(host: str) -> bool:
    return _normalize_sandbox_host(host) in {"::1", "[::1]"}


def _is_loopback_sandbox_host(host: str) -> bool:
    return _normalize_sandbox_host(host) in {"", "localhost", "127.0.0.1", "::1", "[::1]"}


def _is_ip_bind_spec(value: str) -> bool:
    """Return True when ``value`` (bare or bracketed) is an IP literal."""
    inner = value.strip()
    if inner.startswith("[") and inner.endswith("]"):
        inner = inner[1:-1]
    try:
        ipaddress.ip_address(inner)
        return True
    except ValueError:
        return False


def _normalize_docker_bind_spec(value: str) -> str:
    """Bracket bare IPv6 literals for Docker's ``-p`` publish syntax.

    Docker requires the host part of a publish spec to be a bracketed IPv6
    literal (``[fd00::1]:port:8080``), but operators writing the bind override
    naturally give the bare address. Raw and already-bracketed IPv6 forms are
    normalized; IPv4 addresses and hostnames pass through unchanged.
    """
    candidate = value.strip()
    inner = candidate
    if candidate.startswith("[") and candidate.endswith("]"):
        inner = candidate[1:-1]
    try:
        if ipaddress.ip_address(inner).version == 6:
            return f"[{inner}]"
    except ValueError:
        pass
    return candidate


# Fallback gateway of Docker's default bridge network (docker0). Used when the
# daemon cannot be queried (see _docker_bridge_gateway_ip) so non-loopback
# sandbox deployments still get a host-only bind instead of 0.0.0.0.
_DOCKER_BRIDGE_GATEWAY_FALLBACK = "172.17.0.1"

# Hardening defaults for sandbox containers. The sandbox executes untrusted,
# model-authored code, so containers get bounded resources by default; every
# value can be tuned or disabled through the corresponding DEER_FLOW_SANDBOX_*
# environment variable (see _start_container).
_DEFAULT_SANDBOX_MEMORY = "2g"
# The trusted network-policy sidecar is a small Python process; its memory
# limit is tunable through DEER_FLOW_SANDBOX_PROXY_MEMORY (see
# _start_network_proxy) so a memory-budgeted host can size it from a
# measurement instead of inheriting this default.
_DEFAULT_PROXY_MEMORY = "256m"
_DEFAULT_SANDBOX_CPUS = "2"
_DEFAULT_SANDBOX_PIDS_LIMIT = "512"
# The trusted network-policy sidecar is a small Python process; its memory
# limit is tunable through DEER_FLOW_SANDBOX_PROXY_MEMORY (see
# _start_network_proxy) so a memory-budgeted host can size it from a
# measurement instead of inheriting this default.
_DEFAULT_PROXY_MEMORY = "256m"
_NETWORK_PROXY_CONTAINER_SCRIPT = "/tmp/deerflow-network-proxy.py"
_NETWORK_POLICY_DIGEST_LABEL = "deerflow.network_policy_digest"
#: Whose a sandbox is, recorded when it is created (``SandboxInfo.owner``).
_OWNER_USER_LABEL = "deerflow.owner_user_id"
_OWNER_THREAD_LABEL = "deerflow.thread_id"
#: Which conversation a sandbox works for whose thread label is only a digest (``SandboxInfo.conversation``).
_DATA_THREAD_LABEL = "deerflow.data_thread_id"
_NETWORK_GATEWAY_MODE_IPV4 = "com.docker.network.bridge.gateway_mode_ipv4"
_NETWORK_GATEWAY_MODE_IPV6 = "com.docker.network.bridge.gateway_mode_ipv6"
_NETWORK_ENABLE_ICC = "com.docker.network.bridge.enable_icc"


def _docker_bridge_gateway_ip() -> str | None:
    """Return the gateway IPv4 of Docker's default bridge network, or None.

    The gateway is discovered from the daemon (``docker network inspect
    bridge``) because the address is deployment-specific: daemons with a
    custom ``bip`` or rootless/multi-network setups do not use 172.17.0.1.
    Any failure (docker missing, daemon down, unparsable or non-IPv4 output)
    returns None so the caller can fall back to the well-known default.
    """
    try:
        result = subprocess.run(
            [
                "docker",
                "network",
                "inspect",
                "bridge",
                "--format",
                "{{(index .IPAM.Config 0).Gateway}}",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        logger.debug(f"Could not query Docker bridge gateway: {e}")
        return None
    if result.returncode != 0:
        logger.debug(f"docker network inspect bridge failed: {(result.stderr or '').strip()}")
        return None
    candidate = (result.stdout or "").strip()
    try:
        if ipaddress.ip_address(candidate).version != 4:
            return None
    except ValueError:
        return None
    return candidate


_DOCKER_SERVER_OS_UNSET = object()
_DOCKER_SERVER_OS: object = _DOCKER_SERVER_OS_UNSET


def _docker_server_operating_system() -> str | None:
    """Query and cache the Docker daemon's OperatingSystem string.

    Transient probe failures are not cached so subsequent calls can retry.
    """
    global _DOCKER_SERVER_OS
    if _DOCKER_SERVER_OS is not _DOCKER_SERVER_OS_UNSET:
        return _DOCKER_SERVER_OS if isinstance(_DOCKER_SERVER_OS, str) else None
    try:
        result = subprocess.run(
            ["docker", "info", "--format", "{{json .OperatingSystem}}"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError) as exc:
        logger.warning("Could not identify the Docker server platform; assuming non-Desktop: %s", exc)
        return None
    if result.returncode != 0:
        logger.warning("Could not identify the Docker server platform; assuming non-Desktop: %s", (result.stderr or "").strip())
        return None
    raw = (result.stdout or "").strip()
    try:
        operating_system = json.loads(raw)
    except json.JSONDecodeError:
        operating_system = raw
    normalized = operating_system if isinstance(operating_system, str) else None
    _DOCKER_SERVER_OS = normalized
    return normalized


def _docker_server_is_desktop() -> bool:
    """Detect Desktop from the daemon, including a Linux DooD Gateway."""
    operating_system = _docker_server_operating_system()
    return isinstance(operating_system, str) and "docker desktop" in operating_system.lower()


def _docker_server_uses_loopback_bind() -> bool:
    """Detect Docker daemons (Docker Desktop, OrbStack) that forward host.docker.internal to host loopback."""
    if _docker_server_is_desktop():
        return True
    operating_system = _docker_server_operating_system()
    return isinstance(operating_system, str) and "orbstack" in operating_system.lower()


def _clear_docker_desktop_cache() -> None:
    global _DOCKER_SERVER_OS
    _DOCKER_SERVER_OS = _DOCKER_SERVER_OS_UNSET


_docker_server_is_desktop.cache_clear = _clear_docker_desktop_cache  # type: ignore[attr-defined]
_docker_server_uses_loopback_bind.cache_clear = _clear_docker_desktop_cache  # type: ignore[attr-defined]


def _resolve_docker_bind_host(sandbox_host: str | None = None, bind_host: str | None = None) -> str:
    """Choose the host interface for legacy Docker ``-p`` sandbox publishing.

    Bare-metal/local runs talk to sandboxes through localhost and bind to
    127.0.0.1, so the sandbox HTTP API (which has no authentication — anyone
    who can reach it gets arbitrary shell execution) is never exposed on
    other host interfaces.

    Non-loopback sandbox hosts (typically Docker-outside-of-Docker via
    ``host.docker.internal``) used to bind 0.0.0.0, which published the
    unauthenticated exec API on every interface of the host. They now bind
    the address the sandbox host itself resolves to: ``host.docker.internal``
    follows the daemon's ``host-gateway-ip`` mapping (customizable, possibly
    IPv6), so resolving it yields exactly where the gateway will connect —
    the published port and the advertised sandbox URL always match. On
    Docker Desktop and OrbStack, resolving ``host.docker.internal`` yields an
    internal VM gateway address that the host OS cannot bind, so Desktop
    daemons default to host loopback (127.0.0.1) for ``host.docker.internal``;
    they forward ``host.docker.internal`` to host loopback automatically. Custom non-loopback
    sandbox hosts on Desktop daemons continue to bind their resolved address.
    Only when resolution fails does the
    default bridge gateway serve as a best-effort fallback (with a warning).
    Operators that genuinely need the old broad bind (e.g. remote clients
    connecting to the sandbox API directly) can restore it with
    ``DEER_FLOW_SANDBOX_BIND_HOST=0.0.0.0`` — that re-exposes an
    unauthenticated shell endpoint and should be paired with an external
    firewall. When operators choose an IPv6 loopback sandbox host, bind
    Docker to IPv6 loopback as well so the advertised sandbox URL and
    published socket use the same address family.
    """
    explicit_bind = bind_host if bind_host is not None else os.environ.get("DEER_FLOW_SANDBOX_BIND_HOST", "").strip()
    if explicit_bind:
        explicit_bind = _normalize_docker_bind_spec(explicit_bind)
        if explicit_bind and not _is_ip_bind_spec(explicit_bind):
            # -p requires an IP literal as the host part; Docker rejects a
            # hostname there, which would prevent every sandbox from
            # starting. Resolve hostname overrides to the address the daemon
            # actually maps (e.g. host.docker.internal -> host-gateway-ip).
            resolved = _resolve_sandbox_host_address(explicit_bind)
            if resolved is None:
                raise RuntimeError(
                    f"DEER_FLOW_SANDBOX_BIND_HOST={explicit_bind!r} is not an IP literal and could not be resolved; "
                    "Docker publish specs require an IP address as the host part. "
                    "Set an IPv4/IPv6 literal (bare or bracketed) or a resolvable hostname."
                )
            explicit_bind = resolved
        if explicit_bind:
            logger.debug("Docker sandbox bind: %s (explicit bind host override)", explicit_bind)
            return explicit_bind

    host = sandbox_host if sandbox_host is not None else os.environ.get("DEER_FLOW_SANDBOX_HOST", "localhost")
    if _is_ipv6_loopback_sandbox_host(host):
        logger.debug("Docker sandbox bind: [::1] (IPv6 loopback sandbox host)")
        return "[::1]"
    if _is_loopback_sandbox_host(host):
        logger.debug("Docker sandbox bind: 127.0.0.1 (loopback default)")
        return "127.0.0.1"

    if _docker_server_uses_loopback_bind() and host.strip().rstrip(".").lower() in (
        "host.docker.internal",
        "gateway.docker.internal",
        "docker.for.mac.host.internal",
        "docker.for.mac.localhost",
        "docker.for.win.host.internal",
        "docker.for.win.localhost",
    ):
        logger.debug("Docker sandbox bind: 127.0.0.1 (Desktop daemon host loopback)")
        return "127.0.0.1"

    resolved = _resolve_sandbox_host_address(host)
    if resolved:
        logger.debug(
            "Docker sandbox bind: %s (resolved from sandbox host %r, follows the daemon host-gateway mapping)",
            resolved,
            host,
        )
        return resolved

    # Resolution failed (unusual — e.g. a custom hostname with no DNS entry
    # yet). Fall back to the default bridge gateway so non-loopback setups
    # still get a host-only bind, and tell the operator to set the explicit
    # override when their host-gateway-ip is customized or IPv6.
    gateway = _docker_bridge_gateway_ip() or _DOCKER_BRIDGE_GATEWAY_FALLBACK
    logger.warning(
        "Could not resolve sandbox host %r for the Docker bind; falling back to the default bridge gateway %s. If the daemon's host-gateway-ip is customized or IPv6, set DEER_FLOW_SANDBOX_BIND_HOST to that address explicitly.",
        host,
        gateway,
    )
    return gateway


def _env_flag_enabled(name: str) -> bool:
    """Return True when environment variable ``name`` holds an affirmative value."""
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


def _env_flag_disabled(name: str) -> bool:
    """Return True when ``name`` is explicitly set to a negative value.

    For flags whose behavior defaults to ON, only an explicit opt-out
    (``0``/``false``/``no``/``off``) counts as disabled; any other value,
    including unset, keeps the default.
    """
    return os.environ.get(name, "").strip().lower() in {"0", "false", "no", "off"}


def _strip_ipv6_brackets(value: str) -> str:
    """Return ``value`` without IPv6 URL-style brackets, if any."""
    inner = value.strip()
    if inner.startswith("[") and inner.endswith("]"):
        return inner[1:-1]
    return inner


def _normalize_sandbox_host_for_url(host: str) -> str:
    """Bracket IPv6 literals exactly once for a URL authority (``host:port``).

    ``http://fd00::1:8080`` is malformed — the URL authority form requires
    brackets around IPv6 (``http://[fd00::1]:8080``), while operators (and
    DEER_FLOW_SANDBOX_HOST) may carry the address in either bare or
    bracketed form. Strip first, re-bracket once, so both inputs produce the
    same URL; IPv4 addresses and hostnames pass through unchanged.
    """
    inner = _strip_ipv6_brackets(host)
    try:
        if ipaddress.ip_address(inner).version == 6:
            return f"[{inner}]"
    except ValueError:
        pass
    return inner


def _resolve_sandbox_host_address(host: str) -> str | None:
    """Resolve ``host`` to the bind spec Docker should publish sandboxes on.

    ``host.docker.internal`` resolves to whatever the daemon's
    ``host-gateway-ip`` maps it to (customizable and possibly IPv6), so the
    address the gateway will actually *connect* to is exactly this
    resolution — binding it keeps the published port and the advertised
    sandbox URL on the same address instead of guessing the default bridge
    IPv4. IPv6 results are bracketed for Docker's ``-p`` syntax. Returns
    None when the name cannot be resolved.
    """
    # getaddrinfo takes the bare form; a bracketed IPv6 literal (legal in
    # DEER_FLOW_SANDBOX_HOST) would fail to resolve and silently fall back
    # to the IPv4 bridge gateway, splitting the bind from the URL address.
    lookup = _strip_ipv6_brackets(host)
    try:
        infos = socket.getaddrinfo(lookup, None)
    except OSError as e:
        logger.debug(f"Could not resolve sandbox host {host!r}: {e}")
        return None
    for family, _, _, _, sockaddr in infos:
        ip = sockaddr[0]
        if family == socket.AF_INET6:
            # Drop any zone id (%eth0) — Docker bind specs do not accept it.
            ip = ip.split("%", 1)[0]
            if ip in ("::",):
                continue
            return f"[{ip}]"
        if family == socket.AF_INET and ip not in ("0.0.0.0",):
            return ip
    return None


def _effective_docker_network_target(raw: str) -> str:
    r"""Return the network Docker will actually attach to for ``--network raw``.

    Mirrors Docker CLI's parser (opts/network.go): a value without ``=`` is
    the short syntax — the whole value is a network name or ID. A value with
    ``=`` is the long syntax — a CSV of ``key=value`` fields in any order
    (``name=``, ``alias=``, ``ip=``, ``ip6=``, ``mac-address=``,
    ``link-local-ip=``, ``driver-opt=``, ``gw-priority=``) — and the network
    is the value of the ``name=`` field, with the last occurrence winning
    and fields lowercased, exactly as Docker does it.

    Validation must run on this effective value: neither ``name=host`` nor
    ``gw-priority=0,name=host`` reads as the bare word ``host``, but both
    attach the host network namespace all the same, silently voiding the
    port publish. A long-syntax value with no ``name=`` field cannot name a
    network at all (Docker rejects it as well), so the raw value is returned
    and falls through the checks harmlessly.
    """
    value = raw.strip()
    if "=" not in value:
        return value.lower()
    target = ""
    for part in next(csv.reader([value])):
        key, _, val = part.partition("=")
        key = key.strip().lower()
        val = val.strip().lower()  # Docker lowercases the whole field as well
        if key == "name":
            target = val  # last name= wins, mirroring the loop in network.go
    return target or value.lower()


def _docker_resource_limit(env_name: str, default: str) -> str | None:
    """Resolve a Docker resource limit from the environment with a safe default.

    Unset/empty keeps the secure default; ``0`` or ``none`` disables the limit
    entirely (escape hatch for hosts where the default breaks a workload);
    any other value is passed through verbatim so operators can tune it.
    """
    raw = os.environ.get(env_name)
    if raw is None or not raw.strip():
        return default
    value = raw.strip()
    if value.lower() in {"0", "none"}:
        return None
    return value


def _docker_oci_runtime() -> str | None:
    """Return the OCI runtime name sandbox containers must run under, if any.

    ``DEER_FLOW_SANDBOX_RUNTIME`` names a runtime registered with the Docker
    daemon (``runtimes`` in ``daemon.json``, e.g. ``runsc`` for gVisor). It is
    passed through as ``--runtime`` on the sandbox's ``docker run``; unset or
    empty emits nothing so the daemon's default runtime applies unchanged.
    This is the OCI runtime, not the container CLI that
    ``LocalContainerBackend.runtime`` reports (``docker`` vs Apple
    ``container``).
    """
    value = os.environ.get("DEER_FLOW_SANDBOX_RUNTIME", "").strip()
    return value or None


def _docker_memory_limit_args(env_name: str, default: str) -> list[str]:
    """Return ``--memory``/``--memory-swap`` for a resolved memory limit.

    ``--memory-swap`` is pinned to the memory limit so a bounded container
    cannot spill past its budget into host swap (Docker's default otherwise
    grants swap equal to the memory limit on top of it). ``0``/``none``
    disables both, matching ``_docker_resource_limit``.
    """
    memory = _docker_resource_limit(env_name, default)
    if not memory:
        return []
    return ["--memory", memory, "--memory-swap", memory]


# Docker's missing-resource scaffolding drifted in case across CLI releases:
# v28 printed "Error: No such object: <name>" while v29 lowercases the
# client-side form to "error: no such object: <name>". The daemon-side wrapper
# ("Error response from daemon: ") is stable but normalized here as well.
# Match the fixed scaffolding case-insensitively while capturing the resource
# name for a byte-exact comparison, so Docker context names and unrelated
# runtime failures containing "container"/"not found" can never pass.
_DOCKER_NO_SUCH_CONTAINER_RE = re.compile(
    r"(?:error(?: response from daemon)?: )?no such (?:object|container): (?P<name>.+)",
    re.IGNORECASE,
)
_DOCKER_NO_SUCH_NETWORK_RE = re.compile(
    r"(?:error(?: response from daemon)?: )?(?:no such network: (?P<named>.+)|network (?P<embedded>.+) not found)(?:\nexit status 1)?",
    re.IGNORECASE,
)


def _is_no_such_container_error(stderr: str, container_name: str) -> bool:
    """Return True only when stderr definitively says the container does not exist.

    Match the complete resource error and exact target, rather than searching
    for "container" / "not found": Docker context names and runtime failures
    can contain both. The Docker scaffolding is compared case-insensitively
    (CLI v29 lowercases it) while the container name stays byte-exact.
    Apple Container's missing-resource error must identify this container too;
    its logical name is not proof of another missing file.
    """
    message = (stderr or "").strip()
    docker_match = _DOCKER_NO_SUCH_CONTAINER_RE.fullmatch(message)
    if docker_match is not None and docker_match["name"] == container_name:
        return True
    apple_errors = {
        f"Error: container not found: {container_name}",
        f'Error: notFound: "container not found: {container_name}"',
        f'notFound: "container not found: {container_name}"',
        # Preserve the older generic response only for the exact quoted target.
        f'Error: not found: "{container_name}"',
    }
    return message in apple_errors


def _is_no_such_network_error(stderr: str, network_name: str) -> bool:
    """Accept Docker's complete missing-network response for this exact name.

    Same contract as ``_is_no_such_container_error``: case-insensitive
    scaffolding, byte-exact network name, full-message match. Docker CLI v29
    may append exactly one ``exit status 1`` line; other diagnostics still fail.
    """
    message = (stderr or "").strip()
    match = _DOCKER_NO_SUCH_NETWORK_RE.fullmatch(message)
    if match is None:
        return False
    return (match["named"] or match["embedded"]) == network_name


class LocalContainerBackend(SandboxBackend):
    """Backend that manages sandbox containers locally using Docker or Apple Container.

    On macOS, automatically prefers Apple Container if available, otherwise falls back to Docker.
    On other platforms, uses Docker.

    Features:
    - Deterministic container naming for cross-process discovery
    - Port allocation with thread-safe utilities
    - Container lifecycle management (start/stop with --rm)
    - Support for volume mounts and environment variables
    """

    # Wall clock for a single `stop`. Comfortably above the runtime's own default
    # SIGKILL escalation (10s for docker/podman), so this only fires when the
    # daemon itself is wedged rather than truncating a slow-but-progressing stop.
    _STOP_TIMEOUT_SECONDS = 120.0
    # How long SIGTERM is given before the runtime escalates to SIGKILL: not at
    # all, because somebody waits through it and neither member of a set ends in
    # that time. The sandbox's init traps SIGTERM and hands it to a supervisor
    # that takes its services down one group a second, about 17s in all, so a
    # limit of a few seconds ended in SIGKILL anyway; the sidecar is a Python
    # server as PID 1 with no handler, which ignores it. Nothing in either is
    # asked to save anything on the way. What a process has written to a mounted
    # directory is the host's already; what it still held in memory is lost.
    _STOP_GRACE_SECONDS = 0

    # Wall clock for a single `start`. `docker run -d` / `container run -d`
    # returns once the container has started, but it also performs the first
    # image pull. The sandbox image is larger than the proxy sidecar image, so
    # this budget is deliberately above the proxy pull timeout. The bound only
    # stops a wedged CLI from blocking sandbox creation forever; the port stays
    # reserved because the outcome is unknown, per the module's port rule.
    _START_TIMEOUT_SECONDS = 600.0

    def __init__(
        self,
        *,
        image: str,
        base_port: int,
        container_prefix: str,
        config_mounts: list,
        environment: dict[str, str],
        network_config: dict[str, object] | None = None,
        required_shell_sessions: int = 0,
        max_runs_per_synth_sandbox: int = DEFAULT_RUNS_PER_SYNTH_SANDBOX,
    ):
        """Initialize the local container backend.

        Args:
            image: Container image to use.
            base_port: Base port number to start searching for free ports.
            container_prefix: Prefix for container names (e.g., "deer-flow-sandbox").
            config_mounts: Volume mount configurations from config (list of VolumeMountConfig).
            environment: Environment variables to inject into containers.
            required_shell_sessions: Minimum usable capacity, independent of image environment overrides.
            max_runs_per_synth_sandbox: Resident runs sharing one persistent shell pool.
        """
        self._image = image
        self._base_port = base_port
        self._container_prefix = container_prefix
        self._config_mounts = config_mounts
        self._environment = environment
        self._required_shell_sessions = required_shell_sessions
        self._max_runs_per_synth_sandbox = max_runs_per_synth_sandbox
        self._network_config = network_config or {"mode": "open"}
        self._network_mode = str(self._network_config.get("mode", "open"))
        self._allow_synthetic_dns = False
        # Teardown reservations serialize each generation. Different sandbox
        # generations have independent entries; process restart also resets
        # the process-local PortAllocator, so these need no durable storage.
        self._pending_cleanup_ports: dict[str, tuple[str, int]] = {}
        # Native Apple / legacy metadata and incomplete startup may lack a
        # runtime generation. Tokens distinguish ownership of local reservations,
        # never container identity;
        # present-resource inspection must not inherit it. Name vacancy under
        # the provider's teardown fences is its sole fallback release proof.
        self._unknown_cleanup_ports: dict[str, dict[int, object]] = {}
        self._pending_cleanup_ports_lock = threading.Lock()
        self._runtime = self._detect_runtime()
        self._managed_native_required = False
        self._native_creation = None

        if self._network_mode != "open":
            if self._runtime != "docker":
                raise RuntimeError("sandbox.network restricted modes require Docker; Apple Container is not supported")
            self._require_restricted_network_support()
            self._allow_synthetic_dns = self._docker_server_is_desktop()

    @property
    def runtime(self) -> str:
        """The detected container runtime ("docker" or "container")."""
        return self._runtime

    def _run(self, *args, **kwargs):
        """Use the retained pool owner for managed native child commands."""
        deadline = _NATIVE_SLOT_INVENTORY_DEADLINE.get()
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise StorageHostUnqualified("Native slot inventory exhausted its overall command budget")
            timeout = kwargs.get("timeout")
            kwargs["timeout"] = remaining if timeout is None else min(timeout, remaining)
        return getattr(self, "_runtime_runner", subprocess.run)(*args, **kwargs)

    def _managed_native_bridge(self, labels):
        if labels and labels.get("deerflow.role") == "resident":
            from .resident_preparation import require_resident_submission

            require_resident_submission(self, labels)
            return None
        if not getattr(self, "_managed_native_required", False) or not labels:
            return None
        if labels.get("hartmesh.chat.storage") != "on" and not any(isinstance(key, str) and key.startswith("hartmesh.storage.space.") for key in labels):
            return None
        bridge = getattr(self, "_native_creation", None)
        if self._runtime != "docker" or not isinstance(bridge, NativeCreateBridge) or not bridge.ready:
            raise StorageRuntimeUnavailable("Managed native creation requires its completely installed owning journal bridge")
        return bridge

    @property
    def network_mode(self) -> str:
        return self._network_mode

    def _slot_containers(self, slot_id: str) -> tuple[NativeSlotContainer, ...]:
        """Read all states/prefixes on the exact host; never adopt or mutate."""
        bridge = getattr(self, "_native_creation", None)
        if self._runtime != "docker" or not isinstance(bridge, NativeCreateBridge) or not isinstance(slot_id, str) or re.fullmatch(r"[0-9a-f]{32}", slot_id) is None:
            raise StorageHostUnqualified("Native slot inventory requires its qualified runtime and exact slot")
        prefix = "hartmesh.storage.space."
        inherited = _NATIVE_SLOT_INVENTORY_DEADLINE.get()
        deadline = _NATIVE_SLOT_INVENTORY_DEADLINE.set(min(time.monotonic() + 30, inherited) if inherited is not None else time.monotonic() + 30)
        try:
            bridge.assert_current(teardown=True)
            listed = self._run(["docker", "ps", "--all", "--no-trunc", "--filter", "label=" + prefix + slot_id + "=1", "--format", "{{.ID}}"], capture_output=True, text=True, encoding="utf-8", errors="replace", check=True, timeout=15)
            ids = listed.stdout.splitlines()
            if listed.returncode or len(ids) > 256 or len(set(ids)) != len(ids) or any(re.fullmatch(r"[0-9a-f]{64}", identifier) is None for identifier in ids):
                raise ValueError("Malformed or duplicate slot inventory")
            result, names = [], set()
            for identifier in ids:
                inspected = self._run(["docker", "inspect", identifier], capture_output=True, text=True, encoding="utf-8", errors="replace", check=True, timeout=15)
                payload = json.loads(inspected.stdout, object_pairs_hook=_unique_object)
                if inspected.returncode or not isinstance(payload, list) or len(payload) != 1 or not isinstance(payload[0], dict):
                    raise ValueError("Missing or ambiguous slot inspection")
                actual = _native_inspection(payload[0], identifier, bridge.evidence.daemon_id, slot_id=slot_id)
                actual = self._native_resource_facts(payload[0], actual)
                if actual.container_name in names:
                    raise ValueError("Native inventory observed two container incarnations with one name")
                names.add(actual.container_name)
                result.append(actual)
            bridge.assert_current(teardown=True)
            if time.monotonic() >= _NATIVE_SLOT_INVENTORY_DEADLINE.get():
                raise ValueError("Native inventory proof arrived after its overall deadline")
            return tuple(result)
        except Exception as exc:
            raise StorageHostUnqualified("Native slot inventory is unconfirmed; preserve its backing and containers") from exc
        finally:
            _NATIVE_SLOT_INVENTORY_DEADLINE.reset(deadline)

    def _qualify_native_mountless(self, entry, actual, binds):
        """Pin exact host operational binds and modes, outside the pool."""
        if actual.slots or not isinstance(binds, (tuple, list)) or len(binds) > 4096:
            raise StorageHostUnqualified("Mountless accounting requires its bounded host projection")
        observed = _inspect_mounts(entry)
        if observed is None or len(observed) > 4096:
            raise StorageHostUnqualified("Mountless accounting lacks complete mount facts")
        protected = (PurePosixPath("/mnt/user-data"), PurePosixPath("/mnt/acp-workspace"), PurePosixPath("/mnt/spaces"))
        pool = self._native_creation.evidence.pool.resolve()
        roots = tuple(Path(root).resolve() for root in getattr(self, "_native_protected_roots", ()))
        allowed = set()
        for bind in binds:
            if not isinstance(bind, (tuple, list)) or len(bind) != 3 or type(bind[2]) is not bool or any(not isinstance(value, str) or not value or len(value) > 4096 or "\x00" in value for value in bind[:2]):
                raise StorageHostUnqualified("Mountless projection contains invalid operational binds")
            source, destination = (PurePosixPath(posixpath.normpath(value)) for value in bind[:2])
            resolved = Path(source).resolve()
            if (
                not source.is_absolute()
                or not destination.is_absolute()
                or any(destination.is_relative_to(root) or root.is_relative_to(destination) for root in protected)
                or any(resolved.is_relative_to(root) or root.is_relative_to(resolved) for root in (pool, *roots))
            ):
                raise StorageHostUnqualified("Mountless projection exposes protected storage")
            allowed.add((str(source), str(destination), bind[2]))
        projection, destinations = [], set()
        for mount in observed:
            key = (posixpath.normpath(mount.source), posixpath.normpath(mount.destination), not mount.writable)
            if mount.type != "bind" or mount.propagation != "rprivate" or key not in allowed or key[1] in destinations:
                raise StorageHostUnqualified("Mountless candidate differs from its exact operational projection")
            destinations.add(key[1])
            projection.append(key)
        facts = {field.name: getattr(actual, field.name) for field in dataclasses.fields(NativeSlotContainer)}
        return NativeMountlessContainer(**facts, mountless_binds=tuple(sorted(projection)))

    def _bootstrap_primary_inventory(self, *, known_slots, mountless_binds=None):
        """Strict all-state/prefix accounting facts; no adoption or cleanup authority."""
        bridge = getattr(self, "_native_creation", None)
        if self._runtime != "docker" or not isinstance(bridge, NativeCreateBridge):
            raise StorageHostUnqualified("Bootstrap census requires its qualified native runtime")
        if not isinstance(known_slots, (tuple, list, frozenset, set)) or len(known_slots) > 4096 or any(not isinstance(slot, str) or re.fullmatch(r"[0-9a-f]{32}", slot) is None for slot in known_slots):
            raise StorageHostUnqualified("Bootstrap census requires a bounded exact pool scope")
        slots = frozenset(known_slots)
        inherited = _NATIVE_SLOT_INVENTORY_DEADLINE.get()
        deadline = _NATIVE_SLOT_INVENTORY_DEADLINE.set(min(time.monotonic() + 30, inherited) if inherited is not None else time.monotonic() + 30)
        try:
            bridge.assert_current()
            listed = self._run(["docker", "ps", "--all", "--no-trunc", "--filter", "label=deerflow.role=sandbox", "--format", "{{.ID}}"], capture_output=True, text=True, encoding="utf-8", errors="replace", check=True, timeout=15)
            identifiers = listed.stdout.splitlines()
            if listed.returncode or len(identifiers) > 256 or len(set(identifiers)) != len(identifiers) or any(re.fullmatch(r"[0-9a-f]{64}", identifier) is None for identifier in identifiers):
                raise ValueError("Bootstrap primary census is malformed or exceeds its bound")
            result, names, sandbox_ids = [], set(), set()
            for identifier in identifiers:
                inspected = self._run(["docker", "inspect", identifier], capture_output=True, text=True, encoding="utf-8", errors="replace", check=True, timeout=15)
                payload = json.loads(inspected.stdout, object_pairs_hook=_unique_object)
                if inspected.returncode or not isinstance(payload, list) or len(payload) != 1 or not isinstance(payload[0], dict):
                    raise ValueError("Bootstrap primary inspection is missing or ambiguous")
                actual = _native_inspection(payload[0], identifier, bridge.evidence.daemon_id, allow_mountless=mountless_binds is not None)
                if not actual.slots:
                    projection = mountless_binds(*actual.owner) if callable(mountless_binds) else mountless_binds
                    actual = self._qualify_native_mountless(payload[0], actual, projection)
                if not set(actual.slots).issubset(slots):
                    raise ValueError("Bootstrap primary has foreign or unknown pool attribution")
                if actual.container_name in names or actual.sandbox_id in sandbox_ids:
                    raise ValueError("Bootstrap census has conflicting primary incarnations")
                names.add(actual.container_name)
                sandbox_ids.add(actual.sandbox_id)
                result.append(self._native_resource_facts(payload[0], actual))
                bridge.assert_current()
                if time.monotonic() >= _NATIVE_SLOT_INVENTORY_DEADLINE.get():
                    raise ValueError("Bootstrap census exceeded its overall deadline")
            bridge.assert_current()
            if time.monotonic() >= _NATIVE_SLOT_INVENTORY_DEADLINE.get():
                raise ValueError("Bootstrap census arrived after its overall deadline")
            return tuple(result)
        except Exception as exc:
            raise StorageHostUnqualified("Bootstrap primary inventory is incomplete; preserve existing accounting") from exc
        finally:
            _NATIVE_SLOT_INVENTORY_DEADLINE.reset(deadline)

    def _native_candidate_container(self, info):
        """Strict actual candidate facts for admission; no lifecycle effects."""
        bridge = getattr(self, "_native_creation", None)
        if self._runtime != "docker" or not isinstance(bridge, NativeCreateBridge) or not isinstance(info.container_id, str) or re.fullmatch(r"[0-9a-f]{64}", info.container_id) is None:
            raise StorageHostUnqualified("Native candidate lacks its installed runtime and immutable ID")
        deadline = _NATIVE_SLOT_INVENTORY_DEADLINE.set(time.monotonic() + 30)
        try:
            bridge.assert_current()
            result = self._run(["docker", "inspect", info.container_id], capture_output=True, text=True, encoding="utf-8", errors="replace", check=True, timeout=15)
            payload = json.loads(result.stdout, object_pairs_hook=_unique_object)
            if result.returncode or not isinstance(payload, list) or len(payload) != 1 or not isinstance(payload[0], dict):
                raise ValueError("Native candidate inspection is missing or ambiguous")
            original = getattr(info, "native_container", None)
            actual = _native_inspection(payload[0], info.container_id, bridge.evidence.daemon_id, allow_mountless=isinstance(original, NativeMountlessContainer))
            if not actual.slots:
                actual = self._qualify_native_mountless(payload[0], actual, original.mountless_binds)
                if actual.mountless_binds != original.mountless_binds:
                    raise ValueError("Mountless accounting projection changed")
            if (actual.container_name, actual.sandbox_id, actual.owner) != (info.container_name, info.sandbox_id, info.owner):
                raise ValueError("Native candidate identity conflicts with tracking")
            bridge.assert_current()
            if time.monotonic() >= _NATIVE_SLOT_INVENTORY_DEADLINE.get():
                raise ValueError("Native candidate proof exceeded its overall deadline")
            return actual
        except Exception as exc:
            raise StorageHostUnqualified("Native candidate is unconfirmed; refuse publication") from exc
        finally:
            _NATIVE_SLOT_INVENTORY_DEADLINE.reset(deadline)

    def _native_resource_facts(self, entry, actual):
        from .native_resource_set import NativeResourceSet

        bridge = self._native_creation
        records = [record for record in bridge.teardowns.records() if record.container_id == actual.container_id]
        reader = NativeResourceSet(self, guard=lambda: bridge.assert_current(teardown=True))
        if records:
            if len(records) != 1:
                raise StorageHostUnqualified("Native candidate has conflicting original teardown records")
            record = records[0]
            if (record.daemon_id, record.name, record.sandbox_id, record.owner_id, record.thread_id, record.slots, record.created_at, record.network_mode) != (
                actual.daemon_id,
                actual.container_name,
                actual.sandbox_id,
                *actual.owner,
                actual.slots,
                actual.created_at,
                actual.network_mode,
            ):
                raise StorageHostUnqualified("Native candidate differs from original teardown correlation")
            reader.qualify(record)
            return dataclasses.replace(actual, policy_digest=record.policy_digest, resources=record.resources)
        if actual.network_mode == "open":
            return actual
        digest, resources = reader.capture(entry, actual)
        return dataclasses.replace(actual, policy_digest=digest, resources=resources)

    def native_resource_candidate(self, info):
        """Actual graph capture under the caller's retained canonical lifetime."""
        from .native_resource_set import NativeResourceSet

        bridge = self._native_creation
        bridge.assert_current(teardown=True)
        entry = NativeResourceSet(self, guard=lambda: bridge.assert_current(teardown=True)).inspect("container", info.container_id)
        if entry is None:
            raise StorageHostUnqualified("Unrecorded native primary has no complete resource proof")
        original = getattr(info, "native_container", None)
        projection = getattr(self, "_native_mountless_binds", None)
        actual = _native_inspection(entry, info.container_id, bridge.evidence.daemon_id, allow_mountless=isinstance(original, NativeMountlessContainer) or callable(projection))
        if not actual.slots:
            binds = original.mountless_binds if isinstance(original, NativeMountlessContainer) else projection(*actual.owner)
            actual = self._qualify_native_mountless(entry, actual, binds)
            if isinstance(original, NativeMountlessContainer) and actual.mountless_binds != original.mountless_binds:
                raise StorageHostUnqualified("Mountless cleanup projection changed")
        if (actual.container_name, actual.sandbox_id, actual.owner) != (info.container_name, info.sandbox_id, info.owner):
            raise StorageHostUnqualified("Native resource candidate differs from its canonical incarnation")
        return self._native_resource_facts(entry, actual)

    def _resource_names(self, sandbox_id: str) -> tuple[str, str]:
        digest = hashlib.sha256(f"{self._container_prefix}:{sandbox_id}".encode()).hexdigest()[:16]
        return f"deer-flow-netproxy-{digest}", f"deer-flow-sandbox-net-{digest}"

    def _egress_network_name(self, sandbox_id: str) -> str:
        digest = hashlib.sha256(f"{self._container_prefix}:{sandbox_id}".encode()).hexdigest()[:16]
        return f"deer-flow-sandbox-egress-{digest}"

    def _proxy_image(self) -> str:
        return str(
            self._network_config.get(
                "proxy_image",
                "ghcr.io/bytedance/deer-flow-sandbox-network-proxy:latest",
            )
        )

    def _sandbox_labels(self, sandbox_id: str) -> dict[str, str]:
        """Return the stable identity shared by every Docker sandbox mode."""
        return {
            "deerflow.sandbox_id": sandbox_id,
            "deerflow.role": "sandbox",
            "deerflow.network_mode": self._network_mode,
        }

    def _has_compatible_shell_capacity(self, inspection: _ContainerInspection) -> bool:
        """Check both the runtime minimum and any explicit environment override."""
        configured = self._environment.get("MAX_SHELL_SESSIONS")
        required = self._required_shell_sessions
        try:
            if configured is not None:
                required = max(required, int(configured))
        except (TypeError, ValueError):
            return False
        actual = inspection.max_shell_sessions if inspection.max_shell_sessions is not None else _AIO_DEFAULT_MAX_SHELL_SESSIONS
        if actual < required:
            return False
        # A reused container may predate the current Bash environment override.
        # Never admit it using the new client's larger semaphore budget.
        required_bash = int(self._environment.get("AIO_BASH_MAX_SESSIONS", "50"))
        actual_bash = inspection.max_bash_sessions if inspection.max_bash_sessions is not None else 50
        return actual_bash >= required_bash

    def _network_policy_digest(self) -> str:
        allow_domains = self._network_config.get("allow_domains", [])
        canonical_domains = sorted({value for value in allow_domains if isinstance(value, str)}) if isinstance(allow_domains, list) else []
        proxy_source = Path(__file__).with_name("network_proxy.py").read_bytes()
        material = {
            "schema": 1,
            "mode": self._network_mode,
            "allow_domains": canonical_domains,
            "approval": self._network_config.get("approval", "prompt"),
            "temporary_grant_ttl": self._network_config.get("temporary_grant_ttl", 300),
            "proxy_image": self._proxy_image(),
            "proxy_source_sha256": hashlib.sha256(proxy_source).hexdigest(),
            "allow_synthetic_dns": self._allow_synthetic_dns,
            "network": {
                "driver": "bridge",
                "internal": True,
                "gateway_mode_ipv4": "isolated",
                "gateway_mode_ipv6": "isolated",
            },
            "egress_network": {
                "driver": "bridge",
                "internal": False,
                "enable_icc": False,
            },
        }
        encoded = json.dumps(material, sort_keys=True, separators=(",", ":")).encode()
        return hashlib.sha256(encoded).hexdigest()

    @staticmethod
    def _owner_labels(user_id: str | None, thread_id: str | None) -> dict[str, str]:
        """Whose the sandbox is, recorded on the container; not part of its identity or policy, so never compared."""
        if not user_id or not thread_id:
            return {}
        return {_OWNER_USER_LABEL: user_id, _OWNER_THREAD_LABEL: thread_id}

    @staticmethod
    def _owner_from_labels(labels: dict[str, str]) -> tuple[str, str] | None:
        user_id, thread_id = labels.get(_OWNER_USER_LABEL), labels.get(_OWNER_THREAD_LABEL)
        return (user_id, thread_id) if user_id and thread_id else None

    @staticmethod
    def _conversation_labels(thread_id: str | None) -> dict[str, str]:
        """Apart from the owner labels: a sandbox from before this one is still its owner's."""
        return {_DATA_THREAD_LABEL: sandbox_data_thread_id(thread_id)} if thread_id and is_skill_sandbox_scope(thread_id) else {}

    @classmethod
    def _conversation_from_labels(cls, labels: dict[str, str]) -> tuple[str, str] | None:
        owner = cls._owner_from_labels(labels)
        if owner is None or not is_skill_sandbox_scope(owner[1]):
            return owner
        return (owner[0], labels[_DATA_THREAD_LABEL]) if labels.get(_DATA_THREAD_LABEL) else None

    def _restricted_labels(self, sandbox_id: str, role: str) -> dict[str, str]:
        return {
            "deerflow.sandbox_id": sandbox_id,
            "deerflow.role": role,
            "deerflow.network_mode": self._network_mode,
            _NETWORK_POLICY_DIGEST_LABEL: self._network_policy_digest(),
        }

    def _attempt_labels(self, sandbox_id: str, role: str, start_token: str | None) -> dict[str, str]:
        """The policy labels, plus which start created the resource when one did."""
        labels = self._restricted_labels(sandbox_id, role)
        return {**labels, _START_TOKEN_LABEL: start_token} if start_token else labels

    def _persisted_sandbox_mode(self, sandbox: _ContainerInspection, sandbox_id: str) -> str | None:
        """Classify an inspected container without claiming or mutating it.

        Matching DeerFlow identity labels are authoritative. Unlabelled
        containers can only be legacy ``open`` sandboxes: open mode preserves
        the historical name-based discovery contract, while a restricted
        process accepts the narrower legacy shape of the configured image with
        a published API port. Any partial/mismatched DeerFlow identity is left
        unmanaged so a configurable prefix cannot turn a sidecar or unrelated
        labelled container into a sandbox.
        """
        labels = sandbox.labels
        role = labels.get("deerflow.role")
        labelled_id = labels.get("deerflow.sandbox_id")
        labelled_mode = labels.get("deerflow.network_mode")
        identity_keys_present = any(key in labels for key in ("deerflow.role", "deerflow.sandbox_id", "deerflow.network_mode"))

        if role == "sandbox" and labelled_id == sandbox_id:
            # A missing/unknown value still proves DeerFlow ownership, but it
            # cannot be adopted under any current policy. Returning a sentinel
            # routes it through the fenced replacement path.
            return labelled_mode or "unknown"
        if identity_keys_present:
            return None

        if self._network_mode == "open":
            return "open"
        if sandbox.host_port is not None and sandbox.image == self._image:
            return "open"
        return None

    @staticmethod
    def _labels_match(actual: dict[str, str], expected: dict[str, str]) -> bool:
        return all(actual.get(key) == value for key, value in expected.items())

    def _inspect_network(self, network_name: str) -> _NetworkInspection | None:
        try:
            result = self._run(
                ["docker", "network", "inspect", network_name],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
            )
        except (FileNotFoundError, subprocess.TimeoutExpired, OSError) as exc:
            raise RuntimeError(f"Failed to inspect restricted sandbox network {network_name}") from exc
        if result.returncode != 0:
            if _is_no_such_network_error(result.stderr or "", network_name):
                return None
            raise RuntimeError(f"Failed to inspect restricted sandbox network {network_name}: {(result.stderr or '').strip()}")
        try:
            payload = json.loads(result.stdout or "[]")
            entry = payload[0]
            return _NetworkInspection(
                driver=str(entry.get("Driver") or ""),
                internal=entry.get("Internal") is True,
                labels={str(key): str(value) for key, value in (entry.get("Labels") or {}).items()},
                options={str(key): str(value) for key, value in (entry.get("Options") or {}).items()},
            )
        except (IndexError, TypeError, AttributeError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"Docker returned invalid inspection data for restricted sandbox network {network_name}") from exc

    def _network_matches_policy(self, network: _NetworkInspection, sandbox_id: str) -> bool:
        return (
            network.driver == "bridge"
            and network.internal
            and network.options.get(_NETWORK_GATEWAY_MODE_IPV4) == "isolated"
            and network.options.get(_NETWORK_GATEWAY_MODE_IPV6) == "isolated"
            and self._labels_match(network.labels, self._restricted_labels(sandbox_id, "network"))
        )

    def _egress_network_matches_policy(self, network: _NetworkInspection, sandbox_id: str) -> bool:
        return network.driver == "bridge" and not network.internal and network.options.get(_NETWORK_ENABLE_ICC) == "false" and self._labels_match(network.labels, self._restricted_labels(sandbox_id, "egress-network"))

    def _restricted_resources_status(
        self,
        sandbox_id: str,
        *,
        inspections: dict[str, _ContainerInspection] | None = None,
    ) -> str:
        """Return missing, compatible, or mismatch for one restricted sandbox set."""
        container_name = f"{self._container_prefix}-{sandbox_id}"
        proxy_name, network_name = self._resource_names(sandbox_id)
        egress_network_name = self._egress_network_name(sandbox_id)
        if inspections is None:
            inspections = self._batch_inspect([container_name, proxy_name], strict=True)
        sandbox = inspections.get(container_name)
        proxy = inspections.get(proxy_name)
        network = self._inspect_network(network_name)
        egress_network = self._inspect_network(egress_network_name)
        if sandbox is None and proxy is None and network is None and egress_network is None:
            return "missing"
        if sandbox is None or proxy is None or network is None or egress_network is None:
            return "mismatch"
        sandbox_matches = sandbox.host_port is None and sandbox.networks == frozenset({network_name}) and self._labels_match(sandbox.labels, self._restricted_labels(sandbox_id, "sandbox"))
        proxy_matches = (
            proxy.host_port is not None
            and proxy.image == self._proxy_image()
            and proxy.networks == frozenset({egress_network_name, network_name})
            and isinstance(proxy.relay_token, str)
            and len(proxy.relay_token) >= 32
            and self._labels_match(proxy.labels, self._restricted_labels(sandbox_id, "network-proxy"))
        )
        return "compatible" if sandbox_matches and proxy_matches and self._network_matches_policy(network, sandbox_id) and self._egress_network_matches_policy(egress_network, sandbox_id) else "mismatch"

    def _require_restricted_network_support(self) -> None:
        try:
            result = self._run(
                ["docker", "version", "--format", "{{.Server.Version}}"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=True,
                timeout=10,
            )
            major = int(result.stdout.strip().split(".", 1)[0])
        except (FileNotFoundError, subprocess.CalledProcessError, subprocess.TimeoutExpired, ValueError) as exc:
            raise RuntimeError("sandbox.network restricted modes require a reachable Docker Engine 28 or newer") from exc
        if major < 28:
            raise RuntimeError("sandbox.network restricted modes require Docker Engine 28 or newer so both internal bridge gateway families can use isolated mode")

    def _docker_server_is_desktop(self) -> bool:
        """Detect Desktop from the daemon, including a Linux DooD Gateway."""
        return _docker_server_is_desktop()

    def _docker_has_managed_sandboxes(self) -> bool:
        """Keep using Docker while this prefix still has managed sandboxes.

        Restricted networking is Docker-only. On macOS, switching its config
        back to ``open`` must not make Apple Container hide the Docker
        resources that startup reconciliation needs to replace. The role
        label excludes fixed-name proxy sidecars even when a custom sandbox
        prefix overlaps their names.
        """
        try:
            result = self._run(
                [
                    "docker",
                    "ps",
                    "--filter",
                    f"name={self._container_prefix}-",
                    "--filter",
                    "label=deerflow.role=sandbox",
                    "--format",
                    "{{.Names}}",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=5,
            )
        except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
            return False
        if result.returncode != 0:
            return False
        prefix = self._container_prefix + "-"
        return any(name.strip().startswith(prefix) for name in result.stdout.splitlines())

    def _detect_runtime(self) -> str:
        """Detect which container runtime to use.

        On macOS, prefer Apple Container if available, otherwise fall back to Docker.
        On other platforms, use Docker.

        Returns:
            "container" for Apple Container, "docker" for Docker.
        """
        if platform.system() == "Darwin" and self._network_mode == "open":
            try:
                result = self._run(
                    ["container", "--version"],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    check=True,
                    timeout=5,
                )
                logger.info(f"Detected Apple Container: {result.stdout.strip()}")
                if self._docker_has_managed_sandboxes():
                    logger.info("Keeping Docker runtime so managed sandboxes remain visible to startup reconciliation")
                    return "docker"
                return "container"
            except (FileNotFoundError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
                logger.info("Apple Container not available, falling back to Docker")

        if platform.system() == "Darwin" and self._network_mode != "open":
            logger.info("sandbox.network mode %s requires Docker; skipping Apple Container detection", self._network_mode)

        return "docker"

    # ── SandboxBackend interface ──────────────────────────────────────────

    def create(
        self,
        thread_id: str | None,
        sandbox_id: str,
        extra_mounts: list[tuple[str, str, bool]] | None = None,
        *,
        config_mount_exclusion_root: str | None = None,
        user_id: str | None = None,
        provision_lark_cli_runtime: bool = False,
        provision_lark_cli_broker: bool = False,
        storage_labels: dict[str, str] | None = None,
    ) -> SandboxInfo:
        """Start a new container and return its connection info.

        Args:
            thread_id: Thread ID for which the sandbox is being created. Useful for backends that want to organize sandboxes by thread.
            sandbox_id: Deterministic sandbox identifier (used in container name).
            extra_mounts: Additional volume mounts as (host_path, container_path, read_only) tuples.
            config_mount_exclusion_root: Exclude config-level mounts at or
                below this container path. Policy-scoped skill projections use
                this to prevent a nested operator mount from overlaying an
                excluded skill back into the restricted view.
            user_id: User bucket already reflected in extra_mounts. Accepted for
                interface compatibility with remote backends.
            provision_lark_cli_runtime: Ignored — the local backend provisions the
                lark-cli runtime via the Gateway-download bind mount in extra_mounts.
            provision_lark_cli_broker: Ignored — the local backend has no sandbox
                boundary to protect, so it keeps the credential-mount overlay.

        Returns:
            SandboxInfo with container details.

        Raises:
            RuntimeError: If the container fails to start.
            subprocess.TimeoutExpired: If the runtime CLI does not return within
                the start timeout. In open mode the port stays reserved and is
                recorded for reconciliation, because the container may have
                been created; restricted modes roll back through the sidecar
                cleanup instead.
        """
        del provision_lark_cli_runtime, provision_lark_cli_broker
        container_name = f"{self._container_prefix}-{sandbox_id}"
        owner_labels = self._owner_labels(user_id, thread_id)
        if owner_labels:
            owner_labels.update(self._conversation_labels(thread_id))
        if storage_labels is not None:
            if not isinstance(storage_labels, dict) or any(not isinstance(key, str) or re.fullmatch(r"hartmesh\.storage\.space\.[0-9a-f]{32}", key) is None or value != "1" for key, value in storage_labels.items()):
                raise ValueError("Chat storage labels must be exact host slot identities")
            owner_labels.update({**storage_labels, "hartmesh.chat.storage": "on"})
        native_bridge = self._managed_native_bridge(owner_labels)
        if native_bridge is not None:
            native_bridge._requested({**self._sandbox_labels(sandbox_id), **owner_labels})
            native_bridge.require_admissible(name=container_name, owner_id=user_id)

        if self._network_mode == "open":
            self._reconcile_uncertain_open_start(sandbox_id)

        # Retry loop: if Docker rejects the port (e.g. a stale container still
        # holds the binding after a process restart), skip that port and try the
        # next one.  The socket-bind check in get_free_port mirrors Docker's
        # 0.0.0.0 bind, but Docker's port-release can be slightly asynchronous,
        # so a reactive fallback here ensures we always make progress.
        _next_start = self._base_port
        container_id: str | None = None
        relay_token: str | None = None
        port: int = 0
        for _attempt in range(10):
            port = get_free_port(start_port=_next_start)
            proxy_state = _RestrictedProxyState() if self._network_mode != "open" else None
            # The open-mode token marks a start whose outcome is unknown, so the
            # next request can reconcile a leftover Created container before
            # retrying; the restricted token records proxy removal evidence.
            uncertain_start = None if proxy_state is not None else _UncertainStart()
            token = proxy_state if proxy_state is not None else uncertain_start
            # Register before the runtime can expose this attempt to teardown.
            with self._pending_cleanup_ports_lock:
                self._unknown_cleanup_ports.setdefault(sandbox_id, {})[port] = token
            try:
                if self._network_mode == "open":
                    container_id = self._start_container(
                        container_name,
                        port,
                        extra_mounts,
                        config_mount_exclusion_root=config_mount_exclusion_root,
                        labels={**self._sandbox_labels(sandbox_id), **owner_labels, _START_TOKEN_LABEL: uncertain_start.start_token},
                        release_port_on_spawn_failure=lambda port=port, token=token: self._release_uncertain_ports(sandbox_id, {port: token}),
                    )
                else:
                    relay_token = secrets.token_urlsafe(32)
                    container_id = self._start_restricted_sandbox(
                        sandbox_id,
                        container_name,
                        port,
                        extra_mounts,
                        config_mount_exclusion_root=config_mount_exclusion_root,
                        relay_token=relay_token,
                        owner_labels=owner_labels,
                        proxy_state=proxy_state,
                    )
                with self._pending_cleanup_ports_lock:
                    if self._unknown_cleanup_ports.get(sandbox_id, {}).get(port) is token:
                        self._forget_unknown_cleanup_port(sandbox_id, port)
                break
            except NativeCreateUnconfirmed as exc:
                withdrawn = exc.withdrawn = self._withdraw_unsubmitted(native_bridge, exc.handoff, sandbox_id)
                if proxy_state is not None:
                    self._release_failed_restricted_port(sandbox_id, port, proxy_state)
                elif withdrawn:
                    self._release_uncertain_ports(sandbox_id, {port: token})
                else:
                    # The journal owns this attempt now, so a later open start
                    # must not reconcile it. A fenced teardown may already have
                    # returned the port, and a successor may hold it.
                    with self._pending_cleanup_ports_lock:
                        if self._unknown_cleanup_ports.get(sandbox_id, {}).get(port) is token:
                            self._unknown_cleanup_ports[sandbox_id][port] = object()
                logger.warning("Managed native sandbox creation unconfirmed: %s", _native_creation_diagnostic(exc, withdrawn=withdrawn))
                # A nonzero CLI reply is never permission to submit another
                # request or adopt a conflicting name past pending evidence.
                raise
            except _ExistingRestrictedSandbox as exc:
                if proxy_state is not None:
                    self._release_failed_restricted_port(sandbox_id, port, proxy_state)
                else:
                    release_port(port)
                return dataclasses.replace(exc.info, provenance=PROVENANCE_REDISCOVERED)
            except BaseException as exc:
                if proxy_state is not None:
                    released = self._release_failed_restricted_port(sandbox_id, port, proxy_state)
                    if not released:
                        raise
                elif isinstance(exc, RuntimeError):
                    # A non-zero runtime exit can happen after the container was
                    # created (for example a failed host-port bind), so release
                    # the reservation only with the same evidence the timeout
                    # path uses: a vacant name, or the removal of this start's
                    # own leftover.
                    self._reconcile_uncertain_open_start(sandbox_id)
                if not isinstance(exc, RuntimeError):
                    raise
                err = str(exc)
                err_lower = err.lower()
                # Port already bound: skip this port and retry with the next one.
                if "port is already allocated" in err or "address already in use" in err_lower:
                    logger.warning(f"Port {port} rejected by Docker (already allocated), retrying with next port")
                    _next_start = port + 1
                    continue
                # Container-name conflict: another process may have already started
                # the deterministic sandbox container for this sandbox_id. Try to
                # discover and adopt the existing container instead of failing.
                if "is already in use by container" in err_lower or "conflict. the container name" in err_lower:
                    if proxy_state is None:
                        # Docker refused at create time, so this attempt created
                        # no container and its reservation holds nothing; keep
                        # only the reservations a prior uncertain start owns.
                        self._release_uncertain_ports(sandbox_id, {port: token})
                    logger.warning(f"Container name {container_name} already in use, attempting to discover existing sandbox instance")
                    try:
                        existing = self.discover(sandbox_id)
                    except Exception:
                        logger.warning("Could not probe conflicting sandbox %s", sandbox_id, exc_info=True)
                        if proxy_state is None:
                            raise
                        raise exc
                    if existing is not None and not existing.requires_replacement:
                        return dataclasses.replace(existing, provenance=PROVENANCE_REDISCOVERED)
                raise
        else:
            raise RuntimeError("Could not start sandbox container: all candidate ports are already allocated by Docker")

        # When running inside Docker (DooD), sandbox containers are reachable via
        # host.docker.internal rather than localhost (they run on the host daemon).
        sandbox_host = _normalize_sandbox_host_for_url(os.environ.get("DEER_FLOW_SANDBOX_HOST", "localhost"))
        return SandboxInfo(
            sandbox_id=sandbox_id,
            sandbox_url=f"http://{sandbox_host}:{port}",
            container_name=container_name,
            container_id=container_id,
            request_headers={RELAY_AUTH_HEADER: relay_token} if relay_token is not None else {},
            provenance=PROVENANCE_CREATED,
            owner=self._owner_from_labels(owner_labels),
            conversation=self._conversation_from_labels(owner_labels),
            chat_storage_enabled=storage_labels is not None,
        )

    def _withdraw_unsubmitted(self, bridge, handoff, sandbox_id: str) -> bool:
        """Let one failed start cost one attempt, not the owner's sandboxes for good.

        Nothing else clears a pending record. One that sent no primary reserves
        nothing, but it does keep this name to this worker, so the set goes first.
        Any doubt leaves it in place, because refusing is the safe answer.
        """
        if handoff is None or handoff.submitted:
            return False
        try:
            if self._network_mode != "open" and not self._remove_partial_set(sandbox_id):
                return False
            bridge.withdraw(handoff)
            return True
        except Exception as exc:
            logger.warning("Native create attempt %s stays reserved: %s", handoff.attempt.id, type(exc).__name__)
            return False

    def _remove_partial_set(self, sandbox_id: str) -> bool:
        """The set was absent before this attempt, so these names are its own.

        A stopped ``--rm`` proxy keeps its networks until the daemon has finished
        removing it, so one pass can leave them behind. A failed start used to
        return at once, so all of this shares one deadline.
        """
        inherited = _NATIVE_SLOT_INVENTORY_DEADLINE.get()
        deadline = time.monotonic() + _PARTIAL_SET_SECONDS
        token = _NATIVE_SLOT_INVENTORY_DEADLINE.set(min(deadline, inherited) if inherited is not None else deadline)
        try:
            for attempt in range(_PARTIAL_SET_PASSES):
                if attempt:
                    time.sleep(1)
                if self._partial_set_gone(sandbox_id):
                    return True
                self._cleanup_restricted_resources(sandbox_id, stop_sandbox=False)
            return self._partial_set_gone(sandbox_id)
        finally:
            _NATIVE_SLOT_INVENTORY_DEADLINE.reset(token)

    def _partial_set_gone(self, sandbox_id: str) -> bool:
        """A read Docker refused proves nothing yet, and the removal after it may still work."""
        try:
            return self._restricted_resources_status(sandbox_id) == "missing"
        except StorageHostUnqualified:
            raise
        except RuntimeError:
            return False

    def resident_shell_capacity(self) -> int:
        return resident_shell_sessions(self._max_runs_per_synth_sandbox, self._required_shell_sessions, int(self._environment.get("MAX_SHELL_SESSIONS", 0)))

    def prepare_resident(self, sandbox_id, container_name, extra_mounts, labels):
        """Prepare one stopped workspace through the existing native builder."""
        from .resident_preparation import capture_resident_resources, resident_submission

        if self._runtime != "docker":
            raise ValueError("Stopped environment preparation requires Docker")
        environment = {"MAX_SHELL_SESSIONS": str(self.resident_shell_capacity())}
        with resident_submission(self, sandbox_id, container_name, extra_mounts, labels) as proof:
            owner = dict(proof.labels)
            if self.network_mode == "open":
                container = self._start_container(container_name, 0, extra_mounts, publish_port=False, extra_environment=environment, labels=owner, start=False)
            else:
                container = self._start_restricted_sandbox(
                    sandbox_id,
                    container_name,
                    0,
                    extra_mounts,
                    config_mount_exclusion_root=None,
                    relay_token=secrets.token_urlsafe(32),
                    owner_labels=owner,
                    start=False,
                    publish=False,
                    extra_environment=environment,
                )
            proof.assert_current()
            if not isinstance(container, str) or not re.fullmatch(r"[0-9a-f]{64}", container):
                raise StorageHostUnqualified("Resident preparation did not return an immutable Docker identity")
            capture_resident_resources(proof, container)
            return container

    def _resident_resources_status(self, sandbox_id, container_name):
        """Only positive absence admits preparation; never adopt a resident."""
        proxy, network = self._resource_names(sandbox_id)
        for kind, name in (("container", container_name), ("container", proxy), ("network", network), ("network", self._egress_network_name(sandbox_id))):
            command = ["docker", *(["network"] if kind == "network" else []), "inspect", name]
            try:
                result = self._run(command, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15)
            except (OSError, subprocess.SubprocessError) as exc:
                raise StorageHostUnqualified("Resident resource absence is unconfirmed") from exc
            if result.returncode == 0:
                return "mismatch"
            absent = (
                ("Error: No such object: " + name, "error: no such object: " + name, "Error response from daemon: No such container: " + name)
                if kind == "container"
                else ("Error: No such network: " + name, "Error response from daemon: network " + name + " not found")
            )
            if result.returncode != 1 or result.stderr.strip() not in absent or result.stdout.strip() not in ("", "[]"):
                raise StorageHostUnqualified("Resident resource absence is unconfirmed")
        return "missing"

    def _release_failed_restricted_port(self, sandbox_id: str, port: int, proxy_state: _RestrictedProxyState) -> bool:
        """Return this reservation only with absence evidence and release ownership.

        Uncertain ports stay in the existing cleanup ledger until fenced absent
        teardown. Ordinary create calls do not reconcile earlier failures.
        """
        if proxy_state.proxy_may_exist:
            proxy_name, _ = self._resource_names(sandbox_id)
            try:
                if proxy_name in self._inspect_container_entries([proxy_name], timeout=5):
                    return False
            except Exception:
                logger.warning("Could not confirm proxy absence for sandbox %s; retaining its port", sandbox_id, exc_info=True)
                return False
        with self._pending_cleanup_ports_lock:
            if self._unknown_cleanup_ports.get(sandbox_id, {}).get(port) is not proxy_state:
                return False
            self._forget_unknown_cleanup_port(sandbox_id, port)
            release_port(port)
        return True

    def _reconcile_uncertain_open_start(self, sandbox_id: str) -> None:
        """Resolve this process's prior open-mode start before retrying it.

        ``docker run --rm`` can time out, or exit non-zero after the daemon
        already created the container, and that container then stays in
        ``Created`` state: ``--rm`` only removes a container that ran, and
        ``discover`` only sees running containers, so both the name and the
        reserved port would otherwise be stranded. Reconcile only entries
        this process recorded as uncertain. Release their ports once the
        runtime proves the name vacant, or after removing the inspected
        generation by its immutable ID without force: a container that starts
        between inspection and removal refuses the removal, and a name reused by
        a newer generation keeps both. Removal also requires the container's
        recorded start label, so a generation this process did not start stays.
        A name provably held by another generation releases the reservations
        instead, because every attempt shares this one name and none of them
        can own a container while another generation holds it. Any other
        uncertainty retains both.
        """
        with self._pending_cleanup_ports_lock:
            uncertain = {port: token for port, token in self._unknown_cleanup_ports.get(sandbox_id, {}).items() if isinstance(token, _UncertainStart)}
        if not uncertain:
            return

        container_name = f"{self._container_prefix}-{sandbox_id}"
        try:
            entry = self._inspect_container_entries([container_name], timeout=5).get(container_name)
        except RuntimeError:
            logger.warning(
                "Could not inspect the container from an uncertain start for sandbox %s; retaining its reservations",
                sandbox_id,
                exc_info=True,
            )
            return

        if entry is not None:
            if self._runtime != "docker" or (entry.get("State") or {}).get("Running") is not False:
                # Apple Container exposes no Docker creation state, and a
                # running or unrecognized container may be adoptable; neither
                # authorizes removing the container or releasing its port.
                # This is also the one outcome that never self-heals, so name
                # the retained reservations and the manual cleanup step.
                logger.warning(
                    "Container %s for sandbox %s cannot be proven to be a non-running leftover; retaining ports %s. Inspect it and remove it with `%s rm` if the sandbox stays unavailable",
                    container_name,
                    sandbox_id,
                    sorted(uncertain),
                    self._runtime,
                )
                return
            labels = (entry.get("Config") or {}).get("Labels") or {}
            if labels.get("deerflow.role") != "sandbox" or labels.get("deerflow.sandbox_id") != sandbox_id:
                logger.warning(
                    "Container %s from an uncertain start is not owned by sandbox %s; not removing it and releasing ports %s",
                    container_name,
                    sandbox_id,
                    sorted(uncertain),
                )
                # Every attempt uses this deterministic name, so a holder that
                # is provably not ours means none of our uncertain attempts
                # created a container; their reservations hold nothing.
                self._release_uncertain_ports(sandbox_id, uncertain)
                return
            if labels.get(_START_TOKEN_LABEL) not in {token.start_token for token in uncertain.values()}:
                # The name holds a generation this process did not record as
                # an uncertain start; it belongs to another attempt or an
                # older process, and removing it could delete live work.
                logger.warning(
                    "Container %s from an uncertain start was not created by a recorded start; not removing it and releasing ports %s",
                    container_name,
                    sorted(uncertain),
                )
                self._release_uncertain_ports(sandbox_id, uncertain)
                return
            container_id = entry.get("Id")
            if not isinstance(container_id, str) or not container_id:
                logger.warning(
                    "Container %s from an uncertain start has no runtime generation; retaining its reservations",
                    container_name,
                )
                return
            try:
                # Remove the inspected generation, not the reusable name, and
                # without force: a container that started after the inspection
                # refuses removal, and a newer generation under the same name is
                # left untouched.
                removed = self._run(
                    [self._runtime, "rm", container_id],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=15,
                )
            except (OSError, subprocess.SubprocessError):
                # An unconfirmed removal must retain the container and its
                # reservations; the next attempt reconciles again.
                logger.warning(
                    "Could not remove leftover container %s from an uncertain start; retaining its reservations",
                    container_name,
                    exc_info=True,
                )
                return
            if removed.returncode != 0:
                if not _is_no_such_container_error(removed.stderr or "", container_id):
                    logger.warning(
                        "Could not remove leftover container %s (%s) from an uncertain start; retaining its reservations: %s",
                        container_name,
                        container_id,
                        (removed.stderr or "").strip(),
                    )
                    return
                # The inspected generation is already gone, but the
                # deterministic name can have been reused since. Release only
                # after a fresh inspection proves the name vacant.
                try:
                    reused = self._inspect_container_entries([container_name], timeout=5).get(container_name)
                except RuntimeError:
                    logger.warning(
                        "Could not confirm the name %s is vacant after an uncertain start; retaining its reservations",
                        container_name,
                        exc_info=True,
                    )
                    return
                if reused is not None:
                    logger.info(
                        "Container name %s is held by a newer generation after an uncertain start; retaining its reservations",
                        container_name,
                    )
                    return
                logger.info("Leftover container %s from an uncertain start was already gone", container_name)
            else:
                logger.info("Removed leftover container %s from an uncertain start", container_name)

        self._release_uncertain_ports(sandbox_id, uncertain)

    def _release_uncertain_ports(self, sandbox_id: str, uncertain: dict[int, _UncertainStart]) -> None:
        """Release the given uncertain reservations that this process still owns."""
        for port, token in uncertain.items():
            with self._pending_cleanup_ports_lock:
                if self._unknown_cleanup_ports.get(sandbox_id, {}).get(port) is not token:
                    continue
                self._forget_unknown_cleanup_port(sandbox_id, port)
            release_port(port)

    def _start_restricted_sandbox(
        self,
        sandbox_id: str,
        container_name: str,
        port: int,
        extra_mounts: list[tuple[str, str, bool]] | None,
        *,
        config_mount_exclusion_root: str | None,
        relay_token: str,
        owner_labels: dict[str, str] | None = None,
        start: bool = True,
        publish: bool = True,
        extra_environment: dict[str, str] | None = None,
        proxy_state: _RestrictedProxyState | None = None,
    ) -> str:
        proxy_name, network_name = self._resource_names(sandbox_id)
        egress_network_name = self._egress_network_name(sandbox_id)
        if start and proxy_state is None:
            proxy_state = _RestrictedProxyState()
        # A resident's committed attachment is its identity; it carries no token.
        start_token = proxy_state.start_token if start else None
        resource_status = self._restricted_resources_status(sandbox_id) if start else self._resident_resources_status(sandbox_id, container_name)
        if not start and resource_status != "missing":
            raise StorageHostUnqualified("Resident preparation refuses an existing or unconfirmed resource set")
        if resource_status == "mismatch":
            # Enumeration/provisioning is deliberately non-destructive. A
            # mismatched set can still belong to a live Gateway from an older
            # rolling-deployment revision, so only the provider may replace it
            # after acquiring both teardown fences.
            raise RuntimeError(f"Restricted sandbox {sandbox_id} requires ownership-fenced replacement")
        if resource_status == "compatible":
            existing = self.discover(sandbox_id)
            if existing is not None and not existing.requires_replacement:
                raise _ExistingRestrictedSandbox(existing)
            raise RuntimeError(f"Restricted sandbox {sandbox_id} already exists but is not ready for adoption")

        native_bridge = self._managed_native_bridge(owner_labels)
        handoff = None
        context = None
        if native_bridge is not None:
            # Count uncertainty before any sidecar/network effect, including
            # failure before the primary container can return an identity.
            handoff = native_bridge.begin(name=container_name, labels={**self._restricted_labels(sandbox_id, "sandbox"), **(owner_labels or {})})
            context = NATIVE_CREATE_HANDOFF.set(handoff)
        try:
            self._create_internal_network(network_name, sandbox_id, start_token)
            self._create_egress_network(egress_network_name, sandbox_id, start_token)
            proxy_arguments = {} if publish else {"publish": False}
            proxy_address = self._start_network_proxy(proxy_name, network_name, egress_network_name, container_name, port, sandbox_id, relay_token, proxy_state=proxy_state, **proxy_arguments)
            if proxy_address is None:
                # Without the hosts entry below, a sandbox whose runtime has its
                # own network stack (gVisor's runsc) passes readiness through the
                # proxy's relay and then fails every proxied request; refuse now
                # so the teardown below reclaims the resource set and the
                # acquisition retries, instead of handing out a sandbox with no
                # egress.
                raise RuntimeError(f"Sandbox network proxy {proxy_name} reported no address on {network_name}; refusing to start {container_name} without a resolvable proxy")
            proxy_url = f"http://{proxy_name}:3128"
            return self._start_container(
                container_name,
                port,
                extra_mounts,
                config_mount_exclusion_root=config_mount_exclusion_root,
                network_override=network_name,
                publish_port=False,
                extra_environment={
                    "HTTP_PROXY": proxy_url,
                    "HTTPS_PROXY": proxy_url,
                    "ALL_PROXY": proxy_url,
                    "http_proxy": proxy_url,
                    "https_proxy": proxy_url,
                    "all_proxy": proxy_url,
                    "NO_PROXY": "localhost,127.0.0.1,::1",
                    "no_proxy": "localhost,127.0.0.1,::1",
                    # The upstream AIO image uses these to configure Chromium;
                    # Chromium does not consistently consume shell proxy vars.
                    "PROXY_SERVER": f"{proxy_name}:3128",
                    "PROXY_EXCLUDE": "localhost,127.0.0.1,::1",
                    **(extra_environment or {}),
                },
                # The sandbox reaches its proxy by name. Docker's embedded DNS
                # (127.0.0.11) is a NAT rule in the host network namespace,
                # which a sandbox running under its own network stack (gVisor's
                # runsc) never sees, so the name is also pinned in /etc/hosts
                # with the address Docker assigned on the internal network.
                extra_hosts={proxy_name: proxy_address},
                labels={**self._attempt_labels(sandbox_id, "sandbox", start_token), **(owner_labels or {})},
                **({} if start else {"start": False}),
            )
        except BaseException as exc:
            if not start:
                # The committed attachment retains uncertain primary creation.
                # Derived names cannot authorize rollback of a possible peer.
                raise
            if handoff is not None:
                if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                    raise
                raise NativeCreateUnconfirmed(handoff) from exc
            message = str(exc).lower()
            if "is already in use by container" in message or "conflict. the container name" in message:
                try:
                    existing = self.discover(sandbox_id)
                    resource_status = "compatible" if existing is not None and not existing.requires_replacement else self._restricted_resources_status(sandbox_id)
                except Exception:
                    # An unavailable peer probe cannot authorize rollback or
                    # replace the error that caused creation to fail.
                    logger.warning("Could not probe conflicting sandbox %s", sandbox_id, exc_info=True)
                    raise exc
                if existing is not None and not existing.requires_replacement:
                    raise _ExistingRestrictedSandbox(existing) from exc
                # A peer may still be provisioning the deterministic resource
                # set. Never roll it back just because its readiness check has
                # not completed yet.
                if resource_status != "missing":
                    raise
            try:
                self._cleanup_restricted_resources(sandbox_id, proxy_state=proxy_state, start_token=start_token)
            except Exception:
                logger.warning("Restricted sandbox rollback failed for %s", sandbox_id, exc_info=True)
            raise
        finally:
            if context is not None:
                NATIVE_CREATE_HANDOFF.reset(context)

    def _create_internal_network(self, network_name: str, sandbox_id: str, start_token: str | None = None) -> None:
        existing = self._inspect_network(network_name)
        if existing is not None:
            if self._network_matches_policy(existing, sandbox_id):
                return
            raise RuntimeError(f"Restricted sandbox network {network_name} exists with incompatible policy or isolation settings")
        labels = self._attempt_labels(sandbox_id, "network", start_token)
        result = self._run(
            [
                "docker",
                "network",
                "create",
                "--driver",
                "bridge",
                "--internal",
                "--opt",
                f"{_NETWORK_GATEWAY_MODE_IPV4}=isolated",
                "--opt",
                f"{_NETWORK_GATEWAY_MODE_IPV6}=isolated",
                *(item for key, value in labels.items() for item in ("--label", f"{key}={value}")),
                network_name,
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
        )
        if result.returncode != 0:
            raise RuntimeError(f"Failed to create restricted sandbox network: {result.stderr.strip()}")

    def _create_egress_network(self, network_name: str, sandbox_id: str, start_token: str | None = None) -> None:
        existing = self._inspect_network(network_name)
        if existing is not None:
            if self._egress_network_matches_policy(existing, sandbox_id):
                return
            raise RuntimeError(f"Restricted sandbox egress network {network_name} exists with incompatible policy or isolation settings")
        labels = self._attempt_labels(sandbox_id, "egress-network", start_token)
        result = self._run(
            [
                "docker",
                "network",
                "create",
                "--driver",
                "bridge",
                "--opt",
                f"{_NETWORK_ENABLE_ICC}=false",
                *(item for key, value in labels.items() for item in ("--label", f"{key}={value}")),
                network_name,
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
        )
        if result.returncode != 0:
            raise RuntimeError(f"Failed to create restricted sandbox egress network: {result.stderr.strip()}")

    def _start_network_proxy(
        self,
        proxy_name: str,
        network_name: str,
        egress_network_name: str,
        container_name: str,
        port: int,
        sandbox_id: str,
        relay_token: str,
        proxy_state: _RestrictedProxyState | None = None,
        *,
        publish: bool = True,
    ) -> str | None:
        """Create, connect, start and provision the sidecar; return its internal-network address."""
        allow_domains = self._network_config.get("allow_domains", [])
        proxy_image = self._proxy_image()
        labels = self._attempt_labels(sandbox_id, "network-proxy", proxy_state.start_token if proxy_state is not None else None)
        port_mapping = f"{_resolve_docker_bind_host()}:{port}:8080"
        cmd = [
            "docker",
            "create",
            "--rm",
            "--cap-drop=ALL",
            "--security-opt",
            "no-new-privileges",
            *_docker_memory_limit_args("DEER_FLOW_SANDBOX_PROXY_MEMORY", _DEFAULT_PROXY_MEMORY),
            # CPU and PID limits stay fixed: the sidecar relays one sandbox's
            # traffic and has never needed tuning.
            "--cpus",
            "1",
            "--pids-limit",
            "128",
            "--read-only",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,size=16m",
            "--user",
            "65532:65532",
            *(["-p", port_mapping] if publish else []),
            "--network",
            egress_network_name,
            "--name",
            proxy_name,
            *(item for key, value in labels.items() for item in ("--label", f"{key}={value}")),
            "-e",
            f"DEERFLOW_NETWORK_MODE={self._network_mode}",
            "-e",
            f"DEERFLOW_ALLOW_DOMAINS_JSON={json.dumps(allow_domains, separators=(',', ':'))}",
            "-e",
            f"DEERFLOW_SANDBOX_TARGET={container_name}:8080",
            "-e",
            f"DEERFLOW_ALLOW_SYNTHETIC_DNS={'1' if self._allow_synthetic_dns else '0'}",
            "-e",
            f"DEERFLOW_RECORD_DENIALS={'1' if self._network_mode == 'allowlist' and self._network_config.get('approval', 'prompt') == 'prompt' else '0'}",
            "-e",
            f"{RELAY_TOKEN_ENV}={relay_token}",
            proxy_image,
            "sh",
            "-c",
            f"while [ ! -f {_NETWORK_PROXY_CONTAINER_SCRIPT} ]; do sleep 0.05; done; exec python {_NETWORK_PROXY_CONTAINER_SCRIPT} serve",
        ]
        # First use may pull the sidecar image. The proxy image is typically
        # smaller than the sandbox image, so this shorter budget is still
        # generous for its download and avoids killing Docker mid-pull.
        if proxy_state is not None:
            proxy_state.proxy_may_exist = True
        try:
            created = self._run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
        except (FileNotFoundError, PermissionError):
            if proxy_state is not None:
                proxy_state.proxy_may_exist = False
            raise
        except subprocess.TimeoutExpired as exc:
            # As for the sandbox itself, the error can reach clients, and the
            # full command holds the relay token.
            exc.cmd = [self._runtime, "create"]
            exc.args = (exc.cmd, exc.timeout)
            exc.output = None
            exc.stderr = None
            raise
        if created.returncode != 0:
            message = created.stderr.lower()
            if proxy_state is not None and ("is already in use by container" in message or "conflict. the container name" in message):
                proxy_state.proxy_may_exist = False
            raise RuntimeError(f"Failed to create sandbox network proxy: {created.stderr.strip()}")
        connected = self._run(
            ["docker", "network", "connect", network_name, proxy_name],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
        )
        if connected.returncode != 0:
            raise RuntimeError(f"Failed to connect sandbox network proxy: {connected.stderr.strip()}")
        started = self._run(["docker", "start", proxy_name], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15)
        if started.returncode != 0:
            raise RuntimeError(f"Failed to start sandbox network proxy: {started.stderr.strip()}")
        source = Path(__file__).with_name("network_proxy.py")
        copied = self._run(
            [
                "docker",
                "exec",
                "-i",
                proxy_name,
                "python",
                "-c",
                (f"import pathlib,sys; p=pathlib.Path({_NETWORK_PROXY_CONTAINER_SCRIPT!r}); tmp=p.with_suffix('.tmp'); tmp.write_bytes(sys.stdin.buffer.read()); tmp.replace(p)"),
            ],
            input=source.read_bytes(),
            capture_output=True,
            timeout=15,
        )
        if copied.returncode != 0:
            raise RuntimeError(f"Failed to install sandbox network proxy: {(copied.stderr or b'').decode(errors='replace').strip()}")
        return self._container_network_address(proxy_name, network_name)

    def _container_network_address(self, container_name: str, network_name: str) -> str | None:
        """Return the IPv4 address Docker assigned to ``container_name`` on ``network_name``."""
        try:
            result = self._run(
                ["docker", "inspect", "--format", "{{(index .NetworkSettings.Networks " + json.dumps(network_name) + ").IPAddress}}", container_name],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15,
            )
        except (FileNotFoundError, subprocess.TimeoutExpired, OSError) as exc:
            logger.warning("Could not read the network address of %s on %s: %s", container_name, network_name, exc)
            return None
        candidate = (result.stdout or "").strip()
        if result.returncode != 0 or not candidate:
            logger.warning("Could not read the network address of %s on %s: %s", container_name, network_name, (result.stderr or "").strip() or "<empty>")
            return None
        try:
            ipaddress.ip_address(candidate)
        except ValueError:
            logger.warning("Docker reported a non-address %r for %s on %s", candidate, container_name, network_name)
            return None
        return candidate

    def destroy(self, info: SandboxInfo) -> DestroyOutcome:
        """Stop the resource set, then report what is established to be absent.

        The commands are attempted in order (sandbox stop, sidecar stop and
        remove, both networks) and none of their results is taken as proof:
        ``docker stop`` can fail and return, a remove can be refused, and a
        wedged daemon can time out. What is returned is what an inspection of
        the set shows afterwards -- one resource set counted once, absent only
        when every member is positively not found. A member the daemon could
        not answer for makes the whole result unknown, never absent.

        The host port is released only once the set is absent: while the
        sidecar or container may still hold it, handing it to a new container
        would only fail that start.
        """
        from .native_teardown_execution import current_cleanup

        capability = current_cleanup(self, info)
        if capability is not None:
            port_claim = self._claim_cleanup_port(info)
            inherited = _NATIVE_SLOT_INVENTORY_DEADLINE.get()
            deadline = min(time.monotonic() + 60, inherited) if inherited is not None else time.monotonic() + 60
            token = _NATIVE_SLOT_INVENTORY_DEADLINE.set(deadline)
            try:
                outcome = capability.destroy()
                if time.monotonic() >= deadline:
                    raise StorageHostUnqualified("Native cleanup exceeded its overall deadline")
                if outcome is DestroyOutcome.ABSENT:
                    self._release_sandbox_port(info, port_claim)
                return outcome
            except Exception:
                logger.warning("Native resource set remains unconfirmed for %s", info.sandbox_id, exc_info=True)
                return DestroyOutcome.UNKNOWN
            finally:
                _NATIVE_SLOT_INVENTORY_DEADLINE.reset(token)
        if info.native_container is not None:
            port_claim = self._claim_cleanup_port(info)
            outcome = self._destroy_native_primary(info)
            if outcome is DestroyOutcome.ABSENT:
                self._release_sandbox_port(info, port_claim)
            return outcome
        if getattr(self, "_managed_native_required", False) and getattr(getattr(info, "mountless_provider", None), "_backend", None) is not self:
            return DestroyOutcome.UNKNOWN
        if info.runtime_recovery_required:
            current = self.inspect_runtime(info.sandbox_id)
            if not info.container_id or (current is not None and current.container_id != info.container_id) or self._network_mode != "open":
                return DestroyOutcome.UNKNOWN
        port_claim = self._claim_cleanup_port(info)
        # Prefer container_id, fall back to container_name (both accepted by docker stop).
        # This ensures containers discovered via list_running() (which only has the name)
        # can also be stopped.
        stop_target = info.container_id or info.container_name
        restricted = self._runtime == "docker" and (self._network_mode != "open" or (info.requires_replacement and not info.runtime_recovery_required))
        timed_out = False
        if stop_target:
            try:
                self._stop_container(stop_target)
            except subprocess.TimeoutExpired:
                # The container's state is unknown; the rest of the set is still
                # attempted so a retry has less to do, and the result says unknown.
                timed_out = True
        # An incompatible sandbox discovered while the new process is in open
        # mode may have been provisioned by a previous restricted-mode process.
        # Remove its deterministic sidecar/networks from this provider-owned,
        # fenced destroy path as well (never from discovery itself).
        if restricted:
            try:
                self._cleanup_restricted_resources(info.sandbox_id, stop_sandbox=False)
            except subprocess.TimeoutExpired:
                timed_out = True

        if self._runtime == "docker" and not restricted and info.container_name and re.fullmatch(r"[0-9a-f]{64}", info.container_id or ""):
            outcome = self._confirm_open_docker_stop(info.container_id, info.container_name)
        else:
            outcome = self._destroy_outcome(info, restricted=restricted)
        if timed_out and outcome is not DestroyOutcome.ABSENT:
            outcome = DestroyOutcome.UNKNOWN
        if outcome is DestroyOutcome.ABSENT:
            self._release_sandbox_port(info, port_claim)
        else:
            logger.warning("Sandbox %s resource set is not confirmed absent after destroy: %s", info.sandbox_id, outcome)
        return outcome

    def _native_mountless_primary(self, expected, bridge):
        from .native_resource_set import NativeResourceSet

        reader = NativeResourceSet(self, guard=lambda: bridge.assert_current(teardown=True))
        entry = reader.inspect("container", expected.container_id)
        if entry is None:
            return ()
        actual = _native_inspection(entry, expected.container_id, bridge.evidence.daemon_id, require_open=True, allow_mountless=True)
        if actual.slots:
            raise StorageHostUnqualified("Mountless primary acquired an unexpected Space slot")
        return (self._qualify_native_mountless(entry, actual, expected.mountless_binds),)

    def _destroy_native_primary(self, info):
        """Called by canonical provider fencing; correlation alone grants nothing."""
        expected = info.native_container
        bridge = getattr(self, "_native_creation", None)
        if (
            not isinstance(expected, NativeSlotContainer)
            or (not expected.slots and not isinstance(expected, NativeMountlessContainer))
            or expected.network_mode != "open"
            or self._runtime != "docker"
            or not isinstance(bridge, NativeCreateBridge)
        ):
            return DestroyOutcome.UNKNOWN
        inherited = _NATIVE_SLOT_INVENTORY_DEADLINE.get()
        deadline = _NATIVE_SLOT_INVENTORY_DEADLINE.set(min(time.monotonic() + 60, inherited) if inherited is not None else time.monotonic() + 60)
        try:
            if (info.container_id, info.container_name, info.sandbox_id, info.owner) != (expected.container_id, expected.container_name, expected.sandbox_id, expected.owner):
                raise StorageHostUnqualified("Native cleanup correlation changed")
            if bridge.teardowns.blocks(owner_id=expected.owner[0], name=expected.container_name, container_id=expected.container_id, slots=expected.slots):
                from .native_teardown_execution import current_cleanup

                capability = current_cleanup(self, info)
                if capability is None or not capability.permits(info):
                    raise StorageHostUnqualified("Native teardown requires its qualified recovery capability")
            bridge.assert_current(teardown=True)

            def current_primary():
                if expected.slots:
                    return tuple(entry for entry in self._slot_containers(expected.slots[0]) if entry.container_id == expected.container_id)
                return self._native_mountless_primary(expected, bridge)

            matches = current_primary()
            if not matches:
                return DestroyOutcome.ABSENT if self._native_primary_absent(expected, bridge) else DestroyOutcome.UNKNOWN
            if len(matches) != 1 or dataclasses.replace(matches[0], running=False) != dataclasses.replace(expected, running=False):
                raise StorageHostUnqualified("Native cleanup lacks the same inspected immutable resource set")
            # Never derive restricted resources from this process's prefix or
            # configured network mode. Strict inventory qualified an open set.
            first_stop = matches[0].running

            def gone():
                from .native_teardown_execution import removal_finished

                # Docker may still be removing its --rm container, and then refuses our `rm`.
                return self._native_primary_absent(expected, bridge) or removal_finished(
                    self, lambda: bridge.assert_current(teardown=True), expected.sandbox_id, expected.container_id, expected.container_name, expected.created_at, first_stop=first_stop
                )

            self._stop_container(expected.container_id)
            absent = self._container_absent(expected.container_id)
            if absent is False:
                try:
                    matches = current_primary()
                    if len(matches) != 1 or matches[0].running or dataclasses.replace(matches[0], running=False) != dataclasses.replace(expected, running=False):
                        raise StorageHostUnqualified("Stopped native incarnation cannot be positively removed")
                except StorageHostUnqualified:
                    # --rm can finish between the first presence check and
                    # this inventory. It permits no further destructive
                    # command; only fresh terminal ID AND name absence can
                    # establish completion under the retained host proof.
                    if gone():
                        return DestroyOutcome.ABSENT
                    raise
                try:
                    self._run(["docker", "rm", expected.container_id], capture_output=True, text=True, encoding="utf-8", errors="replace", check=True, timeout=15)
                except subprocess.CalledProcessError:
                    # --rm may win after the stopped inventory. The command's
                    # error proves nothing; require the same fresh terminal
                    # ID AND name absence proof below, without another remove.
                    pass
            elif absent is not True:
                raise StorageHostUnqualified("Native stop has no qualified absence result")
            # A reused name is never removed or counted as the old set's absence.
            if gone():
                return DestroyOutcome.ABSENT
            return DestroyOutcome.UNKNOWN
        except Exception:
            logger.warning("Native immutable resource set remains unconfirmed for %s", info.sandbox_id, exc_info=True)
            return DestroyOutcome.UNKNOWN
        finally:
            _NATIVE_SLOT_INVENTORY_DEADLINE.reset(deadline)

    def _forget_unknown_cleanup_port(self, sandbox_id: str, port: int) -> None:
        """Remove a released reservation; caller holds the cleanup ledger lock."""
        pending = self._unknown_cleanup_ports.get(sandbox_id)
        if pending is not None:
            pending.pop(port, None)
            if not pending:
                self._unknown_cleanup_ports.pop(sandbox_id)

    def complete_absent_teardown(self, sandbox_id: str) -> None:
        """Release local reservations after fenced, authoritative name vacancy.

        A timed-out stop can still remove its container. The provider calls this
        only after confirming absence under both teardown fences, before it
        retires quarantine records. Metadata inspection stays read-only.
        """
        if self._runtime == "docker":
            # A timeout can remove the main container before its deterministic
            # sidecar/networks are cleaned. Retry even after a process restart,
            # where the local reservation ledger is empty. Unknown cleanup
            # failures must retain quarantine instead of stranding new creation
            # behind the existing-resource mismatch guard.
            self._cleanup_restricted_resources(sandbox_id, stop_sandbox=False, strict=True)
        with self._pending_cleanup_ports_lock:
            ports = {port for owner_id, port in self._pending_cleanup_ports.values() if owner_id == sandbox_id}
            ports.update(self._unknown_cleanup_ports.pop(sandbox_id, {}))
            # Drop every reservation owned by this logical ID from both ledgers
            # in one pass. The set union releases each port at most once even if
            # a reservation ever exists in both ledgers.
            retained = {generation: entry for generation, entry in self._pending_cleanup_ports.items() if entry[0] != sandbox_id}
            self._pending_cleanup_ports.clear()
            self._pending_cleanup_ports.update(retained)
            for port in ports:
                release_port(port)

    def _claim_cleanup_port(self, info):
        """Transfer this reservation to one teardown before any cleanup I/O."""
        try:
            port = urlparse(info.sandbox_url).port
        except (TypeError, ValueError):
            port = None
        generation = info.container_id if self._runtime == "docker" else None
        with self._pending_cleanup_ports_lock:
            if generation:
                previous = self._pending_cleanup_ports.get(generation)
                port = previous[1] if previous is not None else port
                if port:
                    claim = (info.sandbox_id, port)
                    self._pending_cleanup_ports[generation] = claim
                    self._forget_unknown_cleanup_port(info.sandbox_id, port)
                    return (generation, port, claim)
            elif port and (info.sandbox_id, port) not in self._pending_cleanup_ports.values():
                claim = object()
                self._unknown_cleanup_ports.setdefault(info.sandbox_id, {})[port] = claim
                return (None, port, claim)
        return None

    def _release_sandbox_port(self, info, reservation):
        """Release only this teardown's reservation after complete absence proof."""
        if reservation is None:
            return
        generation, port, claim = reservation
        with self._pending_cleanup_ports_lock:
            if generation:
                if self._pending_cleanup_ports.get(generation) is not claim:
                    return
                self._pending_cleanup_ports.pop(generation)
            else:
                if self._unknown_cleanup_ports.get(info.sandbox_id, {}).get(port) is not claim:
                    return
                self._forget_unknown_cleanup_port(info.sandbox_id, port)
            release_port(port)

    def _native_primary_absent(self, expected, bridge):
        bridge.assert_current(teardown=True)
        absent = self._container_absent(expected.container_id) is True and self._container_absent(expected.container_name) is True
        bridge.assert_current(teardown=True)
        if time.monotonic() >= _NATIVE_SLOT_INVENTORY_DEADLINE.get():
            raise StorageHostUnqualified("Native absence proof arrived after its deadline")
        return absent

    def _confirm_open_docker_stop(self, container_id: str, name: str) -> DestroyOutcome:
        """Docker stop can return while its --rm container is still being removed."""
        from .native_resource_set import NativeResourceSet

        reader = NativeResourceSet(self)
        reader.deadline = time.monotonic() + _OPEN_REMOVAL_SECONDS
        while True:
            try:
                entry = reader.inspect("container", name)
                if entry is None:
                    entry = reader.inspect("container", container_id)
                    if entry is None:
                        return DestroyOutcome.ABSENT
            except StorageHostUnqualified:
                return DestroyOutcome.UNKNOWN
            if entry["Id"] != container_id or entry["Name"] != "/" + name:
                return DestroyOutcome.UNKNOWN
            state, config = entry.get("State"), entry.get("HostConfig")
            if not isinstance(state, dict) or not isinstance(config, dict) or type(state.get("Running")) is not bool or type(config.get("AutoRemove")) is not bool:
                return DestroyOutcome.UNKNOWN
            if state["Running"] or not config["AutoRemove"] or state.get("Status") not in ("exited", "removing", "dead"):
                return DestroyOutcome.FAILED
            # Repeat inspections only. An uncertain stop never permits removal
            # by name, and a replacement's presence cannot release this slot.
            if reader.deadline - time.monotonic() <= 0.05:
                return DestroyOutcome.FAILED
            time.sleep(0.05)

    def _destroy_outcome(self, info: SandboxInfo, *, restricted: bool) -> DestroyOutcome:
        """Inspect every member of *info*'s resource set and classify what remains."""
        members: list[bool | None] = []
        container_name = info.container_name or (f"{self._container_prefix}-{info.sandbox_id}" if info.sandbox_id else None)
        if container_name:
            members.append(self._container_absent(container_name))
        elif info.container_id:
            members.append(self._container_absent(info.container_id))
        if restricted:
            proxy_name, network_name = self._resource_names(info.sandbox_id)
            members.append(self._container_absent(proxy_name))
            for current_network_name in (network_name, self._egress_network_name(info.sandbox_id)):
                try:
                    members.append(self._inspect_network(current_network_name) is None)
                except RuntimeError:
                    members.append(None)
        if not members:
            return DestroyOutcome.UNKNOWN
        if any(member is None for member in members):
            return DestroyOutcome.UNKNOWN
        if all(members):
            return DestroyOutcome.ABSENT
        if any(members):
            return DestroyOutcome.PARTIAL
        return DestroyOutcome.FAILED

    def _container_absent(self, container_ref: str) -> bool | None:
        """Whether a container positively does not exist: True, False, or None if unanswerable.

        A stopped-but-present container (Docker's Created or Exited state) is
        present: the ``--rm`` flag removes a container after it stops, so one
        that still answers ``inspect`` was not removed.
        """
        try:
            result = self._run(
                [self._runtime, "inspect", "-f", "{{.Id}}", container_ref],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=5,
            )
        except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
            return None
        if result.returncode == 0:
            return False
        if _is_no_such_container_error(result.stderr or "", container_ref):
            return True
        return None

    def is_alive(self, info: SandboxInfo) -> bool:
        """Check if the container is still running (lightweight, no HTTP)."""
        if info.container_name:
            if not self._is_container_running(info.container_name):
                return False
            if self._network_mode != "open":
                proxy_name, _ = self._resource_names(info.sandbox_id)
                return self._is_container_running(proxy_name) and self._restricted_resources_status(info.sandbox_id) == "compatible"
            return True
        return False

    @staticmethod
    def _desired_chat_storage():
        from deerflow.config.paths import get_paths
        from deerflow.spaces.chat_bridge import get_chat_storage_host
        from deerflow.spaces.chat_paths import ChatStoragePaths

        return isinstance(get_paths(), ChatStoragePaths) or get_chat_storage_host() is not None

    @staticmethod
    def _observed_chat_storage(inspection):
        profile = inspection.labels.get("hartmesh.chat.storage")
        if profile is not None and profile != "on":
            return None
        return profile == "on" or any(key.startswith("hartmesh.storage.space.") for key in inspection.labels)

    def inspect_runtime(self, sandbox_id: str) -> SandboxInfo | None:
        """Inspect resource identity without requiring a running, healthy sandbox.

        Only an exact runtime missing-resource response returns None. Docker's
        immutable ID fences teardown by generation; Apple Container exposes a
        caller-selected logical ID instead, so its generation stays unknown.
        """
        name = f"{self._container_prefix}-{sandbox_id}"
        entry = self._inspect_container_entries([name], timeout=5).get(name)
        if entry is None:
            return None
        container_id = None
        if self._runtime == "docker":
            container_id = entry.get("Id")
            if not isinstance(container_id, str) or not container_id.strip():
                raise RuntimeError(f"Docker did not report a runtime generation for container {name}")
        host_port = _extract_host_port(entry, 8080, include_stopped=True)
        if self._runtime == "docker":
            config = entry.get("Config") or {}
            labels = config.get("Labels") or {}
            if labels.get("deerflow.network_mode") in {"allowlist", "isolated"} or self._network_mode != "open":
                proxy_name, _ = self._resource_names(sandbox_id)
                proxy = self._inspect_container_entries([proxy_name], timeout=5).get(proxy_name)
                # Missing proxy metadata does not prove the sandbox is absent.
                # Only an observed binding may release a local reservation.
                if host_port is None and proxy is not None:
                    host_port = _extract_host_port(proxy, 8080, include_stopped=True)
        sandbox_host = _normalize_sandbox_host_for_url(os.environ.get("DEER_FLOW_SANDBOX_HOST", "localhost"))
        if container_id:
            with self._pending_cleanup_ports_lock:
                pending = self._pending_cleanup_ports.get(container_id)
                if pending is not None:
                    host_port = pending[1]
        state = entry.get("State")
        running = None
        if isinstance(state, dict):
            if state.get("Running") is True and state.get("Status") == "running":
                running = True
            elif state.get("Running") is False and state.get("Status") in ("created", "exited", "dead"):
                running = False
        return SandboxInfo(
            sandbox_id=sandbox_id,
            sandbox_url=f"http://{sandbox_host}:{host_port}" if host_port else "",
            container_name=name,
            container_id=container_id,
            created_at=_parse_docker_timestamp(entry.get("Created", "")),
            runtime_running=running,
        )

    def is_absent(self, sandbox_id: str) -> bool:
        """Only an explicit missing-container response proves name vacancy."""
        return self.inspect_runtime(sandbox_id) is None

    def discover(self, sandbox_id: str) -> SandboxInfo | None:
        """Discover an existing container by its deterministic name.

        Checks if a container with the expected name is running, retrieves its
        port, and verifies it responds to health checks.

        Args:
            sandbox_id: The deterministic sandbox ID (determines container name).

        Returns:
            SandboxInfo if a container is found and healthy, or a non-adoptable
            SandboxInfo with ``requires_replacement=True`` when its persisted
            restricted-network policy is incompatible. A failed runtime check
            (e.g. transient daemon error) returns None — discovery must not
            adopt a container it cannot verify, and falling through to create
            keeps acquire recoverable instead of hard-failing on a hiccup.
        """
        container_name = f"{self._container_prefix}-{sandbox_id}"

        try:
            running = self._is_container_running(container_name)
        except RuntimeError as e:
            logger.warning(f"Could not verify container {container_name} during discovery; not adopting it: {e}")
            return None

        if not running:
            return None

        request_headers: dict[str, str] = {}
        restricted_port: int | None = None
        created_at = time.time()
        inspections: dict[str, _ContainerInspection] = {}
        sandbox_inspection: _ContainerInspection | None = None
        if self._runtime == "docker":
            try:
                inspections = self._batch_inspect([container_name], strict=True)
            except RuntimeError as e:
                logger.warning("Could not inspect persisted sandbox %s: %s", sandbox_id, e)
                return None
            sandbox_inspection = inspections.get(container_name)
            if sandbox_inspection is None:
                return None
            persisted_mode = self._persisted_sandbox_mode(sandbox_inspection, sandbox_id)
            if persisted_mode is None:
                logger.warning(
                    "Container %s uses the sandbox name but lacks a compatible DeerFlow identity; leaving it unmanaged",
                    container_name,
                )
                return None
            created_at = sandbox_inspection.created_at
            storage_mode = self._observed_chat_storage(sandbox_inspection)
            if storage_mode != self._desired_chat_storage():
                return SandboxInfo(sandbox_id=sandbox_id, sandbox_url="", container_name=container_name, container_id=sandbox_inspection.container_id, created_at=created_at, requires_replacement=True, chat_storage_enabled=storage_mode)
            if persisted_mode != self._network_mode:
                return SandboxInfo(
                    sandbox_id=sandbox_id,
                    sandbox_url="",
                    container_name=container_name,
                    container_id=sandbox_inspection.container_id,
                    created_at=created_at,
                    requires_replacement=True,
                )
            if not self._has_compatible_shell_capacity(sandbox_inspection):
                return SandboxInfo(
                    sandbox_id=sandbox_id,
                    sandbox_url="",
                    container_name=container_name,
                    container_id=sandbox_inspection.container_id,
                    created_at=created_at,
                    requires_replacement=True,
                )

        if self._network_mode != "open":
            proxy_name, _ = self._resource_names(sandbox_id)
            try:
                inspections.update(self._batch_inspect([proxy_name], strict=True))
                resource_status = self._restricted_resources_status(sandbox_id, inspections=inspections)
            except RuntimeError as e:
                logger.warning("Could not verify persisted network policy for sandbox %s: %s", sandbox_id, e)
                return None
            if resource_status != "compatible":
                return SandboxInfo(
                    sandbox_id=sandbox_id,
                    sandbox_url="",
                    container_name=container_name,
                    container_id=sandbox_inspection.container_id if sandbox_inspection else None,
                    created_at=created_at,
                    requires_replacement=True,
                )
            proxy_inspection = inspections.get(proxy_name)
            if proxy_inspection is None or proxy_inspection.host_port is None or proxy_inspection.relay_token is None:
                return None
            restricted_port = proxy_inspection.host_port
            request_headers = {RELAY_AUTH_HEADER: proxy_inspection.relay_token}

        if restricted_port is not None:
            port = restricted_port
        elif sandbox_inspection is not None:
            port = sandbox_inspection.host_port
        else:
            # Apple Container is supported only in open mode and does not use
            # Docker labels, so retain its native port-discovery path.
            port = self._get_container_port(container_name)
        if port is None:
            return SandboxInfo(
                sandbox_id=sandbox_id,
                sandbox_url="",
                container_name=container_name,
                container_id=sandbox_inspection.container_id if sandbox_inspection else None,
                created_at=created_at,
                requires_replacement=True,
            )

        sandbox_host = _normalize_sandbox_host_for_url(os.environ.get("DEER_FLOW_SANDBOX_HOST", "localhost"))
        sandbox_url = f"http://{sandbox_host}:{port}"
        readiness_kwargs = {"headers": request_headers} if request_headers else {}
        if not wait_for_sandbox_ready(sandbox_url, timeout=5, **readiness_kwargs):
            return None

        return SandboxInfo(
            sandbox_id=sandbox_id,
            sandbox_url=sandbox_url,
            container_name=container_name,
            created_at=created_at,
            request_headers=request_headers,
            container_id=sandbox_inspection.container_id if sandbox_inspection is not None else None,
            chat_storage_enabled=self._observed_chat_storage(sandbox_inspection) if sandbox_inspection is not None else None,
        )

    def list_running(self, *, strict: bool = False) -> list[SandboxInfo]:
        """Enumerate all running containers matching the configured prefix.

        Uses a single ``docker ps`` call to list container names, then a
        batched ``docker inspect`` calls to retrieve creation timestamp, mode,
        and port mapping. Restricted mode uses a second inspect only for the
        proxies paired with already-identified restricted sandboxes, avoiding
        fabricated resource names for sidecars caught by an overlapping custom
        prefix. Total subprocess calls: 2 in open mode and at most 3 in a
        restricted mode (down from 2N+1 in the naive per-container approach).

        Note: Docker's ``--filter name=`` performs *substring* matching,
        so a secondary ``startswith`` check is applied to ensure only
        containers with the exact prefix are included.

        Containers without a usable port mapping are still included with an
        empty sandbox URL and ``requires_replacement=True`` so startup
        reconciliation can remove them only after ownership fencing.
        """
        # Step 1: enumerate container names via docker ps
        try:
            result = self._run(
                [
                    self._runtime,
                    "ps",
                    *(["--all"] if strict else []),
                    "--filter",
                    f"name={self._container_prefix}-",
                    "--format",
                    "{{.Names}}",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
            )
            if result.returncode != 0:
                stderr = (result.stderr or "").strip()
                if strict:
                    raise RuntimeError("Container cleanup inventory is unavailable")
                logger.warning(
                    "Failed to list running containers with %s ps (returncode=%s, stderr=%s)",
                    self._runtime,
                    result.returncode,
                    stderr or "<empty>",
                )
                return []
            if not result.stdout.strip():
                return []
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, FileNotFoundError, OSError) as e:
            if strict:
                raise RuntimeError("Container cleanup inventory is unavailable") from e
            logger.warning(f"Failed to list running containers: {e}")
            return []

        # Filter to names matching our exact prefix (docker filter is substring-based)
        container_names = [name.strip() for name in result.stdout.strip().splitlines() if name.strip().startswith(self._container_prefix + "-")]
        if not container_names:
            return []

        # Step 2: inspect candidate containers before deriving any paired
        # resource names. A custom prefix can overlap the fixed sidecar prefix,
        # and only the inspected role label distinguishes that sidecar from a
        # real sandbox.
        try:
            inspections = self._batch_inspect(container_names, strict=True)
        except RuntimeError as e:
            if strict:
                raise
            logger.warning("Failed to inspect running sandbox resources: %s", e)
            return []

        persisted_modes: dict[str, str | None] = {}
        for container_name in container_names:
            data = inspections.get(container_name)
            if data is None:
                if strict:
                    raise RuntimeError("Container cleanup inventory is missing a listed candidate's inspection")
                continue
            sandbox_id = container_name[len(self._container_prefix) + 1 :]
            persisted_modes[container_name] = self._persisted_sandbox_mode(data, sandbox_id) if self._runtime == "docker" else "open"

        if self._network_mode != "open":
            proxy_names = [self._resource_names(name[len(self._container_prefix) + 1 :])[0] for name, persisted_mode in persisted_modes.items() if persisted_mode == self._network_mode]
            if proxy_names:
                try:
                    inspections.update(self._batch_inspect(proxy_names, strict=True))
                except RuntimeError as e:
                    if strict:
                        raise
                    logger.warning("Failed to inspect running sandbox proxy resources: %s", e)
                    return []

        infos: list[SandboxInfo] = []
        sandbox_host = _normalize_sandbox_host_for_url(os.environ.get("DEER_FLOW_SANDBOX_HOST", "localhost"))
        for container_name in container_names:
            data = inspections.get(container_name)
            if data is None:
                # Container disappeared between ps and inspect, or inspect failed
                continue
            sandbox_id = container_name[len(self._container_prefix) + 1 :]
            persisted_mode = persisted_modes.get(container_name)
            if persisted_mode is None:
                # A custom prefix such as ``deer-flow`` also matches the fixed
                # ``deer-flow-netproxy-*`` sidecar names. Inspecting the stable
                # role/id identity excludes them while still allowing legacy
                # open sandboxes to be reported for a fenced mode transition.
                if strict:
                    labelled_id = data.labels.get("deerflow.sandbox_id")
                    known_proxy = (
                        data.labels.get("deerflow.role") == "network-proxy"
                        and isinstance(labelled_id, str)
                        and bool(labelled_id)
                        and container_name == self._resource_names(labelled_id)[0]
                        and data.labels.get("deerflow.network_mode") in ("blocked", "allowlist")
                        and isinstance(data.container_id, str)
                        and re.fullmatch(r"[0-9a-f]{64}", data.container_id) is not None
                    )
                    if not known_proxy:
                        raise RuntimeError("Container cleanup inventory contains an ambiguous candidate")
                continue
            if strict and (not isinstance(data.container_id, str) or re.fullmatch(r"[0-9a-f]{64}", data.container_id) is None or self._owner_from_labels(data.labels) is None):
                raise RuntimeError("Container cleanup inventory has an unknown owner or incarnation")
            created_at, host_port = data.created_at, data.host_port
            request_headers: dict[str, str] = {}
            storage_mode = self._observed_chat_storage(data)
            requires_replacement = persisted_mode != self._network_mode or not self._has_compatible_shell_capacity(data) or storage_mode != self._desired_chat_storage()
            if not requires_replacement and self._network_mode != "open":
                proxy_name, _ = self._resource_names(sandbox_id)
                proxy_data = inspections.get(proxy_name)
                try:
                    resource_status = self._restricted_resources_status(sandbox_id, inspections=inspections)
                except RuntimeError as e:
                    if strict:
                        raise
                    logger.warning("Could not verify persisted network policy for sandbox %s during reconciliation: %s", sandbox_id, e)
                    continue
                if resource_status != "compatible":
                    requires_replacement = True
                    host_port = None
                else:
                    host_port = proxy_data.host_port if proxy_data is not None else None
                    if proxy_data is not None and proxy_data.relay_token is not None:
                        request_headers = {RELAY_AUTH_HEADER: proxy_data.relay_token}
            elif not requires_replacement and host_port is None:
                # An open-mode container without its published API port cannot
                # be adopted. Report it instead of placing an unusable empty URL
                # in the warm pool.
                requires_replacement = True
            if requires_replacement:
                host_port = None
            sandbox_url = f"http://{sandbox_host}:{host_port}" if host_port else ""

            infos.append(
                SandboxInfo(
                    sandbox_id=sandbox_id,
                    sandbox_url=sandbox_url,
                    container_name=container_name,
                    created_at=created_at,
                    request_headers=request_headers,
                    requires_replacement=requires_replacement,
                    owner=self._owner_from_labels(data.labels),
                    conversation=self._conversation_from_labels(data.labels),
                    container_id=data.container_id,
                    chat_storage_enabled=storage_mode,
                )
            )

        logger.info(f"Found {len(infos)} running sandbox container(s)")
        return infos

    def _remove_restricted_proxy(self, sandbox_id: str) -> None:
        """Remove the sidecar by its name. Only a fenced teardown may call this."""
        self._remove_proxy_container(self._resource_names(sandbox_id)[0])

    def _discard_attempt_proxy(self, sandbox_id: str, start_token: str) -> bool:
        """Remove the sidecar this start created, and never a peer's under its name.

        Returns whether this start's sidecar is known to be gone. A peer that won
        the name leaves an unanswered create unresolved, so it is not proof.
        """
        proxy_name, _ = self._resource_names(sandbox_id)
        try:
            entry = self._inspect_container_entries([proxy_name], timeout=5).get(proxy_name)
        except RuntimeError:
            logger.warning("Could not inspect network proxy %s; resolving this start attempt's container by token", proxy_name, exc_info=True)
            container_ids = self._attempt_container_ids(sandbox_id, "network-proxy", start_token)
            for container_id in container_ids:
                self._remove_proxy_container(container_id)
            return bool(container_ids)
        if entry is None:
            return True
        container_id = entry.get("Id")
        if ((entry.get("Config") or {}).get("Labels") or {}).get(_START_TOKEN_LABEL) != start_token or not isinstance(container_id, str) or not container_id:
            logger.warning("Network proxy %s was not created by this start attempt; not stopping or removing it", proxy_name)
            return False
        self._remove_proxy_container(container_id)
        return True

    def _remove_proxy_container(self, identifier: str) -> None:
        self._stop_container(identifier)
        # ``--rm`` removes a container after it has run and then stopped, but
        # not one left in Docker's Created state by a failure before start.
        # An explicit remove closes that lifecycle gap and is harmless after a
        # normal stop (Docker reports the already-removed name as not found).
        removed = self._run(
            ["docker", "rm", "-f", identifier],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
        )
        if removed.returncode != 0 and not _is_no_such_container_error(removed.stderr or "", identifier):
            raise RuntimeError(f"Failed to remove sandbox network proxy {identifier}: {(removed.stderr or '').strip()}")

    def _cleanup_restricted_resources(
        self,
        sandbox_id: str,
        *,
        stop_sandbox: bool = True,
        remove_proxy: bool = True,
        strict: bool = False,
        proxy_state: _RestrictedProxyState | None = None,
        start_token: str | None = None,
    ) -> None:
        """Tear down the restricted sidecar set.

        ``strict=True`` makes any stage failure raise so the caller retains the
        quarantine fence. Best-effort rollback logs stop/remove failures;
        network CLI exceptions can still interrupt it. ``proxy_state`` records
        confirmed proxy removal independently of subsequent network failures,
        and ``start_token`` bounds every stop and removal, of the main
        container, the sidecar and both networks, to the attempt that carries
        it. Without one, the main container is left to fenced replacement, and
        the caller's teardown fences are what authorize removing the rest by
        name.
        """
        _, network_name = self._resource_names(sandbox_id)
        egress_network_name = self._egress_network_name(sandbox_id)
        if stop_sandbox:
            container_name = f"{self._container_prefix}-{sandbox_id}"
            # Every stop is gated on the attempt's token; a caller without one
            # cannot prove which generation holds the name, so the helper leaves
            # the container to fenced replacement instead of stopping by name.
            try:
                self._discard_stopped_restricted_sandbox(
                    sandbox_id,
                    container_name,
                    start_token=start_token,
                    stop=start_token is not None,
                )
            except Exception:
                if strict:
                    raise
                logger.warning(
                    "Failed to discard the sandbox container from a failed start for %s during best-effort cleanup",
                    sandbox_id,
                    exc_info=True,
                )
        if remove_proxy and (start_token is None or proxy_state is None or proxy_state.proxy_may_exist):
            try:
                gone = True
                if start_token is None:
                    self._remove_restricted_proxy(sandbox_id)
                else:
                    gone = self._discard_attempt_proxy(sandbox_id, start_token)
                if gone and proxy_state is not None:
                    proxy_state.proxy_may_exist = False
            except Exception:
                if strict:
                    raise
                logger.warning(
                    "Failed to remove network proxy for %s during best-effort cleanup",
                    sandbox_id,
                    exc_info=True,
                )
        for current_network_name in (network_name, egress_network_name):
            if start_token is None or self._attempt_owns_network(current_network_name, start_token):
                self._remove_network(current_network_name, strict=strict)

    def _attempt_owns_network(self, network_name: str, start_token: str) -> bool:
        try:
            network = self._inspect_network(network_name)
        except RuntimeError:
            logger.warning("Could not inspect sandbox network %s; leaving it to fenced replacement", network_name, exc_info=True)
            return False
        return network is not None and network.labels.get(_START_TOKEN_LABEL) == start_token

    def _discard_stopped_restricted_sandbox(
        self,
        sandbox_id: str,
        container_name: str,
        *,
        start_token: str | None = None,
        stop: bool = False,
    ) -> None:
        """Discard the restricted sandbox container a failed start left behind.

        ``docker stop`` does not remove a ``--rm`` container that never ran, and
        its deterministic name then keeps the resource set at ``mismatch``: the
        next start refuses before ``docker run``, and the leftover container also
        blocks network removal. The shared labels alone cannot prove provenance,
        because every launch of this sandbox under one policy carries them, so
        the caller passes the attempt's own ``start_token`` and both the stop
        and the removal require a match. Act only on the inspected generation,
        by its immutable ID and without force: the name may already belong to a
        different generation, which must not be stopped or removed. ``stop``
        additionally stops this attempt's own container when it did start, which
        an uncertain ``docker run`` outcome can leave running.
        """
        try:
            entry = self._inspect_container_entries([container_name], timeout=5).get(container_name)
        except RuntimeError:
            if not stop or start_token is None:
                raise
            # An uncertain start can leave the daemon unable to answer a name
            # lookup while the container still exists. The per-attempt token
            # label proves provenance just as well, so resolve the generation
            # by label and keep acting on IDs only.
            logger.warning(
                "Could not inspect sandbox container %s; resolving this start attempt's container by token",
                container_name,
                exc_info=True,
            )
            self._discard_sandbox_attempt_by_start_token(sandbox_id, container_name, start_token)
            return
        if entry is None:
            return
        labels = (entry.get("Config") or {}).get("Labels") or {}
        if not self._labels_match(labels, self._restricted_labels(sandbox_id, "sandbox")):
            logger.warning(
                "Sandbox container %s is not owned by sandbox %s; not stopping or removing it",
                container_name,
                sandbox_id,
            )
            return
        if start_token is None:
            logger.warning(
                "Sandbox container %s has no recorded start attempt to match; not stopping or removing it",
                container_name,
            )
            return
        if labels.get(_START_TOKEN_LABEL) != start_token:
            logger.warning(
                "Sandbox container %s was not created by this start attempt; not stopping or removing it",
                container_name,
            )
            return
        container_id = entry.get("Id")
        if not isinstance(container_id, str) or not container_id:
            logger.warning(
                "Sandbox container %s from a failed start has no runtime generation; not stopping or removing it",
                container_name,
            )
            return
        if (entry.get("State") or {}).get("Running") is not False:
            if not stop:
                # A running or unrecognized container may be adoptable or live;
                # the name alone does not authorize touching it.
                logger.warning(
                    "Sandbox container %s was not stopped by the rollback; retaining it",
                    container_name,
                )
                return
            # Stop this attempt's own generation, not the reusable name, which a
            # later generation may already hold.
            self._stop_and_remove_restricted_container(container_name, container_id)
        else:
            # Remove the inspected generation, not the reusable name, and
            # without force: a container that started after the inspection
            # refuses removal.
            self._remove_docker_container(container_id)
        logger.info("Removed sandbox container %s from a failed restricted start", container_name)

    def _remove_docker_container(self, identifier: str) -> None:
        # Non-forced removal of the inspected generation refuses a live peer.
        result = self._run(["docker", "rm", identifier], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15)
        if result.returncode and not _is_no_such_container_error(result.stderr or "", identifier):
            raise RuntimeError("Could not confirm removal of the stopped sandbox attempt")

    def _stop_and_remove_restricted_container(self, container_name: str, container_id: str) -> None:
        """Stop this attempt's container by ID, then remove it without force.

        A failed stop must not skip the cleanup chance the pre-token rollback
        had: a non-forced remove still refuses a container that kept running.
        """
        try:
            self._stop_container(container_id, rollback=True)
        except Exception:
            logger.warning(
                "Failed to stop sandbox container %s from a failed start; attempting a non-forced removal",
                container_name,
                exc_info=True,
            )
        self._remove_docker_container(container_id)

    def _discard_sandbox_attempt_by_start_token(self, sandbox_id: str, container_name: str, start_token: str) -> None:
        """Stop and remove a failed start's container when its name cannot be inspected.

        The token label is written when the container is created, so matching it
        proves the container came from this attempt without trusting the name.
        Every matched generation is stopped and removed by its immutable ID.
        """
        container_ids = self._attempt_container_ids(sandbox_id, "sandbox", start_token)
        if not container_ids:
            logger.warning(
                "No container carries the start token of the failed attempt for %s; leaving the name to fenced replacement",
                container_name,
            )
            return
        errors: list[Exception] = []
        for container_id in container_ids:
            try:
                self._stop_and_remove_restricted_container(container_name, container_id)
            except Exception as exc:
                # Keep discarding the remaining token-matched generations; the
                # caller still learns that the teardown was incomplete.
                errors.append(exc)
                logger.warning(
                    "Failed to discard sandbox container %s from a failed start",
                    container_id,
                    exc_info=True,
                )
        if errors:
            raise errors[0]
        logger.info("Removed the sandbox container from a failed restricted start by its attempt token")

    def _attempt_container_ids(self, sandbox_id: str, role: str, start_token: str) -> list[str]:
        """Find what one start created in this role, by its label rather than a name."""
        result = self._run(
            [
                "docker",
                "ps",
                "-aq",
                # ``ps -q`` truncates IDs to 12 characters, but the removal
                # confirmation below compares the full daemon-side ID.
                "--no-trunc",
                "--filter",
                f"label=deerflow.sandbox_id={sandbox_id}",
                "--filter",
                f"label=deerflow.role={role}",
                "--filter",
                f"label={_START_TOKEN_LABEL}={start_token}",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
        )
        if result.returncode != 0:
            raise RuntimeError(f"Failed to resolve the {role} container by start token: {(result.stderr or '').strip() or '<empty>'}")
        return [line.strip() for line in result.stdout.splitlines() if line.strip()]

    def _remove_network(self, identifier: str, *, strict: bool) -> None:
        result = self._run(
            ["docker", "network", "rm", identifier],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
        )
        if result.returncode != 0:
            stderr = (result.stderr or "").strip()
            if strict:
                if not _is_no_such_network_error(stderr, identifier):
                    raise RuntimeError(f"Failed to remove sandbox network {identifier}: {stderr or '<empty>'}")
            elif "not found" not in stderr.lower():
                logger.warning("Failed to remove sandbox network %s: %s", identifier, stderr)

    def _run_proxy_command(self, sandbox_id: str, purpose: str, *args: str, proxy_id: str | None = None) -> subprocess.CompletedProcess[str] | None:
        """Run one command in the sandbox's proxy, or return None when it gives no answer.

        The outcome is then unknown: a timeout can follow a command that the
        proxy already carried out. The log names the *purpose* only. A timeout
        quotes the whole command line, with the request id a client sent.
        """
        proxy = proxy_id if proxy_id is not None else self._resource_names(sandbox_id)[0]
        try:
            return self._run(
                ["docker", "exec", proxy, "python", *args],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
            )
        except (subprocess.TimeoutExpired, OSError, ValueError) as exc:
            # ValueError: a request id with a NUL byte is refused before docker starts.
            detail = type(exc).__name__ if isinstance(exc, subprocess.TimeoutExpired) else f"{type(exc).__name__}: {exc}"
            logger.warning("Sandbox network proxy did not answer (%s) for %s: %s", purpose, sandbox_id, detail)
            return None

    def consume_network_policy_events(self, sandbox_id: str) -> list[dict[str, object]]:
        if self._network_mode != "allowlist" or self._network_config.get("approval", "prompt") != "prompt":
            return []
        result = self._run_proxy_command(sandbox_id, "pending", _NETWORK_PROXY_CONTAINER_SCRIPT, "pending")
        if result is None:
            return []
        if result.returncode != 0:
            logger.warning("Failed to read sandbox network policy events for %s: %s", sandbox_id, result.stderr.strip())
            return []
        try:
            payload = json.loads(result.stdout)
        except json.JSONDecodeError:
            logger.warning("Sandbox network proxy returned invalid policy events for %s", sandbox_id)
            return []
        return [event for event in payload if isinstance(event, dict)] if isinstance(payload, list) else []

    def deny_pending_network_policy_events(self, sandbox_id: str) -> bool:
        """Atomically deny every unsurfaced proxy event for one sandbox."""
        if self._network_mode != "allowlist" or self._network_config.get("approval", "prompt") != "prompt":
            return True
        result = self._run_proxy_command(sandbox_id, "deny-pending", _NETWORK_PROXY_CONTAINER_SCRIPT, "deny-pending")
        if result is None:
            return False
        if result.returncode != 0:
            logger.warning("Failed to deny pending sandbox network policy events for %s: %s", sandbox_id, result.stderr.strip())
            return False
        return True

    def network_policy_request_pending(self, sandbox_id: str, request_id: str) -> bool:
        if self._network_mode != "allowlist":
            return False
        # Read the deployed proxy's existing receipt without changing its
        # policy digest or requiring the running container to be replaced.
        read = """import os, sqlite3, sys
from pathlib import Path
path = Path(os.environ.get("DEERFLOW_POLICY_DB", "/tmp/deerflow-network-policy.sqlite3"))
with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as db:
    row = db.execute("SELECT 1 FROM events WHERE request_id = ? AND surfaced = 1 AND decision IS NULL", (sys.argv[1],)).fetchone()
print("pending" if row else "closed")
"""
        result = self._run_proxy_command(sandbox_id, "read request", "-c", read, request_id)
        if result is None or result.returncode or result.stdout.strip() not in {"pending", "closed"}:
            raise RuntimeError("Could not read the sandbox network request")
        return result.stdout.strip() == "pending"

    def resident_network_decision(self, sandbox_id: str, request_id: str, decision: str, *, action: str) -> str:
        """Operate only on the relay retained for this prepared attachment."""
        from .resident_network import DECISION_COMMAND

        pending_result = {"inspect": "pending", "apply": "applied", "retire": "retired"}
        if decision not in {"allow_temporary", "deny"} or action not in pending_result:
            raise ValueError("Invalid resident network operation")
        bridge = self._native_creation
        if bridge is None or not bridge.ready:
            raise RuntimeError("Resident accounting is unavailable")
        bridge.assert_current()
        record = bridge.residents.for_attachment(sandbox_id)
        if (
            record is None
            or record.phase != "prepared"
            or record.network_mode != "allowlist"
            or self._network_mode != "allowlist"
            or self._network_config.get("approval", "prompt") != "prompt"
            or record.policy_digest != self._network_policy_digest()
        ):
            raise RuntimeError("Cannot verify the resident network policy")
        (proxy_id,) = (member.identity for member in record.resources if member.role == "network-proxy")
        ttl = int(self._network_config.get("temporary_grant_ttl", 300))
        result = self._run_proxy_command(sandbox_id, "resident decision", "-c", DECISION_COMMAND, request_id, decision, str(ttl), action, proxy_id=proxy_id)
        outcome = result.stdout.strip() if result is not None and result.returncode == 0 else None
        if outcome is None or outcome not in {"confirmed", "conflict", "retired", "missing", pending_result[action]}:
            raise RuntimeError("Could not confirm the resident network decision")
        return outcome

    def decide_network_policy_request(self, sandbox_id: str, request_id: str, decision: str) -> bool:
        if self._network_mode != "allowlist" or decision not in {"deny", "allow_temporary", "allow_sandbox"}:
            return False
        ttl = int(self._network_config.get("temporary_grant_ttl", 300))
        result = self._run_proxy_command(sandbox_id, "decide", _NETWORK_PROXY_CONTAINER_SCRIPT, "decide", request_id, decision, "--ttl", str(ttl))
        # No answer is no confirmation, though the proxy may have applied it.
        return result is not None and result.returncode == 0

    def _inspect_container_entries(self, container_names: list[str], *, timeout: float = 15, runtime_identity: bool = True) -> dict[str, dict]:
        """Read inspect JSON, accounting for every queried name or exact absence."""
        if not container_names:
            return {}
        try:
            result = self._run(
                [self._runtime, "inspect", *container_names],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
            )
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError) as exc:
            raise RuntimeError(f"Failed to inspect containers with {self._runtime}") from exc

        missing: set[str] = set()
        if result.returncode != 0:
            stderr = (result.stderr or "").strip()
            # Deliberate all-or-nothing: one unrecognized stderr line fails the
            # whole batch instead of risking a misread error as absence. Callers
            # like list_running treat this as "reconcile nothing this tick" and
            # retry; do not weaken this into per-container best effort.
            for line in stderr.splitlines():
                absent = {name for name in container_names if _is_no_such_container_error(line, name)}
                if not absent:
                    raise RuntimeError(f"Failed to inspect containers with {self._runtime}: {stderr or '<empty>'}")
                missing.update(absent)
            if not missing:
                raise RuntimeError(f"Failed to inspect containers with {self._runtime}: {stderr or '<empty>'}")

        try:
            payload = json.loads(result.stdout or ("[]" if missing else ""))
        except (json.JSONDecodeError, TypeError) as exc:
            raise RuntimeError("Failed to parse container inspection data") from exc
        if not isinstance(payload, list):
            raise RuntimeError("Container inspection data must be a list")

        entries: dict[str, dict] = {}
        requested = set(container_names)
        for entry in payload:
            if not isinstance(entry, dict):
                raise RuntimeError("Invalid container inspection entry")
            if self._runtime == "docker" or not runtime_identity:
                raw_name = entry.get("Name")
            else:
                config = entry.get("configuration")
                raw_name = config.get("id") if isinstance(config, dict) else None
            name = raw_name.lstrip("/") if isinstance(raw_name, str) else ""
            if name not in requested or name in entries or name in missing:
                raise RuntimeError("Container inspection returned an unexpected or duplicate resource")
            entries[name] = entry
        if requested != entries.keys() | missing:
            raise RuntimeError("Container inspection did not account for every requested resource")
        return entries

    def _batch_inspect(self, container_names: list[str], *, strict: bool = False) -> dict[str, _ContainerInspection]:
        """Batch-inspect creation, port, generation and policy metadata.

        Exact missing resources are omitted. Strict callers propagate query and
        parse failures; best-effort enumeration logs them and returns no entries.
        """
        try:
            # Apple configuration.id establishes raw resource presence, but its
            # port/policy schema is not Docker's. Preserve the legacy Name-based
            # batch path rather than misclassifying those entries for teardown.
            entries = self._inspect_container_entries(container_names, runtime_identity=False)
        except RuntimeError as exc:
            if strict:
                raise
            logger.warning("Failed to batch-inspect containers: %s", exc)
            return {}

        out: dict[str, _ContainerInspection] = {}
        for name, entry in entries.items():
            created_at = _parse_docker_timestamp(entry.get("Created", ""))
            host_port = _extract_host_port(entry, 8080)
            config = entry.get("Config") or {}
            network_settings = entry.get("NetworkSettings") or {}
            max_shell_sessions: int | None = None
            configured_shell_sessions = _extract_container_environment(config, "MAX_SHELL_SESSIONS")
            if configured_shell_sessions is not None:
                try:
                    parsed_shell_sessions = int(configured_shell_sessions)
                    if parsed_shell_sessions > 0:
                        max_shell_sessions = parsed_shell_sessions
                    else:
                        max_shell_sessions = 0
                except ValueError:
                    max_shell_sessions = 0
            out[name] = _ContainerInspection(
                created_at=created_at,
                host_port=host_port,
                labels={str(key): str(value) for key, value in (config.get("Labels") or {}).items()},
                image=str(config.get("Image") or ""),
                networks=frozenset(str(value) for value in (network_settings.get("Networks") or {})),
                relay_token=_extract_container_environment(config, RELAY_TOKEN_ENV),
                max_shell_sessions=max_shell_sessions,
                max_bash_sessions=_parse_bash_capacity(config),
                container_id=entry.get("Id") if isinstance(entry.get("Id"), str) and entry.get("Id") else None,
                mounts=_inspect_mounts(entry),
            )
        return out

    def validate_thread_mounts(self, info, *, mounts, protected_roots=()):
        """Inspect a candidate without adopting it or changing any holder's state."""
        from deerflow.spaces.backings import BackingUnavailable

        if self._runtime != "docker" or not info.container_name:
            raise BackingUnavailable("Chat storage requires inspectable Docker bind mounts")
        try:
            observed = self._batch_inspect([info.container_name], strict=True).get(info.container_name)
        except (RuntimeError, OSError, ValueError, TypeError, AttributeError) as exc:
            raise BackingUnavailable("Chat container mount inspection is unavailable") from exc
        if observed is None or observed.container_id is None or re.fullmatch(r"[0-9a-f]{64}", observed.container_id) is None or observed.mounts is None:
            raise BackingUnavailable("Chat container mount identity is unknown")
        if info.container_id is not None and info.container_id != observed.container_id:
            raise BackingUnavailable("Chat container identity changed during reuse")
        if not self._labels_match(observed.labels, self._owner_labels(mounts.user_id, mounts.thread_id)):
            raise BackingUnavailable("Chat container belongs to another owner or conversation")
        slot_labels = {key: value for key, value in observed.labels.items() if key.startswith("hartmesh.storage.space.")}
        if slot_labels != dict(mounts.labels):
            raise ChatMountMismatch("Chat container storage slot attribution changed")
        self._validate_thread_mount_profile(observed.mounts, mounts=mounts, protected_roots=protected_roots)
        return observed.container_id

    def validate_planned_thread_mounts(self, extra_mounts, *, mounts, protected_roots=(), config_mount_exclusion_root=None):
        """Reject extra data exposure before Docker can start any container."""
        if self._runtime != "docker":
            raise BackingUnavailable("Chat storage requires Docker bind mounts")
        exclusion = PurePosixPath(posixpath.normpath(config_mount_exclusion_root)) if config_mount_exclusion_root is not None else None
        planned = list(extra_mounts or ())
        for configured in self._config_mounts:
            destination = PurePosixPath(posixpath.normpath(str(configured.container_path)))
            if exclusion is not None and destination.is_relative_to(exclusion):
                continue
            planned.append((configured.host_path, configured.container_path, configured.read_only))
        observed = tuple(_MountInspection("bind", str(source), str(destination), not readonly, "rprivate") for source, destination, readonly in planned)
        self._validate_thread_mount_profile(observed, mounts=mounts, protected_roots=protected_roots)
        # A configured alias can hide a Space behind an unrelated lexical
        # source. Exact conversation sources were already checked no-follow.
        expected = {destination for _, destination, _ in mounts.binds}
        roots = (*protected_roots, *(path for volume in (mounts.user, mounts.company) if volume is not None for name in ("mount_path", "image_path") if isinstance((path := getattr(volume.spec, name, None)), Path)))
        protected = tuple(Path(root).resolve() for root in roots)
        for source, destination, _ in planned:
            if posixpath.normpath(str(destination)) in expected:
                continue
            actual = Path(source).resolve()
            if any(actual.is_relative_to(root) or root.is_relative_to(actual) for root in protected):
                raise ChatMountMismatch("Chat mount configuration exposes an unadmitted Space path")

    @staticmethod
    def _validate_thread_mount_profile(observed_mounts, *, mounts, protected_roots):
        expected = {destination: (source, not readonly) for source, destination, readonly in mounts.binds}
        remaining = set(expected)
        roots = (*protected_roots, *(path for volume in (mounts.user, mounts.company) if volume is not None for name in ("mount_path", "image_path") if isinstance((path := getattr(volume.spec, name, None)), Path)))
        protected = tuple(PurePosixPath(root) for root in roots)
        destinations = (PurePosixPath("/mnt/user-data"), PurePosixPath("/mnt/acp-workspace"))
        for mount in observed_mounts:
            source = PurePosixPath(posixpath.normpath(mount.source))
            destination = PurePosixPath(posixpath.normpath(mount.destination))
            if not destination.is_absolute() or "\x00" in mount.source or "\x00" in mount.destination:
                raise BackingUnavailable("Chat container has invalid mount facts")
            target = str(destination)
            if target in expected:
                if target not in remaining or mount.type != "bind" or (str(source), mount.writable) != expected[target] or mount.propagation != "rprivate":
                    raise ChatMountMismatch("Chat container does not have its exact admitted bind")
                remaining.remove(target)
                continue
            if any(destination.is_relative_to(root) or root.is_relative_to(destination) for root in destinations):
                raise ChatMountMismatch("Chat container has an unexpected data overlay")
            if any(source.is_relative_to(root) or root.is_relative_to(source) for root in protected):
                raise ChatMountMismatch("Chat container exposes an unadmitted Space path")
        if remaining:
            raise ChatMountMismatch("Chat container is missing an admitted data bind")

    # ── Container operations ─────────────────────────────────────────────

    def _start_container(
        self,
        container_name: str,
        port: int,
        extra_mounts: list[tuple[str, str, bool]] | None = None,
        *,
        config_mount_exclusion_root: str | None = None,
        network_override: str | None = None,
        publish_port: bool = True,
        extra_environment: dict[str, str] | None = None,
        labels: dict[str, str] | None = None,
        extra_hosts: dict[str, str] | None = None,
        start: bool = True,
        release_port_on_spawn_failure: Callable[[], None] | None = None,
    ) -> str:
        """Start a new container.

        Args:
            container_name: Name for the container.
            port: Host port to map to container port 8080.
            extra_mounts: Additional volume mounts.
            config_mount_exclusion_root: Config-level mounts at or below this
                container root are omitted for this container only.
            release_port_on_spawn_failure: Return the reservation when the CLI
                is missing or cannot execute. Only open-mode creation opts in;
                a restricted sandbox's proxy may already own the port.

        Returns:
            The container ID.

        Raises:
            RuntimeError: If container fails to start.
            subprocess.TimeoutExpired: If the runtime CLI does not start the
                container within the start timeout. The port reservation is
                left in place, and the propagated exception carries only the
                runtime and subcommand because callers persist and publish it.
        """
        if type(start) is not bool or (not start and self._runtime != "docker"):
            raise ValueError("Stopped environment preparation requires Docker")
        cmd = [self._runtime, "run" if start else "create"]

        # Docker-only security hardening. The sandbox container executes
        # untrusted, model-authored code, so it must not run with the
        # daemon's permissive defaults: all Linux capabilities are dropped
        # except a small compatibility set needed across supported AIO image
        # startup/runtime paths, privilege escalation (setuid/sudo) is blocked,
        # and CPU/memory/PID footprints are bounded so one runaway sandbox
        # cannot exhaust the host or fork-bomb it. Each knob has an env
        # escape hatch documented in backend/docs/CONFIGURATION.md. Apple
        # Container's CLI does not support these flags, so they are
        # Docker-only.
        if self._runtime == "docker":
            # Supported shipped/recommended AIO images start as root, create
            # the gem account at runtime, chown -R /opt/jupyter, and drop to
            # that user via su. CHOWN/SETUID/SETGID cover that ownership
            # handoff. FOWNER is specifically required by the newer 1.11.x
            # startup path (regression-tested against 1.11.0), which chmods
            # /run/user/1000 after capabilities are dropped. Images that do
            # not perform that chmod do not need FOWNER; DeerFlow deliberately
            # keeps this compatibility allowlist version-agnostic instead of
            # guessing from mutable tags/digests or arbitrary custom images.
            # The root nginx master also writes gem-owned logs under
            # /var/log/nginx, which requires DAC_OVERRIDE — without it nginx
            # dies with "open() .../access.log failed (13: Permission denied)"
            # on every start (a runtime need, not just startup). Dropping ALL
            # of these can make root-initialized images fail before readiness.
            # no-new-privileges stays: it only blocks *gaining* privileges
            # through exec, it does not revoke the capabilities added here,
            # and su from the already-root entrypoint does not need to gain
            # anything. Everything else (NET_RAW, SYS_PTRACE, ...) stays
            # dropped, which is the bulk of the attack-surface reduction.
            # A pre-initialized non-root image that needs none of these
            # compatibility capabilities should opt out with
            # DEER_FLOW_SANDBOX_IMAGE_STARTUP_CAPS=0 (see CONFIGURATION.md).
            # That switch drops the whole set; it is intentionally not used
            # to infer or trim individual capabilities for older/custom root-
            # initialized images that may still need the remaining entries.
            if _env_flag_disabled("DEER_FLOW_SANDBOX_IMAGE_STARTUP_CAPS"):
                cmd.extend(["--cap-drop=ALL", "--security-opt", "no-new-privileges"])
            else:
                cmd.extend(
                    [
                        "--cap-drop=ALL",
                        "--cap-add=CHOWN",
                        "--cap-add=FOWNER",
                        "--cap-add=SETUID",
                        "--cap-add=SETGID",
                        "--cap-add=DAC_OVERRIDE",
                        "--security-opt",
                        "no-new-privileges",
                    ]
                )

            # The shipped AIO image runs a Chromium-based browser that does
            # not start under Docker's default seccomp profile — its upstream
            # quick-start always passes seccomp=unconfined and the upstream
            # FAQ documents the browser failing under the default profile
            # (Chromium needs namespace-related syscalls). Keep that option
            # as the default so the shipped image keeps working. Two ways to
            # tighten it for a known image:
            #   DEER_FLOW_SANDBOX_SECCOMP_PROFILE=/path/to/profile.json
            #       → use a restricted, Chromium-compatible profile instead
            #         (Docker's default profile plus the needed syscalls);
            #   DEER_FLOW_SANDBOX_SECCOMP_UNCONFINED=0
            #       → fall back to Docker's default profile, only for images
            #         verified to start and pass their browser checks with it.
            seccomp_profile = os.environ.get("DEER_FLOW_SANDBOX_SECCOMP_PROFILE", "").strip()
            if seccomp_profile:
                cmd.extend(["--security-opt", f"seccomp={seccomp_profile}"])
            elif not _env_flag_disabled("DEER_FLOW_SANDBOX_SECCOMP_UNCONFINED"):
                cmd.extend(["--security-opt", "seccomp=unconfined"])
            else:
                # The documented opt-out must actually enable Docker's
                # built-in filtering: merely omitting the option would
                # inherit the daemon's configured default, which can itself
                # be unconfined or a custom profile.
                # https://docs.docker.com/reference/cli/docker/container/run/#optional-security-options---security-opt
                cmd.extend(["--security-opt", "seccomp=builtin"])

            cmd.extend(_docker_memory_limit_args("DEER_FLOW_SANDBOX_MEMORY", _DEFAULT_SANDBOX_MEMORY))
            if cpus := _docker_resource_limit("DEER_FLOW_SANDBOX_CPUS", _DEFAULT_SANDBOX_CPUS):
                cmd.extend(["--cpus", cpus])
            if pids_limit := _docker_resource_limit("DEER_FLOW_SANDBOX_PIDS_LIMIT", _DEFAULT_SANDBOX_PIDS_LIMIT):
                cmd.extend(["--pids-limit", pids_limit])

            # No --user is forced by default: the default AIO sandbox image
            # is upstream-built and its runtime user is not pinned here, and
            # a wrong user would break the sandbox server's home-directory
            # assumptions. Deployments that know their image's user (and the
            # UID/GID ownership of its mounts) can pass it through.
            if container_user := os.environ.get("DEER_FLOW_SANDBOX_CONTAINER_USER", "").strip():
                cmd.extend(["--user", container_user])

            # Optional OCI runtime (e.g. gVisor's runsc) for the sandbox only;
            # the network-policy sidecar deliberately keeps the daemon default.
            if oci_runtime := _docker_oci_runtime():
                cmd.extend(["--runtime", oci_runtime])

            # Default: the daemon's default network (unchanged behavior).
            # Point this at a dedicated, egress-controlled Docker network so
            # sandbox traffic can be filtered by that network's policy —
            # otherwise sandbox code can reach internal networks and cloud
            # metadata endpoints directly, bypassing the gateway's SSRF
            # protections.
            network = network_override
            if network is None:
                network = os.environ.get("DEER_FLOW_SANDBOX_NETWORK", "").strip()
            if network:
                # Validate the *effective* target: Docker accepts the extended
                # "name=<network>" long syntax in addition to plain names and
                # network IDs, and "name=host" / "name=none" attach exactly
                # like the bare words while dodging a raw-string check.
                target = _effective_docker_network_target(network)
                if target == "host" or target.startswith("container:"):
                    # Docker discards -p/--publish in host mode and
                    # container:<name> shares another container's network
                    # namespace, so either one voids the hardened bind below
                    # and re-exposes the unauthenticated sandbox exec API on
                    # the host's interfaces. Refuse instead of silently
                    # losing the bind.
                    # https://docs.docker.com/engine/network/drivers/host/
                    raise RuntimeError(
                        f"DEER_FLOW_SANDBOX_NETWORK={network!r} resolves to the {target.split(':', 1)[0]!r} network, "
                        "which would void the sandbox port bind (Docker drops -p/--publish in host mode and shares "
                        "the network namespace for container:<name>). Use a dedicated egress-controlled bridge "
                        "network instead."
                    )
                if target == "none":
                    # The none driver gives the container only a loopback
                    # interface, so the published sandbox HTTP API cannot
                    # receive traffic: readiness would time out (60s), the
                    # container would be destroyed, and every acquisition
                    # would fail. Refuse at start-up with a clear message
                    # instead of failing opaquely on first use.
                    # https://docs.docker.com/engine/network/drivers/none/
                    raise RuntimeError(
                        f"DEER_FLOW_SANDBOX_NETWORK={network!r} resolves to the 'none' network, which leaves the "
                        "container loopback-only, so the published sandbox API port cannot receive traffic (readiness "
                        "would time out and every acquisition would fail). Use a dedicated egress-controlled bridge "
                        "network instead."
                    )
                # Pass the raw value through: custom names, network IDs, and
                # the legit name=<custom-net> long form all keep working.
                cmd.extend(["--network", network])

        cmd.append("--rm")
        if start:
            cmd.append("-d")
        if publish_port:
            if self._runtime == "docker":
                port_mapping = f"{_resolve_docker_bind_host()}:{port}:8080"
            else:
                port_mapping = f"{port}:8080"
            cmd.extend(["-p", port_mapping])
        cmd.extend(["--name", container_name])

        if labels and self._runtime == "docker":
            for key, value in labels.items():
                cmd.extend(["--label", f"{key}={value}"])
        if extra_hosts and self._runtime == "docker":
            for host, address in extra_hosts.items():
                cmd.extend(["--add-host", f"{host}:{address}"])

        # Environment variables
        for key, value in {**self._environment, **(extra_environment or {})}.items():
            cmd.extend(["-e", f"{key}={value}"])

        # Config-level volume mounts. A policy-scoped skills view owns its
        # complete container subtree; keeping a more-specific config mount
        # would let Docker overlay an excluded skill inside that view.
        exclusion_root = None
        if config_mount_exclusion_root is not None:
            exclusion_root = posixpath.normpath(config_mount_exclusion_root.rstrip("/") or "/")

        for mount in self._config_mounts:
            mount_path = posixpath.normpath(str(mount.container_path).rstrip("/") or "/")
            if exclusion_root is not None and (mount_path == exclusion_root or mount_path.startswith(exclusion_root.rstrip("/") + "/")):
                logger.info(
                    "Skipping config mount inside policy-scoped skills root: %s",
                    mount.container_path,
                )
                continue
            cmd.extend(
                _format_container_mount(
                    self._runtime,
                    mount.host_path,
                    mount.container_path,
                    mount.read_only,
                )
            )

        # Extra mounts (thread-specific, skills, etc.)
        if extra_mounts:
            for host_path, container_path, read_only in extra_mounts:
                cmd.extend(
                    _format_container_mount(
                        self._runtime,
                        host_path,
                        container_path,
                        read_only,
                    )
                )

        cmd.append(self._image)

        log_cmd = _format_container_command_for_log(_redact_container_command_for_log(cmd))
        logger.info(f"Starting container using {self._runtime}: {log_cmd}")

        try:
            if labels and labels.get("deerflow.role") == "resident":
                from .resident_preparation import consume_resident_command

                consume_resident_command(self, container_name, extra_mounts, labels, start=start, publish=publish_port)
            native_bridge = self._managed_native_bridge(labels)
            if native_bridge is not None:
                return native_bridge.submit(name=container_name, labels=labels, command=cmd, runner=self._run, handoff=NATIVE_CREATE_HANDOFF.get())
            result = self._run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=True, timeout=30 if not start else self._START_TIMEOUT_SECONDS)
        except (FileNotFoundError, PermissionError):
            if release_port_on_spawn_failure is not None:
                release_port_on_spawn_failure()
            raise
        except subprocess.CalledProcessError as e:
            logger.error(f"Failed to start container using {self._runtime}: {e.stderr}")
            raise RuntimeError(f"Failed to start sandbox container: {e.stderr}")
        except subprocess.TimeoutExpired as exc:
            # The CLI may have created the container before it wedged, so keep
            # the port reservation and re-raise. This exception becomes the run
            # error message that is persisted and published to clients, so
            # replace its argv with the runtime and subcommand: the full command
            # contains bind-mount host paths, and only the server log keeps it
            # (with environment values redacted). Clear the captured output too
            # so serializing the exception object cannot expose it either.
            logger.error(
                "Timed out after %ss starting container using %s: %s",
                exc.timeout,
                self._runtime,
                log_cmd,
            )
            exc.cmd = [self._runtime, "run"]
            exc.args = (exc.cmd, exc.timeout)
            exc.output = None
            exc.stderr = None
            raise

        container_id = result.stdout.strip()
        logger.info(f"Started container {container_name} (ID: {container_id}) using {self._runtime}")
        return container_id

    def _stop_container(self, *container_ids: str, rollback: bool = False) -> None:
        """Stop a container (--rm ensures automatic removal), or several at the same time.

        Docker stops the members of one command in parallel. A refusal of one does not
        spare the others and is reported once for the command, like that of a single one.

        The timeout bounds the worst case independently of the ownership layer.
        The teardown lease keeps a peer from re-acquiring the container while
        this runs, but that exclusion is a lease and can lapse (a store outage
        longer than the TTL); an unbounded ``docker stop`` against a wedged
        daemon could then outlive it and land on a peer's live container — #4206.
        Bounding the stop caps how long that exposure can last even when the
        store is perfectly healthy.

        The grace period is sent only to Docker, which is what the tenant
        profile and CI run and where ``_STOP_GRACE_SECONDS`` was measured.
        Apple Container's spelling of the flag is not verified in this
        repository, so that runtime keeps its own default rather than gaining
        an argument nobody here has run.
        """
        # The grace period is sent only to Docker, where it was measured.
        grace = ["-t", str(self._STOP_GRACE_SECONDS)] if self._runtime == "docker" else []
        container_id = " ".join(container_ids)
        try:
            self._run(
                [self._runtime, "stop", *grace, *container_ids],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=True,
                timeout=self._STOP_TIMEOUT_SECONDS,
            )
            logger.info(f"Stopped container {container_id} using {self._runtime}")
        except subprocess.TimeoutExpired:
            # Deliberately not swallowed like a CalledProcessError: the container
            # may still be running, so the caller must not report a clean stop.
            logger.error(f"Timed out after {self._STOP_TIMEOUT_SECONDS}s stopping container {container_id} using {self._runtime}")
            raise
        except subprocess.CalledProcessError as e:
            # Every caller inspects the set afterwards and reports from what is
            # actually left (DestroyOutcome), so a refused stop is not raised here.
            if rollback:
                raise
            logger.warning(f"Failed to stop container {container_id}: {e.stderr}")

    def _is_container_running(self, container_name: str) -> bool:
        """Check if a named container is currently running.

        This enables cross-process container discovery — any process can detect
        containers started by another process via the deterministic container name.

        Raises:
            RuntimeError: If the container runtime cannot answer the inspect
                query. A failed check is intentionally distinct from a
                definitive "container does not exist" result so callers do not
                destroy healthy containers during transient Docker/Container
                daemon failures.
        """
        try:
            result = self._run(
                [self._runtime, "inspect", "-f", "{{.State.Running}}", container_name],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=5,
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(f"Timed out checking container {container_name}") from exc

        if result.returncode == 0:
            return result.stdout.strip().lower() == "true"
        if _is_no_such_container_error(result.stderr, container_name):
            return False
        raise RuntimeError(f"Failed to inspect container {container_name}: {result.stderr.strip()}")

    def _get_container_port(self, container_name: str) -> int | None:
        """Get the host port of a running container.

        Args:
            container_name: The container name to inspect.

        Returns:
            The host port mapped to container port 8080, or None if not found.
        """
        try:
            result = self._run(
                [self._runtime, "port", container_name, "8080"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=5,
            )
            if result.returncode == 0 and result.stdout.strip():
                # Output format: "0.0.0.0:PORT" or ":::PORT"
                port_str = result.stdout.strip().split(":")[-1]
                return int(port_str)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, ValueError):
            pass
        return None
