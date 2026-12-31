"""Cancelling a run must stop the command the sandbox is running, not only the graph.

Before this, ``run_sync_lifecycle_operation`` waited for the worker thread that
``asyncio.to_thread`` cannot interrupt, so a cancelled run's bash call ran to
its natural end: on a deployment an operator turned an account off while its
``sleep 541`` was in flight and the sandbox process, and the stream, ran on for
another 537 s. The sandbox now carries an abort hook, the tool wrapper calls it
on cancellation, and the drain that follows returns as soon as the command dies.

The local cases run real processes and assert real pids are gone; the AIO cases
drive a fake client, because the abort it issues is an HTTP call into a
container this suite has no way to start.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
import selectors
import shlex
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from deerflow.sandbox.local.local_sandbox import LocalSandbox
from deerflow.sandbox.sandbox import ABORT_TOKEN_ENV

posix_only = pytest.mark.skipif(os.name == "nt", reason="POSIX process-group semantics")
linux_proc_only = pytest.mark.skipif(not Path("/proc/self/environ").exists(), reason="requires Linux /proc environ")


def _wait_for_file(path: Path, *, timeout: float = 10.0) -> str:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.exists():
            text = path.read_text().strip()
            if text:
                return text
        time.sleep(0.05)
    raise AssertionError(f"{path} never appeared")


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _wait_until_gone(pid: int, *, timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _alive(pid):
            return True
        time.sleep(0.05)
    return False


def _run_in_thread(sandbox: LocalSandbox, command: str, *, timeout: float = 300) -> tuple[threading.Thread, list[str]]:
    """Start a long command and return once the sandbox has recorded it.

    The process runs a moment before it is recorded, so a file the command
    writes does not show that an abort would count it.
    """
    output: list[str] = []
    recorded = len(sandbox._running_commands)
    thread = threading.Thread(
        target=lambda: output.append(sandbox.execute_command(command, timeout=timeout)),
        daemon=True,
    )
    thread.start()
    deadline = time.monotonic() + 10
    while len(sandbox._running_commands) == recorded:
        assert time.monotonic() < deadline, "the sandbox never recorded the command"
        time.sleep(0.01)
    return thread, output


# ── The local sandbox, with real processes ──────────────────────────────


@posix_only
def test_abort_kills_the_running_command_and_its_background_child(tmp_path):
    """The foreground shell and a job it backgrounded both die, and the call returns."""
    shell_pid_file = tmp_path / "shell.pid"
    child_pid_file = tmp_path / "child.pid"
    sandbox = LocalSandbox("t")
    thread, _ = _run_in_thread(
        sandbox,
        f"echo $$ > {shell_pid_file}; sleep 300 & echo $! > {child_pid_file}; wait",
    )
    shell_pid = int(_wait_for_file(shell_pid_file))
    child_pid = int(_wait_for_file(child_pid_file))

    assert sandbox.abort_running_commands() == 1

    thread.join(timeout=15)
    assert not thread.is_alive(), "the command call must return once its process is killed"
    assert _wait_until_gone(shell_pid), "the command's shell is still running"
    assert _wait_until_gone(child_pid), "a job the command backgrounded is still running"


@posix_only
@linux_proc_only
def test_abort_kills_a_child_that_left_the_process_group(tmp_path):
    """``setsid`` escapes the killed process group; the environment token does not.

    A command that detaches its work is the case the operator cares about --
    the point of ending a removed person's run is that nothing of theirs keeps
    writing files or calling out afterwards.
    """
    detached_pid_file = tmp_path / "detached.pid"
    sandbox = LocalSandbox("t")
    thread, _ = _run_in_thread(
        sandbox,
        f"setsid sh -c 'echo $$ > {detached_pid_file}; sleep 300' & sleep 300",
    )
    detached_pid = int(_wait_for_file(detached_pid_file))

    sandbox.abort_running_commands()

    thread.join(timeout=15)
    assert not thread.is_alive()
    assert _wait_until_gone(detached_pid), "a detached child outlived the abort"


@posix_only
@linux_proc_only
@pytest.mark.parametrize("aborted_call", ["stopped", None], ids=["one-call", "whole-sandbox"])
def test_an_abort_between_the_start_and_the_record_reaches_a_detached_child(tmp_path, monkeypatch, aborted_call):
    """A command runs a moment before it is recorded, and a Stop can land there.

    The abort then finds nothing to kill and the command has to end itself,
    detached children included: one of those holds the output pipes, so the
    call a person stopped would sit out the whole pipe drain. A command of
    another call, started after the abort, must not notice any of it.
    """
    from deerflow.sandbox.local import local_sandbox

    detached_pid_file = tmp_path / "detached.pid"
    other_began, go_on, finished = (tmp_path / name for name in ("other-began", "go-on", "finished"))
    sandbox = LocalSandbox("t")
    spawned, release = threading.Event(), threading.Event()
    tokens: list[str] = []
    record = LocalSandbox._track_command_process

    def record_late(process):
        ownership = local_sandbox._COMMAND_OWNER.ownership
        tokens.append(ownership.token)
        if ownership.call_id == "stopped":
            spawned.set()
            release.wait(timeout=20)
        record(process)

    monkeypatch.setattr(LocalSandbox, "_track_command_process", staticmethod(record_late))
    threads = []
    try:
        late = _run_in_call(sandbox, f"setsid sh -c 'echo $$ > {detached_pid_file}; sleep 300' & sleep 300", "stopped")
        threads.append(late)
        assert spawned.wait(timeout=10)
        detached_pid = int(_wait_for_file(detached_pid_file))

        assert sandbox.abort_running_commands(aborted_call) == 0, "the abort must land before the command is recorded"

        # Detached like the stopped one, so only its token tells the two apart.
        waits = f"echo began > {other_began}; for i in $(seq 600); do [ -e {go_on} ] && break; sleep 0.1; done; echo finished > {finished}"
        other = _run_in_call(sandbox, f"setsid sh -c '{waits}' & wait", "other")
        threads.append(other)
        _wait_for_file(other_began)
        release.set()

        # Well under the 20 s the two pipe drains take when a child holds them.
        late.join(timeout=8)
        assert not late.is_alive(), "a detached child kept the stopped call waiting"
        assert _wait_until_gone(detached_pid), "a detached child outlived the abort"
        assert not finished.exists()
        go_on.touch()
        other.join(timeout=10)
        assert finished.exists(), "the stopped command's sweep reached another command"
    finally:
        release.set()
        sandbox.abort_running_commands()
        sandbox._kill_processes_carrying_the_abort_tokens(set(tokens))
        for thread in threads:
            thread.join(timeout=25)


@posix_only
def test_a_command_nobody_stopped_never_scans_the_process_table(monkeypatch):
    """The sweep reads every process's environment; only a stopped command pays for it."""
    sandbox = LocalSandbox("t")
    sweeps: list[set[str]] = []
    monkeypatch.setattr(sandbox, "_kill_processes_carrying_the_abort_tokens", sweeps.append)

    assert "ok" in sandbox.execute_command("echo ok", timeout=10)

    assert sweeps == []


