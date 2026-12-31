"""Control requests name the admitted immutable container, never a recycled IP."""

import base64
import json
import subprocess
from types import SimpleNamespace

import httpx
import pytest

from deerflow.agent_instances.docker_transport import DockerControlTransport


def test_snapshot_in_the_exact_container_does_not_open_another_pty():
    from deerflow.community.aio_sandbox.aio_sandbox import AioSandbox

    calls = []

    def run(command, **options):
        calls.append((command, options))
        return SimpleNamespace(returncode=0, stdout=b"DF_ABORT_SNAPSHOT 40:70012 502:90122 \nDF_ABORT_DONE\n")

    sandbox = AioSandbox("example", "http://127.0.0.1:8080", control_transport=DockerControlTransport("b" * 64, runner=run))
    try:
        assert sandbox._snapshot_existing_abort_processes(None, "unique-token") == {(40, 70012), (502, 90122)}
    finally:
        sandbox.close()
    ((command, options),) = calls
    assert command == ["docker", "exec", "-i", "b" * 64, "/bin/sh", "-s"]
    assert options["timeout"] == 5
    assert b"DEERFLOW_SANDBOX_ABORT_TOKEN=unique-token" in options["input"]
    assert b"/proc/[0-9]*" in options["input"] and b"/stat" in options["input"]


def test_snapshot_generations_match_only_the_original_shell_jobs(tmp_path):
    from deerflow.community.aio_sandbox.aio_sandbox import AioSandbox
    from deerflow.sandbox.sandbox import ABORT_TOKEN_ENV

    for pid, token, ticks in ((13, "one", 120), (42, "one-more", 122), (300, "other", 124), (511, "one", 130)):
        row = tmp_path / "proc" / str(pid)
        row.mkdir(parents=True)
        (row / "environ").write_bytes(f"OTHER=1\0{ABORT_TOKEN_ENV}={token}\0".encode())
        (row / "stat").write_text(f"{pid} (name) more) S " + "0 " * 18 + f"{ticks} 0\n")

    def run(command, **options):
        options["input"] = options["input"].replace(b"/proc/", b"./proc/")
        return subprocess.run(command[-2:], cwd=tmp_path, **options)

    sandbox = AioSandbox("example", "http://127.0.0.1:8080", control_transport=DockerControlTransport("b" * 64, runner=run))
    try:
        assert sandbox._snapshot_existing_abort_processes(None, "one") == {(13, 120), (511, 130)}
        assert sandbox._snapshot_existing_abort_processes(None, "missing") == set()
    finally:
        sandbox.close()


@pytest.mark.parametrize("failure", ["tr", "grep", "stat"])
def test_scan_failure_cannot_dispatch_over_an_older_job(tmp_path, failure):
    from deerflow.community.aio_sandbox.aio_sandbox import AioSandbox
    from deerflow.sandbox.sandbox import ABORT_TOKEN_ENV

    row = tmp_path / "proc" / "13"
    row.mkdir(parents=True)
    (row / "environ").write_bytes(f"{ABORT_TOKEN_ENV}=job\0".encode())
    if failure != "stat":
        (row / "stat").write_text("13 (older) S " + "0 " * 18 + "120 0\n")

    calls = []

    def run(command, **options):
        calls.append(command)
        assert command[-2:] == ["/bin/sh", "-s"]
        options["input"] = f"{failure}() {{ return 2; }}\n".encode() + options["input"].replace(b"/proc/", b"./proc/")
        return subprocess.run(command[-2:], cwd=tmp_path, **options)

    sandbox = AioSandbox("example", "http://127.0.0.1:8080", control_transport=DockerControlTransport("b" * 64, runner=run))
    sandbox._session_abort_tokens["session"] = "job"
    try:
        with pytest.raises(RuntimeError, match="background jobs"):
            sandbox._exec_shell(None, "do not dispatch", session_id="session", timeout=10)
    finally:
        sandbox.close()
    assert len(calls) == 1


@pytest.mark.parametrize("status,reply", [(0, b""), (0, b"DF_ABORT_SNAPSHOT 2:3 \n"), (0, b"DF_ABORT_SNAPSHOT malformed \nDF_ABORT_DONE\n"), (1, b"DF_ABORT_SNAPSHOT \nDF_ABORT_DONE\n")])
def test_incomplete_docker_snapshot_refuses_dispatch_without_fallback(status, reply):
    from deerflow.community.aio_sandbox.aio_sandbox import AioSandbox

    calls = []

    def run(command, **options):
        calls.append(command)
        return SimpleNamespace(returncode=status, stdout=reply)

    sandbox = AioSandbox("example", "http://127.0.0.1:8080", control_transport=DockerControlTransport("b" * 64, runner=run))
    sandbox._session_abort_tokens["session"] = "job"
    try:
        with pytest.raises(RuntimeError, match="background jobs"):
            sandbox._exec_shell(None, "do not dispatch", session_id="session", timeout=10)
    finally:
        sandbox.close()
    assert len(calls) == 1


