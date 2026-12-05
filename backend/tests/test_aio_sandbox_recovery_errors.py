"""AIO transport failures must not leave a shell generation reusable."""

import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest
from agent_sandbox.core.api_error import ApiError

from deerflow.community.aio_sandbox.aio_sandbox import AioSandbox, _ScopedShellSession
from deerflow.sandbox.command_scope import command_owner
from deerflow.sandbox.sandbox import SANDBOX_COMMAND_CALL


@pytest.fixture
def sandbox():
    with patch("deerflow.community.aio_sandbox.aio_sandbox.AioSandboxClient"):
        instance = AioSandbox(id="recovery-test", base_url="http://localhost:8080")
        instance._snapshot_existing_abort_processes = lambda *_a: frozenset()
        yield instance


def completed(output="/test\n/test/file\n\n__DF_FIND_STATUS__:0\n"):
    return SimpleNamespace(data=SimpleNamespace(output=output, exit_code=0, status="completed"))


@pytest.mark.parametrize("plane", ["default-shell", "scoped-shell", "bash"])
@pytest.mark.parametrize("receipt", ["unreadable", "empty", "connection-lost", 500, 502, 503, 504])
def test_lost_command_receipt_reports_unknown_without_replaying_effect(sandbox, plane, receipt):
    effects = []

    def dispatch(**kwargs):
        effects.append(kwargs["command"])
        if receipt == "unreadable":
            raise ApiError(status_code=200, body="incomplete response")
        if receipt == "connection-lost":
            raise httpx.ReadError("connection lost")
        if isinstance(receipt, int):
            raise ApiError(status_code=receipt, body="result could not be returned")
        return SimpleNamespace(data=None)

    if plane == "bash":
        sandbox._client.bash.exec.side_effect = dispatch
        result = sandbox.execute_command("produce result", env={"REQUEST_VALUE": "example"})
    else:
        sandbox._client.shell.exec_command.side_effect = dispatch
        if plane == "scoped-shell":
            result = sandbox.execute_command_in_scope("produce result", scope_id="task")
        else:
            result = sandbox.execute_command("produce result")

    assert len(effects) == 1
    assert "unknown" in result and "not retried" in result and "Check" in result
    assert sandbox.execution_outcome_uncertain
    assert sandbox.command_outcome_uncertain
    assert sandbox.runtime_recovery_required


def test_authorization_error_does_not_make_command_outcome_unknown(sandbox):
    sandbox._client.shell.exec_command.side_effect = ApiError(status_code=403, body="Forbidden")
    result = sandbox.execute_command("produce result")
    assert "unknown" not in result
    assert not sandbox.execution_outcome_uncertain
    assert not sandbox.command_outcome_uncertain
    assert not sandbox.runtime_recovery_required


@pytest.mark.parametrize(
    ("plane", "poll"),
    [
        ("default-shell", "wait_for_process"),
        ("default-shell", "view"),
        ("scoped-shell", "wait_for_process"),
        ("scoped-shell", "view"),
        ("owned-shell", "wait_for_process"),
        ("owned-shell", "view"),
        ("owned-bash", "output"),
    ],
)
@pytest.mark.parametrize("error", [httpx.ConnectError("poll endpoint unavailable"), ApiError(status_code=200, body="unreadable poll")])
def test_poll_failure_after_acceptance_is_unknown(sandbox, plane, poll, error):
    effects = []

    def dispatch(**kwargs):
        effects.append(kwargs["command"])
        return SimpleNamespace(data=SimpleNamespace(status="running", command_id="accepted"))

    if plane == "owned-bash":
        sandbox.supports_command_cancellation = True
        sandbox._client.bash.exec.side_effect = dispatch
        getattr(sandbox._client.bash, poll).side_effect = error
        with command_owner(sandbox, "task"):
            result = sandbox.execute_command("produce result", env={"REQUEST_VALUE": "example"})
    else:
        sandbox._client.shell.exec_command.side_effect = dispatch
        sandbox._client.shell.wait_for_process.return_value = SimpleNamespace(data=SimpleNamespace(status="completed"))
        getattr(sandbox._client.shell, poll).side_effect = error
        if plane == "scoped-shell":
            result = sandbox.execute_command_in_scope("produce result", scope_id="task")
        elif plane == "owned-shell":
            sandbox.supports_command_cancellation = True
            with command_owner(sandbox, "task"):
                result = sandbox.execute_command("produce result")
        else:
            result = sandbox.execute_command("produce result")

    assert len(effects) == 1
    assert "unknown" in result and "Check" in result
    assert sandbox.command_outcome_uncertain


