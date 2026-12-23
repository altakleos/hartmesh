from __future__ import annotations

import logging
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import RLock, Thread, get_ident
from unittest.mock import Mock

import pytest
import requests
import yaml

import deerflow.skills.storage as storage_mod
from deerflow.community.aio_sandbox import remote_backend as remote_backend_mod
from deerflow.community.aio_sandbox.remote_backend import RemoteSandboxBackend
from deerflow.community.aio_sandbox.sandbox_info import SandboxInfo
from deerflow.config.app_config import AppConfig
from deerflow.config.paths import SkillSandboxScope
from deerflow.config.sandbox_config import SandboxConfig
from deerflow.skills.types import SkillCategory


class _StubResponse:
    def __init__(
        self,
        *,
        status_code: int = 200,
        payload: object | None = None,
        json_exc: Exception | None = None,
        headers: dict | None = None,
    ):
        self.status_code = status_code
        self._payload = {} if payload is None else payload
        self._json_exc = json_exc
        self.headers = headers or {}
        self.ok = 200 <= status_code < 400
        self.text = ""

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            error = requests.HTTPError(f"HTTP {self.status_code}")
            error.response = self
            raise error

    def json(self) -> object:
        if self._json_exc is not None:
            raise self._json_exc
        return self._payload


@pytest.fixture
def qualified_create_transport(monkeypatch):
    """Supply ordinary provisioner storage evidence for tests of other response fields."""
    monkeypatch.setattr(RemoteSandboxBackend, "_require_case_safe_provisioner", lambda _backend: None)

    def install(post):
        def send(url, *, json, **kwargs):
            assert kwargs.pop("allow_redirects") is False
            response = post(url, json=json, **kwargs)
            if response.ok:
                payload = response.json()
                payload.setdefault("container_id", "pod-id")
                payload.setdefault("status", "Running")
                payload.setdefault("sandbox_id", json["sandbox_id"])
                payload["thread_storage_root_qualified"] = True
                payload["thread_data_directory"] = json["thread_data_directory"]
            return response

        monkeypatch.setattr(requests, "post", send)

    return install


@pytest.mark.parametrize("status", ["Running", "Pending", "Terminating", "Failed"])
def test_absence_requires_missing_pod_not_an_unhealthy_phase(monkeypatch, status):
    backend = RemoteSandboxBackend("http://provisioner:8002", api_key="test-key")
    calls = []

    def get(url, **kwargs):
        calls.append((url, kwargs["headers"]))
        return _StubResponse(payload={"sandbox_id": "sandbox-id", "exists": True, "status": status})

    monkeypatch.setattr(requests, "get", get)

    assert backend.is_absent("sandbox-id") is False
    assert calls == [("http://provisioner:8002/api/sandboxes/sandbox-id/presence", {"X-API-Key": "test-key"})]


def test_absence_accepts_only_confirmed_not_found(monkeypatch):
    backend = RemoteSandboxBackend("http://provisioner:8002")
    monkeypatch.setattr(requests, "get", lambda *_args, **_kwargs: _StubResponse(payload={"sandbox_id": "sandbox-id", "exists": False}))
    assert backend.is_absent("sandbox-id") is True
    # Old provisioners can report 404 for a missing Service while the Pod lives.
    monkeypatch.setattr(requests, "get", lambda *_args, **_kwargs: _StubResponse(status_code=404))
    with pytest.raises(RuntimeError):
        backend.is_absent("sandbox-id")


@pytest.mark.parametrize("payload", [{}, {"exists": False}, {"sandbox_id": "another-id", "exists": False}, {"sandbox_id": "sandbox-id", "exists": "false"}])
def test_absence_rejects_unattested_or_mismatched_responses(monkeypatch, payload):
    backend = RemoteSandboxBackend("http://provisioner:8002")
    monkeypatch.setattr(requests, "get", lambda *_args, **_kwargs: _StubResponse(payload=payload))
    with pytest.raises(RuntimeError):
        backend.is_absent("sandbox-id")


@pytest.mark.parametrize("generation", ["pod-generation", None])
def test_runtime_inspection_preserves_pod_identity_without_a_service(monkeypatch, generation):
    backend = RemoteSandboxBackend("http://provisioner:8002", api_key="test-key")
    calls = []

    def get(url, **kwargs):
        calls.append((url, kwargs["headers"]))
        return _StubResponse(payload={"sandbox_id": "sandbox-id", "exists": True, "container_id": generation})

    monkeypatch.setattr(requests, "get", get)

    info = backend.inspect_runtime("sandbox-id")
    assert info.sandbox_id == "sandbox-id"
    assert info.container_id == generation
    assert info.sandbox_url == ""
    assert calls == [("http://provisioner:8002/api/sandboxes/sandbox-id/presence", {"X-API-Key": "test-key"})]


def test_runtime_inspection_returns_none_only_after_attested_absence(monkeypatch):
    backend = RemoteSandboxBackend("http://provisioner:8002")
    monkeypatch.setattr(requests, "get", lambda *_args, **_kwargs: _StubResponse(payload={"sandbox_id": "sandbox-id", "exists": False}))
    assert backend.inspect_runtime("sandbox-id") is None


@pytest.mark.parametrize(
    "payload",
    [
        {"sandbox_id": "sandbox-id", "exists": True, "container_id": False},
        {"sandbox_id": "sandbox-id", "exists": True, "container_id": ""},
        {"sandbox_id": "sandbox-id", "exists": False, "container_id": "still-present"},
    ],
)
def test_runtime_inspection_rejects_inconsistent_generation_metadata(monkeypatch, payload):
    backend = RemoteSandboxBackend("http://provisioner:8002")
    monkeypatch.setattr(requests, "get", lambda *_args, **_kwargs: _StubResponse(payload=payload))
    with pytest.raises(RuntimeError):
        backend.inspect_runtime("sandbox-id")


@pytest.mark.parametrize("failure", [requests.ConnectionError("provisioner unavailable"), ValueError("invalid response JSON")])
def test_runtime_inspection_errors_do_not_attest_absence(monkeypatch, failure):
    backend = RemoteSandboxBackend("http://provisioner:8002")

    def get(*_args, **_kwargs):
        if isinstance(failure, requests.RequestException):
            raise failure
        return _StubResponse(json_exc=failure)

    monkeypatch.setattr(requests, "get", get)
    with pytest.raises(RuntimeError):
        backend.inspect_runtime("sandbox-id")


@pytest.mark.parametrize(
    "container_path",
    [
        "/",
        "relative-skills",
        "//custom-skills",
        "/custom//skills",
        "/custom/../skills",
        "/mnt",
        "/mnt/user-data/skills",
        "/mnt/acp-workspace/skills",
        "/mnt/integrations/lark-cli/skills",
    ],
)
def test_skills_container_path_rejects_unsafe_or_noncanonical_roots(
    container_path,
):
    with pytest.raises(ValueError):
        remote_backend_mod._normalize_skills_container_path(container_path)


def test_skills_container_path_accepts_isolated_custom_root():
    assert remote_backend_mod._normalize_skills_container_path("/custom-skills") == "/custom-skills"


def test_list_running_delegates_to_provisioner_list(monkeypatch):
    backend = RemoteSandboxBackend("http://provisioner:8002")
    sandbox_info = SandboxInfo(sandbox_id="test-id", sandbox_url="http://localhost:8080")

    def mock_list():
        return [sandbox_info]

    monkeypatch.setattr(backend, "_provisioner_list", mock_list)

    assert backend.list_running() == [sandbox_info]