@posix_only
def test_abort_with_nothing_running_reports_nothing_and_is_harmless():
    sandbox = LocalSandbox("t")
    assert sandbox.abort_running_commands() == 0
    assert "ok" in sandbox.execute_command("echo ok", timeout=10)


@posix_only
def test_a_command_started_after_an_abort_runs_normally(tmp_path):
    """The abort ends what was in flight; it does not poison the sandbox."""
    pid_file = tmp_path / "shell.pid"
    sandbox = LocalSandbox("t")
    thread, _ = _run_in_thread(sandbox, f"echo $$ > {pid_file}; sleep 300")
    _wait_for_file(pid_file)
    sandbox.abort_running_commands()
    thread.join(timeout=15)

    assert "after" in sandbox.execute_command("echo after", timeout=10)


@posix_only
def test_abort_kills_every_command_in_flight_on_one_sandbox(tmp_path):
    """One sandbox serves a lead agent and its subagents; a cancel ends all of it."""
    first = tmp_path / "first.pid"
    second = tmp_path / "second.pid"
    sandbox = LocalSandbox("t")
    thread_one, _ = _run_in_thread(sandbox, f"echo $$ > {first}; sleep 300")
    thread_two, _ = _run_in_thread(sandbox, f"echo $$ > {second}; sleep 300")
    first_pid = int(_wait_for_file(first))
    second_pid = int(_wait_for_file(second))

    assert sandbox.abort_running_commands() == 2

    for thread in (thread_one, thread_two):
        thread.join(timeout=15)
        assert not thread.is_alive()
    assert _wait_until_gone(first_pid) and _wait_until_gone(second_pid)


@posix_only
def test_a_command_that_finishes_leaves_nothing_for_a_later_abort_to_kill():
    """The registry must not hold a finished command, or an abort would kill a stranger's pid."""
    sandbox = LocalSandbox("t")
    sandbox.execute_command("echo done", timeout=10)
    assert sandbox.abort_running_commands() == 0


@posix_only
@linux_proc_only
def test_the_token_sweep_never_kills_the_gateway_itself(monkeypatch):
    """One line stands between the sweep and SIGKILLing the process it runs in.

    The Gateway's own environment can carry the variable -- it is inherited by
    anything the deployment was started from, and a test process is proof the
    shape is reachable -- so the sweep skips its own pid explicitly.
    """
    sandbox = LocalSandbox("t")
    token = "df-sweep-must-not-kill-its-own-process"
    monkeypatch.setitem(os.environ, ABORT_TOKEN_ENV, token)

    sandbox._kill_processes_carrying_the_abort_tokens({token})

    assert _alive(os.getpid()), "the sweep killed the process it was running in"


# ── The AIO sandbox, against a fake client ──────────────────────────────


def _is_sweep(command: str) -> bool:
    return "for d in /proc/[0-9]*" in command


class _FakeShell:
    """Records what the sandbox asks the container to do, and how it bounds it."""

    def __init__(self) -> None:
        self.sessions: list[str] = []
        self.cleaned: list[str] = []
        self.commands: list[tuple[str | None, str]] = []
        self.killed: list[str] = []
        self.events: list[tuple[str, str]] = []
        #: The ``request_options`` of every call, in order. An abort request
        #: with no timeout can hang the cancelled call's drain for the client's
        #: whole 600 s command budget, so every one of them is recorded.
        self.request_options: list[dict | None] = []
        self.block = threading.Event()
        #: The id the image's implicit session answers with.
        self.implicit_session_id = "implicit-1"

    def create_session(self, *, id: str | None = None, request_options=None, **kwargs) -> None:  # noqa: A002 - the SDK's parameter name
        self.sessions.append(id)
        self.request_options.append(request_options)

    def cleanup_session(self, session_id: str, request_options=None, **kwargs) -> None:
        self.cleaned.append(session_id)
        self.request_options.append(request_options)
        self.block.set()

    def update_session(self, *, id, request_options=None, **kwargs):  # noqa: A002
        self.request_options.append(request_options)

    def kill_process(self, *, id: str, request_options=None, **kwargs):  # noqa: A002 - the SDK's parameter name
        self.killed.append(id)
        self.events.append(("kill", id))
        self.request_options.append(request_options)
        self.block.set()
        return SimpleNamespace(data=None)

    def exec_command(self, *, command: str, id: str | None = None, request_options=None, **kwargs):  # noqa: A002
        self.commands.append((id, command))
        self.events.append(("exec", command))
        self.request_options.append(request_options)
        if id in self.sessions and not _is_sweep(command) and "read -r p expected" not in command:
            self.block.wait(timeout=30)
        return SimpleNamespace(data=SimpleNamespace(output="", exit_code=0, session_id=id or self.implicit_session_id))


class _FakeBash:
    """The env-bearing path: `bash.exec` on a session the container creates."""

    def __init__(self, shell: _FakeShell) -> None:
        self._shell = shell
        self.calls: list[dict] = []
        self.sessions: list[str] = []

    def create_session(self, *, session_id: str, request_options=None, **kwargs) -> None:
        self.sessions.append(session_id)

    def close_session(self, session_id: str, **kwargs) -> None:
        pass

    def exec(self, *, command: str, env=None, **kwargs):
        self.calls.append({"command": command, "env": env or {}})
        self._shell.block.wait(timeout=30)
        return SimpleNamespace(data=SimpleNamespace(stdout="", stderr=None, exit_code=0))


def _aio_sandbox():
    """A real AioSandbox with a fake client: no HTTP, every code path its own."""
    from deerflow.community.aio_sandbox.aio_sandbox import AioSandbox

    shell = _FakeShell()
    bash = _FakeBash(shell)
    sandbox = AioSandbox("aio-test", base_url="http://sandbox.invalid", home_dir="/home/gem")
    sandbox._client = SimpleNamespace(shell=shell, bash=bash)
    sandbox._snapshot_existing_abort_processes = lambda *_a: frozenset()
    return sandbox, shell, bash


