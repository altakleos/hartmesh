import base64
import contextlib
import errno
import json
import logging
import math
import posixpath
import shlex
import threading
import time
import uuid
from contextlib import nullcontext
from dataclasses import dataclass, field

import httpx
from agent_sandbox import Sandbox as AioSandboxClient
from agent_sandbox.core.api_error import ApiError
from pydantic import ValidationError

from deerflow.config.paths import VIRTUAL_PATH_PREFIX
from deerflow.sandbox.command_scope import COMMAND_OWNER_ENV, CommandScopeCancelled, command_lock, current_command_scope
from deerflow.sandbox.download import DEFAULT_DOWNLOAD_LIMIT as _MAX_DOWNLOAD_SIZE
from deerflow.sandbox.download import download_limit, read_download_stream
from deerflow.sandbox.read_file_contract import SandboxReadFailure, slice_file_lines
from deerflow.sandbox.remote_absence import CONFIRM_ABSENT_SCRIPT
from deerflow.sandbox.remote_list_dir import (
    parse_remote_find_output,
    parse_remote_list_dir_output,
    remote_list_dir_command,
)
from deerflow.sandbox.sandbox import (
    ABORT_TOKEN_ENV,
    Sandbox,
    _validate_extra_env,
    current_sandbox_command_call,
)
from deerflow.sandbox.search import (
    GrepMatch,
    is_user_data_path,
    normalize_sandbox_path,
    path_matches,
    should_ignore_path_under_root,
    truncate_line,
)

from .backend import sandbox_http_trust_env
from .command_cleanup import cleanup_command

logger = logging.getLogger(__name__)

_ERROR_OBSERVATION_SIGNATURE = "'ErrorObservation' object has no attribute 'exit_code'"
_CHECK_COMMAND_EFFECTS = "Check the command's files and other effects before sending another command."


class _UnreadableCommandReceipt(httpx.ReadError):
    """A submitted command may already have taken effect."""


class _ClosedShellPoll(_UnreadableCommandReceipt):
    """An accepted shell poll found its captured session terminated or gone."""


class _CommandNotSubmitted(httpx.ConnectError):
    """The initial connection failed before dispatch."""


class _StoppedByAbort(str):
    """Output ``_exec_shell`` returns when this sandbox's own abort ended the command."""


#: The command did not fail: HartMesh's per-call abort ended it on purpose.
_STOPPED_BY_ABORT = _StoppedByAbort("Error: command cancelled")

# How many aborted calls a sandbox remembers. The memory only has to outlive
# the command each abort was aimed at; nothing here can see a tool call end, so
# it is bounded rather than cleared.
_ABORTED_CALL_MEMORY = 512

# How many shell sessions' abort tokens a sandbox remembers.
_SESSION_TOKEN_MEMORY = 256

# How much older than its command a process may look and still be taken for
# that command's own. The command's age is measured on this side and each
# process's age in the container, in whole seconds, so the allowance covers the
# rounding on both and the time the sweep request takes to arrive.
_ABORT_SWEEP_AGE_ALLOWANCE_SECONDS = 3

# The abort's kill sweep, run in the container on a fresh shell session while
# the command it is ending still holds the client's serialization lock. It
# finds the command's processes by the token in their environment, because a
# child that detached itself (``setsid``, ``nohup``) has left the shell's
# process group but not the environment it inherited. Written for POSIX ``sh``
# with busybox-compatible ``grep`` flags so it does not depend on the image
# carrying bash or GNU coreutils. It returns a status without using ``exit``:
# the sweep is one command in a persistent session, and closing that session's
# shell would leave the request waiting for an answer that never comes.
_ABORT_SCAN_START = "for d in /proc/[0-9]*; do p=${d#/proc/}; "
_ABORT_MATCH_TOKEN = "if tr '\\0' '\\n' 2>/dev/null < \"$d/environ\" | grep -qxF "
_ABORT_MATCH_ARGUMENTS = "if tr '\\0' '\\n' 2>/dev/null < \"$d/cmdline\" | grep -qxF "
_ABORT_MATCH_EITHER = "if cat \"$d/environ\" \"$d/cmdline\" 2>/dev/null | tr '\\0' '\\n' | grep -qxF "
_ABORT_READ_GENERATION = 'df_generation=; if read -r df_stat 2>/dev/null < "$d/stat"; then df_stat=${df_stat##*) }; set -- $df_stat; df_generation=${20:-}; fi; '
_ABORT_SWEEP_START = _ABORT_SCAN_START + _ABORT_READ_GENERATION
_ABORT_SWEEP_HEAD = _ABORT_SWEEP_START + _ABORT_MATCH_TOKEN
# A sweep stops each process as it finds it and ends them all only after the
# last one: a shell that sees its child end goes on with its next statement, and
# the order of the process table does not say which of two is the parent.
# Record the exact generations this sweep signals. A failed signal can race a
# natural exit; a successful signal can also leave the same process running.
# Recheck them together until each has vanished, been reused or become a zombie:
# a process with much memory takes a while to end. One still live or unreadable
# after about two seconds keeps the control unconfirmed.
_ABORT_SIGNAL_HELPERS = (
    "df_pending=; df_failed=0; "
    "df_signal() { df_pid=$1; df_expected=${2:-}; "
    'if ! read -r df_stat 2>/dev/null < "/proc/$df_pid/stat"; then [ ! -d "/proc/$df_pid" ] || df_failed=1; return; fi; '
    "df_stat=${df_stat##*) }; set -- $df_stat; df_ticks=${20:-}; "
    'case "$df_ticks" in ""|*[!0-9]*) df_failed=1; return;; esac; '
    'case "$df_expected" in ""|*[!0-9]*) df_failed=1; return;; esac; '
    '[ "$df_expected" = "$df_ticks" ] || return; '
    "case $1 in Z|X) return;; esac; "
    'kill -STOP "$df_pid" 2>/dev/null; df_pending="$df_pending $df_pid:$df_ticks"; }; '
    'df_verify() { for df_identity in $df_pending; do kill -9 "${df_identity%:*}" 2>/dev/null; done; '
    "df_tries=0; while :; do df_left=; "
    "for df_identity in $df_pending; do df_pid=${df_identity%:*}; "
    'if read -r df_stat 2>/dev/null < "/proc/$df_pid/stat"; then '
    "df_stat=${df_stat##*) }; set -- $df_stat; "
    'case "${20:-}" in ""|*[!0-9]*) df_left=1; continue;; esac; '
    'if [ "${20:-}" = "${df_identity#*:}" ]; then case $1 in Z|X) ;; *) df_left=1;; esac; fi; '
    'elif [ -d "/proc/$df_pid" ]; then df_left=1; fi; done; '
    '[ -n "$df_left" ] && [ "$df_tries" -lt 40 ] || break; '
    "df_tries=$((df_tries + 1)); sleep 0.05; done; "
    '[ -z "$df_left" ] && [ "$df_failed" = 0 ]; }; '
)
_ABORT_SWEEP_KILL = 'df_signal "$p" "$df_generation"'
# Under job control a shell goes on when its child merely stops, so shells are
# noted with their parent ($2 of the stat line just read) and stopped from the
# parent down.
_ABORT_NOTE_SHELL = 'df_shells="$df_shells $p:$df_generation:${2:-0}"'
_ABORT_STOP_SHELLS = (
    'while [ -n "$df_shells" ]; do '
    # The numbers of all shells still to stop.
    'df_ids=" "; for s in $df_shells; do df_ids="$df_ids${s%%:*} "; done; '
    "df_left=; "
    "for s in $df_shells; do "
    # ``s`` is pid:start:parent. A shell whose parent is still to stop waits.
    'case "$df_ids" in *" ${s##*:} "*) df_left="$df_left $s";; '
    '*) p=${s%%:*}; s=${s#*:}; df_signal "$p" "${s%:*}";; '
    "esac; done; "
    # Nothing could be stopped: leave the rest to the sweep that follows.
    '[ "$df_left" != "$df_shells" ] || break; '
    "df_shells=$df_left; done; "
)
# A persistent shell's token marks everything that shell ever started, so the
# sweep also asks how old each process is and spares the ones that were already
# running before the command began (a server an earlier command left in the
# background). Field 22 of ``/proc/<pid>/stat`` is the start time in clock
# ticks; the text up to the last ``)`` is cut first because a process name may
# itself contain spaces. "Now" is the start time of a process the sweep has
# just started, read the same way, so both ends of the subtraction come from
# one clock -- ``/proc/uptime`` does not, where a container runtime rewrites
# it. A process whose age cannot be read is killed: the caller asked for the
# command to stop.
_ABORT_SWEEP_NOW = "t=$(getconf CLK_TCK 2>/dev/null); n=$(cat /proc/self/stat 2>/dev/null); n=${n##*) }; set -- $n; n=${20:-}; "
_ABORT_SWEEP_AGE_TEST = 's=$(cat "$d/stat" 2>/dev/null); s=${s##*) }; set -- $s; if [ -z "${20:-}" ] || [ -z "$n" ] || [ $(( (n - ${20}) / ${t:-100} )) -le %d ]; then '


def _abort_sweep_command(token: str, *, started_within_seconds: int | None = None, protected_processes: frozenset[tuple[int, int]] | None = None) -> str:
    """The shell text that kills every process carrying ``token``.

    ``started_within_seconds`` limits the kill to processes no older than
    that; ``None`` kills every carrier, which is right when the token belongs
    to one command alone.
    """
    marker = shlex.quote(f"{ABORT_TOKEN_ENV}={token}")
    if protected_processes is not None:
        guard = ""
        test = ""
        if protected_processes:
            identities = "|".join(f"{pid}:{ticks}" for pid, ticks in sorted(protected_processes))
            guard = (
                'df_keep() { q=$1; depth=0; while [ "$q" -gt 1 ] && [ "$depth" -lt 256 ]; do '
                'read -r s < "/proc/$q/stat" 2>/dev/null || return 1; s=${s##*) }; set -- $s; '
                f'case "$q:${{20:-}}" in {identities}) return 0;; esac; '
                "q=${2:-0}; depth=$((depth + 1)); done; return 1; }; "
            )
            test = 'if df_keep "$p"; then continue; fi; '
        return f"{_ABORT_SIGNAL_HELPERS}{guard}{_ABORT_SWEEP_HEAD}{marker}; then {test}{_ABORT_SWEEP_KILL}; fi; done; df_verify"
    if started_within_seconds is None:
        return f"{_ABORT_SIGNAL_HELPERS}{_ABORT_SWEEP_HEAD}{marker}; then {_ABORT_SWEEP_KILL}; fi; done; df_verify"
    return f"{_ABORT_SIGNAL_HELPERS}{_ABORT_SWEEP_NOW}{_ABORT_SWEEP_HEAD}{marker}; then {_ABORT_SWEEP_AGE_TEST % started_within_seconds}{_ABORT_SWEEP_KILL}; fi; fi; done; df_verify"


def _shell_identity_path(token: str) -> str:
    return f"/tmp/.deerflow-shell-{token}.pid"


def _shell_marking_prefix(token: str) -> str:
    """Record the parent shell before running the first user command.

    The subshell keeps positional parameters and umask out of the persistent
    shell's state. PID plus Linux start ticks prevent killing a reused PID.
    """
    path = shlex.quote(_shell_identity_path(token))
    return f'export {ABORT_TOKEN_ENV}={shlex.quote(token)}; (umask 077; read -r s < /proc/$$/stat; s=${{s##*) }}; set -- $s; printf "%s %s\\n" "$$" "${{20}}" > {path}); '


def _abort_shell_command(token: str) -> str:
    """Kill the shell before any child, so it cannot run trailing statements."""
    path = shlex.quote(_shell_identity_path(token))
    return (
        _ABORT_SIGNAL_HELPERS + f"if read -r p expected 2>/dev/null < {path}; then "
        'case "$p:$expected" in *[!0-9:]*|:*|*:) df_failed=1;; *) df_signal "$p" "$expected";; esac; '
        f"elif [ -e {path} ]; then df_failed=1; fi; df_verify && rm -f {path}"
    )


def _bash_stopped_path(token: str) -> str:
    return f"/tmp/.deerflow-stopped-{token}"


def _bash_command_prefix(token: str) -> str:
    """The line in front of a command sent through ``bash.exec``.

    It closes the default input, and ends a command whose Stop came first: the
    request can arrive after the abort's sweep, and the image creates a closed
    session again, so only the command itself can refuse. One line, so that an
    error message keeps its line number.
    """
    return f"exec < /dev/null; if [ -e {_bash_stopped_path(token)} ]; then exit 130; fi"


def _abort_bash_command(token: str) -> str:
    """Stop one ``bash.exec`` command, whether or not it has started.

    The stop file is written before the first scan: a command that looked for
    it earlier is already in ``/proc``, and a later one finds it. The image
    exports the token inside the shell that runs the command, so that shell
    and its subshells do not have it in their own environment; they are found
    by the prefix line in their arguments. They are stopped first, because a
    shell whose child ends continues with its next statement.

    One ``grep`` over all arguments names the candidates of that first scan,
    since a few processes per entry are what a scan costs. It matches a part of
    a line too, itself included, so each candidate is still compared exactly.
    """
    line = f"-e {shlex.quote(_bash_command_prefix(token))}"
    marker = f"-e {shlex.quote(f'{ABORT_TOKEN_ENV}={token}')}"
    return (
        f"{_ABORT_SIGNAL_HELPERS}df_shells=; touch {_bash_stopped_path(token)} 2>/dev/null || df_failed=1; "
        f"for d in $(grep -lF {line} /proc/[0-9]*/cmdline 2>/dev/null); do d=${{d%/cmdline}}; p=${{d#/proc/}}; "
        f"{_ABORT_READ_GENERATION}{_ABORT_MATCH_ARGUMENTS}{line}; then {_ABORT_NOTE_SHELL}; fi; done; {_ABORT_STOP_SHELLS}"
        f"{_ABORT_SWEEP_START}{_ABORT_MATCH_EITHER}{marker} {line}; then {_ABORT_SWEEP_KILL}; fi; done; df_verify"
    )