def test_provisioner_list_returns_sandbox_infos_and_filters_invalid_entries(monkeypatch):
    backend = RemoteSandboxBackend("http://provisioner:8002")

    def mock_get(url: str, timeout: int, headers=None):
        assert url == "http://provisioner:8002/api/sandboxes"
        assert timeout == 10
        assert headers == {}
        return _StubResponse(
            payload={
                "sandboxes": [
                    {"sandbox_id": "abc123", "sandbox_url": "http://k3s:31001"},
                    {"sandbox_id": "missing-url"},
                    {"sandbox_url": "http://k3s:31002"},
                ]
            }
        )

    monkeypatch.setattr(requests, "get", mock_get)

    infos = backend._provisioner_list()
    assert len(infos) == 1
    assert infos[0].sandbox_id == "abc123"
    assert infos[0].sandbox_url == "http://k3s:31001"


def test_provisioner_list_marks_insufficient_shell_capacity_for_replacement(monkeypatch):
    backend = RemoteSandboxBackend(
        "http://provisioner:8002",
        max_shell_sessions=13,
    )

    def mock_get(url: str, timeout: int, headers=None):
        return _StubResponse(
            payload={
                "sandboxes": [
                    {
                        "sandbox_id": "abc123",
                        "sandbox_url": "http://k3s:31001",
                        "max_shell_sessions": 10,
                    }
                ]
            }
        )

    monkeypatch.setattr(requests, "get", mock_get)

    infos = backend._provisioner_list()

    assert len(infos) == 1
    assert infos[0].requires_replacement is True


def test_provisioner_list_sends_auth_header_when_api_key_set(monkeypatch):
    backend = RemoteSandboxBackend("http://provisioner:8002", api_key="secret")
    captured: list[dict] = []

    def mock_get(url: str, timeout: int, headers=None):
        captured.append({"headers": headers})
        return _StubResponse(payload={"sandboxes": []})

    monkeypatch.setattr(requests, "get", mock_get)

    backend._provisioner_list()
    assert captured[0]["headers"] == {"X-API-Key": "secret"}


def test_shipped_provisioner_example_sends_the_key(monkeypatch):
    # The provisioner answers 401 to every /api/* request without the key, so
    # uncommenting the example must also configure it.
    example = (Path(__file__).resolve().parents[2] / "config.example.yaml").read_text(encoding="utf-8")
    block = example.split("# Option 4: Provisioner-managed AIO Sandbox", 1)[1].split("\n\n", 1)[0]
    lines = block[block.index("# sandbox:") :].splitlines()
    uncommented = yaml.safe_load("\n".join(line.removeprefix("# ") for line in lines))
    monkeypatch.setenv("PROVISIONER_API_KEY", "example-key")
    sandbox = SandboxConfig(**AppConfig.resolve_env_variables(uncommented)["sandbox"])
    backend = RemoteSandboxBackend(sandbox.provisioner_url, api_key=sandbox.provisioner_api_key or "")
    captured: list[dict] = []

    def mock_get(url: str, timeout: int, headers=None):
        captured.append({"url": url, "headers": headers})
        return _StubResponse(payload={"sandboxes": []})

    monkeypatch.setattr(requests, "get", mock_get)

    backend._provisioner_list()
    assert captured == [{"url": "http://provisioner:8002/api/sandboxes", "headers": {"X-API-Key": "example-key"}}]


def test_provisioner_list_sends_stripped_key_when_configured_key_has_whitespace(monkeypatch):
    # A Secret mounted through envFrom keeps its trailing newline; the raw
    # value would make requests refuse the header before anything is sent.
    backend = RemoteSandboxBackend("http://provisioner:8002", api_key="secret\r\n")
    captured: list[dict] = []

    def mock_get(url: str, timeout: int, headers=None):
        captured.append({"headers": headers})
        return _StubResponse(payload={"sandboxes": []})

    monkeypatch.setattr(requests, "get", mock_get)

    backend._provisioner_list()
    assert captured[0]["headers"] == {"X-API-Key": "secret"}


def test_provisioner_list_sends_no_header_for_whitespace_only_key(monkeypatch):
    backend = RemoteSandboxBackend("http://provisioner:8002", api_key=" \r\n")
    captured: list[dict] = []

    def mock_get(url: str, timeout: int, headers=None):
        captured.append({"headers": headers})
        return _StubResponse(payload={"sandboxes": []})

    monkeypatch.setattr(requests, "get", mock_get)

    backend._provisioner_list()
    assert captured[0]["headers"] == {}


def test_provisioner_list_redacts_key_from_transport_refusal(monkeypatch, caplog):
    backend = RemoteSandboxBackend("http://provisioner:8002", api_key="secret")
    refusal = requests.exceptions.InvalidHeader("Invalid leading whitespace, reserved character(s), or return character(s) in header value: 'secret\\r\\n'")

    def mock_get(url: str, timeout: int, headers=None):
        raise refusal

    monkeypatch.setattr(requests, "get", mock_get)

    with caplog.at_level(logging.WARNING):
        assert backend._provisioner_list() == []
    assert "secret" not in caplog.text
    assert "[REDACTED]" in caplog.text


def test_create_failure_redacts_key_from_error_and_log(monkeypatch, qualified_create_transport, caplog):
    backend = RemoteSandboxBackend("http://provisioner:8002", api_key="secret")
    monkeypatch.setattr(remote_backend_mod, "user_should_see_legacy_skills", lambda _user_id: False)
    refusal = requests.exceptions.InvalidHeader("Invalid leading whitespace, reserved character(s), or return character(s) in header value: 'secret\\r\\n'")

    def mock_post(url: str, json=None, timeout: int = 0, headers=None):
        raise refusal

    qualified_create_transport(mock_post)

    with caplog.at_level(logging.ERROR):
        with pytest.raises(RuntimeError, match="Provisioner create failed") as excinfo:
            backend.create("thread-1", "abc123", user_id="user-1")
    assert "secret" not in str(excinfo.value)
    assert "[REDACTED]" in str(excinfo.value)
    assert "secret" not in caplog.text


def test_inspect_runtime_failure_redacts_key_from_error(monkeypatch):
    backend = RemoteSandboxBackend("http://provisioner:8002", api_key="secret")
    refusal = requests.exceptions.InvalidHeader("Invalid leading whitespace, reserved character(s), or return character(s) in header value: 'secret\\r\\n'")

    def mock_get(url: str, timeout: int, headers=None):
        raise refusal

    monkeypatch.setattr(requests, "get", mock_get)

    with pytest.raises(RuntimeError, match="Could not inspect runtime") as excinfo:
        backend.inspect_runtime("abc123")
    assert "secret" not in str(excinfo.value)
    assert "[REDACTED]" in str(excinfo.value)


def test_transport_refusal_chain_never_carries_the_key(monkeypatch):
    # Upstream logger.exception / exc_info=True callers print the whole cause
    # chain; the unredacted transport exception must not survive in it.
    backend = RemoteSandboxBackend("http://provisioner:8002", api_key="secret")
    refusal = requests.exceptions.InvalidHeader("Invalid leading whitespace, reserved character(s), or return character(s) in header value: 'secret\\r\\n'")

    def mock_get(url: str, timeout: int, headers=None):
        raise refusal

    monkeypatch.setattr(requests, "get", mock_get)

    with pytest.raises(RuntimeError) as excinfo:
        backend.inspect_runtime("abc123")
    rendered = "".join(traceback.format_exception(type(excinfo.value), excinfo.value, excinfo.value.__traceback__))
    assert "secret" not in rendered
    assert "[REDACTED]" in rendered