@pytest.mark.parametrize("scan_seconds", [3, 6])
def test_existing_jobs_scan_shares_the_cleanup_budget_without_retry(scan_seconds):
    sandbox, shell, _ = _aio_sandbox()
    del sandbox._snapshot_existing_abort_processes

    def scan(*, command, no_change_timeout, request_options, **kwargs):
        assert _is_sweep(command)
        assert request_options == {"timeout_in_seconds": 5, "max_retries": 0}
        assert no_change_timeout < request_options["timeout_in_seconds"]
        shell.commands.append((kwargs["id"], command))
        if no_change_timeout <= scan_seconds:
            return SimpleNamespace(data=SimpleNamespace(output="DF_ABORT_SNAPSHOT", status="no_change_timeout", exit_code=-1))
        return SimpleNamespace(data=SimpleNamespace(output="DF_ABORT_SNAPSHOT 42:108", status="completed", exit_code=0))

    shell.exec_command = scan
    if scan_seconds == 3:
        assert sandbox._snapshot_existing_abort_processes(sandbox._client, "token") == {(42, 108)}
    else:
        with pytest.raises(RuntimeError, match="Could not identify existing sandbox background jobs"):
            sandbox._snapshot_existing_abort_processes(sandbox._client, "token")
    assert len(shell.commands) == 1
    assert shell.cleaned == shell.sessions == [shell.commands[0][0]]


def _run_in_call(sandbox, command: str, call_id: str, *, env=None) -> threading.Thread:
    """Run one command in the context of one tool call, as the wrapper does."""
    from deerflow.sandbox.sandbox import SANDBOX_COMMAND_CALL

    def body() -> None:
        SANDBOX_COMMAND_CALL.set(call_id)
        sandbox.execute_command(command, env=env)

    thread = threading.Thread(target=body, daemon=True)
    thread.start()
    return thread