# Env-bearing commands require the bash.exec API (POST /v1/bash/exec), which the
# all-in-one-sandbox image only ships since 1.9.x. Older images (including any
# ``latest`` tag frozen on the 1.0.0.x line) answer 404 for the whole /v1/bash/*
# namespace. That raw 404 is useless to the model (it just retries), so the
# sandbox fails fast with this operator-facing message instead (#3921).
_BASH_EXEC_UNSUPPORTED_ERROR = (
    "Error: this sandbox image does not support per-command environment injection "
    "(POST /v1/bash/exec returned 404), which is required to run skills that declare "
    "required-secrets. This is a deployment issue that retrying cannot fix: upgrade the "
    "sandbox image to all-in-one-sandbox >= 1.9.3 (set `sandbox.image` in config.yaml, "
    "e.g. pin the tag `1.11.0`) and recreate the sandbox container, then try again."
)


def _pattern_name_glob(pattern: str) -> str:
    """Return the basename of a glob pattern for a server-side ``find -name``.

    ``find -name`` tests only the basename, so it is always a superset of the
    anchored :func:`path_matches` semantics — it never drops a path the local
    walk would keep. Brace alternation (``*.{log,txt}``) is NOT expanded by
    ``find`` nor by ``path_matches``, so both agree. The client re-applies
    ``path_matches`` on every returned entry, so this coarse filter only decides
    what transfers, never what matches.
    """
    return pattern.rstrip("/").rsplit("/", 1)[-1] or pattern


@dataclass
class _InflightCommand:
    """One command executing in the container right now."""

    #: The tool call it belongs to, or None outside one.
    call_id: str | None
    #: The explicit shell session, or None for the env-bearing bash.exec path.
    session_id: str | None
    #: Carried in the environment of every process the command starts.
    token: str
    #: When the command was sent (monotonic clock), for a token its whole shell
    #: session shares; None when the token is this command's alone.
    started: float | None
    protected_processes: frozenset[tuple[int, int]] | None = None
    aborted: bool = False
    abort_confirmed: bool = False
    abort_complete: threading.Event = field(default_factory=threading.Event)
    abort_wait_timeout: float = 0


@dataclass
class _ScopedShellSession:
    """An execution's command lock and optional persistent shell session."""

    lock: threading.Lock = field(default_factory=threading.Lock)
    session_id: str | None = None
    releasing: bool = False


@dataclass
class _SessionCreationState:
    """Process-local ownership state for one server-side session plane."""

    pending: set[str] = field(default_factory=set)
    ambiguous: set[str] = field(default_factory=set)