def test_redaction_scrubs_repr_escaped_interior_whitespace(monkeypatch):
    # A multi-line Secret value keeps interior newlines after strip; the
    # transport quotes it repr-escaped, so the raw substring never matches.
    backend = RemoteSandboxBackend("http://provisioner:8002", api_key="sec\nret")
    refusal = requests.exceptions.InvalidHeader("Invalid leading whitespace, reserved character(s), or return character(s) in header value: 'sec\\nret'")

    def mock_get(url: str, timeout: int, headers=None):
        raise refusal

    monkeypatch.setattr(requests, "get", mock_get)

    with pytest.raises(RuntimeError) as excinfo:
        backend.inspect_runtime("abc123")
    message = str(excinfo.value)
    assert "sec\\nret" not in message
    assert "sec\nret" not in message
    assert "[REDACTED]" in message


def test_destroy_failure_redacts_key_from_error(monkeypatch):
    backend = RemoteSandboxBackend("http://provisioner:8002", api_key="secret")
    refusal = requests.exceptions.InvalidHeader("Invalid leading whitespace, reserved character(s), or return character(s) in header value: 'secret\\r\\n'")

    def mock_delete(url: str, timeout: int, headers=None, **kwargs):
        raise refusal

    monkeypatch.setattr(requests, "delete", mock_delete)

    with pytest.raises(RuntimeError, match="Provisioner destroy failed") as excinfo:
        backend.destroy(SandboxInfo(sandbox_id="abc123", sandbox_url="http://k3s:31001", container_id="pod-id"))
    assert "secret" not in str(excinfo.value)
    assert "[REDACTED]" in str(excinfo.value)


def test_health_check_failure_redacts_key_from_error(monkeypatch):
    backend = RemoteSandboxBackend("http://provisioner:8002", api_key="secret")
    refusal = requests.exceptions.InvalidHeader("Invalid leading whitespace, reserved character(s), or return character(s) in header value: 'secret\\r\\n'")

    def mock_get(url: str, timeout: int, headers=None):
        raise refusal

    monkeypatch.setattr(requests, "get", mock_get)

    with pytest.raises(RuntimeError, match="Provisioner health check failed") as excinfo:
        backend.is_alive(SandboxInfo(sandbox_id="abc123", sandbox_url="http://k3s:31001"))
    assert "secret" not in str(excinfo.value)
    assert "[REDACTED]" in str(excinfo.value)


def test_discover_failure_redacts_key_from_log(monkeypatch, caplog):
    backend = RemoteSandboxBackend("http://provisioner:8002", api_key="secret")
    refusal = requests.exceptions.InvalidHeader("Invalid leading whitespace, reserved character(s), or return character(s) in header value: 'secret\\r\\n'")

    def mock_get(url: str, timeout: int, headers=None):
        raise refusal

    monkeypatch.setattr(requests, "get", mock_get)

    with caplog.at_level(logging.DEBUG, logger="deerflow.community.aio_sandbox.remote_backend"):
        assert backend.discover("abc123") is None
    assert "secret" not in caplog.text
    assert "[REDACTED]" in caplog.text


def test_none_api_key_reads_as_unconfigured(monkeypatch):
    backend = RemoteSandboxBackend("http://provisioner:8002", api_key=None)
    captured: list[dict] = []

    def mock_get(url: str, timeout: int, headers=None):
        captured.append({"headers": headers})
        return _StubResponse(payload={"sandboxes": []})

    monkeypatch.setattr(requests, "get", mock_get)

    backend._provisioner_list()
    assert captured[0]["headers"] == {}