@pytest.mark.parametrize("poll", ["wait_for_process", "view"])
@pytest.mark.parametrize(
    "case",
    [
        "confirmed-stop",
        "poll-running",
        "poll-running-failed-kill",
        "terminal-before-stop",
        "terminal-before-failed-stop",
        "already-cleaned",
        "terminated-wait",
        "running-wait",
        "kill-failed",
        "kill-unconfirmed",
        "sweep-failed",
        "cleanup-failed",
        "unrelated-cleanup",
        "wrong-cleanup-id",
        "wrong-sweep-id",
        "wrong-kill-id",
        "transport-lost",
        "unrelated-error",
        "wrong-session",
        "wrong-terminal-id",
        "wrong-dispatch-id",
        "conflicting-poll",
        "wrong-call",
    ],
)
def test_lost_poll_counts_as_stopped_only_after_its_own_confirmed_abort(sandbox, poll, case):
    shell = sandbox._client.shell
    polling, release_poll = threading.Event(), threading.Event()
    submitted = []
    session = "captured-session"
    sandbox._recovery_session_id = session

    def dispatch(*, command, id, **_kwargs):
        if id == session:
            submitted.append(command)
            if case == "wrong-dispatch-id":
                polling.set()
                assert release_poll.wait(5)
                return SimpleNamespace(success=True, data=SimpleNamespace(status="completed", exit_code=0, output="other result", session_id="other-session"))
            return SimpleNamespace(success=True, data=SimpleNamespace(status="running", session_id=id))
        return SimpleNamespace(success=True, data=SimpleNamespace(status="completed", exit_code=int(case == "sweep-failed"), session_id="other-session" if case == "wrong-sweep-id" else id))

    def interrupted_poll(*, id, **_kwargs):
        assert id == session
        polling.set()
        assert release_poll.wait(5)
        if case.startswith("poll-running"):
            return SimpleNamespace(success=True, data=SimpleNamespace(status="running", session_id=session))
        if case.startswith("terminal-before"):
            return SimpleNamespace(success=True, data=SimpleNamespace(status="completed", exit_code=7, output="finished", session_id=session))
        if case == "transport-lost":
            raise httpx.ReadError("Docker control connection closed")
        if case == "unrelated-error":
            raise ApiError(status_code=503, body={"message": "service unavailable"})
        if case in {"terminated-wait", "running-wait"}:
            return SimpleNamespace(success=False, message="Session unavailable", data=SimpleNamespace(status="terminated" if case == "terminated-wait" else "running"))
        if case == "conflicting-poll":
            if poll == "wait_for_process":
                raise ApiError(status_code=404, body={"success": True, "message": "Session not found", "data": {"status": "running"}})
            return SimpleNamespace(success=False, message="Session unavailable", data=SimpleNamespace(status="terminated", session_id="other-session"))
        if case == "wrong-terminal-id":
            return SimpleNamespace(success=True, data=SimpleNamespace(status="completed", output="other result", exit_code=0, session_id="other-session"))
        if case == "wrong-session":
            raise ApiError(status_code=404, body={"success": False, "message": "Session other-session not found", "data": None})
        message = "Session not found" if poll == "wait_for_process" else f"Session {session} not found"
        raise ApiError(status_code=404, body={"success": False, "message": message, "data": None})

    def kill(*, id, **_kwargs):
        assert id == session
        release_poll.set()
        if case in {"kill-failed", "poll-running-failed-kill", "terminal-before-failed-stop"}:
            raise httpx.ReadError("kill acknowledgement lost")
        return SimpleNamespace(success=True, data=SimpleNamespace(status="running" if case == "kill-unconfirmed" else "terminated", session_id="other-session" if case == "wrong-kill-id" else id))

    def cleanup(id, **_kwargs):
        if case == "cleanup-failed" and id == session:
            raise httpx.ReadError("cleanup acknowledgement lost")
        if id == session and case in {"already-cleaned", "unrelated-cleanup", "wrong-cleanup-id"}:
            return SimpleNamespace(success=False, message=f"Session {'other-session' if case == 'unrelated-cleanup' else id} not found", data={"session_id": "other-session" if case == "wrong-cleanup-id" else id})
        return SimpleNamespace(success=True, data={"session_id": id})

    def execute():
        token = SANDBOX_COMMAND_CALL.set("owned-work")
        try:
            return sandbox.execute_command("sleep 300")
        finally:
            SANDBOX_COMMAND_CALL.reset(token)

    if case.startswith("terminal-before"):
        shell.view.return_value = SimpleNamespace(success=True, data=SimpleNamespace(status="completed", exit_code=7, output="finished", session_id=session))
    shell.exec_command.side_effect = dispatch
    shell.kill_process.side_effect = kill
    shell.cleanup_session.side_effect = cleanup
    shell.wait_for_process.return_value = SimpleNamespace(success=True, data=SimpleNamespace(status="running"))
    getattr(shell, poll).side_effect = interrupted_poll
    with ThreadPoolExecutor(max_workers=1) as pool:
        worker = pool.submit(execute)
        try:
            assert polling.wait(5)
            if case == "wrong-call":
                assert sandbox.abort_running_commands("other-work") == 0
            else:
                assert sandbox.abort_running_commands("owned-work") == 1
        finally:
            release_poll.set()
        result = worker.result(timeout=5)

    assert len(submitted) == 1 and submitted[0].endswith("sleep 300")
    if case.startswith("terminal-before"):
        assert result == "finished\nExit Code: 7"
        assert sandbox._recovery_session_id is None
        assert not sandbox.command_outcome_uncertain
        assert sandbox.execution_outcome_uncertain is (case == "terminal-before-failed-stop")
    elif case in {"confirmed-stop", "already-cleaned", "terminated-wait", "poll-running"}:
        assert "command cancelled" in result.lower()
        assert not sandbox.command_outcome_uncertain and not sandbox.execution_outcome_uncertain
        assert not sandbox.runtime_recovery_required and not sandbox.requires_container_recycle
    else:
        assert "command outcome is unknown" in result
        assert sandbox.command_outcome_uncertain and sandbox.execution_outcome_uncertain
        assert sandbox.runtime_recovery_required and sandbox.requires_container_recycle