def _wait_for(predicate, *, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("the container was never asked to run anything")


class _ProcessShell:
    """A small shell transport using real Bash, including its kill semantics.

    An omitted id creates a new session, as the AIO API does. Killing only a
    foreground child lets Bash execute the rest of the submitted command.
    """

    def __init__(self, child_file: Path):
        self.processes = {}
        self.commands = []
        self.child_file = child_file

    def create_session(self, *, id=None, **kwargs):  # noqa: A002
        session_id = id or str(uuid.uuid4())
        self.processes[session_id] = subprocess.Popen(
            ["bash", "--noprofile", "--norc"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        return SimpleNamespace(data=SimpleNamespace(session_id=session_id))

    def exec_command(self, *, command, id=None, **kwargs):  # noqa: A002
        from agent_sandbox.core.api_error import ApiError

        if id is None:
            id = self.create_session().data.session_id  # noqa: A001
        self.commands.append((id, command))
        process = self.processes[id]
        delimiter = uuid.uuid4().hex
        try:
            process.stdin.write(f'{command}\nprintf "\\n{delimiter}:%d\\n" "$?"\n'.encode())
            process.stdin.flush()
            output = b""
            with selectors.DefaultSelector() as selector:
                selector.register(process.stdout, selectors.EVENT_READ)
                deadline = time.monotonic() + 15
                while time.monotonic() < deadline:
                    if not selector.select(timeout=0.1):
                        continue
                    chunk = os.read(process.stdout.fileno(), 65536)
                    if not chunk:
                        break
                    output += chunk
                    if f"{delimiter}:".encode() in output and output.endswith(b"\n"):
                        content, code = output.decode().rsplit(f"{delimiter}:", 1)
                        return SimpleNamespace(
                            success=True,
                            data=SimpleNamespace(
                                output=content,
                                exit_code=int(code),
                                session_id=id,
                                status="completed",
                            ),
                        )
        except BrokenPipeError:
            pass
        raise ApiError(status_code=404, body={"message": "Shell session not found"})

    def update_session(self, **kwargs):
        pass

    def kill_process(self, *, id, **kwargs):  # noqa: A002
        # AIO kills the foreground process rather than the interactive shell.
        if self.processes[id].poll() is None and self.child_file.exists():
            with contextlib.suppress(ProcessLookupError):
                os.kill(int(self.child_file.read_text()), 9)
        return SimpleNamespace(success=True, data=SimpleNamespace(status="terminated"))

    def cleanup_session(self, session_id, **kwargs):
        process = self.processes[session_id]
        if process.poll() is None:
            process.kill()
        process.wait(timeout=5)
        return SimpleNamespace(success=True, data={"session_id": session_id})


@linux_proc_only
@posix_only
@pytest.mark.parametrize("control", ["parent", "descendants"])
@pytest.mark.parametrize("signal_rc", [0, 1])
def test_aio_abort_sweep_reports_its_still_live_target(control, signal_rc):
    from deerflow.community.aio_sandbox.aio_sandbox import _abort_shell_command, _abort_sweep_command, _shell_identity_path

    token = f"df-test-{uuid.uuid4().hex}"
    marker = Path(_shell_identity_path(token))
    sleeper = subprocess.Popen(["sleep", "30"], env={**os.environ, ABORT_TOKEN_ENV: token})
    try:
        ticks = Path(f"/proc/{sleeper.pid}/stat").read_text().rsplit(") ", 1)[1].split()[19]
        marker.write_text(f"{sleeper.pid} {ticks}\n")
        script = _abort_shell_command(token) if control == "parent" else _abort_sweep_command(token, protected_processes=frozenset())
        # This control shell acknowledges or refuses a signal without delivering it.
        result = subprocess.run(["sh", "-c", f"kill() {{ return {signal_rc}; }}; {script}"], capture_output=True, timeout=10)
        assert result.returncode != 0
        assert sleeper.poll() is None
        sleeper.terminate()
        sleeper.wait(timeout=5)
        assert subprocess.run(["sh", "-c", script], capture_output=True, timeout=10).returncode == 0
    finally:
        sleeper.kill()
        sleeper.wait(timeout=5)
        marker.unlink(missing_ok=True)


@linux_proc_only
@posix_only
def test_aio_parent_control_distinguishes_unreadable_and_reused_identities():
    from deerflow.community.aio_sandbox.aio_sandbox import _abort_shell_command, _shell_identity_path

    token = f"df-test-{uuid.uuid4().hex}"
    marker = Path(_shell_identity_path(token))
    script = _abort_shell_command(token)
    sleeper = subprocess.Popen(["sleep", "30"])
    try:
        marker.write_text("")
        assert subprocess.run(["sh", "-c", script], capture_output=True, timeout=5).returncode != 0
        ticks = int(Path(f"/proc/{sleeper.pid}/stat").read_text().rsplit(") ", 1)[1].split()[19])
        marker.write_text(f"{sleeper.pid} {ticks + 1}\n")
        assert subprocess.run(["sh", "-c", script], capture_output=True, timeout=5).returncode == 0
        assert sleeper.poll() is None
    finally:
        sleeper.kill()
        sleeper.wait(timeout=5)
        marker.unlink(missing_ok=True)


@linux_proc_only
@posix_only
def test_aio_stop_prevents_trailing_statements_preserves_old_jobs_and_recovers(
    tmp_path,
):
    """Exercise the production abort with actual shell processes, not kill mocks."""
    if shutil.which("bash") is None:
        pytest.skip("requires Bash")
    from deerflow.community.aio_sandbox.aio_sandbox import AioSandbox

    child_file = tmp_path / "current.pid"
    old_file = tmp_path / "older.pid"
    trailing = tmp_path / "should-not-exist"
    shell = _ProcessShell(child_file)
    sandbox = AioSandbox("process-test", base_url="http://sandbox.invalid", home_dir="/home/gem")
    sandbox._client = SimpleNamespace(shell=shell)
    older_pid = None
    try:
        sandbox.execute_command(f"sleep 300 >/dev/null 2>&1 & echo $! > {old_file}; export REMEMBERED=ok; cd {tmp_path}")
        older_pid = int(_wait_for_file(old_file))
        assert "ok" in sandbox.execute_command('printf "%s %s" "$REMEMBERED" "$PWD"')
        assert sum(p.poll() is None for p in shell.processes.values()) == 1, "default calls must reuse one explicitly named shell"
        # Warm-pool release closes host sockets, while the next turn reconnects
        # to the same server-side shell rather than killing its older jobs.
        state = sandbox.detach_default_shell()
        sandbox.close()
        sandbox = AioSandbox("process-test", base_url="http://sandbox.invalid", home_dir="/home/gem")
        sandbox._client = SimpleNamespace(shell=shell)
        sandbox.restore_default_shell(state)
        assert "ok" in sandbox.execute_command('printf "%s %s" "$REMEMBERED" "$PWD"')
        assert sum(p.poll() is None for p in shell.processes.values()) == 1
        worker = _run_in_call(
            sandbox,
            f"sleep 300 & echo $! > {child_file}; wait $!; echo bad > {trailing}",
            "stop-call",
        )
        current_pid = int(_wait_for_file(child_file))
        before = time.monotonic()
        assert sandbox.abort_running_commands("stop-call") == 1
        worker.join(timeout=8)
        assert not worker.is_alive(), "the cancelled command did not drain"
        assert time.monotonic() - before < 8
        assert not trailing.exists(), "Bash continued executing after Stop"
        assert _alive(older_pid), "Stop killed a job from an earlier command"
        assert not _alive(current_pid) or Path(f"/proc/{current_pid}/stat").read_text().split(") ")[-1].startswith("Z")
        assert "after" in sandbox.execute_command("echo after")
        assert len([command for _, command in shell.commands if str(trailing) in command]) == 1, "404 recovery replayed the cancelled command"
    finally:
        for process in shell.processes.values():
            if process.poll() is None:
                process.kill()
            process.wait(timeout=5)
        if older_pid is not None:
            with contextlib.suppress(ProcessLookupError):
                os.kill(older_pid, 9)


def test_aio_marks_a_shell_session_once_and_sends_later_commands_as_written():
    """The shell is persistent: a prefix on every command would reset ``$?``
    and ``PIPESTATUS`` between calls. One export on the session's first command
    is inherited by everything the session starts afterwards."""
    sandbox, shell, _ = _aio_sandbox()
    shell.block.set()

    sandbox.execute_command("echo one")
    sandbox.execute_command("echo two")
    sandbox.execute_command("")

    first, second, third = (command for _, command in shell.commands)
    assert first.startswith(f"export {ABORT_TOKEN_ENV}=df-") and first.endswith("; echo one")
    assert second == "echo two"
    assert third == ""


def test_aio_gives_each_shell_session_its_own_token():
    """A subagent's session must not share a token with the lead's, or ending
    one's command would sweep the other's processes."""
    sandbox, shell, _ = _aio_sandbox()
    shell.block.set()

    sandbox.execute_command("echo lead")
    sandbox.execute_command_in_scope("echo sub", scope_id="subagent-a")

    lead, sub = (command for _, command in shell.commands)
    assert lead.startswith(f"export {ABORT_TOKEN_ENV}=df-") and sub.startswith(f"export {ABORT_TOKEN_ENV}=df-")
    assert lead.split(";")[0] != sub.split(";")[0]


def test_aio_reuses_the_explicit_default_session():
    """A response from a different session cannot silently redirect later calls."""
    sandbox, shell, _ = _aio_sandbox()
    shell.block.set()

    sandbox.execute_command("echo one")
    shell.implicit_session_id = "implicit-2"
    sandbox.execute_command("echo two")
    sandbox.execute_command("echo three")
    sandbox.execute_command("echo four")

    commands = [command for _, command in shell.commands]
    assert commands[1] == "echo two", "the change is only known once the new session has answered"
    assert commands[2] == "echo three"
    assert commands[3] == "echo four"
    assert len(shell.sessions) == 1
    assert all(session_id == shell.sessions[0] for session_id, _ in shell.commands)


def test_aio_abort_targets_the_explicit_default_session():
    """Cancellation knows the session id before even its first command returns."""
    sandbox, shell, _ = _aio_sandbox()
    shell.block.set()
    sandbox.execute_command("echo warm-up")
    shell.block.clear()
    worker = _run_in_call(sandbox, "sleep 300", "call-1")
    _wait_for(lambda: len(shell.commands) == 2)

    assert sandbox.abort_running_commands("call-1") == 1

    assert shell.sessions[0] in shell.cleaned
    sweep = next(command for _, command in shell.commands if _is_sweep(command))
    token = shell.commands[0][1].split(";")[0].removeprefix(f"export {ABORT_TOKEN_ENV}=")
    assert token in sweep, "the sweep must look for the token that session exports"
    worker.join(timeout=15)
    assert not worker.is_alive()


def test_aio_sweep_of_a_session_token_spares_what_older_commands_started():
    """A session's token is on everything it ever started, so the sweep is told
    how long ago the command began; a per-command token needs no such limit."""
    sandbox, shell, bash = _aio_sandbox()
    sandbox._default_shell_corrupted = True
    worker = _run_in_call(sandbox, "sleep 300", "call-1")
    _wait_for(lambda: bool(shell.commands))
    sandbox.abort_running_commands("call-1")
    worker.join(timeout=15)
    session_sweep = next(command for _, command in shell.commands if _is_sweep(command))
    assert "/proc/self/stat" not in session_sweep, "the shell sweep uses exact prior-job identities, not a rounded age"

    shell.commands.clear()
    shell.block.clear()
    worker = _run_in_call(sandbox, "gh pr create", "call-2", env={"GH_TOKEN": "FAKE-CREDENTIAL-SENTINEL-NOT-A-KEY"})
    _wait_for(lambda: bool(bash.calls))
    sandbox.abort_running_commands("call-2")
    shell.block.set()
    worker.join(timeout=15)
    command_sweep = next(command for _, command in shell.commands if _is_sweep(command))
    assert "/proc/self/stat" not in command_sweep


def test_aio_abort_kills_the_session_process_and_sweeps_its_descendants():
    sandbox, shell, _ = _aio_sandbox()
    sandbox._default_shell_corrupted = True  # forces an explicit session, as a live image does after one ErrorObservation
    worker = _run_in_call(sandbox, "sleep 300", "call-1")
    _wait_for(lambda: bool(shell.commands))

    stopped = sandbox.abort_running_commands("call-1")

    assert stopped == 1
    assert shell.sessions[0] in shell.cleaned, "the cancelled session must be discarded"
    parent_index = next(i for i, event in enumerate(shell.events) if event[0] == "exec" and "read -r p expected" in event[1])
    wake_index = next(i for i, event in enumerate(shell.events) if event[0] == "kill")
    sweep_index = next(i for i, event in enumerate(shell.events) if event[0] == "exec" and _is_sweep(event[1]))
    assert parent_index < wake_index < sweep_index, "the PTY must wake after stopping the parent and before sweeping its children"
    sweep = next((command for _, command in shell.commands if _is_sweep(command)), None)
    assert sweep is not None, "descendants are found by the environment they inherited"
    assert "kill -9" in sweep
    marked = next(command for _, command in shell.commands if command.endswith("sleep 300"))
    assert marked.split(";")[0].removeprefix(f"export {ABORT_TOKEN_ENV}=") in sweep, "the sweep must look for this command's own token"

    worker.join(timeout=15)
    assert not worker.is_alive()


def test_aio_abort_reaches_a_command_carrying_injected_secrets():
    """Every skill that declares a required secret runs through `bash.exec`.

    That path creates its own session and never appears in `shell.exec_command`,
    so a sandbox that only counted the shell path reported nothing to abort and
    left the command running with its credentials for its whole 600 s budget --
    on the provider a tenant actually runs.
    """
    sandbox, shell, bash = _aio_sandbox()
    worker = _run_in_call(sandbox, "gh pr create", "call-1", env={"GH_TOKEN": "FAKE-CREDENTIAL-SENTINEL-NOT-A-KEY"})
    _wait_for(lambda: bool(bash.calls))

    stopped = sandbox.abort_running_commands("call-1")

    assert stopped == 1, "an env-bearing command must be abortable"
    sweep = next((command for _, command in shell.commands if _is_sweep(command)), None)
    assert sweep is not None
    assert bash.calls[0]["env"][ABORT_TOKEN_ENV] in sweep, "the sweep must look for the token that command carried"

    shell.block.set()
    worker.join(timeout=15)


def test_aio_abort_leaves_another_call_s_command_running():
    """One sandbox serves the lead agent and its subagents; a subagent's own
    timeout must not kill the lead's command."""
    sandbox, shell, _ = _aio_sandbox()
    sandbox._default_shell_corrupted = True
    other = _run_in_call(sandbox, "sleep 300", "call-other")
    _wait_for(lambda: bool(shell.commands))

    assert sandbox.abort_running_commands("call-mine") == 0
    assert shell.killed == [] and not any(_is_sweep(command) for _, command in shell.commands)

    shell.block.set()
    other.join(timeout=15)


def test_aio_abort_with_no_call_ends_every_command_in_the_sandbox():
    sandbox, shell, _ = _aio_sandbox()
    sandbox._default_shell_corrupted = True
    worker = _run_in_call(sandbox, "sleep 300", "call-1")
    _wait_for(lambda: bool(shell.commands))

    assert sandbox.abort_running_commands() == 1

    shell.block.set()
    worker.join(timeout=15)


def test_aio_abort_with_nothing_running_does_not_touch_the_container():
    sandbox, shell, _ = _aio_sandbox()
    assert sandbox.abort_running_commands("call-1") == 0
    assert shell.commands == [] and shell.killed == [] and shell.sessions == []


def test_aio_abort_never_waits_on_the_command_lock():
    """The abort runs while a command holds the serialization lock; it must not queue behind it."""
    sandbox, shell, _ = _aio_sandbox()
    sandbox._default_shell_corrupted = True
    worker = _run_in_call(sandbox, "sleep 300", "call-1")
    _wait_for(lambda: bool(shell.commands))

    started = time.monotonic()
    sandbox.abort_running_commands("call-1")
    assert time.monotonic() - started < 5, "the abort waited for the command it was meant to stop"

    worker.join(timeout=15)


def test_aio_abort_bounds_every_request_it_makes():
    """An abort that cannot be delivered must give up, not hang the drain behind it.

    All four calls count: `create_session` and `cleanup_session` inherit the
    client's 600 s command timeout unless the abort overrides it, and the drain
    that follows deliberately cannot be interrupted.
    """
    sandbox, shell, _ = _aio_sandbox()
    sandbox._default_shell_corrupted = True
    worker = _run_in_call(sandbox, "sleep 300", "call-1")
    _wait_for(lambda: bool(shell.commands))
    shell.request_options.clear()

    sandbox.abort_running_commands("call-1")

    assert len(shell.request_options) == 7, shell.request_options
    assert all(options and options.get("timeout_in_seconds") for options in shell.request_options), shell.request_options

    worker.join(timeout=15)


def test_aio_does_not_re_run_a_command_its_own_abort_killed():
    """A killed shell reports corruption; rotating would restart the work just ended."""
    sandbox, shell, _ = _aio_sandbox()
    sandbox._default_shell_corrupted = True
    shell.block.set()
    from deerflow.community.aio_sandbox.aio_sandbox import _ERROR_OBSERVATION_SIGNATURE
    from deerflow.sandbox.sandbox import SANDBOX_COMMAND_CALL

    def corrupted(*, command, id=None, request_options=None, **kwargs):  # noqa: A002
        shell.commands.append((id, command))
        return SimpleNamespace(data=SimpleNamespace(output=_ERROR_OBSERVATION_SIGNATURE, exit_code=None))

    shell.exec_command = corrupted
    SANDBOX_COMMAND_CALL.set("call-1")
    sandbox._aborted_calls["call-1"] = None

    sandbox.execute_command("rm -rf /mnt/user-data/outputs/report")

    assert len([command for _, command in shell.commands if "report" in command]) == 0, "an already cancelled call started a command"


# ── The tool wrapper: a cancelled tool call aborts the command ──────────


@linux_proc_only
@posix_only
def test_aio_shell_identity_guard_spares_a_reused_pid():
    if shutil.which("bash") is None:
        pytest.skip("requires Bash")
    from deerflow.community.aio_sandbox.aio_sandbox import _abort_shell_command, _shell_identity_path

    token = f"df-{uuid.uuid4().hex}"
    process = subprocess.Popen(["sleep", "60"])
    marker = Path(_shell_identity_path(token))
    try:
        ticks = int(Path(f"/proc/{process.pid}/stat").read_text().rsplit(") ", 1)[1].split()[19])
        marker.write_text(f"{process.pid} {ticks + 1}\n")
        subprocess.run(["bash", "-c", _abort_shell_command(token)], check=True, timeout=5)
        assert process.poll() is None, "a stale shell identity killed a different process"
        assert not marker.exists()
    finally:
        marker.unlink(missing_ok=True)
        if process.poll() is None:
            process.kill()
        process.wait(timeout=5)


class _AbortRecordingSandbox:
    def __init__(self) -> None:
        self.released = threading.Event()
        self.aborted: list[str | None] = []

    def abort_running_commands(self, call_id: str | None = None) -> int:
        self.aborted.append(call_id)
        self.released.set()
        return 1

    def run_long_command(self) -> str:
        self.released.wait(timeout=30)
        return "done"


@pytest.mark.anyio
async def test_cancelling_a_sandbox_tool_call_aborts_the_command():
    from deerflow.sandbox.lease import run_sync_sandbox_command

    sandbox = _AbortRecordingSandbox()
    task = asyncio.create_task(run_sync_sandbox_command(sandbox, sandbox.run_long_command))
    await asyncio.sleep(0.05)

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=15)

    assert sandbox.aborted, "cancellation must reach the sandbox command"
    # Scoped to this call, never to the sandbox: the lead agent and its
    # subagents share one, and a subagent's own timeout arrives here too.
    assert sandbox.aborted[0] is not None


@pytest.mark.anyio
async def test_an_uncancelled_sandbox_tool_call_never_aborts_anything():
    from deerflow.sandbox.lease import run_sync_sandbox_command

    sandbox = _AbortRecordingSandbox()
    sandbox.released.set()

    assert await run_sync_sandbox_command(sandbox, sandbox.run_long_command) == "done"
    assert sandbox.aborted == []


@pytest.mark.anyio
async def test_a_sandbox_without_an_abort_hook_still_cancels_the_old_way():
    """Custom providers are loaded by class path; the hook is additive, never required."""
    from deerflow.sandbox.lease import run_sync_sandbox_command

    released = threading.Event()

    class _PlainSandbox:
        def work(self) -> str:
            released.wait(timeout=30)
            return "done"

    sandbox = _PlainSandbox()
    task = asyncio.create_task(run_sync_sandbox_command(sandbox, sandbox.work))
    await asyncio.sleep(0.05)
    task.cancel()
    released.set()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=15)


sweep_runs_here = pytest.mark.skipif(
    shutil.which("bash") is None or not Path("/proc/self/environ").exists(),
    reason="the sweep is a shell loop over /proc",
)


class _ProcessBash:
    """``/v1/bash`` with real processes, started the way the pinned image does.

    The image starts ``bash -c`` on a script that exports the per-call
    environment and then holds the command, so the variables are in the
    environment of what the command starts, never in that shell's own. An exec
    for a session that was closed creates the session again.
    """

    def __init__(self):
        self.requests: list[str] = []
        self.commands: list[str] = []
        self.tokens: list[str] = []
        self.processes: list[subprocess.Popen] = []
        #: Set while an exec request is on its way, before anything started.
        self.on_its_way = threading.Event()
        self.arrives = threading.Event()
        self.arrives.set()

    def create_session(self, *, session_id, **kwargs):
        self.requests.append("create")

    def exec(self, *, command, env, **kwargs):
        self.requests.append("exec")
        self.commands.append(command)
        self.tokens.append(env[ABORT_TOKEN_ENV])
        self.on_its_way.set()
        self.arrives.wait(timeout=20)
        script = "\n".join(["#!/bin/bash", *(f"export {key}={shlex.quote(value)}" for key, value in env.items()), command, "exit $?", ""])
        process = subprocess.Popen(["bash", "-c", script], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
        self.processes.append(process)
        stdout, stderr = process.communicate(timeout=60)
        return SimpleNamespace(success=True, data=SimpleNamespace(stdout=stdout.decode(), stderr=stderr.decode(), exit_code=process.returncode, status="completed"))

    def close_session(self, session_id, **kwargs):
        self.requests.append("close")


@pytest.fixture
def aio_with_processes(tmp_path):
    from deerflow.community.aio_sandbox.aio_sandbox import AioSandbox

    shell, bash = _ProcessShell(tmp_path / "unused.pid"), _ProcessBash()
    sandbox = AioSandbox("process-test", base_url="http://sandbox.invalid", home_dir="/home/gem")
    sandbox._client = SimpleNamespace(shell=shell, bash=bash)
    yield sandbox, bash
    bash.arrives.set()
    for process in bash.processes:
        if process.poll() is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, 9)
    # A command without secrets runs in a session, which exports its own token.
    session_tokens = {token for _, command in shell.commands for token in re.findall(rf"^export {ABORT_TOKEN_ENV}=([\w-]+);", command)}
    LocalSandbox("cleanup")._kill_processes_carrying_the_abort_tokens(set(bash.tokens) | session_tokens)
    for token in session_tokens:
        Path(f"/tmp/.deerflow-shell-{token}.pid").unlink(missing_ok=True)
    for session_id in shell.processes:
        shell.cleanup_session(session_id)
    for token in bash.tokens:
        Path(f"/tmp/.deerflow-stopped-{token}").unlink(missing_ok=True)


_SECRET = {"GH_TOKEN": "FAKE-CREDENTIAL-SENTINEL-NOT-A-KEY"}


@sweep_runs_here
@pytest.mark.parametrize("aborted_call", ["stopped", None], ids=["one-call", "whole-sandbox"])
def test_a_command_with_secrets_that_arrives_after_the_stop_runs_nothing(tmp_path, aio_with_processes, aborted_call):
    """The request can still be on its way when the Stop has already swept.

    Nothing carries the command's token then, and closing its session would
    not refuse it either: the image creates the session again.
    """
    sandbox, bash = aio_with_processes
    ran = tmp_path / "ran"
    bash.arrives.clear()
    worker = _run_in_call(sandbox, f"echo ran > {ran}; sleep 30", "stopped", env=_SECRET)
    assert bash.on_its_way.wait(timeout=10)

    assert sandbox.abort_running_commands(aborted_call) == 1
    bash.arrives.set()

    worker.join(timeout=10)
    assert not worker.is_alive(), "the stopped command kept its call waiting"
    assert not ran.exists(), "a command that arrived after the stop ran"
    assert bash.requests == ["create", "exec", "close"], "a stopped command must not be sent again"
    assert not sandbox.requires_container_recycle


@sweep_runs_here
def test_a_stop_ends_the_shell_of_a_command_with_secrets_and_not_only_its_children(tmp_path, aio_with_processes):
    """The shell running the script does not carry the token in its environment.

    Killing only what it started lets it go on with the rest of the script, and
    so does a subshell in the background, which is a copy of that shell.
    """
    sandbox, bash = aio_with_processes
    began, detached, went_on, untouched, go_on, finished = (tmp_path / name for name in ("began", "detached", "went-on", "untouched", "go-on", "finished"))
    command = f"(sleep 60; echo subshell >> {went_on}; sleep 60) &\nsetsid sh -c 'echo $$ > {detached}; sleep 60' &\necho $$ > {began}\nsleep 60\necho shell >> {went_on}\nsleep 60"
    worker = _run_in_call(sandbox, command, "stopped", env=_SECRET)
    shell_pid, detached_pid = int(_wait_for_file(began)), int(_wait_for_file(detached))
    # The lead's commands with secrets run one after another; a scoped one runs beside them.
    waits = f"echo began > {untouched}\nfor i in $(seq 600); do [ -e {go_on} ] && break; sleep 0.1; done\necho finished > {finished}"
    sibling = threading.Thread(target=lambda: sandbox.execute_command_in_scope(waits, env=_SECRET, scope_id="subagent"), daemon=True)
    sibling.start()
    _wait_for_file(untouched)

    assert sandbox.abort_running_commands("stopped") == 1

    worker.join(timeout=10)
    assert not worker.is_alive(), "the rest of the stopped command kept its call waiting"
    assert not went_on.exists(), went_on.read_text()
    assert _wait_until_gone(shell_pid) and _wait_until_gone(detached_pid)
    assert not finished.exists()
    go_on.touch()
    sibling.join(timeout=10)
    assert finished.exists(), "the stop reached another call's command"
    assert not sandbox.requires_container_recycle


def _look_in_order(shell, *, children_first: bool) -> set[str]:
    """Make the container's looks at ``/proc`` meet the processes in this order.

    A glob sorts numbers as text, so 1000 comes before its parent 999, and
    after the numbers wrap around a parent has the higher one anyway. The order
    a Stop meets them in must not matter.

    Returns the looks that were reordered, for the test to check: a look written
    differently would otherwise keep the table's own order unnoticed.
    """
    listed = f"$(ls -d /proc/[0-9]* | sort -t/ -k3 -n{'r' if children_first else ''})"
    looks = {"shells": ("/proc/[0-9]*/cmdline", f"$(printf '%s/cmdline ' {listed})"), "all": ("in /proc/[0-9]*;", f"in {listed};")}
    reordered: set[str] = set()
    run = shell.exec_command

    def exec_command(*, command, **kwargs):
        for name, (as_written, in_order) in looks.items():
            if as_written in command:
                command = command.replace(as_written, in_order)
                reordered.add(name)
        return run(command=command, **kwargs)

    shell.exec_command = exec_command
    return reordered


@sweep_runs_here
@pytest.mark.parametrize("children_first", [True, False], ids=["children-first", "parents-first"])
@pytest.mark.parametrize(
    "script",
    [
        "(sleep 60; echo subshell >> {went_on})\necho shell >> {went_on}",
        "set -m\n(sleep 60; echo subshell >> {went_on})\necho shell >> {went_on}",
        "bash -c 'sleep 60; echo nested >> {went_on}'\necho shell >> {went_on}",
    ],
    ids=["subshell", "job-control", "nested-script"],
)
def test_no_further_statement_starts_in_whatever_order_a_stop_meets_the_processes(tmp_path, aio_with_processes, script, children_first):
    """A shell that sees its child end, or merely stop under job control, goes on."""
    sandbox, bash = aio_with_processes
    reordered = _look_in_order(sandbox._client.shell, children_first=children_first)
    began, went_on = tmp_path / "began", tmp_path / "went-on"
    worker = _run_in_call(sandbox, f"echo $$ > {began}\n" + script.format(went_on=went_on), "stopped", env=_SECRET)
    _wait_for_file(began)
    _wait_for(lambda: _sleeps_carrying(bash.tokens[0]))

    assert sandbox.abort_running_commands("stopped") == 1

    worker.join(timeout=10)
    assert not worker.is_alive()
    assert not went_on.exists(), went_on.read_text()
    assert not sandbox.requires_container_recycle
    assert reordered == {"shells", "all"}


@sweep_runs_here
@pytest.mark.parametrize("children_first", [True, False], ids=["children-first", "parents-first"])
@pytest.mark.parametrize("env", [_SECRET, None], ids=["with-secrets", "persistent-shell"])
def test_a_stop_ends_a_child_only_while_its_parent_cannot_go_on(tmp_path, aio_with_processes, env, children_first):
    """When a child is ended, its parent is already stopped or gone.

    The parent's state is read by the sweep itself, just before it ends the
    child, so this does not depend on whether the parent would have been quick
    enough to write its next line.
    """
    sandbox, _ = aio_with_processes
    shell = sandbox._client.shell
    reordered = _look_in_order(shell, children_first=children_first)
    began, went_on, seen = (tmp_path / name for name in ("began", "went-on", "seen"))
    worker = _run_in_call(sandbox, f"bash -c 'sleep 60 & echo $$ $! > {began}; wait; echo nested >> {went_on}'", "stopped", env=env)
    parent, child = _wait_for_file(began).split()
    look = f'kill() {{ if [ "$1 $2" = "-9 {child}" ]; then cat /proc/{parent}/stat >> {seen} 2>/dev/null || echo gone >> {seen}; fi; command kill "$@"; }}; '
    run = shell.exec_command
    shell.exec_command = lambda *, command, **kwargs: run(command=look + command, **kwargs)

    assert sandbox.abort_running_commands("stopped") == 1

    worker.join(timeout=10)
    assert not worker.is_alive()
    states = [line.rsplit(") ", 1)[-1].split()[0] for line in seen.read_text().splitlines()]
    assert states and set(states) <= {"T", "Z", "gone"}, states
    assert not went_on.exists(), went_on.read_text()
    assert not sandbox.requires_container_recycle
    assert reordered == ({"shells", "all"} if env else {"all"})


@sweep_runs_here
@pytest.mark.parametrize("env", [_SECRET, None], ids=["with-secrets", "persistent-shell"])
def test_a_stop_waits_for_a_process_that_takes_a_while_to_end(tmp_path, aio_with_processes, env):
    """A process with much memory is still there a moment after it is killed.

    Here the kill itself is held back, so the sweep's first look finds it alive.
    """
    sandbox, _ = aio_with_processes
    shell = sandbox._client.shell
    began = tmp_path / "began"
    worker = _run_in_call(sandbox, f"sleep 60 & echo $! > {began}; wait", "stopped", env=env)
    child = int(_wait_for_file(began))
    slow = f'kill() {{ if [ "$1 $2" = "-9 {child}" ]; then (sleep 0.5; command kill "$@") >/dev/null 2>&1 & else command kill "$@"; fi; }}; '
    run = shell.exec_command
    shell.exec_command = lambda *, command, **kwargs: run(command=slow + command, **kwargs)

    assert sandbox.abort_running_commands("stopped") == 1

    worker.join(timeout=10)
    assert not worker.is_alive()
    assert _wait_until_gone(child)
    assert not sandbox.requires_container_recycle


def _sleeps_carrying(token: str) -> bool:
    for process in Path("/proc").glob("[0-9]*"):
        try:
            if (process / "cmdline").read_bytes() == b"sleep\x0060\x00" and f"{ABORT_TOKEN_ENV}={token}".encode() in (process / "environ").read_bytes():
                return True
        except OSError:
            continue
    return False


@sweep_runs_here
def test_a_command_with_secrets_nobody_stops_costs_no_extra_request(aio_with_processes):
    sandbox, bash = aio_with_processes

    output = []
    worker = threading.Thread(target=lambda: output.append(sandbox.execute_command('echo "$? $GH_TOKEN line $LINENO"', env=_SECRET)))
    worker.start()
    worker.join(timeout=10)

    # Three lines of the image's script, one of ours, then the command: an error
    # message names the same line as before the command could be refused.
    assert output == [f"0 {_SECRET['GH_TOKEN']} line 5\n"]
    assert bash.requests == ["create", "exec", "close"]
    assert sandbox._client.shell.processes == {}


@sweep_runs_here
def test_a_stop_that_cannot_refuse_a_late_command_does_not_report_success():
    from deerflow.community.aio_sandbox.aio_sandbox import _abort_bash_command

    script = _abort_bash_command(f"df-{uuid.uuid4().hex}")

    assert subprocess.run(["sh", "-c", f"touch() {{ return 1; }}; {script}"], capture_output=True, timeout=20).returncode != 0


@sweep_runs_here
def test_a_stop_refuses_late_commands_before_it_looks_for_running_ones(tmp_path):
    """In the other order a command could start between the look and the refusal."""
    from deerflow.community.aio_sandbox.aio_sandbox import _abort_bash_command, _bash_stopped_path

    token, too_early = f"df-{uuid.uuid4().hex}", tmp_path / "too-early"
    stopped = Path(_bash_stopped_path(token))
    looks = "".join(f'{tool}() {{ [ -e {stopped} ] || echo {tool} >> {too_early}; command {tool} "$@"; }}; ' for tool in ("grep", "tr", "cat"))
    try:
        assert subprocess.run(["sh", "-c", looks + _abort_bash_command(token)], capture_output=True, timeout=20).returncode == 0
        assert stopped.exists() and not too_early.exists()
    finally:
        stopped.unlink(missing_ok=True)


@sweep_runs_here
def test_a_stop_compares_each_candidate_exactly_and_survives_one_that_is_gone():
    from deerflow.community.aio_sandbox.aio_sandbox import _abort_bash_command, _bash_command_prefix, _bash_stopped_path

    token = f"df-{uuid.uuid4().hex}"
    line = _bash_command_prefix(token)
    command = subprocess.Popen(["bash", "-c", f"{line}\nsleep 60\ntrue"], start_new_session=True)
    mentions_it = subprocess.Popen(["bash", "-c", f"sleep 60\n: a script that quotes {line}"], start_new_session=True)
    # No process can have this number, as if it had ended since the first look.
    gone = 'grep() { command grep "$@"; df_rc=$?; [ "$1" != -lF ] || echo /proc/999999999/cmdline; return $df_rc; }; '
    try:
        result = subprocess.run(["sh", "-c", gone + _abort_bash_command(token)], capture_output=True, timeout=20)

        assert (result.returncode, result.stdout, result.stderr) == (0, b"", b"")
        assert command.wait(timeout=10) == -9
        assert mentions_it.poll() is None, "a process that only quotes the line was killed"
    finally:
        for process in (command, mentions_it):
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, 9)
            process.wait(timeout=10)
        Path(_bash_stopped_path(token)).unlink(missing_ok=True)