def test_exact_container_request_preserves_binary_payload_and_response():
    calls = []

    def run(command, **kwargs):
        calls.append((command, kwargs))
        body = json.loads(kwargs["input"])
        assert body["url"] == "http://127.0.0.1:8080/v1/files"
        assert base64.b64decode(body["body"]) == b"\x00\xff"
        return SimpleNamespace(returncode=0, stdout=json.dumps({"status": 201, "headers": [["content-type", "application/octet-stream"]], "body": base64.b64encode(b"\x01\xfe").decode()}).encode(), stderr=b"")

    transport = DockerControlTransport("a" * 64, runner=run)
    with httpx.Client(transport=transport) as client:
        response = client.post("http://127.0.0.1:8080/v1/files", content=b"\x00\xff")
    assert response.status_code == 201 and response.content == b"\x01\xfe"
    assert calls[0][0][:5] == ["docker", "exec", "-i", "a" * 64, "python3"]
    assert "\x00" not in " ".join(calls[0][0])


@pytest.mark.parametrize("url", ["http://172.17.0.3:8080/v1/sandbox", "https://127.0.0.1:8080/v1/sandbox", "http://localhost:80/", "http://example.com/"])
def test_network_endpoint_or_redirect_is_never_a_control_fallback(url):
    def forbidden(*args, **kwargs):
        raise AssertionError("Rejected requests must not execute")

    with httpx.Client(transport=DockerControlTransport("a" * 64, runner=forbidden)) as client:
        with pytest.raises(httpx.TransportError):
            client.get(url)


def test_removed_container_has_no_name_or_ip_retry():
    calls = []

    def missing(command, **kwargs):
        calls.append(command)
        return SimpleNamespace(returncode=1, stdout=b"", stderr=b"container is gone")

    with httpx.Client(transport=DockerControlTransport("a" * 64, runner=missing)) as client:
        with pytest.raises(httpx.TransportError):
            client.get("http://127.0.0.1:8080/v1/sandbox")
    assert len(calls) == 1 and calls[0][3] == "a" * 64


def test_instance_sdk_download_root_is_explicit_and_does_not_change_legacy_guard(monkeypatch):
    from deerflow.community.aio_sandbox.aio_sandbox import AioSandbox

    bound = AioSandbox("instance", "http://127.0.0.1:8080", download_roots=("/mnt/spaces/home",))
    ordinary = AioSandbox("ordinary", "http://127.0.0.1:8080")
    try:
        for sandbox, path in ((bound, "/mnt/user-data/file"), (bound, "/mnt/spaces/another/file"), (bound, "/mnt/spaces/home/../../etc/passwd"), (ordinary, "/mnt/spaces/home/file")):
            with pytest.raises(PermissionError):
                sandbox.download_file(path)
    finally:
        bound.close()
        ordinary.close()


@pytest.mark.parametrize("requested,forwarded", [(605, 605), (630, 630), (1000, 630)])
def test_control_timeout_preserves_default_command_reply_and_remains_bounded(requested, forwarded):
    calls = []

    def run(command, **kwargs):
        calls.append(kwargs)
        return SimpleNamespace(returncode=0, stdout=json.dumps({"status": 200, "headers": [], "body": ""}).encode())

    with httpx.Client(transport=DockerControlTransport("a" * 64, runner=run)) as client:
        assert client.get("http://127.0.0.1:8080/v1/shell", timeout=requested).status_code == 200
    assert json.loads(calls[0]["input"])["timeout"] == forwarded
    assert calls[0]["timeout"] == forwarded + 5


async def prepared_client_kwargs(monkeypatch, paths, httpx):
    """What preparation builds one run's client with, and the commands it sends."""
    from unittest.mock import AsyncMock, MagicMock

    from deerflow.agent_instances import runtime
    from deerflow.config.app_config import AppConfig

    captured = {}
    sandbox = MagicMock()
    sandbox.execute_command.return_value = "HARTMESH_HOME_READY\n"

    def build_sandbox(*args, **kwargs):
        captured.update(kwargs)
        return sandbox

    # A bare request transport: preparation asks nothing else of the container.
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={}))
    monkeypatch.setattr("deerflow.agent_instances.docker_transport.DockerControlTransport", lambda container_id: transport)
    monkeypatch.setattr("deerflow.community.aio_sandbox.aio_sandbox.AioSandbox", build_sandbox)
    monkeypatch.setattr(runtime, "InstanceSandboxProvider", lambda execution, client, **kwargs: client)
    baseline = SimpleNamespace(_config={"max_bash_sessions": 3}, sandbox_ready_timeout=lambda: 5)
    execution = SimpleNamespace(authority=SimpleNamespace(validate=AsyncMock()), thread_paths=paths)
    attached = SimpleNamespace(id="attachment", container_id="a" * 64)
    capture = SimpleNamespace(revision="fixed-package", files=[])
    assert await runtime._prepare_client(execution, baseline, attached, capture, AppConfig(sandbox={"use": "deerflow.sandbox.local:LocalSandboxProvider"})) is sandbox
    execution.authority.validate.assert_awaited_once_with(execution)
    return captured, [call.args[0] for call in sandbox.execute_command.call_args_list]


@pytest.mark.asyncio
async def test_instance_client_uses_configured_bash_capacity(monkeypatch):
    from test_agent_execution_runtime import execution

    paths = execution().thread_paths
    captured, _ = await prepared_client_kwargs(monkeypatch, paths, httpx)
    assert captured["max_bash_sessions"] == 3
    # A command starts in the conversation's own folder; the Home as a whole stays downloadable.
    assert captured["home_dir"] == paths["workspace_path"] == "/mnt/spaces/home/conversations/chat"
    assert captured["download_roots"] == ("/mnt/spaces/home",)