@pytest.mark.parametrize("plane", ["default-shell", "scoped-shell", "bash"])
@pytest.mark.parametrize("replacing", [False, True])
def test_connection_failure_during_session_setup_does_not_claim_lost_command(sandbox, plane, replacing):
    shell = sandbox._client.shell if plane != "bash" else sandbox._client.bash
    failure = httpx.ConnectError("connection refused")
    shell.create_session.side_effect = [None, failure] if replacing else failure
    dispatch = shell.exec if plane == "bash" else shell.exec_command
    dispatch.side_effect = ApiError(status_code=404, body={"message": "Session not found"})
    if plane == "bash":
        result = sandbox.execute_command("produce result", env={"REQUEST_VALUE": "example"})
    elif plane == "scoped-shell":
        result = sandbox.execute_command_in_scope("produce result", scope_id="task")
    else:
        result = sandbox.execute_command("produce result")

    assert dispatch.call_count == int(replacing)
    assert "unknown" not in result
    assert not sandbox.command_outcome_uncertain


@pytest.mark.parametrize("sweep_exit", [0, 1])
def test_bash_terminal_receipt_keeps_failed_descendant_cleanup_separate(sandbox, sweep_exit):
    dispatched, release = threading.Event(), threading.Event()

    def run_bash(**_kwargs):
        dispatched.set()
        assert release.wait(5)
        return SimpleNamespace(success=True, data=SimpleNamespace(status="completed", exit_code=0, stdout="finished"))

    shell = sandbox._client.shell
    shell.exec_command.side_effect = lambda id, **_kwargs: SimpleNamespace(success=True, data=SimpleNamespace(status="completed", session_id=id, exit_code=sweep_exit))
    shell.cleanup_session.side_effect = lambda id, **_kwargs: SimpleNamespace(success=True, data={"session_id": id})
    sandbox._client.bash.exec.side_effect = run_bash
    with ThreadPoolExecutor(max_workers=1) as pool:
        worker = pool.submit(sandbox.execute_command, "produce result", env={"EXAMPLE": "value"})
        try:
            assert dispatched.wait(5)
            assert sandbox.abort_running_commands() == 1
        finally:
            release.set()
        assert worker.result(timeout=5) == "finished"
    assert not sandbox.command_outcome_uncertain
    assert sandbox.execution_outcome_uncertain is bool(sweep_exit)
    assert sandbox.requires_container_recycle is bool(sweep_exit)