class AioSandbox(Sandbox):
    """Sandbox implementation using the agent-infra/sandbox Docker container.

    This sandbox connects to a running AIO sandbox container via HTTP API.
    Lead/direct calls retain the legacy serialized shell. Delegated executions
    receive separate server-side sessions, with commands serialized only inside
    the same execution scope, so parallel subagents cannot corrupt one another's
    shell state (see #1433 and #5128).
    """

    #: The legacy exec path reuses one persistent shell session across calls,
    #: so shell state (exports, cwd, functions) carries from one command into
    #: the next — recorded bash evidence cannot prove a clean environment.
    persistent_shell_sessions = True
    marks_read_failures = True
    artifact_root = "/mnt/user-data"

    #: HartMesh keeps per-tool-call abort (decision e of the upstream sync
    #: plan): ``abort_running_commands`` stops one call's commands by abort
    #: token. Upstream's run-scoped cancellation (#7772) would also kill jobs
    #: the run backgrounded earlier, so its worker hooks stay no-ops here.
    supports_command_cancellation = False

    def __init__(
        self,
        id: str,
        base_url: str,
        home_dir: str | None = None,
        request_headers: dict[str, str] | None = None,
        default_command_timeout: float | None = None,
        control_transport: httpx.BaseTransport | None = None,
        download_roots: tuple[str, ...] | None = None,
        lark_cli_broker: bool | None = None,
        max_bash_sessions: int = 50,
    ):
        """Initialize the AIO sandbox.

        Args:
            id: Unique identifier for this sandbox instance.
            base_url: URL of the sandbox API (e.g., http://localhost:8080).
            home_dir: Home directory inside the sandbox. If None, will be fetched from the sandbox.
            request_headers: Trusted control-plane headers required by a local
                relay. These are never injected into sandbox commands.
            default_command_timeout: Provider-configured command deadline used
                when a command does not provide an explicit timeout.
            lark_cli_broker: Pod-attested Lark broker mode. ``True``/``False``
                are attested states; the ``None`` default keeps an unattested
                sandbox fail-closed, so a construction site that forgets to
                thread the attested value cannot silently authorize the
                plaintext credential-mount overlay.
            max_bash_sessions: Bash admission limit, no greater than the
                admitted runtime's AIO_BASH_MAX_SESSIONS (default 50).
        """
        super().__init__(id)
        if download_roots is not None and (
            not isinstance(download_roots, tuple)
            or not 1 <= len(download_roots) <= 32
            or any(not isinstance(root, str) or not root.startswith("/") or root == "/" or "\\" in root or posixpath.normpath(root) != root for root in download_roots)
        ):
            raise ValueError("Download roots must be bounded canonical absolute directories")
        self._download_roots = download_roots or (VIRTUAL_PATH_PREFIX,)
        if type(max_bash_sessions) is not int or max_bash_sessions <= 0:
            raise ValueError("max_bash_sessions must be a positive integer")
        self._bash_slots = threading.BoundedSemaphore(max_bash_sessions)
        self.lark_cli_broker = lark_cli_broker
        if default_command_timeout is None:
            self._default_command_timeout = self._DEFAULT_HARD_TIMEOUT
        else:
            try:
                resolved_default_timeout = float(default_command_timeout)
            except (TypeError, ValueError) as exc:
                raise ValueError("default_command_timeout must be positive") from exc
            if not math.isfinite(resolved_default_timeout) or resolved_default_timeout <= 0:
                raise ValueError("default_command_timeout must be positive")
            self._default_command_timeout = resolved_default_timeout
        self._base_url = base_url
        client_kwargs = {
            "base_url": base_url,
            "timeout": 600,
        }
        if request_headers:
            client_kwargs["headers"] = dict(request_headers)
        if control_transport is not None:
            self._job_reader = getattr(control_transport, "_background_jobs", None)
            direct_client = httpx.Client(timeout=600, follow_redirects=False, trust_env=False, transport=control_transport)
            self._client = AioSandboxClient(**client_kwargs, httpx_client=direct_client)
        elif sandbox_http_trust_env(base_url):
            self._client = AioSandboxClient(**client_kwargs)
        else:
            direct_client = httpx.Client(timeout=600, follow_redirects=True, trust_env=False)
            self._client = AioSandboxClient(**client_kwargs, httpx_client=direct_client)
        self._home_dir = home_dir
        self._lock = threading.Lock()
        self._scope_registry_lock = threading.Lock()
        self._scoped_shell_sessions: dict[str, _ScopedShellSession] = {}
        self._recovery_session_id: str | None = None
        self._default_shell_corrupted = False
        self._closed = False
        self._default_shell_stopped = False
        self._command_cleanup_failed = False
        # Set to True after bash.exec answers 404 (image predates /v1/bash/*),
        # so later env-bearing calls fail fast instead of re-hitting HTTP (#3921).
        self._bash_exec_unsupported = False
        self._execution_outcome_uncertain = threading.Event()
        self._command_outcome_uncertain = threading.Event()
        self._runtime_recovery = threading.Event()
        self._guard_mutable_runtime_endpoint = False
        self._session_creation_state_lock = threading.Lock()
        self._shell_session_creation_state = _SessionCreationState()
        self._bash_session_creation_state = _SessionCreationState()
        # Abort state, guarded by its own lock and never ``_lock``: the abort
        # runs while the command it is ending holds that one, so anything the
        # abort touches has to be reachable without it.
        self._abort_lock = threading.Lock()
        self._inflight_commands: dict[int, _InflightCommand] = {}
        self._next_command_seq = 0
        # The token each persistent shell session exports, keyed by session id
        # A session is marked once, on
        # the first command this object sends it, so that every later command
        # reaches the shell exactly as written and the shell's own state --
        # ``$?``, ``PIPESTATUS``, traps -- carries from one call to the next.
        self._session_abort_tokens: dict[str, str] = {}
        # Calls already aborted, newest last. A command belonging to one of
        # them refuses to rotate-and-retry, so a killed command is never
        # quietly re-run, and one that has not spawned yet knows not to.
        # Bounded because nothing here can observe a tool call ending; the
        # oldest entry is dropped once the cap is reached.
        self._aborted_calls: dict[str, None] = {}

    @property
    def base_url(self) -> str:
        return self._base_url

    def detach_default_shell(self) -> tuple[str, str | None] | None:
        """Transfer a drained default shell to the provider's warm-pool entry.

        Detaching prevents close() from destroying its shell and older jobs;
        the host HTTP client is still closed normally. Scoped shells are never
        transferred. Call only after execution leases have drained.
        """
        with self._lock:
            session_id = self._recovery_session_id
            if session_id is None:
                return None
            self._recovery_session_id = None
            with self._abort_state_lock():
                return session_id, self._session_abort_tokens.get(session_id)

    def restore_default_shell(self, state: tuple[str, str | None] | None) -> None:
        """Reconnect a new warm-pool client to the previous default shell."""
        if state is None:
            return
        session_id, token = state
        with self._lock:
            self._recovery_session_id = session_id
            if token is not None:
                with self._abort_state_lock():
                    self._remember_session_token(session_id, token)

    def close(self, *, cleanup_sessions: bool = True) -> None:
        """Best-effort close of the host-side HTTP client owned by this sandbox.

        The agent_sandbox SDK is Fern-generated and exposes no ``close()`` /
        ``__exit__``, so we reach the socket-owning ``httpx.Client`` explicitly
        through its attribute chain::

            Sandbox._client_wrapper        -> SyncClientWrapper
                .httpx_client              -> Fern HttpClient (a wrapper, NOT httpx.Client)
                    .httpx_client          -> httpx.Client     <- the real socket owner

        Closing it releases pooled sockets so long-running provider lifecycles
        do not accumulate unreclaimed host-side resources (#2872).

        Resolution is most-specific-first with graceful degradation: if a future
        SDK adds a top-level ``Sandbox.close()`` it is picked up automatically
        without changing this code. Idempotent, thread-safe, and non-fatal:
        failures during teardown are logged and swallowed so provider/backend
        cleanup is never blocked. Skip session cleanup if the endpoint can now
        lead to a different runtime.
        """
        cleanup_sessions = cleanup_sessions and not self._unverified_mutable_runtime()
        # Close admission for scoped commands before draining their sessions.
        # Keep entries registered while draining so concurrent release still
        # joins their locks and cancellation reaches the admitted command owner.
        # Later calls fail without creating an orphaned registry entry.
        with self._scope_registry_lock:
            if self._closed:
                return
            self._closed = True
            scoped_sessions = list(self._scoped_shell_sessions.items())
        for scope_id, scoped in scoped_sessions:
            with scoped.lock:
                if cleanup_sessions and scoped.session_id is not None and self._client is not None:
                    self._cleanup_session_best_effort(
                        self._client,
                        scoped.session_id,
                        context=f"execution scope {scope_id}",
                        request_options=self._bounded_cleanup_request_options(),
                    )
                scoped.session_id = None
                with self._scope_registry_lock:
                    if self._scoped_shell_sessions.get(scope_id) is scoped:
                        self._command_scopes.release(scope_id)
                        self._scoped_shell_sessions.pop(scope_id)

        with self._lock:
            if cleanup_sessions and self._recovery_session_id is not None and self._client is not None:
                self._cleanup_session_best_effort(
                    self._client,
                    self._recovery_session_id,
                    context="default recovery session",
                    request_options=self._bounded_cleanup_request_options(),
                )
                self._recovery_session_id = None
            client = self._client
            if cleanup_sessions and client is not None:
                shell_tombstones, bash_tombstones = self._ambiguous_session_creation_snapshot()
                for session_id in shell_tombstones:
                    self._cleanup_session_best_effort(
                        client,
                        session_id,
                        context="ambiguous shell session creation during close",
                        request_options=self._bounded_cleanup_request_options(),
                    )
                for session_id in bash_tombstones:
                    self._cleanup_bash_session_best_effort(
                        client,
                        session_id,
                    )
            # Drop the reference under the lock for use-after-close safety: any
            # later command on this instance fails loudly instead of reusing a
            # half-closed client.
            self._client = None

        if client is None:
            return

        # Walk from the real httpx.Client up to the top-level client, picking the
        # first object that actually exposes close().
        wrapper = getattr(client, "_client_wrapper", None)
        fern_http = getattr(wrapper, "httpx_client", None)
        real_httpx = getattr(fern_http, "httpx_client", None)
        target = next(
            (c for c in (real_httpx, fern_http, client) if c is not None and hasattr(c, "close")),
            None,
        )
        if target is None:
            logger.debug("AioSandbox %s: no closable client found, nothing to release", self.id)
            return

        try:
            target.close()
        except Exception as e:
            logger.warning(f"Error closing AioSandbox client for {self.id}: {e}")

    def _cleanup_session_best_effort(
        self,
        client,
        session_id: str,
        *,
        context: str,
        request_options: dict[str, int] | None = None,
        confirm: bool = False,
    ) -> bool:
        try:
            receipt = client.shell.cleanup_session(
                session_id,
                **({"request_options": request_options} if request_options is not None else {}),
            )
        except Exception as cleanup_error:
            self._execution_outcome_uncertain.set()
            logger.warning(
                "Failed to release shell session %s (%s): %s",
                session_id,
                context,
                cleanup_error,
            )
            return False
        if confirm:
            data = getattr(receipt, "data", None)
            same_session = data is None or (isinstance(data, dict) and data.get("session_id") == session_id)
            success = getattr(receipt, "success", None)
            absent = success is False and getattr(receipt, "message", None) == f"Session {session_id} not found"
            if not (same_session and (success is True or absent)):
                self._execution_outcome_uncertain.set()
                return False
        return True

    @staticmethod
    def _format_shell_result(result) -> tuple[str, int | None, str | None]:
        data = result.data if result else None
        output = data.output if data else ""
        exit_code = getattr(data, "exit_code", None) if data else None
        status = getattr(data, "status", None) if data else None
        return output, exit_code, status

    @staticmethod
    def _is_missing_shell_session_error(error: ApiError) -> bool:
        body = error.body
        if error.status_code != 404 or not isinstance(body, dict):
            return False
        message = body.get("message")
        return isinstance(message, str) and "session not found" in message.casefold()

    def _cleanup_bash_session_best_effort(self, client, session_id: str) -> None:
        try:
            client.bash.close_session(
                session_id,
                request_options=self._bounded_cleanup_request_options(),
            )
        except Exception as cleanup_error:
            self._execution_outcome_uncertain.set()
            # An unconfirmed server session still consumes its Bash slot.
            # Quarantine further creation rather than risking live-session eviction.
            self._mark_session_creation_ambiguous("bash", session_id)
            logger.warning(
                "Failed to release transient bash session %s: %s",
                session_id,
                cleanup_error,
            )

    @staticmethod
    def _is_definite_session_creation_failure(error: Exception) -> bool:
        if isinstance(error, httpx.ConnectError):
            return True
        if isinstance(error, ApiError):
            return 400 <= error.status_code < 500
        return False

    def _session_creation_state(self, plane: str) -> _SessionCreationState:
        if plane == "shell":
            return self._shell_session_creation_state
        if plane == "bash":
            return self._bash_session_creation_state
        raise ValueError(f"unknown session creation plane: {plane}")

    def _begin_session_creation(self, plane: str, session_id: str) -> None:
        with self._session_creation_state_lock:
            state = self._session_creation_state(plane)
            if state.ambiguous:
                raise RuntimeError(f"AIO {plane} session creation is quarantined after an earlier ambiguous create outcome; recycle the sandbox before creating another session")
            state.pending.add(session_id)

    def _resolve_session_creation(self, plane: str, session_id: str) -> None:
        with self._session_creation_state_lock:
            self._session_creation_state(plane).pending.discard(session_id)

    def _mark_session_creation_ambiguous(
        self,
        plane: str,
        session_id: str,
    ) -> None:
        with self._session_creation_state_lock:
            state = self._session_creation_state(plane)
            state.pending.discard(session_id)
            state.ambiguous.add(session_id)

    def _ambiguous_session_creation_snapshot(
        self,
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        with self._session_creation_state_lock:
            return (
                tuple(self._shell_session_creation_state.ambiguous),
                tuple(self._bash_session_creation_state.ambiguous),
            )

    @property
    def execution_outcome_uncertain(self) -> bool:
        """Monotonic evidence for host Work settlement; closing sockets cannot clear it."""
        return self._execution_outcome_uncertain.is_set()

    @property
    def command_outcome_uncertain(self) -> bool:
        """A submitted shell or Bash command lacks a definitive outcome."""
        return self._command_outcome_uncertain.is_set()

    def _mark_command_outcome_uncertain(self) -> None:
        self._command_outcome_uncertain.set()
        self._execution_outcome_uncertain.set()
        self.require_runtime_recovery()

    @property
    def runtime_recovery_required(self) -> bool:
        return self._runtime_recovery.is_set()

    def require_runtime_recovery(self) -> None:
        self._runtime_recovery.set()

    def confirm_runtime_recovery(self) -> None:
        self._runtime_recovery.clear()

    def _unverified_mutable_runtime(self) -> bool:
        return self._guard_mutable_runtime_endpoint and self.runtime_recovery_required

    def _command_receipt(self, endpoint, *, accepted: bool = False, require_data: bool = True, persistent_shell: bool = False, **kwargs):
        if not accepted and self._unverified_mutable_runtime():
            raise _CommandNotSubmitted("The sandbox endpoint needs verification before starting another command")
        try:
            result = endpoint(**kwargs)
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as error:
            if accepted:
                raise
            raise _CommandNotSubmitted("The sandbox did not accept the command connection") from error
        except (ValidationError, json.JSONDecodeError) as error:
            raise _UnreadableCommandReceipt("Invalid AIO command receipt") from error
        except ApiError as error:
            if persistent_shell and accepted and error.status_code == 404 and isinstance(error.body, dict):
                body = error.body
                missing = body.get("message") in ("Session not found", f"Session {kwargs['id']} not found")
                if missing and body.get("success") is False and body.get("data") is None:
                    raise _ClosedShellPoll("AIO shell poll found the session closed") from error
            if accepted or error.status_code in range(200, 400) or error.status_code in (408, 499) or error.status_code in range(500, 600):
                raise _UnreadableCommandReceipt("AIO command receipt is unavailable") from error
            raise
        if persistent_shell:
            data = getattr(result, "data", None)
            reported_session = getattr(data, "session_id", None)
            if isinstance(reported_session, str) and reported_session != kwargs["id"]:
                raise _UnreadableCommandReceipt("AIO shell receipt reported a different session")
            if accepted and getattr(result, "success", None) is False and getattr(result, "message", None) == "Session unavailable" and getattr(data, "status", None) == "terminated":
                raise _ClosedShellPoll("AIO shell poll found the session terminated")
        if getattr(result, "success", None) is False or (require_data and getattr(result, "data", None) is None):
            raise _UnreadableCommandReceipt("Missing AIO command receipt")
        return result

    @property
    def has_pending_session_creates(self) -> bool:
        """Whether a shell/bash create still needs its outcome reconciled."""
        with self._session_creation_state_lock:
            return bool(self._shell_session_creation_state.pending or self._bash_session_creation_state.pending)

    @property
    def requires_container_recycle(self) -> bool:
        with self._session_creation_state_lock:
            shell = self._shell_session_creation_state
            bash = self._bash_session_creation_state
            # The implicit shell cannot be cleaned up by a known session id.
            # Its fence must outlive this client, including release/reclaim.
            # Pending creations are transient in-flight requests, not uncertain
            # outcomes: an unresolved create becomes an ambiguous tombstone
            # before its execution lease ends. Fencing on pending let a
            # concurrent acquire recycle a healthy container that another run
            # was actively using.
            return bool(self._default_shell_corrupted or getattr(self, "_command_cleanup_failed", False) or shell.ambiguous or bash.ambiguous)

    def _create_shell_session(self, client) -> str:
        if self._unverified_mutable_runtime():
            raise _CommandNotSubmitted("The sandbox endpoint needs verification before creating a session")
        session_id = str(uuid.uuid4())
        self._begin_session_creation("shell", session_id)

        try:
            client.shell.create_session(
                id=session_id,
                request_options=self._session_create_request_options(),
            )
        except Exception as error:
            if isinstance(error, httpx.TransportError):
                self.require_runtime_recovery()
            if self._is_definite_session_creation_failure(error):
                self._resolve_session_creation("shell", session_id)
                if isinstance(error, httpx.ConnectError):
                    raise _CommandNotSubmitted("The sandbox did not accept the session connection") from error
                raise

            self._mark_session_creation_ambiguous("shell", session_id)

            # Best effort only. A successful cleanup does NOT clear the tombstone:
            # the original create may still commit after this cleanup returns.
            self._cleanup_session_best_effort(
                client,
                session_id,
                context="ambiguous shell session creation",
                request_options=self._bounded_cleanup_request_options(),
            )
            raise RuntimeError("AIO shell session creation outcome is unknown; the sandbox is quarantined for recycle. The command was not submitted.") from error

        self._resolve_session_creation("shell", session_id)
        return session_id

    def _create_bash_session(self, client) -> str:
        if self._unverified_mutable_runtime():
            raise _CommandNotSubmitted("The sandbox endpoint needs verification before creating a session")
        session_id = str(uuid.uuid4())
        self._begin_session_creation("bash", session_id)

        try:
            client.bash.create_session(
                session_id=session_id,
                request_options=self._session_create_request_options(),
            )
        except Exception as error:
            if isinstance(error, httpx.TransportError):
                self.require_runtime_recovery()
            if self._is_definite_session_creation_failure(error):
                self._resolve_session_creation("bash", session_id)
                if isinstance(error, httpx.ConnectError):
                    raise _CommandNotSubmitted("The sandbox did not accept the session connection") from error
                raise

            self._mark_session_creation_ambiguous("bash", session_id)

            # Same rule as shell: compensation is bounded but cannot prove that
            # the original create will not commit later.
            self._cleanup_bash_session_best_effort(
                client,
                session_id,
            )
            raise RuntimeError("AIO bash session creation outcome is unknown; the sandbox is quarantined for recycle. The command was not submitted.") from error

        self._resolve_session_creation("bash", session_id)
        return session_id

    def _ensure_default_shell_session_id(self, client) -> str:
        """Return the session id that may safely receive default-shell work.

        Omitting an id creates a new session on the AIO API. Use an explicit id
        from the first command, both for persistence and cancellation targeting.

        Caller must hold ``self._lock``.
        """
        if self._recovery_session_id is None:
            self._recovery_session_id = self._create_shell_session(client)
            self._default_shell_stopped = False
        return self._recovery_session_id

    def _exec_shell(
        self,
        client,
        command: str,
        *,
        session_id: str,
        timeout: float,
    ) -> tuple[str, int | None, str | None, bool]:
        """Return the command receipt and whether abort retired its session."""
        with self._abort_state_lock():
            token = self._session_abort_tokens.get(session_id)
        marking = token is None
        if marking:
            # The first command this object sends a session also exports the
            # session's abort token, so every process the session starts from
            # here on carries it, including one that detaches itself. A fresh
            # session has no state for the prefix to disturb; no later command
            # is touched.
            token = f"df-{uuid.uuid4().hex}"
            sent = _shell_marking_prefix(token) + command
        else:
            sent = command
        protected = frozenset() if marking else self._snapshot_existing_abort_processes(client, token)
        kwargs = {
            # /v1/shell is a persistent PTY. Keep its command and terminal stdin
            # intact; the broker shim already treats a TTY as non-payload input.
            "command": sent,
            "no_change_timeout": self._effective_no_change_timeout(timeout),
            "hard_timeout": timeout,
            "async_mode": True,
            "request_options": self._command_request_options(timeout),
        }
        if session_id is not None:
            kwargs["id"] = session_id
        scope = current_command_scope(self)
        if scope is not None:
            # Upstream's run-scoped ownership (#7772). Unreachable while
            # supports_command_cancellation is False: HartMesh stops commands
            # per tool call through abort_running_commands instead.
            return (*self._exec_owned_shell(client, command, session_id=session_id, timeout=timeout, kwargs=kwargs, scope=scope), False)
        closed_poll = None
        refused = False
        with self._command_in_flight(session_id, token, started=time.monotonic(), protected_processes=protected) as inflight:
            try:
                deadline = time.monotonic() + timeout + 5
                viewed = False
                result = self._command_receipt(client.shell.exec_command, persistent_shell=True, **kwargs)
                while getattr(getattr(result, "data", None), "status", None) == "running":
                    if inflight.aborted:
                        break
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise httpx.ReadTimeout("AIO shell command response deadline exceeded")
                    options = {"timeout_in_seconds": min(2, remaining), "max_retries": 0}
                    wait = self._command_receipt(client.shell.wait_for_process, accepted=True, persistent_shell=True, require_data=False, id=session_id, max_wait_seconds=1, request_options=options)
                    if inflight.aborted and getattr(getattr(wait, "data", None), "status", None) in (None, "running"):
                        break
                    result = self._command_receipt(client.shell.view, accepted=True, persistent_shell=True, id=session_id, request_options=options)
                    viewed = True
            except _ClosedShellPoll as error:
                if not inflight.aborted:
                    raise
                # The poll can wake during the kill. Wait for this invocation's
                # abort control to drain before deciding what its receipt proves.
                closed_poll = error
            except ApiError as error:
                # A definitive refusal before acceptance cannot replay after Stop.
                if not (inflight.aborted and self._is_missing_shell_session_error(error)):
                    raise
                refused = True
        retired = inflight.aborted
        if retired:
            if not inflight.abort_confirmed:
                self._execution_outcome_uncertain.set()
                self._command_cleanup_failed = True
            if refused:
                return _STOPPED_BY_ABORT, None, "terminated", True
            if closed_poll is not None or getattr(result.data, "status", None) == "running":
                if inflight.abort_confirmed:
                    return _STOPPED_BY_ABORT, None, "terminated", True
                raise closed_poll or _UnreadableCommandReceipt("AIO did not confirm the accepted command stopped")
            if inflight.abort_confirmed and getattr(result.data, "status", None) == "terminated":
                return _STOPPED_BY_ABORT, None, "terminated", True
        else:
            with self._abort_state_lock():
                self._remember_session_token(session_id, token)
        output, exit_code, status = self._format_shell_result(result)
        if viewed:
            console = getattr(getattr(result, "data", None), "console", None)
            if console:
                output = console[-1].output
        self._check_command_output(output, exit_code, status)
        return output, exit_code, status, retired

    @staticmethod
    def _check_command_output(output, exit_code, status):
        if status in (None, "completed") and exit_code is None and isinstance(output, str) and output.strip() == _ERROR_OBSERVATION_SIGNATURE:
            raise _UnreadableCommandReceipt("AIO did not report the command's exit status")

    def _snapshot_existing_abort_processes(self, client, token: str) -> frozenset[tuple[int, int]]:
        """Identify older jobs exactly, including ones started moments earlier.

        Host/container clock rounding cannot distinguish adjacent calls. Read
        identities on a separate shell so the user's command stays unchanged.
        """
        options = self._bounded_cleanup_request_options()
        if reader := getattr(self, "_job_reader", None):
            return reader(f"{ABORT_TOKEN_ENV}={token}", timeout=options["timeout_in_seconds"])
        marker = shlex.quote(f"{ABORT_TOKEN_ENV}={token}")
        command = f'printf \'DF_ABORT_SNAPSHOT \'; {_ABORT_SCAN_START}{_ABORT_MATCH_TOKEN}{marker}; then if read -r s < "$d/stat" 2>/dev/null; then s=${{s##*) }}; set -- $s; printf "%s:%s " "$p" "${{20}}"; fi; fi; done; printf "\\n"'
        session_id = self._create_shell_session(client)
        try:
            # Concurrent /proc scans can stay quiet for several seconds. Leave
            # one second for the result to arrive within the cleanup deadline.
            result = client.shell.exec_command(command=command, id=session_id, no_change_timeout=options["timeout_in_seconds"] - 1, request_options=options)
            output, exit_code, status = self._format_shell_result(result)
            parts = output.split()
            if status not in (None, "completed") or exit_code not in (None, 0) or not parts or parts[0] != "DF_ABORT_SNAPSHOT":
                raise RuntimeError("Could not identify existing sandbox background jobs")
            return frozenset((int(pid), int(ticks)) for pid, ticks in (identity.split(":") for identity in parts[1:]))
        finally:
            self._cleanup_session_best_effort(client, session_id, context="background job snapshot", request_options=options)

    def _abort_state_lock(self) -> threading.Lock:
        """The lock guarding the abort state, creating that state where ``__init__`` did not run.

        A sandbox object can be built without its constructor (a caller that
        fills in only what it uses). Executing a command on one must not fail
        for want of bookkeeping that exists only so a command can be stopped.
        """
        state = self.__dict__
        state.setdefault("_pending_bash_admissions", {})
        lock = state.get("_abort_lock")
        if lock is None:
            state.setdefault("_inflight_commands", {})
            state.setdefault("_next_command_seq", 0)
            state.setdefault("_session_abort_tokens", {})
            state.setdefault("_aborted_calls", {})
            lock = state.setdefault("_abort_lock", threading.Lock())
        return lock

    def _remember_session_token(self, session_id: str, token: str) -> None:
        """Record an explicit session's token. Caller holds ``_abort_lock``.

        Sessions come and go with every subagent and nothing here sees one
        end, so the memory is bounded. Forgetting a live session only means it
        is marked again on its next command.
        """
        self._session_abort_tokens[session_id] = token
        while len(self._session_abort_tokens) > _SESSION_TOKEN_MEMORY:
            self._session_abort_tokens.pop(next(iter(self._session_abort_tokens)))

    @contextlib.contextmanager
    def _command_in_flight(self, session_id: str | None, token: str, *, started: float | None = None, protected_processes: frozenset[tuple[int, int]] | None = None):
        """Hold one command open for as long as it is executing in the container.

        Shell commands have explicit session ids before dispatch. Env-bearing
        bash.exec commands use a per-command token rather than a shell identity.
        The token marks the processes the command starts: every
        child inherits it, including one that detaches itself. Persistent
        shells protect exact identities captured before dispatch. ``started``
        remains the fallback for commands without a shell snapshot.
        """
        call_id = current_sandbox_command_call()
        with self._abort_state_lock():
            if self._call_aborted_locked(call_id):
                raise RuntimeError("sandbox command call was cancelled before execution")
            self._next_command_seq += 1
            sequence = self._next_command_seq
            inflight = _InflightCommand(call_id, session_id, token, started, protected_processes)
            self._inflight_commands[sequence] = inflight
        try:
            yield inflight
        finally:
            with self._abort_state_lock():
                self._inflight_commands.pop(sequence, None)
            if inflight.aborted and not inflight.abort_complete.wait(timeout=inflight.abort_wait_timeout):
                logger.warning("Abort control exceeded its cleanup budget for sandbox %s", self.id)

    def _call_aborted_locked(self, call_id: str | None) -> bool:
        return (call_id is not None and call_id in self._aborted_calls) or any(owner == call_id and cancelled.is_set() for owner, cancelled in self._pending_bash_admissions.values())

    @contextlib.contextmanager
    def _bash_command_locks(self, execution_lock):
        # A pending call owns its cancellation token until cleanup finishes,
        # independently of the bounded historical abort-ID cache.
        call_id = current_sandbox_command_call()
        identity, cancelled = object(), threading.Event()
        with self._abort_state_lock():
            if self._call_aborted_locked(call_id):
                raise RuntimeError("sandbox command call was cancelled before execution")
            self._pending_bash_admissions[identity] = (call_id, cancelled)
        scope = current_command_scope(self)

        def check():
            if cancelled.is_set():
                raise RuntimeError("sandbox command call was cancelled before execution")
            if scope is not None:
                scope.check()

        try:
            with contextlib.ExitStack() as locks:
                for lock in (execution_lock, self._bash_slots):
                    check()
                    while not lock.acquire(timeout=0.1):
                        check()
                    locks.callback(lock.release)
                    check()
                yield
        finally:
            with self._abort_state_lock():
                self._pending_bash_admissions.pop(identity, None)

    def _exec_owned_shell(self, client, command, *, session_id, timeout, kwargs, scope):
        scope.check()
        # Keep the original command at top level; legacy AIO rejects a
        # newline prefix. The last matching console entry belongs to this call.
        prepared = f"export {COMMAND_OWNER_ENV}={scope.token}; {command}"
        started = time.monotonic()
        result = self._command_receipt(client.shell.exec_command, **{**kwargs, "command": prepared, "async_mode": True, "request_options": self._bounded_cleanup_request_options()})
        data = result.data if result else None
        active_id = getattr(data, "session_id", None) or session_id
        if not active_id:
            self._command_cleanup_failed = True
            raise _UnreadableCommandReceipt("AIO did not return the command session identity")
        while True:
            if scope.cancelled.is_set():
                self._stop_owned_processes(scope)
                raise CommandScopeCancelled("Sandbox execution was cancelled")
            remaining = timeout - (time.monotonic() - started)
            if remaining <= 0:
                self._command_receipt(client.shell.kill_process, accepted=True, require_data=False, id=active_id, request_options=self._bounded_cleanup_request_options())
                if session_id is None or self._recovery_session_id == active_id:
                    self._recovery_session_id = None
                    self._default_shell_stopped = True
                return "", 124, "hard_timeout"
            wait = self._command_receipt(client.shell.wait_for_process, accepted=True, require_data=False, id=active_id, seconds=1, max_wait_seconds=1, request_options=self._bounded_cleanup_request_options())
            status = getattr(getattr(wait, "data", None), "status", None)
            if scope.cancelled.is_set():
                continue
            if status == "running":
                continue
            view = self._command_receipt(client.shell.view, accepted=True, id=active_id, request_options=self._bounded_cleanup_request_options())
            data = view.data
            output = next((entry.output or "" for entry in reversed(data.console or []) if entry.command == prepared), None)
            if output is None:
                self._command_cleanup_failed = True
                raise _UnreadableCommandReceipt("AIO did not return this command's console record")
            exit_code, status = getattr(data, "exit_code", None), getattr(data, "status", status)
            self._check_command_output(output, exit_code, status)
            return output, exit_code, status

    def cancel_command_scope(self, scope_id: str) -> None:
        scope = self._command_scopes.find(scope_id)
        if scope is None:
            return
        self.request_command_cancel(scope_id)
        self._stop_owned_processes(scope)

    def _stop_owned_processes(self, scope) -> None:
        with scope.lock:
            if scope.cleaned.is_set():
                return
            self._cleanup_owned_processes(scope)

    def _cleanup_owned_processes(self, scope) -> None:
        client = self._client
        if self._unverified_mutable_runtime():
            self._command_cleanup_failed = True
            raise RuntimeError("Sandbox runtime needs verification before command cleanup")
        if client is None:
            raise RuntimeError("Sandbox client closed before command cleanup")
        session_id = None
        try:
            session_id = self._create_shell_session(client)
            client.shell.exec_command(command=cleanup_command(scope.token), id=session_id, async_mode=True, request_options=self._bounded_cleanup_request_options())
            deadline = time.monotonic() + 5
            while True:
                result = client.shell.view(id=session_id, request_options=self._bounded_cleanup_request_options())
                output, code, status = self._format_shell_result(result)
                if status != "running" and output:
                    break
                if time.monotonic() >= deadline:
                    raise RuntimeError("Sandbox process cleanup did not return a result")
                time.sleep(0.1)
            receipt = json.loads(output)
            if code not in (0, None) or status not in (None, "completed") or receipt.get("remaining") != 0:
                raise RuntimeError("Owned sandbox processes did not stop")
            scope.cleaned.set()
        except Exception:
            self._command_cleanup_failed = True
            raise
        finally:
            if session_id is not None:
                self._cleanup_session_best_effort(client, session_id, context="cancelled execution cleanup", request_options=self._bounded_cleanup_request_options())

    def _rotate_and_retry_shell(
        self,
        client,
        command: str,
        *,
        context: str,
        timeout: float,
    ) -> tuple[str, int | None, str | None, str | None]:
        cleanup_options = self._bounded_cleanup_request_options()
        replacement_id = self._create_shell_session(client)
        try:
            output, exit_code, status, retired = self._exec_shell(
                client,
                command,
                session_id=replacement_id,
                timeout=timeout,
            )
        except BaseException:
            self._cleanup_session_best_effort(
                client,
                replacement_id,
                context=f"abandoned replacement for {context}",
                request_options=cleanup_options,
            )
            raise
        if retired:
            return output, exit_code, status, None
        if self._is_session_invalidating_shell_status(status):
            if status == "terminated":
                cleanup_context = f"terminated replacement for {context}"
            elif status == "no_change_timeout":
                cleanup_context = f"ambiguous replacement for {context}"
            else:
                cleanup_context = f"unexpected replacement status for {context}"
            self._cleanup_session_best_effort(
                client,
                replacement_id,
                context=cleanup_context,
                request_options=cleanup_options,
            )
            return output, exit_code, status, None
        return output, exit_code, status, replacement_id

    def abort_running_commands(self, call_id: str | None = None) -> int:
        """Kill one call's processes in the container and return how many commands it had.

        Called from a worker thread while the command being ended still holds
        ``_lock`` inside its own HTTP request, so this path takes no lock that
        command holds and never queues behind it.

        Kill the parent shell first: killing only its foreground child lets
        Bash continue with the rest of the submitted command. Then sweep the
        command's descendants, including detached ones, while sparing older
        jobs. Shorten the PTY's idle wait so its pending HTTP request drains.
        Every request is bounded and the cancelled generation is discarded.

        ``call_id`` selects one tool call's commands, because one sandbox is
        shared by the lead agent and its subagents; ``None`` means every
        command in the sandbox.

        Returns the number of commands that were executing. Zero means there
        was nothing to end and nothing is asked of the container.
        """
        with self._abort_state_lock():
            if call_id is not None:
                self._aborted_calls[call_id] = None
                while len(self._aborted_calls) > _ABORTED_CALL_MEMORY:
                    self._aborted_calls.pop(next(iter(self._aborted_calls)))
            for owner, cancelled in self._pending_bash_admissions.values():
                if call_id is None or owner == call_id:
                    cancelled.set()
            selected = [command for command in self._inflight_commands.values() if not command.aborted and (call_id is None or command.call_id == call_id)]
            if selected and self._unverified_mutable_runtime():
                self._command_cleanup_failed = True
                return 0
            for command in selected:
                # Returning early would let ordinary session cleanup kill the
                # foreground child before the abort control kills its parent.
                command.abort_wait_timeout = self._ABORT_REQUEST_TIMEOUT_SECONDS * (6 + 8 * len(selected))
                command.aborted = True
        if not selected:
            return 0
        try:
            client = self._client
            if client is None:
                return 0
            options = {
                "timeout_in_seconds": self._ABORT_REQUEST_TIMEOUT_SECONDS,
                "max_retries": 0,
            }
            for session_id in sorted({command.session_id for command in selected if command.session_id is not None}):
                try:
                    client.shell.update_session(id=session_id, no_change_timeout=1, request_options=options)
                except Exception:
                    logger.warning(
                        "Failed to shorten the drain of shell session %s of sandbox %s",
                        session_id,
                        self.id,
                        exc_info=True,
                    )
            stopped = self._sweep_processes_carrying_the_abort_tokens(client, selected, options)
            for session_id in sorted({command.session_id for command in selected if command.session_id is not None}):
                # Cleanup also removes a generation whose exec request had not
                # arrived when the abort began. A later 404 must never replay it.
                cleaned = self._cleanup_session_best_effort(client, session_id, context="cancelled command", request_options=options, confirm=True)
                if cleaned and stopped and session_id in stopped:
                    for command in selected:
                        if command.session_id == session_id:
                            command.abort_confirmed = True
            logger.info("Sandbox %s aborted %d running command(s)", self.id, len(selected))
            return len(selected)
        finally:
            for command in selected:
                command.abort_complete.set()

    def _sweep_processes_carrying_the_abort_tokens(self, client, commands: list[_InflightCommand], options: dict[str, int]) -> set[str]:
        """Kill these commands and return the shell sessions with confirmed stops.

        Runs on its own fresh shell session so it does not queue behind the
        command it is ending, and cleans that session up afterwards. Every
        request carries the abort's own timeout, never the client's 600 s
        command budget: an abort that cannot be delivered has to give up and
        leave the command's own timeout as the fallback, not become a second
        hang in front of the drain. A failure here is logged and not raised --
        cleanup still discards the cancelled session if this sweep fails.
        """
        stopped = set()
        pending_sweeps = {command.token for command in commands}
        session_id: str | None = None
        try:
            session_id = str(uuid.uuid4())
            client.shell.create_session(id=session_id, request_options=options)
            # One sweep per token. A session runs one command at a time, so a
            # token normally has one command here; should it ever have two,
            # the older one bounds the sweep.
            sweeps: dict[str, float | None] = {}
            for command in commands:
                if command.token not in sweeps:
                    sweeps[command.token] = command.started
                elif sweeps[command.token] is not None and command.started is not None:
                    sweeps[command.token] = min(sweeps[command.token], command.started)
                else:
                    sweeps[command.token] = None
            for token in sorted(sweeps):
                started = sweeps[token]
                killed = set()
                if started is not None:
                    parent = client.shell.exec_command(
                        command=_abort_shell_command(token),
                        no_change_timeout=self._ABORT_NO_CHANGE_TIMEOUT,
                        id=session_id,
                        request_options=options,
                    )
                    # Wake AIO's waiter before the descendant sweep removes its
                    # foreground process. Afterwards AIO can select an older
                    # background job, and the pending exec keeps its idle wait.
                    for target in sorted({command.session_id for command in commands if command.token == token and command.session_id is not None}):
                        try:
                            receipt = client.shell.kill_process(id=target, request_options=options)
                            if (
                                self._abort_control_completed(parent, session_id)
                                and getattr(receipt, "success", None) is True
                                and getattr(receipt.data, "status", None) == "terminated"
                                and getattr(receipt.data, "session_id", target) == target
                            ):
                                killed.add(target)
                        except Exception:
                            logger.warning("Failed to wake the cancelled shell session %s of sandbox %s", target, self.id, exc_info=True)
                # Measured immediately before the request, so the allowance
                # only has to cover the request itself.
                if started is None:
                    sweep = _abort_bash_command(token)
                else:
                    within = int(time.monotonic() - started) + _ABORT_SWEEP_AGE_ALLOWANCE_SECONDS
                    sweep = _abort_sweep_command(token, started_within_seconds=within, protected_processes=next(command.protected_processes for command in commands if command.token == token))
                descendants = client.shell.exec_command(
                    command=sweep,
                    no_change_timeout=self._ABORT_NO_CHANGE_TIMEOUT,
                    id=session_id,
                    request_options=options,
                )
                if self._abort_control_completed(descendants, session_id):
                    pending_sweeps.discard(token)
                    stopped.update(killed)
        except Exception:
            logger.warning(
                "Abort sweep failed in sandbox %s; detached processes may survive",
                self.id,
                exc_info=True,
            )
        finally:
            if session_id is not None and not self._cleanup_session_best_effort(client, session_id, context="abort sweep", request_options=options, confirm=True):
                stopped.clear()
                self._command_cleanup_failed = True
        if pending_sweeps:
            # An env-bearing Bash call can still return its own terminal receipt
            # even when the separate sweep could not retire its known children.
            self._execution_outcome_uncertain.set()
            self._command_cleanup_failed = True
        return stopped

    @staticmethod
    def _abort_control_completed(receipt, session_id: str) -> bool:
        data = getattr(receipt, "data", None)
        return getattr(receipt, "success", None) is True and getattr(data, "session_id", None) == session_id and getattr(data, "status", None) == "completed" and getattr(data, "exit_code", None) == 0

    def execute_command_in_scope(
        self,
        command: str,
        env: dict[str, str] | None = None,
        timeout: float | None = None,
        *,
        scope_id: str | None = None,
    ) -> str:
        """Serialize commands within a subagent scope, independently of others.

        Commands within a scope remain serialized, while independent subagents
        use distinct server-side sessions and can execute concurrently. Secret-
        bearing commands keep the per-call fresh ``bash.exec`` session semantics.
        """
        if scope_id is None:
            return self.execute_command(command, env=env, timeout=timeout)
        _validate_extra_env(env)
        if self._unverified_mutable_runtime():
            return "Error: The sandbox endpoint needs verification before starting another command. Start a new sandbox operation to retry after recovery."

        try:
            with self._scope_registry_lock:
                if self._closed:
                    raise RuntimeError("sandbox client is closed")
                scoped = self._scoped_shell_sessions.setdefault(
                    scope_id,
                    _ScopedShellSession(),
                )
                if scoped.releasing:
                    raise RuntimeError("sandbox command scope is no longer active")
            with self._bash_command_locks(scoped.lock) if env else command_lock(scoped.lock, current_command_scope(self)):
                # Registration and command execution are separated by the
                # per-scope wait.  Revalidate identity after that wait so a
                # release/close which removed this exact scope is a hard
                # lifecycle fence: queued callers cannot resurrect a session
                # on an orphaned registry entry.
                with self._scope_registry_lock:
                    if self._closed or scoped.releasing or self._scoped_shell_sessions.get(scope_id) is not scoped:
                        raise RuntimeError("sandbox command scope is no longer active")
                client = self._client
                if client is None:
                    raise RuntimeError("sandbox client is closed")
                if env:
                    # This registry entry also makes close()/scope release drain
                    # fresh bash work. Keep per-call env sessions independent of
                    # the shared implicit shell and of other execution scopes.
                    return self._execute_with_env(command, env, self._effective_command_timeout(timeout), scope_lock_held=True)
                if scoped.session_id is None:
                    scoped.session_id = self._create_shell_session(client)
                try:
                    effective_timeout = self._effective_command_timeout(timeout)
                    output, exit_code, status, retired = self._exec_shell(
                        client,
                        command,
                        session_id=scoped.session_id,
                        timeout=effective_timeout,
                    )
                    if retired:
                        scoped.session_id = None
                except httpx.TransportError as exc:
                    session_id = scoped.session_id
                    scoped.session_id = None
                    if session_id is not None:
                        self._cleanup_session_best_effort(
                            client,
                            session_id,
                            context="execution scope after transport failure",
                            request_options=self._bounded_cleanup_request_options(),
                        )
                    return self._transport_failure_error(exc, effective_timeout)
                except ApiError as error:
                    if not self._is_missing_shell_session_error(error):
                        raise
                    logger.warning("Execution-scoped sandbox shell session is missing; recreating it once")
                    scoped.session_id = None
                    try:
                        output, exit_code, status, scoped.session_id = self._rotate_and_retry_shell(
                            client,
                            command,
                            context="execution scope after missing session",
                            timeout=effective_timeout,
                        )
                    except httpx.TransportError as exc:
                        return self._transport_failure_error(exc, effective_timeout)
                if self._is_session_invalidating_shell_status(status):
                    session_id = scoped.session_id
                    scoped.session_id = None
                    if session_id is not None:
                        if status == "terminated":
                            cleanup_context = "execution scope after terminal session loss"
                        elif status == "no_change_timeout":
                            cleanup_context = "execution scope after ambiguous no-change timeout"
                        else:
                            cleanup_context = "execution scope after unexpected status"
                        self._cleanup_session_best_effort(
                            client,
                            session_id,
                            context=cleanup_context,
                            request_options=self._bounded_cleanup_request_options(),
                        )
                return self._render_shell_output(
                    output,
                    exit_code,
                    status=status,
                    timeout=effective_timeout,
                )
        except Exception as e:
            logger.error(f"Failed to execute command in sandbox: {e}")
            return f"Error: {e}"

    def release_command_scope(self, scope_id: str) -> None:
        """Fence new commands, drain in-flight work, then release the session.

        Waiting for the scope lock has no separate deadline. An active command
        can hold it for its remaining command timeout (600s by default), plus
        session creation, transport/recovery and cleanup time. Callers holding
        a thread-key serializer must account for this in their release budget.
        Returning early would require retaining ownership until work is drained.
        """
        with self._scope_registry_lock:
            scoped = self._scoped_shell_sessions.get(scope_id)
            if scoped is None:
                self._command_scopes.release(scope_id)
                return
            # Keep draining entries visible to close(), while fencing new
            # and already-queued commands before waiting on their lock.
            scoped.releasing = True
        try:
            with scoped.lock:
                if scoped.session_id is None or self._client is None:
                    return
                if self._unverified_mutable_runtime():
                    self._command_cleanup_failed = True
                    return
                self._cleanup_session_best_effort(
                    self._client,
                    scoped.session_id,
                    context=f"execution scope {scope_id}",
                    request_options=self._bounded_cleanup_request_options(),
                )
                scoped.session_id = None
        finally:
            with self._scope_registry_lock:
                if self._scoped_shell_sessions.get(scope_id) is scoped:
                    # Keep cancellation routed to the original owner until
                    # execution and cleanup drain. Only this entry may retire it.
                    self._command_scopes.release(scope_id)
                    self._scoped_shell_sessions.pop(scope_id)

    @staticmethod
    def _format_timeout_duration(timeout: float) -> str:
        return f"{timeout:g}"

    @classmethod
    def _format_timeout_notice(cls, timeout: float) -> str:
        return f"Command timed out after {cls._format_timeout_duration(timeout)} seconds and was terminated."

    @classmethod
    def _bounded_cleanup_request_options(cls) -> dict[str, int]:
        return {
            "timeout_in_seconds": cls._CLEANUP_REQUEST_TIMEOUT_SECONDS,
            "max_retries": 0,
        }

    @classmethod
    def _session_create_request_options(cls) -> dict[str, int]:
        return {
            "timeout_in_seconds": cls._SESSION_CREATE_REQUEST_TIMEOUT_SECONDS,
            "max_retries": 0,
        }

    def _transport_timeout_error(self, timeout: float) -> str:
        self._mark_command_outcome_uncertain()
        request_timeout = self._command_request_options(timeout)["timeout_in_seconds"]
        return f"Error: Sandbox command response timed out after {request_timeout} seconds; command outcome is unknown and the command was not retried. {_CHECK_COMMAND_EFFECTS}"

    def _transport_failure_error(self, error: httpx.TransportError, timeout: float) -> str:
        self.require_runtime_recovery()
        if isinstance(error, _CommandNotSubmitted):
            return "Error: The sandbox could not be reached. The command was not submitted. Try again after the sandbox is available."
        if isinstance(error, httpx.TimeoutException):
            return self._transport_timeout_error(timeout)
        self._mark_command_outcome_uncertain()
        cause = "Sandbox command receipt is unavailable" if isinstance(error, _UnreadableCommandReceipt) else "Sandbox command transport failed"
        return f"Error: {cause}; command outcome is unknown and the command was not retried. {_CHECK_COMMAND_EFFECTS}"

    @staticmethod
    def _is_unexpected_shell_status(status: str | None) -> bool:
        return status not in (None, "completed", "hard_timeout", "no_change_timeout", "terminated")

    @classmethod
    def _is_session_invalidating_shell_status(cls, status: str | None) -> bool:
        return status in ("terminated", "no_change_timeout") or cls._is_unexpected_shell_status(status)

    @classmethod
    def _unexpected_status_notice(cls, status: str) -> str:
        return f"Error: Sandbox command returned an unexpected status '{status}'; command outcome is unknown and the command was not retried. {_CHECK_COMMAND_EFFECTS}"

    def _render_shell_output(
        self,
        output: str,
        exit_code: int | None,
        *,
        status: str | None,
        timeout: float,
    ) -> str:
        if status == "no_change_timeout" or self._is_unexpected_shell_status(status):
            self._mark_command_outcome_uncertain()
        if status == "hard_timeout":
            notice = self._format_timeout_notice(timeout)
            output = f"{output}\n{notice}" if output else notice
            return f"{output}\nExit Code: 124"

        if status == "no_change_timeout":
            effective_no_change_timeout = self._effective_no_change_timeout(timeout)
            notice = f"Command produced no output change for {effective_no_change_timeout} seconds; it may still be running. Command outcome is unknown and was not retried. {_CHECK_COMMAND_EFFECTS}"
            return f"{output}\n{notice}" if output else notice

        if status == "terminated":
            notice = "Command was terminated because its shell session ended."
            return f"{output}\n{notice}" if output else notice

        if self._is_unexpected_shell_status(status):
            notice = self._unexpected_status_notice(status)
            return f"{output}\n{notice}" if output else notice

        if exit_code not in (0, None):
            output = f"{output}\nExit Code: {exit_code}" if output else f"Command exited with code {exit_code}"
        return output if output else "(no output)"

    @property
    def home_dir(self) -> str:
        """Get the home directory inside the sandbox."""
        if self._home_dir is None:
            context = self._client.sandbox.get_context()
            self._home_dir = context.home_dir
        return self._home_dir

    # Default no_change_timeout base idle guard for exec_command (seconds).
    # The per-command effective value is max(600, ceil(T + 5)); at the default
    # T=600, the value sent to the sandbox is therefore 605, not 600.
    _DEFAULT_NO_CHANGE_TIMEOUT = 600

    # Fallback command hard timeout for both the legacy shell path and
    # env-bearing commands routed through bash.exec when no provider default is set.
    # The bash.exec API exposes no idle/no-change timeout (unlike
    # shell.exec_command's ``no_change_timeout`` on the legacy path), so
    # env-bearing commands are bounded by total elapsed wall-clock time, not
    # time-since-last-output. Kept at the same numeric value as the legacy idle
    # budget so the two paths broadly agree on how long a single command may
    # run; a future SDK that exposes an idle timeout on bash.exec should switch
    # this call site to it.
    _DEFAULT_HARD_TIMEOUT = 600.0
    _REQUEST_TIMEOUT_GRACE_SECONDS = 5.0
    _CLEANUP_REQUEST_TIMEOUT_SECONDS = 5
    _SESSION_CREATE_REQUEST_TIMEOUT_SECONDS = 5

    # Directory-operation deadline for ``list_dir`` (#5644). ``list_dir`` is an
    # independent operation, not a shell command: it must not inherit
    # ``bash_command_timeout`` (600s default), or a wedged ``find`` holds
    # ``self._lock`` for the full SDK budget. 60s is far above a real
    # ``max_depth=2`` traversal and far below the SDK's 600s, and stays a
    # private constant rather than new operator config.
    _LIST_DIR_TIMEOUT_SECONDS = 60.0

    def _effective_command_timeout(self, timeout: float | None) -> float:
        return timeout if timeout is not None else (getattr(self, "_default_command_timeout", None) or self._DEFAULT_HARD_TIMEOUT)

    @classmethod
    def _effective_no_change_timeout(cls, timeout: float) -> int:
        return max(
            cls._DEFAULT_NO_CHANGE_TIMEOUT,
            math.ceil(timeout + cls._REQUEST_TIMEOUT_GRACE_SECONDS),
        )

    @classmethod
    def _command_request_options(cls, timeout: float) -> dict[str, int]:
        return {
            "timeout_in_seconds": max(
                1,
                math.ceil(timeout + cls._REQUEST_TIMEOUT_GRACE_SECONDS),
            ),
            "max_retries": 0,
        }

    # The abort sweep walks /proc and sends signals; it either finishes in a
    # moment or the container is not answering. It must never inherit the
    # 600 s command budget, because the thread waiting on the cancelled tool
    # call is what the bound is really about.
    _ABORT_NO_CHANGE_TIMEOUT = 20

    # HTTP bound for every abort request, separate from the client's 600 s
    # command timeout: an abort that cannot be delivered has to give up so the
    # command's own timeout remains the fallback rather than a second hang.
    _ABORT_REQUEST_TIMEOUT_SECONDS = 20

    def execute_command(
        self,
        command: str,
        env: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> str:
        """Execute a shell command in the sandbox.

        Uses a lock to serialize unscoped requests. The AIO sandbox container's
        implicit persistent shell corrupts when hit with concurrent
        ``exec_command`` calls (returning ``ErrorObservation`` instead of real
        output). If corruption is detected despite the lock (e.g. multiple
        processes sharing a sandbox), the replacement session is promoted for
        subsequent calls rather than returning to the corrupted implicit one.

        Args:
            command: The command to execute.
            env: Optional per-call environment variables (request-scoped secrets,
                issue #3861). When provided, the command runs via the ``bash.exec``
                API (which supports per-command env) on a fresh explicitly released
                session, so the secrets are scoped to this single command and never
                persist; secret values travel in the structured ``env`` field, never
                in the command string. When ``None``, the legacy persistent-shell
                path still uses the provider-wide command timeout via
                ``hard_timeout``, bounded request options, and returned-status
                interpretation.
            timeout: Optional per-call command timeout. The legacy shell path
                enforces it server-side and gives the request a small additional
                response-path grace period.

        Returns:
            The output of the command.
        """
        # Validate ``env`` keys before forwarding them to the ``bash.exec`` API.
        # The public ``Sandbox.execute_command`` contract accepts arbitrary dict
        # keys; enforcing the POSIX env-var name rule keeps the contract
        # consistent with the local and e2b sandboxes and catches unsafe keys
        # early. ``_validate_extra_env`` is a no-op when ``env`` is None or empty.
        _validate_extra_env(env)
        if self._unverified_mutable_runtime():
            return "Error: The sandbox endpoint needs verification before starting another command. Start a new sandbox operation to retry after recovery."
        effective_timeout = self._effective_command_timeout(timeout)
        if env:
            return self._execute_with_env(command, env, effective_timeout)
        with command_lock(self._lock, current_command_scope(self)):
            try:
                client = self._client
                if getattr(self, "_closed", False) or client is None:
                    raise RuntimeError("sandbox client is closed")
                session_id = self._ensure_default_shell_session_id(client)
                try:
                    output, exit_code, status, retired = self._exec_shell(
                        client,
                        command,
                        session_id=session_id,
                        timeout=effective_timeout,
                    )
                    if retired:
                        self._recovery_session_id = None
                except httpx.TransportError as exc:
                    session_id = self._recovery_session_id
                    self._recovery_session_id = None
                    self._default_shell_corrupted = True
                    if session_id is not None:
                        self._cleanup_session_best_effort(
                            client,
                            session_id,
                            context="default shell after transport failure",
                            request_options=self._bounded_cleanup_request_options(),
                        )
                    return self._transport_failure_error(exc, effective_timeout)
                except ApiError as error:
                    if not self._is_missing_shell_session_error(error):
                        raise
                    logger.warning("Default sandbox shell session is missing; recreating it once")
                    self._default_shell_corrupted = True
                    self._recovery_session_id = None
                    try:
                        output, exit_code, status, self._recovery_session_id = self._rotate_and_retry_shell(
                            client,
                            command,
                            context="default shell after missing session",
                            timeout=effective_timeout,
                        )
                    except httpx.TransportError as exc:
                        return self._transport_failure_error(exc, effective_timeout)

                if self._is_session_invalidating_shell_status(status):
                    session_id = self._recovery_session_id
                    self._recovery_session_id = None
                    # HartMesh's default shell has an explicit session id, so a
                    # session that its own per-call abort ended is replaced on
                    # the next command, as a scoped session is. Upstream fences
                    # it because its implicit shell cannot be cleaned up by id;
                    # here that fence is kept only for a cleanup that failed.
                    stopped = status == "terminated" and isinstance(output, _StoppedByAbort)
                    if not stopped:
                        self._default_shell_corrupted = True
                    if session_id is not None:
                        if status == "terminated":
                            cleanup_context = "default shell after terminal session loss"
                        elif status == "no_change_timeout":
                            cleanup_context = "default shell after ambiguous no-change timeout"
                        else:
                            cleanup_context = "default shell after unexpected status"
                        cleaned = self._cleanup_session_best_effort(
                            client,
                            session_id,
                            context=cleanup_context,
                            request_options=self._bounded_cleanup_request_options(),
                        )
                        if stopped and not cleaned:
                            self._default_shell_corrupted = True

                return self._render_shell_output(
                    output,
                    exit_code,
                    status=status,
                    timeout=effective_timeout,
                )
            except Exception as e:
                logger.error(f"Failed to execute command in sandbox: {e}")
                return f"Error: {e}"

    def _execute_with_env(
        self,
        command: str,
        env: dict[str, str],
        timeout: float,
        *,
        scope_lock_held: bool = False,
    ) -> str:
        """Execute a command with per-call environment variables injected.

        The persistent-shell ``shell.exec_command`` API has no env parameter, so
        injected commands use the ``bash.exec`` API which accepts per-command env.
        If ``scope_lock_held`` is True, the caller must hold the registered
        per-scope execution lock through this call, including recovery retries;
        see ``_run_bash_exec`` for the drain contract.
        Each call creates an explicit transient session and closes it after the
        command, so injected request-scoped secrets are scoped to this command,
        never persist across calls, and do not consume the server's session
        capacity after completion. Secret values travel in the structured
        ``env`` field, never in the command string.

        Trade-off of the fresh-session choice: consecutive env-bearing bash calls
        within the same skill do not share session state (cwd, sourced venv,
        exported variables). This mirrors the LocalSandbox model (each call is a
        fresh subprocess) and is intentional — a shared session_id would let
        request-scoped secrets ride the session env into later commands, which the
        SDK does not contractually forbid. Skills that need setup must fold it into
        a single command (e.g. ``cd /mnt/user-data/workspace && source .venv/bin/activate && python run.py``).

        Images older than all-in-one-sandbox 1.9.x have no ``/v1/bash/*`` routes;
        there is no fallback on the legacy shell path that would keep the secret
        values out of the command string, so the only safe behaviour is to fail
        fast with an actionable error (#3921).
        """
        if not scope_lock_held:
            # Keep the exact admission token through recovery decisions/retries.
            with self._bash_command_locks(self._lock):
                return self._execute_with_env(command, env, timeout, scope_lock_held=True)
        if self._bash_exec_unsupported:
            return _BASH_EXEC_UNSUPPORTED_ERROR
        output, _ = self._run_bash_exec(command, env, timeout, scope_lock_held=scope_lock_held)
        return output

    def _render_bash_output(self, stdout, stderr, exit_code, status, timeout) -> tuple[str, str | None]:
        output = stdout
        if stderr:
            output += f"\nStd Error:\n{stderr}" if output else stderr
        self._check_command_output(output, exit_code, status)

        if status == "timed_out":
            notice = self._format_timeout_notice(timeout)
            output = f"{output}\n{notice}" if output else notice
            return f"{output}\nExit Code: 124", status

        if status == "killed":
            notice = "Command was killed before completion."
            output = f"{output}\n{notice}" if output else notice
            return output, status

        if status == "running":
            self._mark_command_outcome_uncertain()
            notice = f"Error: Sandbox command returned a non-terminal running status; command outcome is unknown and was not retried. {_CHECK_COMMAND_EFFECTS}"
            output = f"{output}\n{notice}" if output else notice
            return output, status

        if status not in (None, "completed"):
            self._mark_command_outcome_uncertain()
            notice = self._unexpected_status_notice(status)
            output = f"{output}\n{notice}" if output else notice
            return output, status

        if exit_code not in (0, None):
            # Mirror LocalSandbox: keep the actual shell status in the
            # output text (acceptance-checklist evidence).
            output = f"{output}\nExit Code: {exit_code}" if output else f"Command exited with code {exit_code}"
        return output if output else "(no output)", status

    def _run_owned_bash(self, command, env, timeout, scope):
        scope.check()
        session_id = self._create_bash_session(self._client)
        started = time.monotonic()
        try:
            prepared = f"exec < /dev/null\nexport {COMMAND_OWNER_ENV}={scope.token}\n{command}"
            response = self._command_receipt(self._client.bash.exec, command=prepared, session_id=session_id, env=env, async_mode=True, hard_timeout=timeout, request_options=self._bounded_cleanup_request_options())
            initial = response.data if response else None
            command_id = getattr(initial, "command_id", None)
            if not command_id:
                self._command_cleanup_failed = True
                raise _UnreadableCommandReceipt("AIO did not return the bash command identity")
            stdout, stderr = [], []
            offset = stderr_offset = 0
            while True:
                if scope.cancelled.is_set():
                    self._stop_owned_processes(scope)
                    raise CommandScopeCancelled("Sandbox execution was cancelled")
                if time.monotonic() - started >= timeout:
                    self._command_receipt(self._client.bash.kill, accepted=True, require_data=False, session_id=session_id, signal="SIGKILL", request_options=self._bounded_cleanup_request_options())
                    return self._render_bash_output("".join(stdout), "".join(stderr), 124, "timed_out", timeout)
                response = self._command_receipt(
                    self._client.bash.output,
                    accepted=True,
                    session_id=session_id,
                    command_id=command_id,
                    offset=offset,
                    stderr_offset=stderr_offset,
                    wait=True,
                    wait_timeout=1,
                    request_options=self._bounded_cleanup_request_options(),
                )
                data = response.data
                command_info = getattr(data, "command", None)
                if command_info is None:
                    self._command_cleanup_failed = True
                    raise _UnreadableCommandReceipt("AIO bash command result is unavailable")
                stdout.append(data.stdout or "")
                stderr.append(data.stderr or "")
                status = command_info.status
                if scope.cancelled.is_set():
                    continue
                if status != "running":
                    return self._render_bash_output("".join(stdout), "".join(stderr), command_info.exit_code, status, timeout)
                if (data.stdout and data.offset is None) or (data.stderr and data.stderr_offset is None):
                    self._command_cleanup_failed = True
                    raise _UnreadableCommandReceipt("AIO bash output position is unavailable")
                # Empty polls may omit offsets; retain the last known positions.
                offset = data.offset if data.offset is not None else offset
                stderr_offset = data.stderr_offset if data.stderr_offset is not None else stderr_offset
        finally:
            self._cleanup_bash_session_best_effort(self._client, session_id)

    def _run_bash_exec(
        self,
        command: str,
        env: dict[str, str],
        timeout: float,
        *,
        scope_lock_held: bool = False,
    ) -> tuple[str, str | None]:
        """Single bash.exec invocation in an explicitly released fresh session.

        ``scope_lock_held=True`` requires the caller to hold its registered
        ``_ScopedShellSession.lock`` and a Bash permit for this entire invocation. Release/close
        join that lock to drain work before detaching the client; the shared
        lock is skipped only under this precondition.
        """
        scope = current_command_scope(self)
        # Scoped callers already hold their registered execution lock, which
        # close() and release_command_scope() drain before detaching the client.
        # Unscoped calls retain the shared lock for that lifecycle guarantee.
        with nullcontext() if scope_lock_held else self._bash_command_locks(self._lock):
            for attempt in range(2):
                session_id: str | None = None
                try:
                    if scope is not None:
                        return self._run_owned_bash(command, env, timeout, scope)
                    session_id = self._create_bash_session(self._client)
                    # The abort token rides the structured env, where the
                    # secrets already are, rather than the command string.
                    # Counting this call is what makes it abortable at all.
                    token = f"df-{uuid.uuid4().hex}"
                    with self._command_in_flight(None, token):
                        result = self._command_receipt(
                            self._client.bash.exec,
                            # /v1/bash keeps a subprocess stdin pipe open for writes.
                            # This fresh, released session is non-interactive, so close
                            # its default input before running the original script.
                            # Explicit pipes/heredocs/files still override fd0. A plain
                            # prefix keeps top-level parsing (aliases/extglob) and never
                            # appends a delimiter that a trailing backslash can consume.
                            # Do not apply exec to the persistent PTY transport above.
                            command=f"{_bash_command_prefix(token)}\n{command}",
                            session_id=session_id,
                            env={**env, ABORT_TOKEN_ENV: token},
                            hard_timeout=timeout,
                            request_options=self._command_request_options(timeout),
                        )
                    data = result.data if result else None
                    return self._render_bash_output(getattr(data, "stdout", None) or "", getattr(data, "stderr", None) or "", getattr(data, "exit_code", None), getattr(data, "status", None), timeout)
                except httpx.TransportError as exc:
                    return self._transport_failure_error(exc, timeout), "transport_timeout"
                except ApiError as e:
                    if self._is_missing_shell_session_error(e):
                        if attempt == 0:
                            logger.warning("Transient bash.exec session disappeared; retrying once")
                            continue
                        logger.error("Failed to execute command with injected env: bash.exec session disappeared after retry")
                        return "Error: bash.exec session disappeared after retry", None
                    if e.status_code == 404:
                        self._bash_exec_unsupported = True
                        logger.error("Sandbox %s does not support bash.exec (/v1/bash/exec returned 404); env-bearing commands are unavailable until the sandbox image is upgraded to all-in-one-sandbox >= 1.9.3", self.id)
                        return _BASH_EXEC_UNSUPPORTED_ERROR, None
                    logger.error(f"Failed to execute command with injected env in sandbox: {e}")
                    return f"Error: {e}", None
                except Exception as e:
                    logger.error(f"Failed to execute command with injected env in sandbox: {e}")
                    return f"Error: {e}", None
                finally:
                    if session_id is not None:
                        self._cleanup_bash_session_best_effort(self._client, session_id)
            return "Error: bash.exec session disappeared after retry", None

    def read_file(
        self,
        path: str,
        start_line: int | None = None,
        end_line: int | None = None,
    ) -> str:
        """Read the content of a file in the sandbox.

        A full read returns line endings as stored. A ranged read ends lines
        only at ``"\\n"``, drops the ``"\\r"`` characters that end a line and
        joins the selected lines with ``"\\n"``, as ``LocalSandbox.read_file``
        does.

        Args:
            path: The absolute path of the file to read.
            start_line: Optional starting line number (1-indexed, inclusive).
            end_line: Optional ending line number (1-indexed, inclusive).

        Returns:
            The content of the file, or an ``Error: ...`` string.

        Raises:
            OSError: If the file is larger than the download limit.
        """
        unreadable = f"Error: file not found or unreadable: {path}"
        try:
            # /v1/file/read turns every line ending into "\n", so str_replace
            # wrote a CRLF file back as LF, and its line ranges also end at a
            # bare "\r", \f and Unicode separators. The download route returns
            # the stored bytes. No self._lock: it would make a read wait for a
            # running shell command, and a read cut off by close() still ends
            # in an error result below.
            content = read_download_stream(self._client.file.download_file(path=path), _MAX_DOWNLOAD_SIZE, path).decode("utf-8")
        except ApiError as e:
            if e.status_code in (400, 404):
                # 404 is a missing file, an expected outcome because
                # ReadBeforeWrite probes every new-file write; 400 is a
                # directory. Log quietly and return a model-actionable result.
                logger.debug("Sandbox read_file of %r returned HTTP %s", path, e.status_code)
                # An endpoint or proxy can also answer 404, and images word a
                # missing file differently. Trust the known answer for this
                # exact path; otherwise ask the sandbox itself.
                body = e.body
                missing = e.status_code == 404 and ((isinstance(body, dict) and body.get("success") is False and body.get("message") == f"File does not exist: {path}") or self._confirms_absence(path))
                return SandboxReadFailure(unreadable, e, missing=missing, local_notice=True)
            logger.error("Failed to read file %r in sandbox: HTTP %s", path, e.status_code)
            return SandboxReadFailure(f"Error: failed to read {path} (HTTP {e.status_code})", e)
        except httpx.RemoteProtocolError as e:
            # The server sends the response headers before it opens the file,
            # so a file it may not read (e.g. root-owned) ends the body early.
            logger.warning("Sandbox read_file of %r ended early (%s)", path, type(e).__name__)
            return SandboxReadFailure(unreadable, e, local_notice=True)
        except UnicodeDecodeError as e:
            logger.debug("Sandbox read_file of %r is not UTF-8 text", path)
            return SandboxReadFailure(unreadable, e, local_notice=True)
        except OSError as e:
            if e.errno == errno.EFBIG:
                # Raise instead of returning an error string: str_replace
                # would replace text inside the string and write it over the
                # file whenever old_str happens to occur in it.
                raise OSError(errno.EFBIG, f"File is larger than {_MAX_DOWNLOAD_SIZE // (1024 * 1024)} MB; read part of it with bash (head, tail or sed -n)", path) from None
            logger.error("Sandbox read_file failed for %r (%s)", path, type(e).__name__)
            return SandboxReadFailure(unreadable, e, local_notice=True)
        except Exception as e:
            logger.error("Sandbox read_file failed for %r (%s)", path, type(e).__name__)
            return SandboxReadFailure(unreadable, e, local_notice=True)
        if start_line is None and end_line is None:
            return content
        return slice_file_lines(content, start_line, end_line)

    def _confirms_absence(self, path: str) -> bool:
        """Whether the sandbox proves that nothing has *path*.

        Anything short of the script's own proof, a failed or interrupted
        command included, is False: the path may hold a file nobody can read.
        """
        token = uuid.uuid4().hex
        timeout = self._LIST_DIR_TIMEOUT_SECONDS
        with self._lock:
            client = self._client
            session_id: str | None = None
            data = None
            invalid = True
            try:
                session_id = self._ensure_default_shell_session_id(client)
                result = client.shell.exec_command(
                    id=session_id,
                    command=f"sh -c {shlex.quote(CONFIRM_ABSENT_SCRIPT)} absent {shlex.quote(path)} {token}",
                    no_change_timeout=self._effective_no_change_timeout(timeout),
                    hard_timeout=timeout,
                    request_options=self._command_request_options(timeout),
                )
                data = result.data if result else None
                invalid = self._is_session_invalidating_shell_status(getattr(data, "status", None))
            except ApiError as exc:
                invalid = self._is_missing_shell_session_error(exc)
                logger.warning("Sandbox could not confirm that a file is absent: HTTP %s", exc.status_code)
            except Exception as exc:
                logger.warning("Sandbox could not confirm that a file is absent (%s)", type(exc).__name__)
            if invalid and session_id is not None:
                # As in list_dir: do not reuse a shell in an unknown state.
                self._default_shell_corrupted = True
                self._recovery_session_id = None
                self._cleanup_session_best_effort(client, session_id, context="absence check", request_options=self._bounded_cleanup_request_options())
        if data is None or getattr(data, "status", None) not in (None, "completed") or getattr(data, "exit_code", None) not in (None, 0):
            return False
        return f"{token}:missing" in (getattr(data, "output", None) or "").splitlines()

    def download_file(self, path: str, *, max_bytes: int | None = None) -> bytes:
        """Download file bytes from the sandbox.

        Raises:
            PermissionError: If the path contains '..' traversal segments or is
                outside ``VIRTUAL_PATH_PREFIX``.
            OSError: If the file cannot be retrieved from the sandbox.
        """
        limit = download_limit(max_bytes, _MAX_DOWNLOAD_SIZE)
        # Reject path traversal before sending to the container API.
        # LocalSandbox gets this implicitly via _resolve_path;
        # here the path is forwarded verbatim so we must check explicitly.
        normalised = path.replace("\\", "/")
        for segment in normalised.split("/"):
            if segment == "..":
                logger.error(f"Refused download due to path traversal: {path}")
                raise PermissionError(f"Access denied: path traversal detected in '{path}'")

        stripped_path = normalised.lstrip("/")
        allowed_roots = getattr(self, "_download_roots", (VIRTUAL_PATH_PREFIX,))
        if not any(stripped_path == root.lstrip("/") or stripped_path.startswith(root.lstrip("/") + "/") for root in allowed_roots):
            logger.error("Refused download outside allowed directory: path=%s, allowed_roots=%s", path, allowed_roots)
            raise PermissionError(f"Access denied: path must be under an admitted download root: '{path}'")

        # Keep the lock through iteration and stream cleanup: the SDK iterator
        # opens its HTTP response lazily, and close() detaches this client under
        # the same lock before closing its pooled connections. Request-level
        # concurrency does not make a download safe against concurrent close.
        with self._lock:
            try:
                stream = self._client.file.download_file(path=path)
                return read_download_stream(stream, limit, path)
            except OSError:
                raise
            except Exception as e:
                logger.error(f"Failed to download file in sandbox: {e}")
                raise OSError(f"Failed to download file '{path}' from sandbox: {e}") from e

    def list_dir(self, path: str, max_depth: int = 2) -> list[str]:
        """List the contents of a directory in the sandbox.

        Args:
            path: The absolute path of the directory to list.
            max_depth: The maximum depth to traverse. Default is 2.

        Returns:
            The contents of the directory.
        """
        resolved = path
        user_data = is_user_data_path(resolved)
        timeout = self._LIST_DIR_TIMEOUT_SECONDS
        with self._lock:
            client = self._client
            session_id: str | None = None
            try:
                session_id = self._ensure_default_shell_session_id(client)

                kwargs = {
                    "command": remote_list_dir_command(resolved, max_depth, user_data=user_data),
                    "no_change_timeout": self._effective_no_change_timeout(timeout),
                    "hard_timeout": timeout,
                    "request_options": self._command_request_options(timeout),
                }
                if session_id is not None:
                    kwargs["id"] = session_id

                result = client.shell.exec_command(**kwargs)
            except httpx.TransportError as exc:
                # The response never arrived, so we cannot tell whether ``find``
                # is still running on the targeted shell generation. Fence that
                # generation and replay nothing. Local recovery ownership is
                # dropped before the cleanup attempt, so a failed cleanup can
                # never leave the ambiguous session reusable.
                self._default_shell_corrupted = True
                if session_id is not None:
                    self._recovery_session_id = None
                    self._cleanup_session_best_effort(
                        client,
                        session_id,
                        context="list_dir after transport failure",
                        request_options=self._bounded_cleanup_request_options(),
                    )
                logger.error(f"Failed to list directory in sandbox: {exc}")
                reason = "request timed out" if isinstance(exc, httpx.TimeoutException) else "transport failed"
                raise OSError(f"Failed to list directory '{resolved}': {reason}; directory result is unknown") from exc
            except ApiError as exc:
                if self._is_missing_shell_session_error(exc):
                    # The server has lost this generation. Forget it without replaying
                    # the listing; the next call creates a fresh recovery session.
                    self._default_shell_corrupted = True
                    self._recovery_session_id = None
                logger.error(f"Failed to list directory in sandbox: {exc}")
                raise OSError(f"Failed to list directory '{resolved}' in sandbox: {exc}") from exc
            except Exception as e:
                logger.error(f"Failed to list directory in sandbox: {e}")
                raise OSError(f"Failed to list directory '{resolved}' in sandbox: {e}") from e

            data = result.data if result else None
            if data is None:
                raise OSError(f"Failed to list directory '{resolved}' in sandbox: empty response")

            # Only a completed listing is a listing. ``list_dir`` returns
            # ``list[str]`` or raises; it never surfaces a partial ``find`` as
            # the directory's contents.
            status = getattr(data, "status", None)
            if status == "hard_timeout":
                raise TimeoutError(f"Failed to list directory '{resolved}': find timed out after {timeout:g} seconds; directory result may be incomplete")
            if self._is_session_invalidating_shell_status(status):
                # Same contract as an ambiguous transport timeout: fence the
                # generation that actually executed this listing, dropping local
                # recovery ownership before the bounded cleanup attempt.
                self._default_shell_corrupted = True
                if session_id is not None:
                    self._recovery_session_id = None
                    self._cleanup_session_best_effort(
                        client,
                        session_id,
                        context=f"list_dir after ambiguous status {status}",
                        request_options=self._bounded_cleanup_request_options(),
                    )
                raise OSError(f"Failed to list directory '{resolved}' in sandbox: command status '{status}'; directory result is unknown")

            return parse_remote_list_dir_output(
                data.output or "",
                resolved,
                pipeline_exit_code=getattr(data, "exit_code", None),
                user_data=user_data,
            )

    def write_file(self, path: str, content: str, append: bool = False) -> None:
        """Write content to a file in the sandbox.

        Args:
            path: The absolute path of the file to write to.
            content: The text content to write to the file.
            append: Whether to append the content to the file.
        """
        with self._lock:
            try:
                if append:
                    self._client.file.write_file(file=path, content=content, append=True)
                else:
                    self._client.file.write_file(file=path, content=content)
            except Exception as e:
                self._execution_outcome_uncertain.set()
                logger.error(f"Failed to write file in sandbox: {e}")
                raise

    def glob(self, path: str, pattern: str, *, include_dirs: bool = False, max_results: int = 200) -> tuple[list[str], bool]:
        # The server returns canonical entry paths even when the caller spelled
        # the root with ``//`` or ``./``, so scope comparisons use the canonical
        # spelling; the request keeps the caller's path.
        root_path = normalize_sandbox_path(path) if path else "/"
        # AIO keeps DeerFlow's virtual paths, so the root itself carries the label.
        user_data = is_user_data_path(root_path)
        hard_limit = max(max_results * 4, max_results + 50)
        if include_dirs:
            # ``/v1/file/list`` has no pattern parameter and silently truncates
            # at 10,000 entries BEFORE DeerFlow's ignore rules run, so a search
            # whose match sits behind a large ignored tree (node_modules) came
            # back empty with truncated=false. The in-sandbox ``find`` applies
            # the basename coarse filter and the ignore prune during the walk,
            # so the cap only ever counts real candidates.
            return self._glob_via_find(path, root_path=root_path, pattern=pattern, user_data=user_data, include_dirs=True, max_results=max_results)

        try:
            # A pattern without "/" matches the basename at any depth
            # (``path_matches``), but the endpoint anchors its pattern at the
            # requested root, so ``*.txt`` would only return direct children.
            # Prefixing ``**/`` makes the server walk recursively; the client
            # still filters with the caller's original pattern. A bare ``**``
            # is the same recursive form spelled without a name matcher: the
            # endpoint returns nothing for it, so ask for ``**/*`` instead.
            if "/" in pattern:
                server_pattern = pattern
            elif pattern == "**":
                server_pattern = "**/*"
            else:
                server_pattern = f"**/{pattern}"
            result = self._client.file.glob_files(
                path=path,
                pattern=server_pattern,
                files_only=True,
                include_hidden=True,
                include_metadata=False,
                max_results=hard_limit,
            )
        except ApiError as error:
            if error.status_code != 404:
                raise
            # Images that predate /v1/file/glob still serve the typed listing
            # endpoint, but that listing has the same silent 10,000-entry cap
            # and no pattern parameter, so it cannot be trusted for a search.
            # Run the search inside the sandbox instead: ``find`` walks with
            # the basename coarse filter and the ignore prune, transfers only
            # candidate files, and reports truncation honestly via head+SIGPIPE.
            return self._glob_via_find(path, root_path=root_path, pattern=pattern, user_data=user_data, include_dirs=False, max_results=max_results)

        entries = result.data.files if result.data and result.data.files else []
        matches, truncated = self._glob_matches(
            entries,
            root_path=root_path,
            pattern=pattern,
            user_data=user_data,
            include_dirs=False,
            max_results=max_results,
        )
        # The server cap can truncate before the ignore filter runs, so its flag
        # is conservative evidence of an incomplete result on its own.
        return matches, truncated or bool(result.data and result.data.truncated)

    def _glob_via_find(
        self,
        path: str,
        *,
        root_path: str,
        pattern: str,
        user_data: bool,
        include_dirs: bool,
        max_results: int,
    ) -> tuple[list[str], bool]:
        """Search inside the sandbox with ``find`` and filter client-side.

        Used for the ``include_dirs`` listing and for images whose
        ``/v1/file/glob`` is absent (404). ``find`` applies the basename coarse
        filter and the ignore prune during the walk, so unrelated files and
        whole ignored trees never reach the client and never consume the cap.
        The client still re-applies :func:`path_matches` and the ignore rules,
        so the result matches the local walk exactly. Truncation is detected by
        asking ``head`` for one line past the candidate budget, never silently
        dropped.

        Newline-in-filename limitation: ``find -print`` is newline-delimited, so
        a file whose name contains ``\\n`` is split into fragments the client
        matcher rejects, and every fragment consumes a line of the candidate
        budget — a tree dense with such names can therefore push ordinary
        matches past the budget and report the search truncated. This is the
        same line-delimited channel that ``list_dir`` and the remote ``grep``
        use; the transport cannot carry NUL on this path (the HTTP shell strips
        it), so the limitation is shared and documented rather than patched with
        an encoding layer whose own quoting would be a new failure mode. Results
        are never silently wrong: an affected search reports ``truncated=True``.
        """
        timeout = self._LIST_DIR_TIMEOUT_SECONDS
        # The candidate budget absorbs the entries the client will reject after
        # the basename coarse filter (directories on the way to a match, names
        # the anchored pattern excludes), matching the server-side glob_files
        # hard_limit. ``head`` asks for one line past it so the parser can tell
        # an exact fit from a truncated search without relying on SIGPIPE.
        candidate_budget = max(max_results * 4, max_results + 50)
        head_lines = candidate_budget + 1
        with self._lock:
            client = self._client
            session_id: str | None = None
            try:
                session_id = self._ensure_default_shell_session_id(client)
                command = remote_list_dir_command(
                    path,
                    None,
                    limit=head_lines,
                    user_data=user_data,
                    name_glob=_pattern_name_glob(pattern),
                    files_only=not include_dirs,
                    glob=pattern,
                )
                kwargs = {
                    "command": command,
                    "no_change_timeout": self._effective_no_change_timeout(timeout),
                    "hard_timeout": timeout,
                    "request_options": self._command_request_options(timeout),
                }
                if session_id is not None:
                    kwargs["id"] = session_id
                result = client.shell.exec_command(**kwargs)
            except httpx.TransportError as exc:
                self._default_shell_corrupted = True
                if session_id is not None:
                    self._recovery_session_id = None
                    self._cleanup_session_best_effort(client, session_id, context="glob after transport failure", request_options=self._bounded_cleanup_request_options())
                logger.error(f"Failed to glob in sandbox: {exc}")
                reason = "request timed out" if isinstance(exc, httpx.TimeoutException) else "transport failed"
                raise OSError(f"Failed to glob '{path}': {reason}; result is unknown") from exc
            except ApiError as exc:
                if self._is_missing_shell_session_error(exc):
                    self._default_shell_corrupted = True
                    self._recovery_session_id = None
                logger.error(f"Failed to glob in sandbox: {exc}")
                raise OSError(f"Failed to glob '{path}' in sandbox: {exc}") from exc
            except Exception as e:
                logger.error(f"Failed to glob in sandbox: {e}")
                raise OSError(f"Failed to glob '{path}' in sandbox: {e}") from e

            data = result.data if result else None
            if data is None:
                raise OSError(f"Failed to glob '{path}' in sandbox: empty response")
            status = getattr(data, "status", None)
            if status == "hard_timeout":
                raise TimeoutError(f"Failed to glob '{path}': find timed out after {timeout:g} seconds; result may be incomplete")
            if self._is_session_invalidating_shell_status(status):
                self._default_shell_corrupted = True
                if session_id is not None:
                    self._recovery_session_id = None
                    self._cleanup_session_best_effort(client, session_id, context=f"glob after ambiguous status {status}", request_options=self._bounded_cleanup_request_options())
                raise OSError(f"Failed to glob '{path}' in sandbox: command status '{status}'; result is unknown")

            entries, find_truncated = parse_remote_find_output(
                data.output or "",
                path,
                limit=head_lines,
                pipeline_exit_code=getattr(data, "exit_code", None),
            )
        matches, match_truncated = self._glob_matches(
            entries,
            root_path=root_path,
            pattern=pattern,
            user_data=user_data,
            include_dirs=include_dirs,
            max_results=max_results,
        )
        return matches, find_truncated or match_truncated

    def _glob_matches(
        self,
        entries: list,
        *,
        root_path: str,
        pattern: str,
        user_data: bool,
        include_dirs: bool,
        max_results: int,
    ) -> tuple[list[str], bool]:
        matches: list[str] = []
        root_prefix = root_path if root_path == "/" else f"{root_path}/"
        for entry in entries:
            entry_path = entry if isinstance(entry, str) else entry.path
            if not include_dirs and getattr(entry, "is_directory", False):
                continue
            entry_key = normalize_sandbox_path(entry_path)
            if entry_key != root_path and not entry_key.startswith(root_prefix):
                continue
            if should_ignore_path_under_root(entry_key, root_path, glob=pattern, user_data=user_data):
                continue
            rel_path = entry_key[len(root_path) :].lstrip("/")
            if not rel_path:
                continue
            if path_matches(pattern, rel_path):
                matches.append(entry_path)
                # Look one match past the cap before deciding. Returning on
                # the max-th match cannot tell a listing that held exactly
                # ``max_results`` from one that held more, so an exhausted
                # listing was reported as truncated; it also returned a match
                # for ``max_results=0``. The grep path and the shared
                # ``parse_remote_search_output`` path decide the same way.
                if len(matches) > max_results:
                    return matches[:max_results], True
        return matches, False

    def grep(
        self,
        path: str,
        pattern: str,
        *,
        glob: str | None = None,
        literal: bool = False,
        case_sensitive: bool = False,
        max_results: int = 100,
    ) -> tuple[list[GrepMatch], bool]:
        import re as _re

        regex_source = _re.escape(pattern) if literal else pattern
        # Validate the pattern locally so an invalid regex raises re.error
        # (caught by grep_tool's except re.error handler) rather than a
        # generic remote API error.
        _re.compile(regex_source, 0 if case_sensitive else _re.IGNORECASE)
        total_cap = max(max_results * 4, max_results + 50)
        grep_kwargs = {
            "path": path,
            "pattern": pattern,
            "case_insensitive": not case_sensitive,
            "fixed_strings": literal,
            "max_results": total_cap,
            "max_file_size": "1M",
            "recursive": True,
        }
        if glob is not None:
            # The server applies its own repository filter and never reports a
            # match it skipped, so the caller's explicit glob must reach it.
            # ``include`` matches basenames (the SDK documents the parameter
            # with ``*.py``-style examples), so pass the basename portion as a
            # coarse pre-filter; ``path_matches`` below enforces the directory
            # scope, the same split E2B uses.
            include_pattern = glob.rstrip("/").rsplit("/", 1)[-1] or glob
            grep_kwargs["include"] = [include_pattern]
        result = self._client.file.grep_files(**grep_kwargs)
        data = result.data
        provider_matches = data.matches if data and data.matches else []
        root = normalize_sandbox_path(path) if path else "/"
        root_prefix = root if root == "/" else f"{root}/"
        user_data = is_user_data_path(root)

        matches: list[GrepMatch] = []
        truncated = bool(data and data.truncated)
        for match in provider_matches:
            file_path = match.file
            file_key = normalize_sandbox_path(file_path)
            if should_ignore_path_under_root(file_key, root, glob=glob, user_data=user_data):
                continue
            if file_key == root:
                rel_path = file_key.rsplit("/", 1)[-1]
            elif file_key.startswith(root_prefix):
                rel_path = file_key[len(root_prefix) :]
            else:
                continue
            if glob is not None and not path_matches(glob, rel_path):
                continue
            matches.append(
                GrepMatch(
                    path=file_path,
                    line_number=match.line_number,
                    line=truncate_line(match.line_content),
                )
            )
            # Look one match past the cap before deciding, as ``glob`` above
            # does. Returning on the ``max_results``-th match cannot tell a
            # search that held exactly that many from one that held more, so an
            # exhausted search was reported as truncated.
            if len(matches) > max_results:
                return matches[:max_results], True

        return matches, truncated

    def update_file(self, path: str, content: bytes) -> None:
        """Update a file with binary content in the sandbox.

        Args:
            path: The absolute path of the file to update.
            content: The binary content to write to the file.
        """
        with self._lock:
            try:
                base64_content = base64.b64encode(content).decode("utf-8")
                self._client.file.write_file(file=path, content=base64_content, encoding="base64")
            except Exception as e:
                self._execution_outcome_uncertain.set()
                logger.error(f"Failed to update file in sandbox: {e}")
                raise