@sweep_runs_here
@pytest.mark.parametrize("started_within_seconds", [None, 30])
def test_the_aio_sweep_kills_the_marked_process_and_leaves_its_shell_running(started_within_seconds):
    """The sweep runs as one command in a persistent shell session.

    It once ended with ``exit 0``, which closed that shell: the API never saw
    the command finish and every abort waited out its own 20 s request
    timeout, measured against the released image under gVisor, holding the
    cancelled tool call that long after its command was already dead. Here the
    sweep runs in a shell reading commands the way a session does, and the
    line after it has to run.
    """
    from deerflow.community.aio_sandbox.aio_sandbox import _abort_sweep_command

    token = f"df-{uuid.uuid4().hex}"
    marked = subprocess.Popen(["sleep", "60"], env={**os.environ, ABORT_TOKEN_ENV: token})
    unmarked = subprocess.Popen(["sleep", "60"])
    try:
        command = _abort_sweep_command(token, started_within_seconds=started_within_seconds)
        shell = subprocess.run(["bash"], input=f"{command}\necho the-session-is-still-here\n", capture_output=True, text=True, timeout=30)

        assert "the-session-is-still-here" in shell.stdout, shell
        # Nothing but the answer: an environ the sandbox user cannot read (a
        # root process) is skipped quietly rather than printed per process
        # into the result the abort waits for.
        assert shell.stderr == "", shell.stderr
        assert marked.wait(timeout=10) == -9
        assert unmarked.poll() is None
    finally:
        for process in (marked, unmarked):
            if process.poll() is None:
                process.kill()
                process.wait()