def test_negative_abort_cleanup_receipt_marks_workspace_uncertain(sandbox):
    sandbox._client.shell.cleanup_session.return_value = SimpleNamespace(success=False, message="Session could not be closed", data={"session_id": "session"})
    assert not sandbox._cleanup_session_best_effort(sandbox._client, "session", context="cancelled command", confirm=True)
    assert sandbox.execution_outcome_uncertain
    assert not sandbox.command_outcome_uncertain


def test_cleanup_uncertainty_is_distinct_from_command_uncertainty(sandbox):
    sandbox._client.shell.cleanup_session.side_effect = httpx.ReadError("cleanup receipt lost")
    assert sandbox._cleanup_session_best_effort(sandbox._client, "session", context="test") is False
    assert sandbox.execution_outcome_uncertain
    assert not sandbox.command_outcome_uncertain


def test_mutable_runtime_client_requires_verification_before_another_dispatch(sandbox):
    sandbox._guard_mutable_runtime_endpoint = True
    sandbox.require_runtime_recovery()
    assert "needs verification" in sandbox.execute_command("produce result")
    sandbox._client.shell.create_session.assert_not_called()
    sandbox._client.shell.exec_command.assert_not_called()


@pytest.mark.parametrize("session_id", [None, "old-session"])
@pytest.mark.parametrize("error_type", [httpx.ReadError, httpx.WriteError, httpx.RemoteProtocolError])
def test_list_dir_transport_failure_fences_before_cleanup_and_recovers(sandbox, session_id, error_type):
    sandbox._default_shell_corrupted = session_id is not None
    sandbox._recovery_session_id = session_id
    client = sandbox._client
    client.shell.exec_command.side_effect = [error_type("connection lost"), completed()]

    cleanup_states = []

    def cleanup(*args, **kwargs):
        cleanup_states.append((sandbox._recovery_session_id, sandbox._default_shell_corrupted))
        raise httpx.ReadError("cleanup also failed")

    client.shell.cleanup_session.side_effect = cleanup
    with pytest.raises(OSError, match="unknown"):
        sandbox.list_dir("/test")
    assert client.shell.exec_command.call_count == 1
    assert sandbox._default_shell_corrupted
    assert sandbox._recovery_session_id is None
    assert sandbox._lock.acquire(blocking=False)
    sandbox._lock.release()
    if session_id:
        assert cleanup_states == [(None, True)]
        client.shell.cleanup_session.assert_called_once_with(session_id, request_options={"timeout_in_seconds": 5, "max_retries": 0})
    else:
        assert cleanup_states == [(None, True)]
        client.shell.cleanup_session.assert_called_once()
    assert sandbox.list_dir("/test") == ["/test", "/test/file"]
    replacement = client.shell.create_session.call_args.kwargs["id"]
    assert replacement != session_id
    assert client.shell.exec_command.call_args.kwargs["id"] == replacement