def test_stripped_key_survives_real_transport_header_validation():
    # The transport's own header validation stays in the loop: requests must
    # accept the header and the server must receive the stripped key.
    key = "sk-provisioner-test-4f7c2a91"
    received: list[dict[str, str]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            received.append({name.lower(): value for name, value in self.headers.items()})
            body = b'{"sandboxes": []}'
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        backend = RemoteSandboxBackend(f"http://127.0.0.1:{server.server_port}", api_key=f"{key}\r\n")
        assert backend.list_running() == []
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
    assert received and received[0]["x-api-key"] == key


def test_provisioner_list_returns_empty_on_request_exception(monkeypatch):
    backend = RemoteSandboxBackend("http://provisioner:8002")

    def mock_get(url: str, timeout: int, headers=None):
        raise requests.RequestException("network down")

    monkeypatch.setattr(requests, "get", mock_get)

    assert backend._provisioner_list() == []


def test_provisioner_list_returns_empty_when_payload_is_not_dict(monkeypatch):
    backend = RemoteSandboxBackend("http://provisioner:8002")

    def mock_get(url: str, timeout: int, headers=None):
        return _StubResponse(payload=[{"sandbox_id": "abc", "sandbox_url": "http://k3s:31001"}])

    monkeypatch.setattr(requests, "get", mock_get)

    assert backend._provisioner_list() == []


def test_provisioner_list_returns_empty_when_sandboxes_is_not_list(monkeypatch):
    backend = RemoteSandboxBackend("http://provisioner:8002")

    def mock_get(url: str, timeout: int, headers=None):
        return _StubResponse(payload={"sandboxes": {"sandbox_id": "abc"}})

    monkeypatch.setattr(requests, "get", mock_get)

    assert backend._provisioner_list() == []


def test_provisioner_list_skips_non_dict_sandbox_entries(monkeypatch):
    backend = RemoteSandboxBackend("http://provisioner:8002")

    def mock_get(url: str, timeout: int, headers=None):
        return _StubResponse(
            payload={
                "sandboxes": [
                    {"sandbox_id": "abc123", "sandbox_url": "http://k3s:31001"},
                    "bad-entry",
                    123,
                    None,
                ]
            }
        )

    monkeypatch.setattr(requests, "get", mock_get)

    infos = backend._provisioner_list()
    assert len(infos) == 1
    assert infos[0].sandbox_id == "abc123"
    assert infos[0].sandbox_url == "http://k3s:31001"


@pytest.mark.parametrize(
    ("categories", "expected"),
    [
        ([SkillCategory.LEGACY], True),
        (["legacy"], True),
        ([SkillCategory.CUSTOM], False),
    ],
)
def test_user_should_see_legacy_skills_follows_storage_visibility_rule(monkeypatch, categories, expected):
    class _Storage:
        def load_skills(self, *, enabled_only: bool = False):
            assert enabled_only is False
            return [type("SkillStub", (), {"category": category})() for category in categories]

    monkeypatch.setattr(storage_mod, "get_or_new_user_skill_storage", lambda user_id: _Storage())

    assert storage_mod.user_should_see_legacy_skills("user-1") is expected


@pytest.mark.parametrize("expected_user_id", [None, "owner-1"])
def test_create_delegates_to_provisioner_create(monkeypatch, expected_user_id):
    backend = RemoteSandboxBackend("http://provisioner:8002")
    expected = SandboxInfo(sandbox_id="abc123", sandbox_url="http://k3s:31001")

    def mock_create(
        thread_id: str,
        sandbox_id: str,
        extra_mounts=None,
        *,
        user_id=None,
        skills_container_path="/mnt/skills",
        provision_lark_cli_runtime=False,
        provision_lark_cli_broker=False,
    ):
        assert thread_id == "thread-1"
        assert sandbox_id == "abc123"
        assert extra_mounts == [("/host", "/container", False)]
        assert user_id == expected_user_id
        assert skills_container_path == "/mnt/skills"
        assert provision_lark_cli_runtime is True
        assert provision_lark_cli_broker is False
        return expected

    monkeypatch.setattr(backend, "_provisioner_create", mock_create)

    result = backend.create(
        "thread-1",
        "abc123",
        extra_mounts=[("/host", "/container", False)],
        user_id=expected_user_id,
        provision_lark_cli_runtime=True,
    )
    assert result == expected


def test_provisioner_create_returns_sandbox_info(monkeypatch, qualified_create_transport):
    backend = RemoteSandboxBackend("http://provisioner:8002")
    monkeypatch.setattr(remote_backend_mod, "user_should_see_legacy_skills", lambda user_id: True)

    def mock_post(url: str, json: dict, timeout: int, headers=None):
        assert url == "http://provisioner:8002/api/qualified-sandboxes"
        assert json == {
            "sandbox_id": "abc123",
            "thread_id": "thread-1",
            "thread_data_directory": "thread-1",
            "user_id": "test-user-autouse",
            "include_legacy_skills": True,
            "skills_container_path": "/mnt/skills",
            "provision_lark_cli_runtime": False,
            "provision_lark_cli_broker": False,
        }
        assert timeout == 30
        return _StubResponse(payload={"sandbox_id": "abc123", "sandbox_url": "http://k3s:31001"})

    qualified_create_transport(mock_post)

    info = backend._provisioner_create("thread-1", "abc123")
    assert info.sandbox_id == "abc123"
    assert info.sandbox_url == "http://k3s:31001"


@pytest.mark.parametrize("capability", [None, False, True])
@pytest.mark.parametrize(("thread_id", "directory"), [("Case", "~43617365"), ("case", "case")])
def test_thread_create_requires_a_compatible_provisioner(monkeypatch, capability, thread_id, directory):
    backend = RemoteSandboxBackend("http://provisioner:8002", api_key="test-key")
    legacy_skills = Mock(return_value=False)
    monkeypatch.setattr(remote_backend_mod, "user_should_see_legacy_skills", legacy_skills)
    get = Mock(return_value=_StubResponse(payload={"case_safe_thread_directories": capability, "thread_storage_root_qualified": True}))
    post = Mock(return_value=_StubResponse(payload={"status": "Running", "sandbox_id": "sandbox-id", "sandbox_url": "http://sandbox", "container_id": "pod-id", "thread_data_directory": directory, "thread_storage_root_qualified": True}))
    monkeypatch.setattr(requests, "get", get)
    monkeypatch.setattr(requests, "post", post)

    if capability is True:
        assert backend.create(thread_id, "sandbox-id").thread_data_directory == directory
        assert post.call_args.args[0] == "http://provisioner:8002/api/qualified-sandboxes"
        assert post.call_args.kwargs["json"]["thread_id"] == thread_id
        assert post.call_args.kwargs["json"]["thread_data_directory"] == directory
        legacy_skills.assert_called_once()
    else:
        with pytest.raises(RuntimeError, match="must support case-safe thread storage"):
            backend.create(thread_id, "sandbox-id")
        post.assert_not_called()
        legacy_skills.assert_not_called()
    get.assert_called_once_with("http://provisioner:8002/api/capabilities", headers={"X-API-Key": "test-key"}, timeout=10)


def test_qualified_create_does_not_fall_back_if_post_reaches_an_old_provisioner(monkeypatch):
    backend = RemoteSandboxBackend("http://provisioner:8002")
    monkeypatch.setattr(remote_backend_mod, "user_should_see_legacy_skills", lambda _user_id: False)
    monkeypatch.setattr(requests, "get", Mock(return_value=_StubResponse(payload={"case_safe_thread_directories": True, "thread_storage_root_qualified": True})))
    post = Mock(return_value=_StubResponse(status_code=404))
    monkeypatch.setattr(requests, "post", post)

    with pytest.raises(RuntimeError, match="Provisioner create failed"):
        backend.create("case", "sandbox-id")

    assert post.call_count == 1
    assert post.call_args.args[0] == "http://provisioner:8002/api/qualified-sandboxes"


@pytest.mark.parametrize(
    ("directory", "generation", "qualified", "accepted"),
    [(None, "pod-id", True, False), ("Case", "pod-id", True, False), ("case", "different-pod", True, False), ("case", "pod-id", False, False), ("case", "pod-id", True, True)],
)
def test_cache_rechecks_the_current_pod_layout(monkeypatch, directory, generation, qualified, accepted):
    backend = RemoteSandboxBackend("http://provisioner:8002")
    cached = SandboxInfo("sandbox-id", "http://sandbox", container_id="pod-id", thread_data_directory="case", thread_storage_root_qualified=True)
    get = Mock(
        return_value=_StubResponse(payload={"status": "Running", "sandbox_id": "sandbox-id", "sandbox_url": "http://sandbox", "container_id": generation, "thread_data_directory": directory, "thread_storage_root_qualified": qualified})
    )
    monkeypatch.setattr(requests, "get", get)
    if accepted:
        backend.require_thread_data_directory("case", cached, user_id="alice", refresh=True)
    else:
        with pytest.raises(RuntimeError, match="could not attest"):
            backend.require_thread_data_directory("case", cached, user_id="alice", refresh=True)
    get.assert_called_once_with("http://provisioner:8002/api/sandboxes/sandbox-id", headers={}, timeout=10)


@pytest.mark.parametrize("thread_id", ["Case", "case"])
def test_discovery_rejects_unqualified_pod_before_policy_replacement(monkeypatch, thread_id):
    from deerflow.community.aio_sandbox.aio_sandbox_provider import AioSandboxProvider

    provider = AioSandboxProvider.__new__(AioSandboxProvider)
    provider._backend = RemoteSandboxBackend("http://provisioner:8002", max_shell_sessions=12)
    get = Mock(return_value=_StubResponse(payload={"status": "Running", "sandbox_id": "sandbox-id", "sandbox_url": "http://sandbox", "container_id": "legacy-pod", "max_shell_sessions": 10}))
    monkeypatch.setattr(requests, "get", get)
    with pytest.raises(RuntimeError, match="could not attest"):
        provider._discover_thread_sandbox(thread_id, "sandbox-id", user_id="alice")


@pytest.mark.asyncio
@pytest.mark.parametrize("qualified", [False, True])
async def test_retained_lowercase_tool_client_obtains_fresh_pod_evidence_off_loop(monkeypatch, qualified):
    from deerflow.community.aio_sandbox.aio_sandbox_provider import AioSandboxProvider
    from deerflow.sandbox.tools import _validate_chat_tool_client_async

    provider = AioSandboxProvider.__new__(AioSandboxProvider)
    provider._backend = RemoteSandboxBackend("http://provisioner:8002")
    provider._lock = RLock()
    provider._acquire_epoch = {}
    provider._assert_managed_publication = Mock()
    client = object()
    sandbox_id = "sandbox-id"
    provider._sandboxes = {sandbox_id: client}
    provider._sandbox_infos = {sandbox_id: SandboxInfo(sandbox_id, "http://sandbox", container_id="pod-id", thread_data_directory="case", thread_storage_root_qualified=True)}
    provider._active_sandbox_identity = {sandbox_id: ("alice", "case")}
    loop_thread = get_ident()

    def get(*_args, **_kwargs):
        assert get_ident() != loop_thread
        return _StubResponse(payload={"status": "Running", "sandbox_id": "sandbox-id", "sandbox_url": "http://sandbox", "container_id": "pod-id", "thread_data_directory": "case", "thread_storage_root_qualified": qualified})

    monkeypatch.setattr(requests, "get", get)
    if qualified:
        await _validate_chat_tool_client_async(provider, sandbox_id, client, thread_id="case", user_id="alice")
    else:
        with pytest.raises(RuntimeError, match="could not attest"):
            await _validate_chat_tool_client_async(provider, sandbox_id, client, thread_id="case", user_id="alice")


@pytest.mark.parametrize("reported", [None, False, True])
def test_broker_create_requires_attested_mode(monkeypatch, qualified_create_transport, reported):
    backend = RemoteSandboxBackend("http://provisioner:8002")
    monkeypatch.setattr(remote_backend_mod, "user_should_see_legacy_skills", lambda _user_id: False)
    payload = {"sandbox_url": "http://sandbox", "container_id": "pod-generation", "lark_cli_broker": reported}
    qualified_create_transport(lambda *_args, **_kwargs: _StubResponse(payload=payload))
    if reported is not True:
        with pytest.raises(RuntimeError, match="broker"):
            backend.create("thread", "sandbox", provision_lark_cli_broker=True)
    else:
        info = backend.create("thread", "sandbox", provision_lark_cli_broker=True)
        assert info.lark_cli_broker is True
        assert info.container_id == "pod-generation"


@pytest.mark.parametrize("status", [409, 503])
def test_create_config_conflict_marker_drops_cached_lark_broker_mode(monkeypatch, qualified_create_transport, status):
    """A marked 409/503 means the provisioner's lark config changed: re-probe next acquire."""
    from deerflow.integrations import lark_cli

    backend = RemoteSandboxBackend("http://provisioner:8002", api_key="test-key")
    monkeypatch.setattr(remote_backend_mod, "user_should_see_legacy_skills", lambda _user_id: False)
    cache_key = ("http://provisioner:8002", "test-key")
    stale = lark_cli._LarkBrokerModeCacheEntry(False, time.monotonic())
    monkeypatch.setattr(lark_cli.sandbox_lark_broker_active, "_cache", {cache_key: stale}, raising=False)
    headers = {lark_cli.PROVISIONER_CAPABILITY_REFRESH_HEADER: lark_cli.PROVISIONER_CAPABILITY_REFRESH_LARK_BROKER}
    qualified_create_transport(lambda *_args, **_kwargs: _StubResponse(status_code=status, headers=headers))

    with pytest.raises(RuntimeError, match="Provisioner create failed"):
        backend._provisioner_create("thread-1", "abc123", provision_lark_cli_runtime=True)

    assert cache_key not in lark_cli.sandbox_lark_broker_active._cache


def test_create_coordination_conflict_keeps_cached_lark_broker_mode(monkeypatch, qualified_create_transport):
    """A marker-less 409 (capacity / incompatible Pod / terminating) is not a config change."""
    from deerflow.integrations import lark_cli

    backend = RemoteSandboxBackend("http://provisioner:8002", api_key="test-key")
    monkeypatch.setattr(remote_backend_mod, "user_should_see_legacy_skills", lambda _user_id: False)
    cache_key = ("http://provisioner:8002", "test-key")
    cached = lark_cli._LarkBrokerModeCacheEntry(False, time.monotonic())
    monkeypatch.setattr(lark_cli.sandbox_lark_broker_active, "_cache", {cache_key: cached}, raising=False)
    qualified_create_transport(lambda *_args, **_kwargs: _StubResponse(status_code=409))

    with pytest.raises(RuntimeError, match="Provisioner create failed"):
        backend._provisioner_create("thread-1", "abc123", provision_lark_cli_runtime=True)

    assert lark_cli.sandbox_lark_broker_active._cache.get(cache_key) is cached


def test_create_request_error_without_response_keeps_cached_lark_broker_mode(monkeypatch, qualified_create_transport):
    from deerflow.integrations import lark_cli

    backend = RemoteSandboxBackend("http://provisioner:8002", api_key="test-key")
    monkeypatch.setattr(remote_backend_mod, "user_should_see_legacy_skills", lambda _user_id: False)
    cache_key = ("http://provisioner:8002", "test-key")
    cached = lark_cli._LarkBrokerModeCacheEntry(False, time.monotonic())
    monkeypatch.setattr(lark_cli.sandbox_lark_broker_active, "_cache", {cache_key: cached}, raising=False)
    qualified_create_transport(Mock(side_effect=requests.ConnectionError("unreachable")))

    with pytest.raises(RuntimeError, match="Provisioner create failed"):
        backend._provisioner_create("thread-1", "abc123", provision_lark_cli_runtime=True)

    assert lark_cli.sandbox_lark_broker_active._cache.get(cache_key) is cached


def test_discovery_reports_actual_broker_mode_and_generation(monkeypatch):
    backend = RemoteSandboxBackend("http://provisioner:8002")
    monkeypatch.setattr(requests, "get", lambda *_args, **_kwargs: _StubResponse(payload={"status": "Running", "sandbox_id": "sandbox", "sandbox_url": "http://sandbox", "container_id": "pod-generation", "lark_cli_broker": True}))
    info = backend.discover("sandbox")
    assert info.lark_cli_broker is True
    assert info.container_id == "pod-generation"


def test_provisioner_create_forwards_supported_extra_mounts(monkeypatch, qualified_create_transport):
    backend = RemoteSandboxBackend("http://provisioner:8002")
    monkeypatch.setattr(remote_backend_mod, "user_should_see_legacy_skills", lambda user_id: False)

    def mock_post(url: str, json: dict, timeout: int, headers=None):
        assert url == "http://provisioner:8002/api/qualified-sandboxes"
        assert json["include_legacy_skills"] is False
        assert json["extra_mounts"] == [
            {
                "host_path": "/state/users/alice/skills/integrations",
                "container_path": "/mnt/skills/integrations",
                "read_only": True,
            },
            {
                "host_path": "/state/users/alice/integrations/lark-cli/config",
                "container_path": "/mnt/integrations/lark-cli/config",
                "read_only": False,
            },
        ]
        assert timeout == 30
        return _StubResponse(payload={"sandbox_id": "abc123", "sandbox_url": "http://k3s:31001"})

    qualified_create_transport(mock_post)

    backend._provisioner_create(
        "thread-1",
        "abc123",
        extra_mounts=[
            ("/state/users/alice/threads/thread-1/user-data/workspace", "/mnt/user-data/workspace", False),
            ("/skills", "/mnt/skills", True),
            ("/state/users/alice/skills/integrations", "/mnt/skills/integrations", True),
            ("/state/users/alice/integrations/lark-cli/config", "/mnt/integrations/lark-cli/config", False),
        ],
        user_id="alice",
    )


@pytest.mark.parametrize("subagent_scope", [False, True])
def test_provisioner_create_forwards_custom_skills_root_and_all_policy_mounts(monkeypatch, qualified_create_transport, subagent_scope):
    backend = RemoteSandboxBackend("http://provisioner:8002")
    monkeypatch.setattr(
        remote_backend_mod,
        "user_should_see_legacy_skills",
        lambda user_id: False,
    )
    captured: dict = {}

    def mock_post(url: str, json: dict, timeout: int, headers=None):
        captured.update(json)
        return _StubResponse(
            payload={
                "sandbox_id": "abc123",
                "sandbox_url": "http://k3s:31001",
            }
        )

    qualified_create_transport(mock_post)
    categories = ("public", "custom", "legacy", "integrations")
    thread_id = "thread-1"
    scope = SkillSandboxScope(thread_id, {"specialist"}) if subagent_scope else thread_id
    projection_root = f"subagent_skills_views/{scope}" if subagent_scope else "skills_view"

    backend._provisioner_create(
        scope,
        "abc123",
        extra_mounts=[
            (
                f"/state/users/alice/threads/thread-1/{projection_root}/{category}",
                f"/custom-skills/{category}",
                True,
            )
            for category in categories
        ],
        user_id="alice",
        skills_container_path="/custom-skills",
    )

    assert captured["thread_id"] == thread_id
    assert captured["skills_container_path"] == "/custom-skills"
    assert {mount["container_path"]: mount["host_path"] for mount in captured["extra_mounts"]} == {f"/custom-skills/{category}": f"/state/users/alice/threads/thread-1/{projection_root}/{category}" for category in categories}


def test_provisioner_create_strips_runtime_mount_when_init_container_enabled(monkeypatch, qualified_create_transport):
    backend = RemoteSandboxBackend("http://provisioner:8002")
    monkeypatch.setattr(remote_backend_mod, "user_should_see_legacy_skills", lambda user_id: False)

    captured: dict = {}

    def mock_post(url: str, json: dict, timeout: int, headers=None):
        captured.update(json)
        return _StubResponse(payload={"sandbox_id": "abc123", "sandbox_url": "http://k3s:31001", "lark_cli_broker": False})

    qualified_create_transport(mock_post)

    backend._provisioner_create(
        "thread-1",
        "abc123",
        extra_mounts=[
            ("/state/users/alice/integrations/lark-cli/config", "/mnt/integrations/lark-cli/config", False),
            ("/state/users/alice/integrations/lark-cli/data", "/mnt/integrations/lark-cli/data", False),
            ("/state/integrations/lark-cli/sandbox-cli", "/mnt/integrations/lark-cli/runtime", True),
        ],
        user_id="alice",
        provision_lark_cli_runtime=True,
    )

    assert captured["provision_lark_cli_runtime"] is True
    container_paths = {mount["container_path"] for mount in captured["extra_mounts"]}
    # The init container supplies the runtime, so its mount is dropped, but the
    # per-user credential mounts are still forwarded.
    assert "/mnt/integrations/lark-cli/runtime" not in container_paths
    assert "/mnt/integrations/lark-cli/config" in container_paths
    assert "/mnt/integrations/lark-cli/data" in container_paths


def test_provisioner_create_keeps_runtime_mount_when_init_container_disabled(monkeypatch, qualified_create_transport):
    backend = RemoteSandboxBackend("http://provisioner:8002")
    monkeypatch.setattr(remote_backend_mod, "user_should_see_legacy_skills", lambda user_id: False)

    captured: dict = {}

    def mock_post(url: str, json: dict, timeout: int, headers=None):
        captured.update(json)
        return _StubResponse(payload={"sandbox_id": "abc123", "sandbox_url": "http://k3s:31001"})

    qualified_create_transport(mock_post)

    backend._provisioner_create(
        "thread-1",
        "abc123",
        extra_mounts=[
            ("/state/integrations/lark-cli/sandbox-cli", "/mnt/integrations/lark-cli/runtime", True),
        ],
        user_id="alice",
        provision_lark_cli_runtime=False,
    )

    assert captured["provision_lark_cli_runtime"] is False
    container_paths = {mount["container_path"] for mount in captured["extra_mounts"]}
    assert "/mnt/integrations/lark-cli/runtime" in container_paths


def test_provisioner_create_accepts_anonymous_thread_id(monkeypatch, qualified_create_transport):
    backend = RemoteSandboxBackend("http://provisioner:8002")
    monkeypatch.setattr(remote_backend_mod, "user_should_see_legacy_skills", lambda user_id: False)

    def mock_post(url: str, json: dict, timeout: int, headers=None):
        assert url == "http://provisioner:8002/api/qualified-sandboxes"
        assert json == {
            "sandbox_id": "anon123",
            "thread_id": None,
            "thread_data_directory": "anon123",
            "user_id": "test-user-autouse",
            "include_legacy_skills": False,
            "skills_container_path": "/mnt/skills",
            "provision_lark_cli_runtime": False,
            "provision_lark_cli_broker": False,
        }
        assert timeout == 30
        return _StubResponse(payload={"sandbox_id": "anon123", "sandbox_url": "http://k3s:31002"})

    qualified_create_transport(mock_post)

    info = backend.create(None, "anon123")
    assert info.sandbox_id == "anon123"
    assert info.sandbox_url == "http://k3s:31002"


def test_provisioner_create_raises_runtime_error_on_request_exception(monkeypatch, qualified_create_transport):
    backend = RemoteSandboxBackend("http://provisioner:8002")
    monkeypatch.setattr(remote_backend_mod, "user_should_see_legacy_skills", lambda user_id: False)

    def mock_post(url: str, json: dict, timeout: int, headers=None):
        raise requests.RequestException("boom")

    qualified_create_transport(mock_post)

    with pytest.raises(RuntimeError, match="Provisioner create failed"):
        backend._provisioner_create("thread-1", "abc123")


def test_destroy_delegates_to_provisioner_destroy(monkeypatch):
    backend = RemoteSandboxBackend("http://provisioner:8002")
    called = []

    def mock_destroy(sandbox_id: str, pod_uid: str):
        called.append((sandbox_id, pod_uid))

    monkeypatch.setattr(backend, "_provisioner_destroy", mock_destroy)
    monkeypatch.setattr(backend, "is_absent", lambda _id: True)

    backend.destroy(SandboxInfo(sandbox_id="abc123", sandbox_url="http://k3s:31001", container_id="pod-id"))
    assert called == [("abc123", "pod-id")]


def test_provisioner_destroy_calls_delete(monkeypatch):
    backend = RemoteSandboxBackend("http://provisioner:8002")

    def mock_delete(url: str, timeout: int, headers=None, **kwargs):
        assert url == "http://provisioner:8002/api/sandboxes/abc123/recovery"
        assert kwargs == {"params": {"pod_uid": "pod-id"}, "allow_redirects": False}
        assert timeout == 15
        return _StubResponse(status_code=200)

    monkeypatch.setattr(requests, "delete", mock_delete)

    backend._provisioner_destroy("abc123", "pod-id")


def test_provisioner_destroy_propagates_request_exception(monkeypatch):
    backend = RemoteSandboxBackend("http://provisioner:8002")

    def mock_delete(url: str, timeout: int, headers=None, **kwargs):
        raise requests.RequestException("network down")

    monkeypatch.setattr(requests, "delete", mock_delete)

    with pytest.raises(RuntimeError, match="destroy failed"):
        backend._provisioner_destroy("abc123", "pod-id")


def test_is_alive_delegates_to_provisioner_is_alive(monkeypatch):
    backend = RemoteSandboxBackend("http://provisioner:8002")

    def mock_is_alive(sandbox_id: str, *, expected):
        assert expected.sandbox_id == sandbox_id
        assert sandbox_id == "abc123"
        return True

    monkeypatch.setattr(backend, "_provisioner_is_alive", mock_is_alive)

    alive = backend.is_alive(SandboxInfo(sandbox_id="abc123", sandbox_url="http://k3s:31001"))
    assert alive is True


def test_provisioner_is_alive_true_only_when_status_running(monkeypatch):
    backend = RemoteSandboxBackend("http://provisioner:8002")

    def mock_get_running(url: str, timeout: int, headers=None):
        return _StubResponse(payload={"status": "Running"})

    monkeypatch.setattr(requests, "get", mock_get_running)
    assert backend._provisioner_is_alive("abc123") is True

    def mock_get_pending(url: str, timeout: int, headers=None):
        return _StubResponse(payload={"status": "Pending"})

    monkeypatch.setattr(requests, "get", mock_get_pending)
    assert backend._provisioner_is_alive("abc123") is False


def test_provisioner_is_alive_returns_false_on_404(monkeypatch):
    backend = RemoteSandboxBackend("http://provisioner:8002")

    def mock_get(url: str, timeout: int, headers=None):
        return _StubResponse(status_code=404)

    monkeypatch.setattr(requests, "get", mock_get)
    assert backend._provisioner_is_alive("abc123") is False


def test_provisioner_is_alive_raises_on_request_exception(monkeypatch):
    backend = RemoteSandboxBackend("http://provisioner:8002")

    def mock_get(url: str, timeout: int, headers=None):
        raise requests.RequestException("boom")

    monkeypatch.setattr(requests, "get", mock_get)
    with pytest.raises(RuntimeError, match="Provisioner health check failed for abc123"):
        backend._provisioner_is_alive("abc123")


def test_provisioner_is_alive_raises_on_server_error_without_upstream_body(monkeypatch):
    # _check_tracked_sandbox_alive logs this error, so an upstream body that
    # echoes headers or proxy diagnostics would bypass the transport redaction.
    backend = RemoteSandboxBackend("http://provisioner:8002", api_key="secret")
    upstream_body = "unavailable; X-API-Key: secret"

    def mock_get(url: str, timeout: int, headers=None):
        response = _StubResponse(status_code=503)
        response.text = upstream_body
        return response

    monkeypatch.setattr(requests, "get", mock_get)
    with pytest.raises(RuntimeError, match="Provisioner health check failed for abc123: HTTP 503") as excinfo:
        backend._provisioner_is_alive("abc123")
    assert upstream_body not in str(excinfo.value)
    assert "secret" not in str(excinfo.value)


def test_discover_delegates_to_provisioner_discover(monkeypatch):
    backend = RemoteSandboxBackend("http://provisioner:8002")
    expected = SandboxInfo(sandbox_id="abc123", sandbox_url="http://k3s:31001")

    def mock_discover(sandbox_id: str):
        assert sandbox_id == "abc123"
        return expected

    monkeypatch.setattr(backend, "_provisioner_discover", mock_discover)

    result = backend.discover("abc123")
    assert result == expected


def test_provisioner_discover_returns_none_on_404(monkeypatch):
    backend = RemoteSandboxBackend("http://provisioner:8002")

    def mock_get(url: str, timeout: int, headers=None):
        return _StubResponse(status_code=404)

    monkeypatch.setattr(requests, "get", mock_get)

    assert backend._provisioner_discover("abc123") is None


def test_provisioner_discover_returns_info_on_success(monkeypatch):
    backend = RemoteSandboxBackend("http://provisioner:8002")

    def mock_get(url: str, timeout: int, headers=None):
        return _StubResponse(payload={"sandbox_id": "abc123", "sandbox_url": "http://k3s:31001"})

    monkeypatch.setattr(requests, "get", mock_get)

    info = backend._provisioner_discover("abc123")
    assert info is not None
    assert info.sandbox_id == "abc123"
    assert info.sandbox_url == "http://k3s:31001"


def test_provisioner_discover_marks_insufficient_shell_capacity_for_replacement(monkeypatch):
    backend = RemoteSandboxBackend(
        "http://provisioner:8002",
        max_shell_sessions=13,
    )

    def mock_get(url: str, timeout: int, headers=None):
        return _StubResponse(
            payload={
                "sandbox_id": "abc123",
                "sandbox_url": "http://k3s:31001",
                "max_shell_sessions": 10,
            }
        )

    monkeypatch.setattr(requests, "get", mock_get)

    info = backend._provisioner_discover("abc123")

    assert info is not None
    assert info.requires_replacement is True


def test_provisioner_create_reports_version_skew_when_capacity_is_missing(monkeypatch, qualified_create_transport):
    backend = RemoteSandboxBackend("http://provisioner:8002", max_shell_sessions=13)
    monkeypatch.setattr(remote_backend_mod, "user_should_see_legacy_skills", lambda _user_id: False)

    def mock_post(url: str, *, json: dict, headers=None, timeout: int):
        return _StubResponse(payload={"sandbox_id": "abc123", "sandbox_url": "http://k3s:31001"})

    qualified_create_transport(mock_post)

    with pytest.raises(RuntimeError, match="version skew"):
        backend._provisioner_create(None, "abc123")


@pytest.mark.parametrize("reported_capacity", [4, 9, 13, None])
def test_create_checks_runtime_minimum_without_sending_image_override(monkeypatch, qualified_create_transport, reported_capacity):
    backend = RemoteSandboxBackend("http://provisioner:8002", required_shell_sessions=9)
    monkeypatch.setattr(remote_backend_mod, "user_should_see_legacy_skills", lambda _user_id: False)

    def post(_url, *, json, **_kwargs):
        assert "max_shell_sessions" not in json
        payload = {"sandbox_url": "http://sandbox:8080"}
        if reported_capacity is not None:
            payload["max_shell_sessions"] = reported_capacity
        return _StubResponse(payload=payload)

    qualified_create_transport(post)
    if reported_capacity == 4:
        with pytest.raises(RuntimeError, match="insufficient shell-session capacity"):
            backend.create("thread-a", "example")
    else:
        # A legacy provisioner without metadata retains the known image default.
        assert backend.create("thread-a", "example").sandbox_url == "http://sandbox:8080"


def test_provisioner_discover_returns_none_on_request_exception(monkeypatch):
    backend = RemoteSandboxBackend("http://provisioner:8002")

    def mock_get(url: str, timeout: int, headers=None):
        raise requests.RequestException("boom")

    monkeypatch.setattr(requests, "get", mock_get)

    assert backend._provisioner_discover("abc123") is None


def test_provisioner_create_forwards_sandbox_environment(monkeypatch, qualified_create_transport):
    backend = RemoteSandboxBackend(
        "http://provisioner:8002",
        environment={"DISABLE_JUPYTER": "true", "DISABLE_CODE_SERVER": "true"},
    )
    monkeypatch.setattr(remote_backend_mod, "user_should_see_legacy_skills", lambda _user_id: False)
    seen = {}

    def mock_post(url, json, timeout, headers=None):
        seen.update(json)
        return _StubResponse(payload={"sandbox_id": "abc123", "sandbox_url": "http://k3s:31001"})

    qualified_create_transport(mock_post)

    backend._provisioner_create("thread-1", "abc123")
    assert seen["environment"] == {"DISABLE_JUPYTER": "true", "DISABLE_CODE_SERVER": "true"}


def test_provisioner_create_leaves_owned_settings_to_dedicated_fields(monkeypatch, qualified_create_transport):
    """Dropped capacity keys must not eat the operator's entry budget."""
    operator = {f"OPERATOR_{index}": "true" for index in range(32)}
    backend = RemoteSandboxBackend(
        "http://provisioner:8002",
        max_shell_sessions=13,
        max_bash_sessions=50,
        environment={
            **operator,
            "AIO_BASH_MAX_SESSIONS": "50",
            "MAX_SHELL_SESSIONS": "13",
            "DEERFLOW_LARK_BROKER_URL": "http://spoofed",
        },
    )
    monkeypatch.setattr(remote_backend_mod, "user_should_see_legacy_skills", lambda _user_id: False)
    seen = {}

    def mock_post(url, json, timeout, headers=None):
        seen.update(json)
        return _StubResponse(payload={"sandbox_id": "abc123", "sandbox_url": "http://k3s:31001", "max_shell_sessions": 13, "max_bash_sessions": 50})

    qualified_create_transport(mock_post)

    backend._provisioner_create("thread-1", "abc123")
    assert seen["environment"] == operator
    assert (seen["max_shell_sessions"], seen["max_bash_sessions"]) == (13, 50)


@pytest.mark.parametrize(
    ("environment", "message"),
    [
        ({f"OPERATOR_{index}": "true" for index in range(33)}, "carries 33 entries"),
        ({"DISABLE JUPYTER": "true"}, "must match"),
        ({"DISABLE_VNC": "x" * 1025}, "exceeds 1024 characters"),
        ({"DISABLE_VNC": "true\x00"}, "NUL byte"),
    ],
)
def test_provisioner_backend_rejects_a_map_the_provisioner_would_refuse(environment, message):
    """A config the provisioner rejects must fail where the operator set it, not on first create."""
    with pytest.raises(ValueError, match=message):
        RemoteSandboxBackend("http://provisioner:8002", environment=environment)


def test_provisioner_backend_counts_entries_the_provisioner_owns_out(monkeypatch, qualified_create_transport):
    """Owned keys never reach the provisioner, so they cannot push a valid map over its limit."""
    operator = {f"OPERATOR_{index}": "true" for index in range(32)}
    backend = RemoteSandboxBackend(
        "http://provisioner:8002",
        environment={**operator, "AIO_BASH_MAX_SESSIONS": "50", "MAX_SHELL_SESSIONS": "13"},
    )
    monkeypatch.setattr(remote_backend_mod, "user_should_see_legacy_skills", lambda _user_id: False)
    seen = {}

    def mock_post(url, json, timeout, headers=None):
        seen.update(json)
        return _StubResponse(payload={"sandbox_id": "abc123", "sandbox_url": "http://k3s:31001", "max_shell_sessions": 13, "max_bash_sessions": 50})

    qualified_create_transport(mock_post)

    backend._provisioner_create("thread-1", "abc123")
    assert seen["environment"] == operator


def test_provisioner_create_omits_environment_when_unconfigured(monkeypatch, qualified_create_transport):
    backend = RemoteSandboxBackend("http://provisioner:8002")
    monkeypatch.setattr(remote_backend_mod, "user_should_see_legacy_skills", lambda _user_id: False)
    seen = {}

    def mock_post(url, json, timeout, headers=None):
        seen.update(json)
        return _StubResponse(payload={"sandbox_id": "abc123", "sandbox_url": "http://k3s:31001"})

    qualified_create_transport(mock_post)

    backend._provisioner_create("thread-1", "abc123")
    assert "environment" not in seen


@pytest.mark.parametrize(
    "url",
    [
        None,
        42,
        " ",
        " http://k3s:31001 ",
        "k3s:31001",
        "ftp://k3s:31001",
        "https://",
        "https://token@k3s",
        "https://k3s:0",
        "http://k3s:99999",
        "http://k3s:not-a-port",
        "http://foo..bar",
        "http://foo%2e%2ebar",
        "http://.foo",
        "http://k3s..:31001",
        "http://%zz:31001",
        "http://xn--a:31001",
        "http://\U0001f600:31001",
        "http://[ab",
        "http://1.2.3.999",
        "http://a b",
        "http://a\nb",
        "http://a/\ud800",
        "http://" + "a" * 64,
    ],
)
def test_invalid_endpoint_retains_only_fresh_generation_for_rollback(monkeypatch, url):
    backend = RemoteSandboxBackend("http://provisioner")
    monkeypatch.setattr(backend, "_require_case_safe_provisioner", lambda: None)
    monkeypatch.setattr(remote_backend_mod, "user_should_see_legacy_skills", lambda _uid: False)
    payload = {"created": True, "sandbox_id": "abc123", "container_id": "pod-id", "sandbox_url": url, "thread_data_directory": "thread-1", "thread_storage_root_qualified": True}
    monkeypatch.setattr(requests, "post", lambda *_args, **_kwargs: _StubResponse(status_code=201, payload=payload))
    with pytest.raises(remote_backend_mod.SandboxCreationError, match="sandbox_url") as error:
        backend.create("thread-1", "abc123")
    assert error.value.info.container_id == "pod-id"
    assert error.value.info.provenance == "created"
    assert error.value.info.sandbox_url == ""
    assert "token" not in str(error.value)


@pytest.mark.parametrize("url", ["http://sandbox", "https://sandbox.example:443", "http://[::1]:31001", "http://k3s.:31001", "HTTP://K3S:31001", "http://host_name:31001"])
def test_an_endpoint_that_both_readiness_clients_accept_is_kept(monkeypatch, qualified_create_transport, url):
    qualified_create_transport(lambda *_args, **_kwargs: _StubResponse(status_code=201, payload={"created": True, "sandbox_url": url}))
    monkeypatch.setattr(remote_backend_mod, "user_should_see_legacy_skills", lambda _uid: False)
    assert RemoteSandboxBackend("http://provisioner").create("thread-1", "abc123").sandbox_url == url


@pytest.mark.parametrize("status", [301, 404, 409, 500])
def test_generation_delete_never_falls_back_to_name(monkeypatch, status):
    backend = RemoteSandboxBackend("http://provisioner", api_key="test-key")
    delete = Mock(return_value=_StubResponse(status_code=status))
    monkeypatch.setattr(requests, "delete", delete)
    with pytest.raises(RuntimeError):
        backend.destroy(SandboxInfo("example", "", container_id="pod-id"))
    delete.assert_called_once_with("http://provisioner/api/sandboxes/example/recovery", headers={"X-API-Key": "test-key"}, params={"pod_uid": "pod-id"}, allow_redirects=False, timeout=15)


def test_generation_delete_refuses_unattested_pod(monkeypatch):
    delete = Mock(return_value=_StubResponse())
    monkeypatch.setattr(requests, "delete", delete)
    with pytest.raises(RuntimeError, match="UID"):
        RemoteSandboxBackend("http://provisioner").destroy(SandboxInfo("abc123", ""))
    delete.assert_not_called()


@pytest.mark.parametrize("kind", ["invalid-json", "wrong-shape", "bad-uid", "unconfirmed", "transport"])
def test_unknown_create_evidence_never_establishes_generation(monkeypatch, kind):
    backend = RemoteSandboxBackend("http://provisioner")
    monkeypatch.setattr(backend, "_require_case_safe_provisioner", lambda: None)
    monkeypatch.setattr(remote_backend_mod, "user_should_see_legacy_skills", lambda _uid: False)
    response = requests.Response()
    response.status_code = 307 if kind == "unconfirmed" else 200
    response._content = {
        "invalid-json": b"<html>raw-secret",
        "wrong-shape": b'["raw-secret"]',
        "bad-uid": b'{"sandbox_id":"abc123","container_id":" ","created":true}',
    }.get(kind, b'{"sandbox_id":"abc123","container_id":"pod","created":true}')
    post = Mock(return_value=response, side_effect=requests.Timeout() if kind == "transport" else None)
    monkeypatch.setattr(requests, "post", post)
    with pytest.raises(RuntimeError) as error:
        backend.create("thread-1", "abc123")
    if kind in ("transport", "unconfirmed"):
        assert not isinstance(error.value, remote_backend_mod.SandboxCreationError)
    else:
        assert error.value.info.provenance == "unknown"
        assert error.value.info.container_id is None
    assert "raw-secret" not in "".join(traceback.format_exception(error.value))
    assert post.call_count == 1 and post.call_args.kwargs["allow_redirects"] is False


def test_an_accepted_fenced_delete_frees_the_slot_without_waiting_for_the_pod(monkeypatch):
    backend = RemoteSandboxBackend("http://provisioner")
    delete = Mock(return_value=_StubResponse(status_code=202))
    monkeypatch.setattr(requests, "delete", delete)
    monkeypatch.setattr(requests, "get", Mock(return_value=_StubResponse(payload={"sandbox_id": "example", "exists": True, "container_id": "pod"})))
    assert backend.destroy(SandboxInfo("example", "", container_id="pod")).confirmed_absent
    assert delete.call_args.kwargs["params"] == {"pod_uid": "pod"}
    # Quarantine still clears only on this separate observation.
    assert backend.is_absent("example") is False