@sweep_runs_here
@pytest.mark.parametrize("shell_name", ["sh", "bash"])
def test_the_aio_sweep_spares_a_marked_process_older_than_the_command(shell_name):
    """A server an earlier command left in the background carries the same
    session token as the command being ended, and has to survive it."""
    from deerflow.community.aio_sandbox.aio_sandbox import _abort_sweep_command

    token = f"df-{uuid.uuid4().hex}"
    env = {**os.environ, ABORT_TOKEN_ENV: token}
    # A name with a space and a parenthesis: the stat line is cut after the
    # last ")" so such a name cannot shift the field the age is read from.
    earlier = subprocess.Popen(["bash", "-c", "exec -a 'dev server) 1' sleep 60"], env=env)
    time.sleep(4.2)
    current = subprocess.Popen(["sleep", "60"], env=env)
    try:
        command = _abort_sweep_command(token, started_within_seconds=2)
        shell = subprocess.run([shell_name], input=f"{command}\necho the-session-is-still-here\n", capture_output=True, text=True, timeout=30)

        assert "the-session-is-still-here" in shell.stdout, shell
        assert shell.stderr == "", shell.stderr
        assert current.wait(timeout=10) == -9
        assert earlier.poll() is None, "a process older than the command was killed"
    finally:
        for process in (earlier, current):
            if process.poll() is None:
                process.kill()
                process.wait()