@pytest.mark.parametrize("session_id", [None, "missing-session"])
def test_list_dir_missing_session_is_forgotten_without_replaying(sandbox, session_id):
    sandbox._default_shell_corrupted = session_id is not None
    sandbox._recovery_session_id = session_id
    client = sandbox._client
    client.shell.exec_command.side_effect = [ApiError(status_code=404, body={"message": "Shell session not found"}), completed()]
    with pytest.raises(OSError):
        sandbox.list_dir("/test")
    assert client.shell.exec_command.call_count == 1
    assert sandbox._default_shell_corrupted
    assert sandbox._recovery_session_id is None
    client.shell.cleanup_session.assert_not_called()
    assert sandbox.list_dir("/test") == ["/test", "/test/file"]
    replacement = client.shell.create_session.call_args.kwargs["id"]
    assert replacement != session_id
    assert client.shell.exec_command.call_args.kwargs["id"] == replacement


@pytest.mark.parametrize("status,body", [(404, {"message": "route not found"}), (503, {"message": "session not found"}), (404, "session not found")])
def test_list_dir_other_api_errors_do_not_discard_recovery_session(sandbox, status, body):
    sandbox._default_shell_corrupted = True
    sandbox._recovery_session_id = "keep-session"
    sandbox._client.shell.exec_command.side_effect = ApiError(status_code=status, body=body)
    with pytest.raises(OSError):
        sandbox.list_dir("/test")
    assert sandbox._recovery_session_id == "keep-session"
    sandbox._client.shell.create_session.assert_not_called()
    sandbox._client.shell.cleanup_session.assert_not_called()


@pytest.mark.parametrize("scoped", [False, True])
@pytest.mark.parametrize("error_type", [httpx.ReadError, httpx.WriteError, httpx.RemoteProtocolError])
def test_command_transport_failure_fences_without_replay(sandbox, scoped, error_type):
    client = sandbox._client
    sandbox._default_shell_corrupted = True
    sandbox._recovery_session_id = "default-session"
    sandbox._scoped_shell_sessions["task"] = _ScopedShellSession(session_id="scoped-session")
    client.shell.exec_command.side_effect = [error_type("connection lost"), completed("recovered")]
    invoke = (lambda: sandbox.execute_command_in_scope("echo test", scope_id="task")) if scoped else (lambda: sandbox.execute_command("echo test"))
    result = invoke()
    assert "unknown" in result
    assert "not retried" in result
    assert client.shell.exec_command.call_count == 1
    if scoped:
        assert sandbox._scoped_shell_sessions["task"].session_id is None
        assert sandbox._recovery_session_id == "default-session"
    else:
        assert sandbox._recovery_session_id is None
        assert sandbox._scoped_shell_sessions["task"].session_id == "scoped-session"
    client.shell.cleanup_session.assert_called_once_with("scoped-session" if scoped else "default-session", request_options={"timeout_in_seconds": 5, "max_retries": 0})
    assert invoke() == "recovered"
    assert client.shell.exec_command.call_args.kwargs["id"] == client.shell.create_session.call_args.kwargs["id"]


@pytest.mark.parametrize("scoped", [False, True])
def test_replacement_transport_failure_is_cleaned_up_without_third_attempt(sandbox, scoped):
    client = sandbox._client
    sandbox._default_shell_corrupted = True
    sandbox._recovery_session_id = "default-session"
    sandbox._scoped_shell_sessions["task"] = _ScopedShellSession(session_id="scoped-session")
    missing_session = ApiError(status_code=404, body={"message": "Session not found"})
    client.shell.exec_command.side_effect = [missing_session, httpx.RemoteProtocolError("connection dropped during recovery")]
    result = sandbox.execute_command_in_scope("echo test", scope_id="task") if scoped else sandbox.execute_command("echo test")
    assert "unknown" in result
    assert "not retried" in result
    assert client.shell.exec_command.call_count == 2
    replacement = client.shell.create_session.call_args.kwargs["id"]
    assert client.shell.cleanup_session.call_args.args == (replacement,)
    assert client.shell.cleanup_session.call_args.kwargs == {"request_options": {"timeout_in_seconds": 5, "max_retries": 0}}
    assert (sandbox._scoped_shell_sessions["task"].session_id if scoped else sandbox._recovery_session_id) is None
