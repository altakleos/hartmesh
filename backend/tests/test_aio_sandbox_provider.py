"""Tests for AioSandboxProvider mount helpers."""

import asyncio
import contextlib
import hashlib
import importlib
import logging
import os
import stat
import threading
import time
from types import SimpleNamespace
from unittest.mock import ANY, AsyncMock, MagicMock, patch

import httpx
import pytest
from _windows_acl_helpers import _windows_acl_owner_sid, _windows_acl_sids
from pydantic import ValidationError

from deerflow.config.paths import Paths, SkillSandboxScope, join_host_path
from deerflow.config.sandbox_config import SandboxConfig
from deerflow.runtime.user_context import reset_current_user, set_current_user
from deerflow.sandbox.acquire_serialization import AcquireSerializer

_LEGACY_COLLIDING_IDENTITIES = (
    ("user-9721", "thread-9721"),
    ("user-94361", "thread-94361"),
)

# ── thread-data mount configuration ─────────────────────────────────────────


@pytest.mark.parametrize(
    ("sandbox_overrides", "expected"),
    [
        ({}, None),
        ({"thread_data_mounts": True}, True),
        ({"thread_data_mounts": False}, False),
    ],
)
def test_load_config_preserves_thread_data_mounts_override(sandbox_overrides, expected, monkeypatch):
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    sandbox_config = SandboxConfig(
        use="deerflow.community.aio_sandbox:AioSandboxProvider",
        **sandbox_overrides,
    )
    app_config = SimpleNamespace(sandbox=sandbox_config, stream_bridge=None)
    monkeypatch.setattr(aio_mod, "get_app_config", lambda: app_config)
    provider = aio_mod.AioSandboxProvider.__new__(aio_mod.AioSandboxProvider)

    loaded = provider._load_config()

    assert loaded["thread_data_mounts"] is expected
    assert loaded["skills_container_path"] == "/mnt/skills"
    assert loaded["max_shell_sessions"] is None
    assert "MAX_SHELL_SESSIONS" not in loaded["environment"]


def test_load_config_snapshots_custom_skills_container_path(monkeypatch):
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    sandbox_config = SandboxConfig(
        use="deerflow.community.aio_sandbox:AioSandboxProvider",
    )
    app_config = SimpleNamespace(
        sandbox=sandbox_config,
        stream_bridge=None,
        skills=SimpleNamespace(container_path="/custom-skills"),
    )
    monkeypatch.setattr(aio_mod, "get_app_config", lambda: app_config)
    provider = aio_mod.AioSandboxProvider.__new__(aio_mod.AioSandboxProvider)

    assert provider._load_config()["skills_container_path"] == "/custom-skills"


def test_load_config_wires_bash_command_timeout_to_aio_default(monkeypatch):
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    sandbox_config = SandboxConfig(
        use="deerflow.community.aio_sandbox:AioSandboxProvider",
        bash_command_timeout=42.5,
    )
    app_config = SimpleNamespace(sandbox=sandbox_config, stream_bridge=None)
    monkeypatch.setattr(aio_mod, "get_app_config", lambda: app_config)
    provider = aio_mod.AioSandboxProvider.__new__(aio_mod.AioSandboxProvider)

    assert provider._load_config()["command_timeout"] == 42.5


@pytest.mark.parametrize("invalid_timeout", [float("nan"), float("inf"), float("-inf"), 0, -1])
def test_positive_float_rejects_non_positive_or_non_finite_values(invalid_timeout):
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")

    with pytest.raises(ValueError, match="sandbox.bash_command_timeout must be positive"):
        aio_mod.AioSandboxProvider._positive_float("bash_command_timeout", invalid_timeout, 600)


def test_positive_float_accepts_fractional_value():
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")

    assert aio_mod.AioSandboxProvider._positive_float("bash_command_timeout", 42.5, 600) == 42.5


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_bash_command_timeout_rejects_non_finite_values(value):
    with pytest.raises(ValidationError):
        SandboxConfig(bash_command_timeout=value)


@pytest.mark.parametrize("bash_capacity", [1, 50])
def test_register_created_sandbox_forwards_configured_command_timeout(tmp_path, bash_capacity):
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider = _make_provider(tmp_path)
    provider._config["command_timeout"] = 42
    provider._config["max_bash_sessions"] = bash_capacity
    provider._warm_pool = {}
    provider._sandbox_infos = {}
    provider._thread_sandboxes = {}
    provider._last_activity = {}
    provider._publish_ownership = MagicMock()
    info = aio_mod.SandboxInfo(sandbox_id="sandbox-timeout", sandbox_url="http://sandbox")

    with patch.object(aio_mod, "AioSandbox") as sandbox_cls:
        provider._register_created_sandbox("thread-timeout", "sandbox-timeout", info, user_id="user-timeout")

    sandbox_cls.assert_called_once_with(
        id="sandbox-timeout",
        base_url="http://sandbox",
        request_headers=info.request_headers,
        default_command_timeout=42,
        max_bash_sessions=bash_capacity,
        lark_cli_broker=False,
    )


def test_load_config_sizes_aio_shell_capacity_for_subagent_runtime(monkeypatch):
    """Twelve subagents must not exceed AIO 1.11's ten-session default."""
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    sandbox_config = SandboxConfig(
        use="deerflow.community.aio_sandbox:AioSandboxProvider",
    )
    app_config = SimpleNamespace(
        sandbox=sandbox_config,
        stream_bridge=None,
        subagent_runtime=SimpleNamespace(max_running=12),
    )
    monkeypatch.setattr(aio_mod, "get_app_config", lambda: app_config)
    provider = aio_mod.AioSandboxProvider.__new__(aio_mod.AioSandboxProvider)

    loaded = provider._load_config()

    assert loaded["max_shell_sessions"] == 27
    assert loaded["required_shell_sessions"] == 27
    assert loaded["environment"]["MAX_SHELL_SESSIONS"] == str(loaded["max_shell_sessions"])


@pytest.mark.parametrize("remote", [False, True], ids=["docker", "provisioner"])
@pytest.mark.parametrize("persisted_capacity", [4, 9, 13])
def test_backend_checks_runtime_minimum_without_overriding_image_default(monkeypatch, remote, persisted_capacity):
    """Removing a four-session override must reserve snapshot and abort controls."""
    from deerflow.community.aio_sandbox import aio_sandbox_provider as aio_mod
    from deerflow.community.aio_sandbox import local_backend as local_mod
    from deerflow.community.aio_sandbox import remote_backend as remote_mod

    app_config = SimpleNamespace(
        sandbox=SandboxConfig(
            use="deerflow.community.aio_sandbox:AioSandboxProvider",
            container_prefix="sandbox",
            provisioner_url="http://provisioner:8002" if remote else None,
            environment={"MAX_SHELL_SESSIONS": "4"},
        ),
        stream_bridge=None,
        subagent_runtime=SimpleNamespace(max_running=0),
    )
    monkeypatch.setattr(aio_mod, "get_app_config", lambda: app_config)
    provider = aio_mod.AioSandboxProvider.__new__(aio_mod.AioSandboxProvider)
    assert provider._load_config()["max_shell_sessions"] == 4
    app_config.subagent_runtime.max_running = 3
    app_config.sandbox.environment = {}
    provider._config = provider._load_config()
    assert provider._config["max_shell_sessions"] is None
    assert "MAX_SHELL_SESSIONS" not in provider._config["environment"]
    monkeypatch.setattr(local_mod.LocalContainerBackend, "_detect_runtime", lambda _self: "docker")
    backend = provider._create_backend()
    if remote:
        payload = {"sandbox_id": "example", "sandbox_url": "http://sandbox:8080", "max_shell_sessions": persisted_capacity, "max_bash_sessions": 50}

        def get(url, **_kwargs):
            data = {"sandboxes": [payload]} if url.endswith("/api/sandboxes") else payload
            return SimpleNamespace(status_code=200, raise_for_status=lambda: None, json=lambda: data)

        monkeypatch.setattr(remote_mod.requests, "get", get)
    else:
        monkeypatch.setattr(backend, "_is_container_running", lambda _name: True)
        monkeypatch.setattr(local_mod, "wait_for_sandbox_ready", lambda *_a, **_kw: True)
        monkeypatch.setattr(local_mod.subprocess, "run", lambda *_a, **_kw: SimpleNamespace(returncode=0, stdout="sandbox-example\n"))
        inspection = local_mod._ContainerInspection(
            created_at=1.0,
            host_port=18080,
            image="sandbox:latest",
            networks=frozenset({"bridge"}),
            labels={"deerflow.role": "sandbox", "deerflow.sandbox_id": "example", "deerflow.network_mode": "open"},
            max_shell_sessions=persisted_capacity,
        )
        monkeypatch.setattr(backend, "_batch_inspect", lambda *_a, **_kw: {"sandbox-example": inspection})

    discovered = backend.discover("example")
    assert discovered is not None
    assert discovered.requires_replacement is (persisted_capacity < 9)
    listed = backend.list_running()
    assert len(listed) == 1
    assert listed[0].requires_replacement is (persisted_capacity < 9)


@pytest.mark.parametrize("remote", [False, True], ids=["docker", "provisioner"])
def test_backend_generated_capacity_stays_out_of_the_forwarded_map(monkeypatch, remote):
    """The provisioner scores its entry budget against operator keys, so owned keys stop at the provider."""
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    app_config = SimpleNamespace(
        sandbox=SandboxConfig(
            use="deerflow.community.aio_sandbox:AioSandboxProvider",
            container_prefix="sandbox",
            provisioner_url="http://provisioner:8002" if remote else None,
            environment={"DISABLE_JUPYTER": "true", "JUPYTER_POOL_SIZE": "0"},
        ),
        stream_bridge=None,
        subagent_runtime=SimpleNamespace(max_running=12),
    )
    monkeypatch.setattr(aio_mod, "get_app_config", lambda: app_config)
    provider = aio_mod.AioSandboxProvider.__new__(aio_mod.AioSandboxProvider)
    provider._config = provider._load_config()
    assert provider._config["environment"]["AIO_BASH_MAX_SESSIONS"] == "50"
    assert provider._config["environment"]["MAX_SHELL_SESSIONS"] == "27"

    backend = provider._create_backend()

    if remote:
        assert backend._environment == {"DISABLE_JUPYTER": "true", "JUPYTER_POOL_SIZE": "0"}
        assert backend._max_shell_sessions == 27
    else:
        assert backend._environment["MAX_SHELL_SESSIONS"] == "27"
        assert backend._environment["AIO_BASH_MAX_SESSIONS"] == "50"


def test_sandbox_config_declares_provisioner_url():
    """A documented provisioner key must not live only in ``model_extra``."""
    configured = SandboxConfig(
        use="deerflow.community.aio_sandbox:AioSandboxProvider",
        provisioner_url="http://provisioner:8002",
    )

    assert "provisioner_url" in SandboxConfig.model_fields
    assert configured.provisioner_url == "http://provisioner:8002"
    assert "provisioner_url" not in (configured.model_extra or {})


@pytest.mark.parametrize("value", [False, 0, 123], ids=["bool", "int-zero", "int"])
def test_sandbox_config_rejects_non_string_provisioner_url(value):
    """Declaring the field rejects non-string scalars at load time.

    Previously they stayed in ``model_extra`` and either selected local mode
    (``False``/``0``) or failed later inside the remote backend.
    """
    with pytest.raises(ValidationError):
        SandboxConfig(
            use="deerflow.community.aio_sandbox:AioSandboxProvider",
            provisioner_url=value,
        )


def _warned_about_missing_provisioner_url(caplog):
    logger_name = "deerflow.community.aio_sandbox.aio_sandbox_provider"
    return [record for record in caplog.records if record.name == logger_name and record.levelno == logging.WARNING and "provisioner_url is empty" in record.getMessage()]


@pytest.mark.parametrize(
    "overrides",
    [{"provisioner_uri": "http://provisioner:8002"}, {"provisioner_url": ""}],
    ids=["misspelled-key", "explicit-empty-url"],
)
def test_create_backend_warns_when_provisioner_url_is_missing_or_misspelled(monkeypatch, caplog, overrides):
    """A key without a usable URL usually means the URL key was misspelled."""
    from deerflow.community.aio_sandbox import aio_sandbox_provider as aio_mod
    from deerflow.community.aio_sandbox import local_backend as local_mod

    app_config = SimpleNamespace(
        sandbox=SandboxConfig(
            use="deerflow.community.aio_sandbox:AioSandboxProvider",
            provisioner_api_key="test-key",
            **overrides,
        ),
        stream_bridge=None,
        subagent_runtime=SimpleNamespace(max_running=3),
    )
    monkeypatch.setattr(aio_mod, "get_app_config", lambda: app_config)
    monkeypatch.setattr(local_mod.LocalContainerBackend, "_detect_runtime", lambda _self: "docker")
    provider = aio_mod.AioSandboxProvider.__new__(aio_mod.AioSandboxProvider)
    provider._config = provider._load_config()

    with caplog.at_level(logging.WARNING, logger="deerflow.community.aio_sandbox.aio_sandbox_provider"):
        backend = provider._create_backend()

    assert isinstance(backend, local_mod.LocalContainerBackend)
    warnings = _warned_about_missing_provisioner_url(caplog)
    assert len(warnings) == 1
    message = warnings[0].getMessage()
    assert "provisioner_api_key" in message
    assert "restart the Gateway" in message
    assert "rerun the launcher" in message
    assert "test-key" not in caplog.text


@pytest.mark.parametrize(
    "overrides",
    [
        {},
        {"provisioner_api_key": ""},
        {"provisioner_api_key": "   "},
        {"provisioner_api_key": "\n"},
        {"provisioner_uri": "http://provisioner:8002"},
    ],
    ids=["no-key", "empty-key", "whitespace-key", "newline-key", "misspelled-key-without-api-key"],
)
def test_create_backend_does_not_warn_without_a_usable_api_key(monkeypatch, caplog, overrides):
    from deerflow.community.aio_sandbox import aio_sandbox_provider as aio_mod
    from deerflow.community.aio_sandbox import local_backend as local_mod

    app_config = SimpleNamespace(
        sandbox=SandboxConfig(
            use="deerflow.community.aio_sandbox:AioSandboxProvider",
            **overrides,
        ),
        stream_bridge=None,
        subagent_runtime=SimpleNamespace(max_running=3),
    )
    monkeypatch.setattr(aio_mod, "get_app_config", lambda: app_config)
    monkeypatch.setattr(local_mod.LocalContainerBackend, "_detect_runtime", lambda _self: "docker")
    provider = aio_mod.AioSandboxProvider.__new__(aio_mod.AioSandboxProvider)
    provider._config = provider._load_config()

    with caplog.at_level(logging.WARNING, logger="deerflow.community.aio_sandbox.aio_sandbox_provider"):
        backend = provider._create_backend()

    assert isinstance(backend, local_mod.LocalContainerBackend)
    assert not _warned_about_missing_provisioner_url(caplog)


def test_create_backend_does_not_warn_when_provisioner_url_is_set(monkeypatch, caplog):
    from deerflow.community.aio_sandbox import aio_sandbox_provider as aio_mod
    from deerflow.community.aio_sandbox import remote_backend as remote_mod

    app_config = SimpleNamespace(
        sandbox=SandboxConfig(
            use="deerflow.community.aio_sandbox:AioSandboxProvider",
            provisioner_url="http://provisioner:8002",
            provisioner_api_key="test-key",
        ),
        stream_bridge=None,
        subagent_runtime=SimpleNamespace(max_running=3),
    )
    monkeypatch.setattr(aio_mod, "get_app_config", lambda: app_config)
    provider = aio_mod.AioSandboxProvider.__new__(aio_mod.AioSandboxProvider)
    provider._config = provider._load_config()

    with caplog.at_level(logging.WARNING, logger="deerflow.community.aio_sandbox.aio_sandbox_provider"):
        backend = provider._create_backend()

    assert isinstance(backend, remote_mod.RemoteSandboxBackend)
    assert not _warned_about_missing_provisioner_url(caplog)


def test_quoted_whitespace_provisioner_url_keeps_launcher_mode_parity(monkeypatch, caplog):
    """The launcher treats any quoted string as nonempty, so the provider does too.

    ``health.resolve_provisioner_url`` and ``lark_cli`` strip the value and
    disagree instead. Normalizing here would make the provider diverge from the
    launcher, which also decides whether to mount the Docker socket; that
    known limitation is out of scope for this change.
    """
    from deerflow.community.aio_sandbox import aio_sandbox_provider as aio_mod
    from deerflow.community.aio_sandbox import remote_backend as remote_mod

    app_config = SimpleNamespace(
        sandbox=SandboxConfig(
            use="deerflow.community.aio_sandbox:AioSandboxProvider",
            provisioner_url="   ",
            provisioner_api_key="test-key",
        ),
        stream_bridge=None,
        subagent_runtime=SimpleNamespace(max_running=3),
    )
    monkeypatch.setattr(aio_mod, "get_app_config", lambda: app_config)
    provider = aio_mod.AioSandboxProvider.__new__(aio_mod.AioSandboxProvider)
    provider._config = provider._load_config()

    with caplog.at_level(logging.WARNING, logger="deerflow.community.aio_sandbox.aio_sandbox_provider"):
        backend = provider._create_backend()

    assert isinstance(backend, remote_mod.RemoteSandboxBackend)
    assert not _warned_about_missing_provisioner_url(caplog)


def test_provisioner_backend_rejects_an_unusable_environment_at_startup(monkeypatch):
    """A map the provisioner would refuse must fail where the operator can see the setting name."""
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    app_config = SimpleNamespace(
        sandbox=SandboxConfig(
            use="deerflow.community.aio_sandbox:AioSandboxProvider",
            container_prefix="sandbox",
            provisioner_url="http://provisioner:8002",
            environment={f"OPERATOR_{index}": "true" for index in range(33)},
        ),
        stream_bridge=None,
        subagent_runtime=SimpleNamespace(max_running=3),
    )
    monkeypatch.setattr(aio_mod, "get_app_config", lambda: app_config)
    provider = aio_mod.AioSandboxProvider.__new__(aio_mod.AioSandboxProvider)
    provider._config = provider._load_config()

    with pytest.raises(ValueError, match=r"sandbox\.environment carries 33 entries; the provisioner applies at most 32"):
        provider._create_backend()


def test_load_config_rejects_shell_capacity_below_subagent_runtime(monkeypatch):
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    sandbox_config = SandboxConfig(
        use="deerflow.community.aio_sandbox:AioSandboxProvider",
        environment={"MAX_SHELL_SESSIONS": "12"},
    )
    app_config = SimpleNamespace(
        sandbox=sandbox_config,
        stream_bridge=None,
        subagent_runtime=SimpleNamespace(max_running=12),
    )
    monkeypatch.setattr(aio_mod, "get_app_config", lambda: app_config)
    provider = aio_mod.AioSandboxProvider.__new__(aio_mod.AioSandboxProvider)

    with pytest.raises(ValueError, match=r"at least 2 \* subagent_runtime\.max_running \+ 3"):
        provider._load_config()


@pytest.mark.parametrize(
    ("backend_is_local", "override", "expected"),
    [
        (True, None, True),
        (False, None, False),
        (True, False, False),
        (False, True, True),
    ],
)
def test_thread_data_mounts_override_precedes_backend_detection(backend_is_local, override, expected):
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider = aio_mod.AioSandboxProvider.__new__(aio_mod.AioSandboxProvider)
    provider._config = {} if override is None else {"thread_data_mounts": override}
    provider._backend = object.__new__(aio_mod.LocalContainerBackend) if backend_is_local else object()

    assert provider.uses_thread_data_mounts is expected


# ── ensure_thread_dirs ───────────────────────────────────────────────────────


def test_ensure_thread_dirs_creates_acp_workspace(tmp_path):
    """ACP workspace directory must be created alongside user-data dirs."""
    paths = Paths(base_dir=tmp_path)
    paths.ensure_thread_dirs("thread-1")

    assert (tmp_path / "threads" / "thread-1" / "user-data" / "workspace").exists()
    assert (tmp_path / "threads" / "thread-1" / "user-data" / "uploads").exists()
    assert (tmp_path / "threads" / "thread-1" / "user-data" / "outputs").exists()
    assert (tmp_path / "threads" / "thread-1" / "acp-workspace").exists()


def test_ensure_thread_dirs_acp_workspace_is_world_writable(tmp_path):
    """ACP workspace must be chmod 0o777 so the ACP subprocess can write into it."""
    paths = Paths(base_dir=tmp_path)
    paths.ensure_thread_dirs("thread-2")

    acp_dir = tmp_path / "threads" / "thread-2" / "acp-workspace"
    mode = oct(acp_dir.stat().st_mode & 0o777)
    assert mode == oct(0o777)


def test_host_thread_dir_rejects_invalid_thread_id(tmp_path):
    paths = Paths(base_dir=tmp_path)

    with pytest.raises(ValueError, match="Invalid thread_id"):
        paths.host_thread_dir("../escape")


# ── _get_thread_mounts ───────────────────────────────────────────────────────


def _make_provider(tmp_path):
    """Build a minimal AioSandboxProvider instance without starting the idle checker.

    ``tmp_path`` is accepted and ignored: ownership no longer lives on disk. Each
    provider gets its own in-process ownership store, so it owns every sandbox it
    tracks — cross-instance behaviour is covered in
    ``test_sandbox_orphan_reconciliation.py`` (shared store) and
    ``test_sandbox_ownership_store.py`` (store contract).
    """
    from deerflow.community.aio_sandbox.ownership.memory import MemoryOwnershipStore
    from deerflow.community.aio_sandbox.quarantine import SandboxQuarantine
    from deerflow.config.sandbox_config import SandboxOwnershipConfig

    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    with patch.object(aio_mod.AioSandboxProvider, "_start_idle_checker"):
        provider = aio_mod.AioSandboxProvider.__new__(aio_mod.AioSandboxProvider)
        provider._config = {"command_timeout": 600.0, "idle_timeout": 600, "replicas": 3}
        provider._backend = SimpleNamespace()
        provider._quarantine = SandboxQuarantine(tmp_path / "quarantine", "test")
        provider._sandboxes = {}
        provider._sandbox_infos = {}
        provider._thread_sandboxes = {}
        provider._warm_pool = {}
        provider._active_sandbox_identity = {}
        provider._warm_pool_identity = {}
        provider._last_activity = {}
        provider._local_teardown = set()
        provider._starting = set()
        provider._unowned_since = {}
        provider._acquire_epoch = {}
        provider._acquire_epoch_counter = 0
        provider._acquire_inflight = {}
        provider._acquire_serializer = AcquireSerializer(thread_name_prefix="aio-sandbox-lock-wait")
        provider._acquire_worker_executor = aio_mod.ThreadPoolExecutor(thread_name_prefix="aio-sandbox-owned-worker-test")
        provider._lock = MagicMock()
        provider._idle_checker_stop = MagicMock()
        provider._idle_checker_thread = None
        provider._renewal_stop = MagicMock()
        provider._renewal_thread = None
        provider._shutdown_called = False
        provider._owner_id = "test-worker"
        provider._ownership_config = SandboxOwnershipConfig()
        provider._ownership = MemoryOwnershipStore(owner_id="test-worker", ttl_seconds=600)
    return provider


def test_get_thread_mounts_includes_acp_workspace(tmp_path, monkeypatch):
    """_get_thread_mounts must include /mnt/acp-workspace (read-only) for docker sandbox."""
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    monkeypatch.setattr(aio_mod, "get_paths", lambda: Paths(base_dir=tmp_path))
    monkeypatch.setattr(aio_mod, "get_effective_user_id", lambda: None)

    mounts = aio_mod.AioSandboxProvider._get_thread_mounts("thread-3")

    container_paths = {m[1]: (m[0], m[2]) for m in mounts}

    assert "/mnt/acp-workspace" in container_paths, "ACP workspace mount is missing"
    expected_host = str(tmp_path / "threads" / "thread-3" / "acp-workspace")
    actual_host, read_only = container_paths["/mnt/acp-workspace"]
    assert actual_host == expected_host
    assert read_only is True, "ACP workspace should be read-only inside the sandbox"


def test_get_thread_mounts_includes_user_data_dirs(tmp_path, monkeypatch):
    """Baseline: user-data mounts must still be present after the ACP workspace change."""
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    monkeypatch.setattr(aio_mod, "get_paths", lambda: Paths(base_dir=tmp_path))

    mounts = aio_mod.AioSandboxProvider._get_thread_mounts("thread-4")
    container_paths = {m[1] for m in mounts}

    assert "/mnt/user-data/workspace" in container_paths
    assert "/mnt/user-data/uploads" in container_paths
    assert "/mnt/user-data/outputs" in container_paths


def test_get_thread_mounts_uses_explicit_user_id(tmp_path, monkeypatch):
    """Channel runs must mount the same user bucket used for artifact delivery."""
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    monkeypatch.setattr(aio_mod, "get_paths", lambda: Paths(base_dir=tmp_path))
    monkeypatch.setattr(aio_mod, "get_effective_user_id", lambda: "default")

    mounts = aio_mod.AioSandboxProvider._get_thread_mounts("thread-4", user_id="ou-user")
    container_paths = {container_path: host_path for host_path, container_path, _ in mounts}

    assert container_paths["/mnt/user-data/workspace"] == str(tmp_path / "users" / "ou-user" / "threads" / "thread-4" / "user-data" / "workspace")
    assert container_paths["/mnt/user-data/uploads"] == str(tmp_path / "users" / "ou-user" / "threads" / "thread-4" / "user-data" / "uploads")
    assert container_paths["/mnt/user-data/outputs"] == str(tmp_path / "users" / "ou-user" / "threads" / "thread-4" / "user-data" / "outputs")


def test_get_lark_cli_runtime_mounts_uses_user_auth_dirs(tmp_path, monkeypatch):
    """Sandbox lark-cli commands must read the same auth dirs as Settings."""
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    lark_cli = importlib.import_module("deerflow.integrations.lark_cli")
    monkeypatch.setattr(aio_mod, "get_paths", lambda: Paths(base_dir=tmp_path))
    monkeypatch.setattr(aio_mod, "get_effective_user_id", lambda: "default")
    runtime_dir = tmp_path / "integrations" / "lark-cli" / "sandbox-cli"
    runtime_dir.mkdir(parents=True)

    mounts = aio_mod.AioSandboxProvider._get_lark_cli_runtime_mounts(user_id="alice")
    mount_order = [container_path for _host_path, container_path, _read_only in mounts]
    container_paths = {container_path: (host_path, read_only) for host_path, container_path, read_only in mounts}

    assert container_paths[lark_cli.LARK_CLI_SANDBOX_CONFIG_DIR] == (
        str(tmp_path / "users" / "alice" / "integrations" / "lark-cli" / "config"),
        True,
    )
    assert container_paths[f"{lark_cli.LARK_CLI_SANDBOX_CONFIG_DIR}/locks"] == (
        str(tmp_path / "users" / "alice" / "integrations" / "lark-cli" / "config" / "locks"),
        False,
    )
    assert mount_order.index(lark_cli.LARK_CLI_SANDBOX_CONFIG_DIR) < mount_order.index(lark_cli.LARK_CLI_SANDBOX_LOCKS_DIR)
    assert container_paths[lark_cli.LARK_CLI_SANDBOX_DATA_DIR] == (
        str(tmp_path / "users" / "alice" / "integrations" / "lark-cli" / "data"),
        False,
    )
    config_dir = tmp_path / "users" / "alice" / "integrations" / "lark-cli" / "config"
    locks_dir = config_dir / "locks"
    data_dir = tmp_path / "users" / "alice" / "integrations" / "lark-cli" / "data"
    if os.name == "nt":
        # NTFS cannot represent POSIX modes; the contract the credential-tree
        # hardener establishes on Windows is an owner-only inheritable DACL.
        owner_sid = _windows_acl_owner_sid(config_dir)
        for hardened in (config_dir, locks_dir, data_dir):
            assert _windows_acl_sids(hardened) == {owner_sid}
    else:
        assert stat.S_IMODE(config_dir.stat().st_mode) == 0o700
        assert stat.S_IMODE(locks_dir.stat().st_mode) == 0o700
        assert stat.S_IMODE(data_dir.stat().st_mode) == 0o700
    assert container_paths["/mnt/integrations/lark-cli/runtime"] == (
        str(runtime_dir),
        True,
    )


def test_get_user_skill_mounts_mounts_only_global_integrations(tmp_path, monkeypatch):
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    skills_root = tmp_path / "skills"
    (skills_root / "public").mkdir(parents=True)
    config = SimpleNamespace(
        skills=SimpleNamespace(
            get_skills_path=lambda: skills_root,
            container_path="/mnt/skills",
        )
    )
    monkeypatch.setattr(aio_mod, "get_app_config", lambda: config)
    monkeypatch.setattr(aio_mod, "get_paths", lambda: Paths(base_dir=tmp_path / "home"))

    alice = {container: host for host, container, _read_only in aio_mod.AioSandboxProvider._get_user_skill_mounts(user_id="alice")}
    bob = {container: host for host, container, _read_only in aio_mod.AioSandboxProvider._get_user_skill_mounts(user_id="bob")}

    assert set(alice) == {"/mnt/skills/integrations"}
    assert set(bob) == {"/mnt/skills/integrations"}
    assert alice["/mnt/skills/integrations"] != bob["/mnt/skills/integrations"]
    assert alice["/mnt/skills/integrations"] == str(tmp_path / "home" / "users" / "alice" / "skills_view" / "integrations")
    assert bob["/mnt/skills/integrations"] == str(tmp_path / "home" / "users" / "bob" / "skills_view" / "integrations")


def test_thread_skill_projection_mounts_all_categories(
    tmp_path,
    monkeypatch,
):
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    paths = Paths(base_dir=tmp_path / "home")
    projection_root = paths.thread_skills_view_dir(
        "thread-policy",
        user_id="alice",
    )
    for category in ("public", "custom", "legacy", "integrations"):
        (projection_root / category).mkdir(parents=True, exist_ok=True)
    config = SimpleNamespace(skills=SimpleNamespace(container_path="/mnt/skills"))
    monkeypatch.setattr(aio_mod, "get_app_config", lambda: config)
    monkeypatch.setattr(aio_mod, "get_paths", lambda: paths)

    mounts = aio_mod.AioSandboxProvider._get_skills_mounts(
        "thread-policy",
        user_id="alice",
    )

    assert {container_path: host_path for host_path, container_path, _ in mounts} == {f"/mnt/skills/{category}": str(projection_root / category) for category in ("public", "custom", "legacy", "integrations")}
    assert all(read_only for _host, _container, read_only in mounts)


def test_thread_skill_projection_uses_distinct_sandbox_identity(
    tmp_path,
    monkeypatch,
):
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    paths = Paths(base_dir=tmp_path / "home")
    monkeypatch.setattr(aio_mod, "get_paths", lambda: paths)
    monkeypatch.setattr(
        aio_mod,
        "get_app_config",
        lambda: SimpleNamespace(skills=SimpleNamespace(container_path="/mnt/skills")),
    )
    provider = _make_provider(tmp_path)

    shared_id = provider._sandbox_id_for_thread("thread-policy", "alice")
    paths.thread_skills_view_dir(
        "thread-policy",
        user_id="alice",
    ).mkdir(parents=True)
    policy_id = provider._sandbox_id_for_thread("thread-policy", "alice")

    assert policy_id != shared_id
    assert policy_id == provider._sandbox_id_for_thread("thread-policy", "alice")
    assert policy_id != provider._deterministic_sandbox_id(
        "thread-policy:agent-skills-v1",
        "alice",
    )


def test_migrated_ordinary_thread_cold_starts_with_its_new_mounts(tmp_path, monkeypatch):
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    paths = Paths(base_dir=tmp_path / "home")
    monkeypatch.setattr(aio_mod, "get_paths", lambda: paths)
    monkeypatch.setattr(aio_mod, "get_app_config", lambda: SimpleNamespace(skills=SimpleNamespace(container_path="/mnt/skills")))
    provider = _make_provider(tmp_path)
    for thread in ("Example", SkillSandboxScope("Example", {"specialist"})):
        paths.thread_skills_view_dir(thread, user_id="alice").mkdir(parents=True)
        previous_id = provider._sandbox_id_for_thread_base(thread, "alice")
        current_id = provider._sandbox_id_for_thread(thread, "alice")
        assert current_id != previous_id
        assert provider._sandbox_id_for_thread(thread, "alice") == current_id
    assert provider._sandbox_id_for_thread("example", "alice") == provider._sandbox_id_for_thread_base("example", "alice")


def test_subagent_skill_scope_keeps_aio_data_mounts_on_the_parent_thread(tmp_path, monkeypatch):
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    paths = Paths(base_dir=tmp_path / "home")
    monkeypatch.setattr(aio_mod, "get_paths", lambda: paths)
    monkeypatch.setattr(aio_mod, "get_app_config", lambda: SimpleNamespace(skills=SimpleNamespace(container_path="/mnt/skills")))
    provider = _make_provider(tmp_path)
    thread_id = "thread-policy"
    user_id = "alice"
    scope = SkillSandboxScope(thread_id, {"specialist"})

    with pytest.raises(aio_mod.SandboxRuntimeError, match="skill projection is missing"):
        provider._get_skills_mounts(scope, user_id=user_id)

    root = paths.thread_skills_view_dir(scope, user_id=user_id)
    categories = ("public", "custom", "legacy", "integrations")
    for category in categories:
        (root / category).mkdir(parents=True)
    paths.thread_skills_view_dir(thread_id, user_id=user_id).mkdir()

    assert provider._sandbox_id_for_thread(scope, user_id) != provider._sandbox_id_for_thread(thread_id, user_id)
    assert provider._get_thread_mounts(scope, user_id=user_id) == provider._get_thread_mounts(thread_id, user_id=user_id)
    assert set(provider._get_skills_mounts(scope, user_id=user_id)) == {(str(root / category), f"/mnt/skills/{category}", True) for category in categories}


def test_policy_scoped_sandbox_identity_changes_with_skills_container_root(
    tmp_path,
    monkeypatch,
):
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    paths = Paths(base_dir=tmp_path / "home")
    paths.thread_skills_view_dir(
        "thread-policy",
        user_id="alice",
    ).mkdir(parents=True)
    monkeypatch.setattr(aio_mod, "get_paths", lambda: paths)
    config = SimpleNamespace(skills=SimpleNamespace(container_path="/mnt/skills"))
    monkeypatch.setattr(aio_mod, "get_app_config", lambda: config)
    provider = _make_provider(tmp_path)

    default_root_id = provider._sandbox_id_for_thread(
        "thread-policy",
        "alice",
    )
    config.skills.container_path = "/custom-skills"
    provider._config["skills_container_path"] = config.skills.container_path
    custom_root_id = provider._sandbox_id_for_thread(
        "thread-policy",
        "alice",
    )

    assert custom_root_id != default_root_id


def test_shared_sandbox_identity_changes_when_custom_skills_root_changes(
    tmp_path,
    monkeypatch,
):
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    paths = Paths(base_dir=tmp_path / "home")
    monkeypatch.setattr(aio_mod, "get_paths", lambda: paths)
    config = SimpleNamespace(skills=SimpleNamespace(container_path="/custom-skills-a"))
    monkeypatch.setattr(aio_mod, "get_app_config", lambda: config)
    provider = _make_provider(tmp_path)
    provider._config["skills_container_path"] = config.skills.container_path

    first_root_id = provider._sandbox_id_for_thread(
        "thread-shared",
        "alice",
    )
    config.skills.container_path = "/custom-skills-b"
    provider._config["skills_container_path"] = config.skills.container_path
    second_root_id = provider._sandbox_id_for_thread(
        "thread-shared",
        "alice",
    )

    assert second_root_id != first_root_id


@pytest.mark.parametrize("active_holder", [False, True], ids=["idle", "in-use"])
def test_cached_sandbox_is_replaced_when_expected_identity_changes(
    tmp_path,
    monkeypatch,
    active_holder,
):
    from deerflow.sandbox.lease import get_sandbox_lease_manager

    provider, sandbox, aio_mod = _make_provider_with_active_sandbox(tmp_path, "stale-root-id")
    provider._config["skills_container_path"] = "/custom-skills"
    provider._thread_sandboxes = {("alice", "thread-shared"): "stale-root-id"}
    provider._active_sandbox_identity["stale-root-id"] = ("alice", "thread-shared")
    monkeypatch.setattr(
        provider,
        "_sandbox_id_for_thread",
        lambda *_args, **_kwargs: "new-root-id",
    )
    manager = get_sandbox_lease_manager(provider)
    try:
        if active_holder:
            manager.retain("live-run", "stale-root-id", thread_id="thread-shared", user_id="alice")
            with pytest.raises(aio_mod.SandboxPolicyReplacementDeferredError, match="outdated skills identity"):
                provider._reuse_in_process_sandbox("thread-shared", user_id="alice")
            assert provider.get("stale-root-id") is sandbox
            sandbox.close.assert_not_called()
            provider._backend.destroy.assert_not_called()
            manager.release("live-run")
        else:
            info = provider._sandbox_infos["stale-root-id"]
            assert provider._reuse_in_process_sandbox("thread-shared", user_id="alice") is None
            sandbox.close.assert_called_once_with()
            provider._backend.destroy.assert_called_once_with(info)
            assert "stale-root-id" not in provider._sandboxes
            assert ("alice", "thread-shared") not in provider._thread_sandboxes
    finally:
        provider.reset()
        provider._ownership.close()


def test_policy_scoped_create_excludes_local_config_mounts_below_skills_root(
    tmp_path,
    monkeypatch,
):
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    paths = Paths(base_dir=tmp_path / "home")
    paths.thread_skills_view_dir(
        "thread-policy",
        user_id="alice",
    ).mkdir(parents=True)
    monkeypatch.setattr(aio_mod, "get_paths", lambda: paths)
    monkeypatch.setattr(
        aio_mod,
        "get_app_config",
        lambda: SimpleNamespace(skills=SimpleNamespace(container_path="/mnt/skills")),
    )

    provider = _make_provider(tmp_path)
    provider._config = {
        "command_timeout": 600.0,
        "replicas": 3,
        "skills_container_path": "/mnt/skills",
    }
    provider._thread_locks = {}
    provider._warm_pool = {}
    provider._sandbox_infos = {}
    provider._thread_sandboxes = {}
    provider._last_activity = {}
    provider._lock = aio_mod.threading.Lock()
    captured: dict = {}

    backend = object.__new__(aio_mod.LocalContainerBackend)

    def _create(thread_id, sandbox_id, **kwargs):
        captured.update(kwargs)
        return aio_mod.SandboxInfo(
            sandbox_id=sandbox_id,
            sandbox_url="http://sandbox",
        )

    backend.create = _create
    provider._backend = backend
    monkeypatch.setattr(aio_mod, "wait_for_sandbox_ready", lambda *_a, **_k: True)
    monkeypatch.setattr(provider, "_get_extra_mounts", lambda *_a, **_k: [])
    monkeypatch.setattr(
        aio_mod.AioSandboxProvider,
        "_lark_integration_active",
        staticmethod(lambda user_id=None: False),
    )
    monkeypatch.setattr(
        aio_mod.AioSandboxProvider,
        "_lark_broker_active",
        staticmethod(lambda user_id=None: False),
    )
    monkeypatch.setattr(
        provider,
        "_register_created_sandbox",
        lambda *a, **k: "sandbox-policy",
    )

    provider._create_sandbox(
        "thread-policy",
        "sandbox-policy",
        user_id="alice",
    )

    assert captured["config_mount_exclusion_root"] == "/mnt/skills"


def test_remote_create_forwards_configured_skills_container_path(
    tmp_path,
    monkeypatch,
):
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider = _make_provider(tmp_path)
    provider._config = {
        "command_timeout": 600.0,
        "replicas": 3,
        "skills_container_path": "/custom-skills",
    }
    provider._thread_locks = {}
    provider._warm_pool = {}
    provider._sandbox_infos = {}
    provider._thread_sandboxes = {}
    provider._last_activity = {}
    provider._lock = aio_mod.threading.Lock()
    captured: dict = {}

    backend = aio_mod.RemoteSandboxBackend("http://provisioner:8002")

    def _create(thread_id, sandbox_id, **kwargs):
        captured.update(kwargs)
        return aio_mod.SandboxInfo(
            sandbox_id=sandbox_id,
            sandbox_url="http://sandbox",
        )

    backend.create = _create
    provider._backend = backend
    monkeypatch.setattr(
        aio_mod,
        "get_app_config",
        lambda: SimpleNamespace(skills=SimpleNamespace(container_path="/custom-skills")),
    )
    monkeypatch.setattr(aio_mod, "wait_for_sandbox_ready", lambda *_a, **_k: True)
    monkeypatch.setattr(provider, "_get_extra_mounts", lambda *_a, **_k: [])
    monkeypatch.setattr(
        aio_mod.AioSandboxProvider,
        "_lark_integration_active",
        staticmethod(lambda user_id=None: False),
    )
    monkeypatch.setattr(
        aio_mod.AioSandboxProvider,
        "_lark_broker_active",
        staticmethod(lambda user_id=None: False),
    )
    monkeypatch.setattr(
        provider,
        "_register_created_sandbox",
        lambda *a, **k: "sandbox-custom-root",
    )

    provider._create_sandbox(
        "thread-custom-root",
        "sandbox-custom-root",
        user_id="alice",
    )

    assert captured["skills_container_path"] == "/custom-skills"


@pytest.mark.anyio
async def test_remote_create_async_forwards_configured_skills_container_path(
    tmp_path,
    monkeypatch,
):
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider = _make_provider(tmp_path)
    provider._config = {
        "command_timeout": 600.0,
        "replicas": 3,
        "skills_container_path": "/custom-skills",
    }
    provider._thread_locks = {}
    provider._warm_pool = {}
    provider._sandbox_infos = {}
    provider._thread_sandboxes = {}
    provider._last_activity = {}
    provider._lock = aio_mod.threading.Lock()
    captured: dict = {}

    backend = aio_mod.RemoteSandboxBackend("http://provisioner:8002")

    def _create(thread_id, sandbox_id, **kwargs):
        captured.update(kwargs)
        return aio_mod.SandboxInfo(
            sandbox_id=sandbox_id,
            sandbox_url="http://sandbox",
        )

    backend.create = _create
    provider._backend = backend
    monkeypatch.setattr(
        aio_mod,
        "get_app_config",
        lambda: SimpleNamespace(skills=SimpleNamespace(container_path="/custom-skills")),
    )

    async def _ready(*_args, **_kwargs):
        return True

    monkeypatch.setattr(aio_mod, "wait_for_sandbox_ready_async", _ready)
    monkeypatch.setattr(provider, "_get_extra_mounts", lambda *_a, **_k: [])
    monkeypatch.setattr(
        aio_mod.AioSandboxProvider,
        "_lark_integration_active",
        staticmethod(lambda user_id=None: False),
    )
    monkeypatch.setattr(
        aio_mod.AioSandboxProvider,
        "_lark_broker_active",
        staticmethod(lambda user_id=None: False),
    )
    monkeypatch.setattr(
        provider,
        "_register_created_sandbox",
        lambda *a, **k: "sandbox-custom-root",
    )

    await provider._create_sandbox_async(
        "thread-custom-root",
        "sandbox-custom-root",
        user_id="alice",
    )

    assert captured["skills_container_path"] == "/custom-skills"


def test_join_host_path_preserves_windows_drive_letter_style():
    base = r"C:\Users\demo\deer-flow\backend\.deer-flow"

    joined = join_host_path(base, "threads", "thread-9", "user-data", "outputs")

    assert joined == r"C:\Users\demo\deer-flow\backend\.deer-flow\threads\thread-9\user-data\outputs"


def test_get_thread_mounts_preserves_windows_host_path_style(tmp_path, monkeypatch):
    """Docker bind mount sources must keep Windows-style paths intact."""
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    monkeypatch.setenv("DEER_FLOW_HOST_BASE_DIR", r"C:\Users\demo\deer-flow\backend\.deer-flow")
    monkeypatch.setattr(aio_mod, "get_paths", lambda: Paths(base_dir=tmp_path))
    monkeypatch.setattr(aio_mod, "get_effective_user_id", lambda: None)

    mounts = aio_mod.AioSandboxProvider._get_thread_mounts("thread-10")

    container_paths = {container_path: host_path for host_path, container_path, _ in mounts}

    assert container_paths["/mnt/user-data/workspace"] == r"C:\Users\demo\deer-flow\backend\.deer-flow\threads\thread-10\user-data\workspace"
    assert container_paths["/mnt/user-data/uploads"] == r"C:\Users\demo\deer-flow\backend\.deer-flow\threads\thread-10\user-data\uploads"
    assert container_paths["/mnt/user-data/outputs"] == r"C:\Users\demo\deer-flow\backend\.deer-flow\threads\thread-10\user-data\outputs"
    assert container_paths["/mnt/acp-workspace"] == r"C:\Users\demo\deer-flow\backend\.deer-flow\threads\thread-10\acp-workspace"


def test_discover_or_create_only_unlocks_when_lock_succeeds(tmp_path, monkeypatch):
    """Unlock should not run if exclusive locking itself fails."""
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider = _make_provider(tmp_path)
    provider._discover_or_create_with_lock = aio_mod.AioSandboxProvider._discover_or_create_with_lock.__get__(
        provider,
        aio_mod.AioSandboxProvider,
    )

    monkeypatch.setattr(aio_mod, "get_paths", lambda: Paths(base_dir=tmp_path))
    monkeypatch.setattr(
        aio_mod,
        "_lock_file_exclusive",
        lambda _lock_file: (_ for _ in ()).throw(RuntimeError("lock failed")),
    )

    unlock_calls: list[object] = []
    monkeypatch.setattr(
        aio_mod,
        "_unlock_file",
        lambda lock_file: unlock_calls.append(lock_file),
    )

    with patch.object(provider, "_create_sandbox", return_value="sandbox-id"):
        with pytest.raises(RuntimeError, match="lock failed"):
            provider._discover_or_create_with_lock("thread-5", "sandbox-5")

    assert unlock_calls == []


@pytest.mark.anyio
async def test_acquire_async_uses_async_readiness_polling(tmp_path, monkeypatch):
    """AioSandboxProvider async creation must not use sync readiness polling."""
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider = _make_provider(tmp_path)
    provider._config = {"command_timeout": 600.0, "replicas": 3}
    provider._warm_pool = {}
    provider._sandbox_infos = {}
    provider._thread_sandboxes = {}
    provider._last_activity = {}
    provider._lock = aio_mod.threading.Lock()
    provider._backend = SimpleNamespace(
        create=MagicMock(return_value=aio_mod.SandboxInfo(sandbox_id="sandbox-async", sandbox_url="http://sandbox")),
        destroy=MagicMock(return_value=None),
        discover=MagicMock(return_value=None),
    )

    async_readiness_calls: list[tuple[str, int]] = []

    async def fake_wait_for_sandbox_ready_async(sandbox_url: str, timeout: int = 30, poll_interval: float = 1.0) -> bool:
        async_readiness_calls.append((sandbox_url, timeout))
        return True

    monkeypatch.setattr(aio_mod, "wait_for_sandbox_ready_async", fake_wait_for_sandbox_ready_async)
    monkeypatch.setattr(
        aio_mod,
        "wait_for_sandbox_ready",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("sync readiness should not be used")),
    )

    sandbox_id = await provider._create_sandbox_async("thread-async", "sandbox-async", user_id="user-async")

    assert sandbox_id == "sandbox-async"
    assert async_readiness_calls == [("http://sandbox", 60)]
    assert provider._backend.destroy.call_count == 0
    assert provider._thread_sandboxes[("user-async", "thread-async")] == "sandbox-async"


@pytest.mark.anyio
async def test_discover_or_create_with_lock_async_offloads_lock_file_open_and_close(tmp_path, monkeypatch):
    """Async lock path must not open or close lock files on the event loop."""
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider = _make_provider(tmp_path)
    provider._discover_or_create_with_lock_async = aio_mod.AioSandboxProvider._discover_or_create_with_lock_async.__get__(
        provider,
        aio_mod.AioSandboxProvider,
    )
    provider._warm_pool = {}
    provider._sandbox_infos = {}
    provider._thread_sandboxes = {("default", "thread-async-lock"): "sandbox-async-lock"}
    provider._sandboxes = {"sandbox-async-lock": aio_mod.AioSandbox(id="sandbox-async-lock", base_url="http://sandbox")}
    provider._last_activity = {}
    provider._lock = aio_mod.threading.Lock()
    provider._backend = SimpleNamespace(discover=MagicMock(return_value=None))

    monkeypatch.setattr(aio_mod, "get_paths", lambda: Paths(base_dir=tmp_path))

    loop_thread = threading.get_ident()
    calls, opened = [], []
    original_open = aio_mod._open_lock_file

    class CheckedLockFile:
        def __init__(self, file):
            self.file = file

        def __getattr__(self, name):
            return getattr(self.file, name)

        def close(self):
            calls.append(("close", threading.get_ident()))
            self.file.close()

    def checked_open(path):
        calls.append(("open", threading.get_ident()))
        file = original_open(path)
        opened.append(file)
        return CheckedLockFile(file)

    monkeypatch.setattr(aio_mod, "_open_lock_file", checked_open)

    sandbox_id = await provider._discover_or_create_with_lock_async("thread-async-lock", "sandbox-async-lock", user_id="default")

    assert sandbox_id == "sandbox-async-lock"
    assert [action for action, _thread in calls] == ["open", "close"]
    assert all(thread != loop_thread for _action, thread in calls)
    assert opened and all(file.closed for file in opened)


@pytest.mark.anyio
async def test_discover_or_create_with_lock_async_cancellation_aborts_flock_wait(tmp_path, monkeypatch):
    """A cancelled waiter must not park until a peer releases the cross-process flock."""
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider = _make_provider(tmp_path)
    provider._discover_or_create_with_lock_async = aio_mod.AioSandboxProvider._discover_or_create_with_lock_async.__get__(
        provider,
        aio_mod.AioSandboxProvider,
    )
    provider._backend = SimpleNamespace(discover=MagicMock(return_value=None))

    peer_lock = threading.Lock()
    peer_lock.acquire()
    attempt_seen = threading.Event()
    closed = threading.Event()

    class TrackedLockFile:
        def __init__(self, inner):
            self._inner = inner

        def __getattr__(self, name):
            return getattr(self._inner, name)

        def close(self):
            self._inner.close()
            closed.set()

    def open_lock_file(lock_path):
        return TrackedLockFile(open(lock_path, "a", encoding="utf-8"))

    def try_lock(_lock_file) -> bool:
        attempt_seen.set()
        return peer_lock.acquire(blocking=False)

    monkeypatch.setattr(aio_mod, "get_paths", lambda: Paths(base_dir=tmp_path))
    monkeypatch.setattr(aio_mod, "_open_lock_file", open_lock_file)
    monkeypatch.setattr(aio_mod, "_try_lock_file_exclusive", try_lock)

    owner = asyncio.create_task(
        provider._discover_or_create_with_lock_async(
            "thread-cancel-flock-wait",
            "sandbox-cancel-flock-wait",
            user_id="default",
        )
    )
    try:
        assert await asyncio.to_thread(attempt_seen.wait, 2)
        owner.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(owner, timeout=0.5)
        assert closed.is_set()
        provider._backend.discover.assert_not_called()
    finally:
        peer_lock.release()
        if not owner.done():
            owner.cancel()
            await asyncio.gather(owner, return_exceptions=True)


@pytest.mark.anyio
async def test_discover_or_create_with_lock_async_cancellation_keeps_file_lock_until_worker_finishes(tmp_path, monkeypatch):
    """Caller cancellation must not release the cross-process lock over an admitted worker."""
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider = _make_provider(tmp_path)
    provider._discover_or_create_with_lock_async = aio_mod.AioSandboxProvider._discover_or_create_with_lock_async.__get__(
        provider,
        aio_mod.AioSandboxProvider,
    )
    provider._warm_pool = {}
    provider._sandbox_infos = {}
    provider._thread_sandboxes = {}
    provider._sandboxes = {}
    provider._last_activity = {}
    provider._lock = aio_mod.threading.Lock()

    discover_started = threading.Event()
    allow_discover = threading.Event()
    contender_acquired = threading.Event()
    release_contender = threading.Event()
    cross_process_lock = threading.Lock()

    def blocking_discover(_sandbox_id: str):
        discover_started.set()
        assert allow_discover.wait(timeout=2)
        return None

    create_calls: list[tuple[str | None, str, str | None]] = []

    async def fake_create(thread_id: str | None, sandbox_id: str, *, user_id: str | None = None) -> str:
        create_calls.append((thread_id, sandbox_id, user_id))
        return sandbox_id

    def contend_for_lock() -> None:
        cross_process_lock.acquire()
        try:
            contender_acquired.set()
            assert release_contender.wait(timeout=2)
        finally:
            cross_process_lock.release()

    provider._backend = SimpleNamespace(discover=blocking_discover)
    monkeypatch.setattr(provider, "_create_sandbox_async", fake_create)
    monkeypatch.setattr(aio_mod, "get_paths", lambda: Paths(base_dir=tmp_path))
    monkeypatch.setattr(aio_mod, "_try_lock_file_exclusive", lambda _lock_file: cross_process_lock.acquire(blocking=False))
    monkeypatch.setattr(aio_mod, "_unlock_file", lambda _lock_file: cross_process_lock.release())

    owner = asyncio.create_task(
        provider._discover_or_create_with_lock_async(
            "thread-cancel-flock",
            "sandbox-cancel-flock",
            user_id="default",
        )
    )
    contender = None
    try:
        assert await asyncio.to_thread(discover_started.wait, 2)
        owner.cancel()
        contender = asyncio.create_task(asyncio.to_thread(contend_for_lock))

        await asyncio.sleep(0.05)
        assert not contender_acquired.is_set(), "cross-process lock released while discover worker was still running"

        allow_discover.set()
        with pytest.raises(asyncio.CancelledError):
            await owner

        assert await asyncio.to_thread(contender_acquired.wait, 2)
        assert create_calls == []
    finally:
        allow_discover.set()
        release_contender.set()
        if not owner.done():
            owner.cancel()
            await asyncio.gather(owner, return_exceptions=True)
        if contender is not None:
            await contender


@pytest.mark.anyio
async def test_discover_or_create_with_lock_async_cancellation_drains_create_before_unlock(tmp_path, monkeypatch):
    """Cancellation during create must finish the async lifecycle before releasing the flock."""
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider = _make_provider(tmp_path)
    provider._discover_or_create_with_lock_async = aio_mod.AioSandboxProvider._discover_or_create_with_lock_async.__get__(
        provider,
        aio_mod.AioSandboxProvider,
    )
    provider._warm_pool = {}
    provider._sandbox_infos = {}
    provider._thread_sandboxes = {}
    provider._sandboxes = {}
    provider._last_activity = {}
    provider._lock = aio_mod.threading.Lock()

    create_started = asyncio.Event()
    allow_create = asyncio.Event()
    create_finished = asyncio.Event()
    contender_acquired = threading.Event()
    release_contender = threading.Event()
    cross_process_lock = threading.Lock()

    async def fake_create(thread_id: str | None, sandbox_id: str, *, user_id: str | None = None) -> str:
        assert thread_id == "thread-cancel-create"
        assert sandbox_id == "sandbox-cancel-create"
        assert user_id == "default"
        create_started.set()
        await allow_create.wait()
        create_finished.set()
        return sandbox_id

    def contend_for_lock() -> None:
        cross_process_lock.acquire()
        try:
            contender_acquired.set()
            assert release_contender.wait(timeout=2)
        finally:
            cross_process_lock.release()

    provider._backend = SimpleNamespace(discover=MagicMock(return_value=None))
    monkeypatch.setattr(provider, "_create_sandbox_async", fake_create)
    monkeypatch.setattr(aio_mod, "get_paths", lambda: Paths(base_dir=tmp_path))
    monkeypatch.setattr(aio_mod, "_try_lock_file_exclusive", lambda _lock_file: cross_process_lock.acquire(blocking=False))
    monkeypatch.setattr(aio_mod, "_unlock_file", lambda _lock_file: cross_process_lock.release())

    owner = asyncio.create_task(
        provider._discover_or_create_with_lock_async(
            "thread-cancel-create",
            "sandbox-cancel-create",
            user_id="default",
        )
    )
    contender = None
    try:
        await asyncio.wait_for(create_started.wait(), timeout=2)
        owner.cancel()
        contender = asyncio.create_task(asyncio.to_thread(contend_for_lock))

        await asyncio.sleep(0.05)
        assert not contender_acquired.is_set(), "flock released before the async create lifecycle finished"

        allow_create.set()
        with pytest.raises(asyncio.CancelledError):
            await owner

        assert create_finished.is_set()
        assert await asyncio.to_thread(contender_acquired.wait, 2)
    finally:
        allow_create.set()
        release_contender.set()
        if not owner.done():
            owner.cancel()
            await asyncio.gather(owner, return_exceptions=True)
        if contender is not None:
            await contender


@pytest.mark.anyio
@pytest.mark.parametrize("blocked_step", ["create", "register"])
async def test_discover_or_create_with_lock_async_cancellation_drains_create_lifecycle_steps(
    blocked_step,
    tmp_path,
    monkeypatch,
):
    """Create/register workers must settle before cancellation releases the flock."""
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider = _make_provider(tmp_path)
    provider._discover_or_create_with_lock_async = aio_mod.AioSandboxProvider._discover_or_create_with_lock_async.__get__(
        provider,
        aio_mod.AioSandboxProvider,
    )
    provider._warm_pool = {}
    provider._sandbox_infos = {}
    provider._thread_sandboxes = {}
    provider._sandboxes = {}
    provider._last_activity = {}
    provider._lock = aio_mod.threading.Lock()
    provider._config = {"command_timeout": 600.0, "idle_timeout": 600, "replicas": 3}

    step_started = threading.Event()
    allow_step = threading.Event()
    step_finished = threading.Event()
    register_called = threading.Event()
    contender_acquired = threading.Event()
    release_contender = threading.Event()
    cross_process_lock = threading.Lock()

    info = aio_mod.SandboxInfo(
        sandbox_id="sandbox-cancel-lifecycle",
        sandbox_url="http://sandbox",
    )

    def create(*_args, **_kwargs):
        if blocked_step == "create":
            step_started.set()
            assert allow_step.wait(timeout=2)
            step_finished.set()
        return info

    def register(*_args, **_kwargs):
        register_called.set()
        if blocked_step == "register":
            step_started.set()
            assert allow_step.wait(timeout=2)
            step_finished.set()
        return info.sandbox_id

    async def ready(*_args, **_kwargs):
        return True

    def contend_for_lock() -> None:
        cross_process_lock.acquire()
        try:
            contender_acquired.set()
            assert release_contender.wait(timeout=2)
        finally:
            cross_process_lock.release()

    provider._backend = SimpleNamespace(
        create=create,
        destroy=MagicMock(),
        discover=MagicMock(return_value=None),
    )
    monkeypatch.setattr(provider, "_get_extra_mounts", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(provider, "_lark_integration_active", lambda *_args, **_kwargs: False)
    monkeypatch.setattr(provider, "_lark_broker_active", lambda *_args, **_kwargs: False)
    monkeypatch.setattr(provider, "_local_config_mount_exclusion_root", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(provider, "_replica_count", lambda: (3, 0))
    monkeypatch.setattr(provider, "_register_created_sandbox", register)
    monkeypatch.setattr(aio_mod, "wait_for_sandbox_ready_async", ready)
    monkeypatch.setattr(aio_mod, "get_paths", lambda: Paths(base_dir=tmp_path))
    monkeypatch.setattr(aio_mod, "_try_lock_file_exclusive", lambda _lock_file: cross_process_lock.acquire(blocking=False))
    monkeypatch.setattr(aio_mod, "_unlock_file", lambda _lock_file: cross_process_lock.release())

    owner = asyncio.create_task(
        provider._discover_or_create_with_lock_async(
            "thread-cancel-lifecycle",
            info.sandbox_id,
            user_id="default",
        )
    )
    contender = None
    try:
        assert await asyncio.to_thread(step_started.wait, 2)
        owner.cancel()
        contender = asyncio.create_task(asyncio.to_thread(contend_for_lock))

        await asyncio.sleep(0.05)
        assert not contender_acquired.is_set()

        allow_step.set()
        with pytest.raises(asyncio.CancelledError):
            await owner

        assert step_finished.is_set()
        assert register_called.is_set()
        assert await asyncio.to_thread(contender_acquired.wait, 2)
    finally:
        allow_step.set()
        release_contender.set()
        if not owner.done():
            owner.cancel()
            await asyncio.gather(owner, return_exceptions=True)
        if contender is not None:
            await contender


@pytest.mark.anyio
async def test_acquire_async_lock_wait_uses_dedicated_executor(tmp_path, monkeypatch):
    """Per-thread lock waits should not consume the default asyncio.to_thread pool."""
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider = _make_provider(tmp_path)

    async def fail_to_thread(*_args, **_kwargs):
        raise AssertionError("thread-lock acquisition must not use asyncio.to_thread")

    monkeypatch.setattr(aio_mod.asyncio, "to_thread", fail_to_thread)

    async def fake_acquire_internal_async(thread_id: str | None, *, user_id: str) -> str:
        await asyncio.sleep(0)
        return "sandbox-lock-wait"

    monkeypatch.setattr(provider, "_acquire_internal_async", fake_acquire_internal_async)

    thread_id = "thread-lock-wait"
    hold = provider._acquire_serializer.hold(provider._thread_key(thread_id, "default"))
    hold.__enter__()
    try:
        waiter = asyncio.create_task(provider.acquire_async(thread_id, user_id="default"))
        await asyncio.sleep(0.05)
        assert not waiter.done()
    finally:
        hold.__exit__(None, None, None)

    assert await asyncio.wait_for(waiter, timeout=1) == "sandbox-lock-wait"


@pytest.mark.anyio
async def test_acquire_async_cancellation_does_not_leak_thread_lock(tmp_path):
    """Cancelled async lock waiters must not leave the per-thread lock held."""
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider = _make_provider(tmp_path)
    provider._warm_pool = {}
    provider._sandbox_infos = {}
    provider._thread_sandboxes = {}
    provider._last_activity = {}
    provider._lock = aio_mod.threading.Lock()

    thread_id = "thread-cancel-lock"
    key = provider._thread_key(thread_id, "default")
    hold = provider._acquire_serializer.hold(key)
    hold.__enter__()

    task = asyncio.create_task(provider.acquire_async(thread_id, user_id="default"))
    await asyncio.sleep(0.05)
    task.cancel()

    try:
        await task
    except asyncio.CancelledError:
        pass

    hold.__exit__(None, None, None)
    deadline = asyncio.get_running_loop().time() + 1
    while asyncio.get_running_loop().time() < deadline:
        if key not in provider._acquire_serializer._table:
            return
        await asyncio.sleep(0.01)

    pytest.fail("provider thread lock was leaked after cancelling acquire_async")


@pytest.mark.anyio
async def test_acquire_async_cancelled_waiter_does_not_block_successor(tmp_path, monkeypatch):
    """A cancelled waiter must not prevent the next live waiter from acquiring."""
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider = _make_provider(tmp_path)
    provider._warm_pool = {}
    provider._sandbox_infos = {}
    provider._thread_sandboxes = {}
    provider._last_activity = {}
    provider._lock = aio_mod.threading.Lock()

    async def fake_acquire_internal_async(thread_id: str | None, *, user_id: str) -> str:
        assert thread_id == "thread-successor-lock"
        assert user_id == "default"
        await asyncio.sleep(0)
        return "sandbox-successor"

    monkeypatch.setattr(provider, "_acquire_internal_async", fake_acquire_internal_async)

    thread_id = "thread-successor-lock"
    key = provider._thread_key(thread_id, "default")
    hold = provider._acquire_serializer.hold(key)
    hold.__enter__()

    cancelled_waiter = asyncio.create_task(provider.acquire_async(thread_id, user_id="default"))
    await asyncio.sleep(0.05)
    cancelled_waiter.cancel()
    try:
        await cancelled_waiter
    except asyncio.CancelledError:
        pass

    live_waiter = asyncio.create_task(provider.acquire_async(thread_id, user_id="default"))
    hold.__exit__(None, None, None)

    assert await asyncio.wait_for(live_waiter, timeout=1) == "sandbox-successor"

    deadline = asyncio.get_running_loop().time() + 1
    while asyncio.get_running_loop().time() < deadline:
        if key not in provider._acquire_serializer._table:
            return
        await asyncio.sleep(0.01)

    pytest.fail("provider thread lock was not released after successor acquire_async")


@pytest.mark.anyio
@pytest.mark.parametrize("blocked_step", ["reuse", "reclaim"])
async def test_acquire_async_cancellation_keeps_serializer_until_started_worker_finishes(
    blocked_step,
    tmp_path,
    monkeypatch,
):
    """A cancelled same-key acquire must not overlap an already-started worker."""
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider = _make_provider(tmp_path)
    provider._warm_pool = {}
    provider._sandbox_infos = {}
    provider._thread_sandboxes = {}
    provider._sandboxes = {}
    provider._last_activity = {}
    provider._lock = aio_mod.threading.Lock()

    first_started = threading.Event()
    allow_first_finish = threading.Event()
    successor_started = threading.Event()
    state_lock = threading.Lock()
    active = 0
    max_active = 0
    calls = 0

    monkeypatch.setattr(provider, "_ensure_skills_projection", lambda _user_id: None)

    def blocked_worker(result):
        nonlocal active, max_active, calls
        with state_lock:
            calls += 1
            call_number = calls
            active += 1
            max_active = max(max_active, active)
        try:
            if call_number == 1:
                first_started.set()
                assert allow_first_finish.wait(timeout=2)
            else:
                successor_started.set()
            return result
        finally:
            with state_lock:
                active -= 1

    def reuse(*_args, **_kwargs):
        if blocked_step == "reuse":
            return blocked_worker("sandbox-reused")
        return None

    def reclaim(*_args, **_kwargs):
        if blocked_step == "reclaim":
            return blocked_worker("sandbox-reclaimed")
        raise AssertionError("warm reclaim should not run after cached reuse succeeds")

    monkeypatch.setattr(provider, "_reuse_in_process_sandbox", reuse)
    monkeypatch.setattr(provider, "_reclaim_warm_pool_sandbox", reclaim)

    owner = asyncio.create_task(provider.acquire_async("thread-owned-worker", user_id="default"))
    successor = None
    try:
        assert await asyncio.to_thread(first_started.wait, 2)
        owner.cancel()
        successor = asyncio.create_task(provider.acquire_async("thread-owned-worker", user_id="default"))

        await asyncio.sleep(0.05)
        assert not successor_started.is_set(), "serializer released while cancelled worker was still running"

        allow_first_finish.set()
        with pytest.raises(asyncio.CancelledError):
            await owner

        assert await asyncio.to_thread(successor_started.wait, 2)
        expected = "sandbox-reused" if blocked_step == "reuse" else "sandbox-reclaimed"
        assert await asyncio.wait_for(successor, timeout=1) == expected
        assert max_active == 1
    finally:
        allow_first_finish.set()
        if not owner.done():
            owner.cancel()
            await asyncio.gather(owner, return_exceptions=True)
        if successor is not None and not successor.done():
            successor.cancel()
            await asyncio.gather(successor, return_exceptions=True)
        provider.reset()


@pytest.mark.anyio
async def test_acquire_async_cancellation_cancels_queued_reclaim_before_it_runs(tmp_path, monkeypatch):
    """Cancellation must not force a not-yet-started reclaim to run later."""
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider = _make_provider(tmp_path)
    provider._acquire_worker_executor.shutdown(wait=False, cancel_futures=True)
    provider._acquire_worker_executor = aio_mod.ThreadPoolExecutor(
        max_workers=1,
        thread_name_prefix="aio-owned-worker-test",
    )
    provider._warm_pool = {}
    provider._sandbox_infos = {}
    provider._thread_sandboxes = {}
    provider._sandboxes = {}
    provider._last_activity = {}
    provider._lock = aio_mod.threading.Lock()

    blocker_started = threading.Event()
    allow_blocker = threading.Event()
    reclaim_submitted = threading.Event()
    reclaim_calls = 0

    executor = provider._acquire_worker_executor
    original_submit = executor.submit
    submit_count = 0

    def occupy_lifecycle_executor():
        blocker_started.set()
        assert allow_blocker.wait(timeout=2)

    def reuse(*_args, **_kwargs):
        # We are running on the owned-lifecycle executor. Queue the blocker
        # behind this worker before returning None; with max_workers=1 it starts
        # immediately after reuse returns and before the event loop can submit
        # warm reclaim.
        original_submit(occupy_lifecycle_executor)
        return None

    def reclaim(*_args, **_kwargs):
        nonlocal reclaim_calls
        reclaim_calls += 1
        return "sandbox-reclaimed"

    def tracking_submit(*args, **kwargs):
        nonlocal submit_count
        submit_count += 1
        future = original_submit(*args, **kwargs)
        # Submission 1 runs cached reuse; submission 2 is warm reclaim,
        # now queued behind occupy_lifecycle_executor.
        if submit_count == 2:
            reclaim_submitted.set()
        return future

    monkeypatch.setattr(provider, "_ensure_skills_projection", lambda _user_id: None)
    monkeypatch.setattr(provider, "_reuse_in_process_sandbox", reuse)
    monkeypatch.setattr(provider, "_reclaim_warm_pool_sandbox", reclaim)
    monkeypatch.setattr(executor, "submit", tracking_submit)

    owner = asyncio.create_task(provider.acquire_async("thread-queued-reclaim", user_id="default"))
    try:
        assert await asyncio.to_thread(blocker_started.wait, 2)
        assert await asyncio.to_thread(reclaim_submitted.wait, 2)

        owner.cancel()
        with pytest.raises(asyncio.CancelledError):
            await owner

        allow_blocker.set()
        await asyncio.sleep(0.05)
        assert reclaim_calls == 0
    finally:
        allow_blocker.set()
        if not owner.done():
            owner.cancel()
            await asyncio.gather(owner, return_exceptions=True)
        provider._acquire_serializer.close()
        provider._acquire_worker_executor.shutdown(wait=False, cancel_futures=True)


@pytest.mark.anyio
async def test_acquire_async_lock_waiters_do_not_starve_holder_worker(tmp_path, monkeypatch):
    """Lock waiters must not occupy the executor needed by the lock holder."""
    provider = _make_provider(tmp_path)
    provider._acquire_serializer.close()
    provider._acquire_serializer = AcquireSerializer(
        max_workers=2,
        thread_name_prefix="aio-holder-deadlock-test",
    )

    projection_started = threading.Event()
    allow_projection = threading.Event()
    waiter_workers_started = threading.Event()
    count_lock = threading.Lock()
    started_workers = 0
    projection_calls = 0

    executor = provider._acquire_serializer.executor
    original_submit = executor.submit

    def tracking_submit(func, /, *args, **kwargs):
        def tracked():
            nonlocal started_workers
            with count_lock:
                started_workers += 1
                if started_workers >= 3:
                    waiter_workers_started.set()
            return func(*args, **kwargs)

        return original_submit(tracked)

    def ensure_projection(_user_id):
        nonlocal projection_calls
        projection_calls += 1
        if projection_calls == 1:
            projection_started.set()
            assert allow_projection.wait(timeout=2)

    monkeypatch.setattr(executor, "submit", tracking_submit)
    monkeypatch.setattr(provider, "_ensure_skills_projection", ensure_projection)
    monkeypatch.setattr(
        provider,
        "_reuse_in_process_sandbox",
        lambda *_args, **_kwargs: "sandbox-cached",
    )

    owner = asyncio.create_task(provider.acquire_async("thread-holder-deadlock", user_id="default"))
    successors: list[asyncio.Task[str]] = []
    try:
        assert await asyncio.to_thread(projection_started.wait, 2)
        successors = [asyncio.create_task(provider.acquire_async("thread-holder-deadlock", user_id="default")) for _ in range(2)]
        # Submission 1 acquired the holder's key. Submissions 2 and 3 are now
        # both running in the bounded serializer pool, blocked on that same key.
        assert await asyncio.to_thread(waiter_workers_started.wait, 2)

        allow_projection.set()
        assert await asyncio.wait_for(owner, timeout=1) == "sandbox-cached"
        assert await asyncio.wait_for(
            asyncio.gather(*successors),
            timeout=1,
        ) == ["sandbox-cached", "sandbox-cached"]
    finally:
        allow_projection.set()
        if not owner.done():
            owner.cancel()
        for task in successors:
            if not task.done():
                task.cancel()
        await asyncio.gather(owner, *successors, return_exceptions=True)
        provider.reset()


@pytest.mark.anyio
async def test_acquire_internal_async_offloads_cached_reuse_health_check(tmp_path, monkeypatch):
    """Async cached reuse must keep backend health checks off the event loop."""
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider, _sandbox, _ = _make_provider_with_active_sandbox(tmp_path, "sandbox-cached-async")
    provider._thread_sandboxes = {("default", "thread-cached-async"): "sandbox-cached-async"}
    provider._backend.is_alive = MagicMock(return_value=True)

    to_thread_calls: list[tuple[object, tuple[object, ...]]] = []

    async def fake_to_thread(func, /, *args, **kwargs):
        to_thread_calls.append((func, args))
        return func(*args, **kwargs)

    monkeypatch.setattr(aio_mod.asyncio, "to_thread", fake_to_thread)

    sandbox_id = await provider._acquire_internal_async("thread-cached-async", user_id="default")

    assert sandbox_id == "sandbox-cached-async"
    assert to_thread_calls == [
        (provider._ensure_skills_projection, ("default",)),
    ]


def test_remote_backend_create_forwards_effective_user_id(monkeypatch):
    """Provisioner mode must receive user_id so PVC subPath matches user isolation."""
    remote_mod = importlib.import_module("deerflow.community.aio_sandbox.remote_backend")
    backend = remote_mod.RemoteSandboxBackend("http://provisioner:8002")
    token = set_current_user(SimpleNamespace(id="user-7"))
    posted: dict = {}

    class _Response:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return {"sandbox_id": "sandbox-42", "status": "Running", "sandbox_url": "http://sandbox.local", "container_id": "pod-id", "thread_data_directory": "thread-42", "thread_storage_root_qualified": True}

    def _post(url, json, timeout, headers=None, allow_redirects=True):  # noqa: A002 - mirrors requests.post kwarg
        posted.update({"url": url, "json": json, "timeout": timeout})
        return _Response()

    monkeypatch.setattr(remote_mod.requests, "post", _post)
    monkeypatch.setattr(backend, "_require_case_safe_provisioner", lambda: None)
    monkeypatch.setattr(remote_mod, "user_should_see_legacy_skills", lambda _user_id: True)

    try:
        backend.create("thread-42", "sandbox-42")
    finally:
        reset_current_user(token)

    assert posted["url"] == "http://provisioner:8002/api/qualified-sandboxes"
    assert posted["json"] == {
        "sandbox_id": "sandbox-42",
        "thread_id": "thread-42",
        "thread_data_directory": "thread-42",
        "user_id": "user-7",
        "include_legacy_skills": True,
        "skills_container_path": "/mnt/skills",
        "provision_lark_cli_runtime": False,
        "provision_lark_cli_broker": False,
    }


def test_remote_backend_create_prefers_explicit_user_id(monkeypatch):
    """Provisioner mode must not fall back to the ambient default for channel runs."""
    remote_mod = importlib.import_module("deerflow.community.aio_sandbox.remote_backend")
    backend = remote_mod.RemoteSandboxBackend("http://provisioner:8002")
    posted: dict = {}

    class _Response:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return {"sandbox_id": "sandbox-42", "status": "Running", "sandbox_url": "http://sandbox.local", "container_id": "pod-id", "thread_data_directory": "thread-42", "thread_storage_root_qualified": True}

    def _post(url, json, timeout, headers=None, allow_redirects=True):  # noqa: A002 - mirrors requests.post kwarg
        posted.update({"url": url, "json": json, "timeout": timeout})
        return _Response()

    monkeypatch.setattr(remote_mod.requests, "post", _post)
    monkeypatch.setattr(backend, "_require_case_safe_provisioner", lambda: None)
    monkeypatch.setattr(remote_mod, "get_effective_user_id", lambda: "default")
    monkeypatch.setattr(remote_mod, "user_should_see_legacy_skills", lambda _user_id: False)

    backend.create("thread-42", "sandbox-42", user_id="ou-user")

    assert posted["json"]["user_id"] == "ou-user"
    assert posted["json"]["include_legacy_skills"] is False


def test_remote_backend_forwards_shell_capacity_to_provisioner(monkeypatch):
    remote_mod = importlib.import_module("deerflow.community.aio_sandbox.remote_backend")
    backend = remote_mod.RemoteSandboxBackend(
        "http://provisioner:8002",
        max_shell_sessions=13,
    )
    posted: dict = {}

    class _Response:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return {"sandbox_id": "sandbox-42", "status": "Running", "sandbox_url": "http://sandbox.local", "max_shell_sessions": 13, "container_id": "pod-id", "thread_data_directory": "thread-42", "thread_storage_root_qualified": True}

    def _post(url, json, timeout, headers=None, allow_redirects=True):  # noqa: A002 - mirrors requests.post kwarg
        posted.update({"url": url, "json": json, "timeout": timeout})
        return _Response()

    monkeypatch.setattr(remote_mod.requests, "post", _post)
    monkeypatch.setattr(backend, "_require_case_safe_provisioner", lambda: None)
    monkeypatch.setattr(remote_mod, "user_should_see_legacy_skills", lambda _user_id: False)

    backend.create("thread-42", "sandbox-42", user_id="user-7")

    assert posted["json"]["max_shell_sessions"] == 13


def test_create_sandbox_requests_runtime_when_lark_installed(tmp_path, monkeypatch):
    """The provider must request lark-cli runtime provisioning when Lark is installed."""
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider = _make_provider(tmp_path)
    provider._config = {"command_timeout": 600.0, "replicas": 3}
    provider._warm_pool = {}
    provider._sandbox_infos = {}
    provider._thread_sandboxes = {}
    provider._last_activity = {}
    provider._lock = aio_mod.threading.Lock()

    captured: dict = {}

    def _create(thread_id, sandbox_id, *, extra_mounts=None, user_id=None, provision_lark_cli_runtime=False, provision_lark_cli_broker=False):
        captured["provision_lark_cli_runtime"] = provision_lark_cli_runtime
        captured["provision_lark_cli_broker"] = provision_lark_cli_broker
        return aio_mod.SandboxInfo(sandbox_id=sandbox_id, sandbox_url="http://sandbox")

    provider._backend = SimpleNamespace(create=_create, destroy=MagicMock(return_value=None), discover=MagicMock(return_value=None))
    monkeypatch.setattr(aio_mod, "wait_for_sandbox_ready", lambda *_a, **_k: True)
    monkeypatch.setattr(provider, "_get_extra_mounts", lambda *_a, **_k: [])
    monkeypatch.setattr(aio_mod.AioSandboxProvider, "_lark_integration_active", staticmethod(lambda user_id=None: True))
    monkeypatch.setattr(aio_mod.AioSandboxProvider, "_lark_broker_active", staticmethod(lambda user_id=None: False))
    monkeypatch.setattr(provider, "_register_created_sandbox", lambda *a, **k: "sandbox-lark")

    provider._create_sandbox("thread-lark", "sandbox-lark", user_id="alice")
    assert captured["provision_lark_cli_runtime"] is True
    assert captured["provision_lark_cli_broker"] is False


def test_create_sandbox_requests_broker_when_active(tmp_path, monkeypatch):
    """Broker mode (Pattern B) is requested when the provisioner reports it."""
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider = _make_provider(tmp_path)
    provider._config = {"command_timeout": 600.0, "replicas": 3}
    provider._warm_pool = {}
    provider._sandbox_infos = {}
    provider._thread_sandboxes = {}
    provider._last_activity = {}
    provider._lock = aio_mod.threading.Lock()

    captured: dict = {}

    def _create(thread_id, sandbox_id, *, extra_mounts=None, user_id=None, provision_lark_cli_runtime=False, provision_lark_cli_broker=False):
        captured["provision_lark_cli_runtime"] = provision_lark_cli_runtime
        captured["provision_lark_cli_broker"] = provision_lark_cli_broker
        return aio_mod.SandboxInfo(sandbox_id=sandbox_id, sandbox_url="http://sandbox")

    provider._backend = SimpleNamespace(create=_create, destroy=MagicMock(return_value=None), discover=MagicMock(return_value=None))
    monkeypatch.setattr(aio_mod, "wait_for_sandbox_ready", lambda *_a, **_k: True)
    monkeypatch.setattr(provider, "_get_extra_mounts", lambda *_a, **_k: [])
    monkeypatch.setattr(aio_mod.AioSandboxProvider, "_lark_integration_active", staticmethod(lambda user_id=None: True))
    monkeypatch.setattr(aio_mod.AioSandboxProvider, "_lark_broker_active", staticmethod(lambda user_id=None: True))
    monkeypatch.setattr(provider, "_register_created_sandbox", lambda *a, **k: "sandbox-broker")

    provider._create_sandbox("thread-broker", "sandbox-broker", user_id="alice")
    assert captured["provision_lark_cli_runtime"] is True
    assert captured["provision_lark_cli_broker"] is True


def test_create_sandbox_skips_runtime_when_lark_absent(tmp_path, monkeypatch):
    """No runtime provisioning request when the Lark skill pack is not installed."""
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider = _make_provider(tmp_path)
    provider._config = {"command_timeout": 600.0, "replicas": 3}
    provider._warm_pool = {}
    provider._sandbox_infos = {}
    provider._thread_sandboxes = {}
    provider._last_activity = {}
    provider._lock = aio_mod.threading.Lock()

    captured: dict = {}

    def _create(thread_id, sandbox_id, *, extra_mounts=None, user_id=None, provision_lark_cli_runtime=False, provision_lark_cli_broker=False):
        captured["provision_lark_cli_runtime"] = provision_lark_cli_runtime
        captured["provision_lark_cli_broker"] = provision_lark_cli_broker
        return aio_mod.SandboxInfo(sandbox_id=sandbox_id, sandbox_url="http://sandbox")

    provider._backend = SimpleNamespace(create=_create, destroy=MagicMock(return_value=None), discover=MagicMock(return_value=None))
    monkeypatch.setattr(aio_mod, "wait_for_sandbox_ready", lambda *_a, **_k: True)
    monkeypatch.setattr(provider, "_get_extra_mounts", lambda *_a, **_k: [])
    monkeypatch.setattr(aio_mod.AioSandboxProvider, "_lark_integration_active", staticmethod(lambda user_id=None: False))
    monkeypatch.setattr(aio_mod.AioSandboxProvider, "_lark_broker_active", staticmethod(lambda user_id=None: False))
    monkeypatch.setattr(provider, "_register_created_sandbox", lambda *a, **k: "sandbox-nolark")

    provider._create_sandbox("thread-nolark", "sandbox-nolark", user_id="alice")
    assert captured["provision_lark_cli_runtime"] is False
    assert captured["provision_lark_cli_broker"] is False


@pytest.mark.asyncio
@pytest.mark.parametrize("async_create", [False, True])
async def test_unknown_broker_probe_stops_creation_before_mounts(tmp_path, monkeypatch, async_create):
    from deerflow.integrations import lark_cli

    provider, _, provider_mod = _make_provider_with_active_sandbox(tmp_path, "sandbox-probe")
    monkeypatch.setattr(provider, "_get_extra_mounts", lambda *_args, **_kwargs: [("credentials", "/mnt/integrations/lark-cli/config", True)])
    monkeypatch.setattr(provider_mod.AioSandboxProvider, "_lark_integration_active", staticmethod(lambda *_args: True))
    monkeypatch.setattr(lark_cli, "sandbox_lark_broker_active", MagicMock(side_effect=RuntimeError("Provisioner capability is unknown")))
    provider._backend.create = MagicMock()

    with pytest.raises(RuntimeError, match="capability is unknown"):
        if async_create:
            await provider._create_sandbox_async("thread", "sandbox", user_id="alice")
        else:
            await asyncio.to_thread(provider._create_sandbox, "thread", "sandbox", user_id="alice")
    provider._backend.create.assert_not_called()
    provider.reset()


# ── Sandbox client teardown (#2872) ──────────────────────────────────────────


def _make_provider_with_active_sandbox(tmp_path, sandbox_id: str):
    """Build a provider with one active sandbox suitable for release/destroy/shutdown tests."""
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider = _make_provider(tmp_path)
    provider._lock = aio_mod.threading.Lock()
    provider._warm_pool = {}
    provider._sandbox_infos = {
        sandbox_id: aio_mod.SandboxInfo(sandbox_id=sandbox_id, sandbox_url="http://sandbox-host"),
    }
    provider._thread_sandboxes = {}
    provider._last_activity = {sandbox_id: time.monotonic()}
    provider._local_teardown = set()
    provider._starting = set()
    provider._acquire_epoch = {}
    provider._acquire_epoch_counter = 0
    provider._acquire_inflight = {}
    provider._shutdown_called = False
    provider._idle_checker_thread = None
    provider._backend = SimpleNamespace(destroy=MagicMock(return_value=None))

    sandbox = MagicMock()
    sandbox.id = sandbox_id
    sandbox.close = MagicMock()
    sandbox.requires_container_recycle = False
    provider._sandboxes = {sandbox_id: sandbox}
    return provider, sandbox, aio_mod


@pytest.mark.parametrize("observation", ["absent", "replaced", "unknown"])
def test_local_docker_recovery_never_destroys_an_unverified_incarnation(tmp_path, monkeypatch, observation):
    sandbox_id = "sandbox-recovery"
    provider, client, aio_mod = _make_provider_with_active_sandbox(tmp_path, sandbox_id)
    key = ("alice", "thread-recovery")
    provider._active_sandbox_identity[sandbox_id] = key
    provider._thread_sandboxes[key] = sandbox_id
    info = provider._sandbox_infos[sandbox_id]
    info.container_id = "old-cid"
    client.runtime_recovery_required = True
    backend = aio_mod.LocalContainerBackend.__new__(aio_mod.LocalContainerBackend)
    backend._runtime, backend._network_mode = "docker", "open"
    provider._backend = backend
    inspect = MagicMock(return_value=None)
    if observation == "replaced":
        inspect.return_value = aio_mod.SandboxInfo(sandbox_id, "http://replacement", container_id="new-cid")
    elif observation == "unknown":
        inspect.side_effect = RuntimeError("Docker did not answer")
    monkeypatch.setattr(backend, "inspect_runtime", inspect)
    destroy = MagicMock(return_value=aio_mod.DestroyOutcome.ABSENT)
    monkeypatch.setattr(backend, "destroy", destroy)
    monkeypatch.setattr(provider, "_sandbox_id_for_thread", lambda *_args: sandbox_id)
    try:
        assert provider.get(sandbox_id) is None
        assert provider.get_scoped(sandbox_id, user_id=key[0], thread_id=key[1]) is None
        assert provider._get_for_cleanup(sandbox_id) is client
        if observation == "absent":
            assert provider._reuse_in_process_sandbox(key[1], user_id=key[0]) is None
            destroy.assert_called_once_with(info)
            client.close.assert_called_once_with(cleanup_sessions=False)
        else:
            with pytest.raises(aio_mod.SandboxRecoveryDeferredError, match="Retry"):
                provider._reuse_in_process_sandbox(key[1], user_id=key[0])
            assert provider._get_for_cleanup(sandbox_id) is client
            destroy.assert_not_called()
            client.close.assert_not_called()
    finally:
        provider.reset()
        provider._ownership.close()


def test_stale_holder_does_not_discard_a_replacements_own_release(tmp_path, monkeypatch):
    provider, _, aio_mod = _make_provider_with_active_sandbox(tmp_path, "shared")
    provider._active_sandbox_identity["shared"] = ("alice", "thread")
    provider._thread_sandboxes[("alice", "thread")] = "shared"
    manager = aio_mod.get_sandbox_lease_manager(provider)
    release = MagicMock()
    monkeypatch.setattr(provider, "_release_for_lease", release)
    try:
        manager.retain("old", "shared", thread_id="thread", user_id="alice")
        replacement = provider._sandboxes["shared"] = MagicMock()
        manager.retain("current", "shared", thread_id="thread", user_id="alice")
        manager.release("current")
        release.assert_not_called()
        manager.release("old")
        release.assert_called_once_with("shared", replacement)
        replacement.release_command_scope.assert_called_once_with("current")
    finally:
        provider.reset()
        provider._ownership.close()


def test_stale_local_docker_lease_cleanup_never_touches_same_id_replacement(tmp_path, monkeypatch):
    sandbox_id = "sandbox-replaced"
    provider, old_client, aio_mod = _make_provider_with_active_sandbox(tmp_path, sandbox_id)
    backend = aio_mod.LocalContainerBackend.__new__(aio_mod.LocalContainerBackend)
    backend._runtime = "docker"
    provider._backend = backend
    key = ("alice", "thread-replaced")
    provider._active_sandbox_identity[sandbox_id] = key
    provider._thread_sandboxes[key] = sandbox_id
    manager = aio_mod.get_sandbox_lease_manager(provider)
    manager.retain("old-execution", sandbox_id, thread_id=key[1], user_id=key[0])
    manager.retain("old-borrower", sandbox_id, thread_id=key[1], user_id=key[0], release_on_last=False)
    assert manager.get_bound_client("old-execution", sandbox_id) is old_client
    manager.release("old-execution")
    replacement = MagicMock()
    with provider._lock:
        provider._sandboxes[sandbox_id] = replacement
        provider._sandbox_infos[sandbox_id] = aio_mod.SandboxInfo(sandbox_id, "http://replacement", container_id="new-cid")
    release = MagicMock()
    monkeypatch.setattr(provider, "_release_for_lease", release)
    try:
        manager.retain("new-borrower", sandbox_id, thread_id=key[1], user_id=key[0], release_on_last=False)
        assert manager.get_bound_client("old-borrower", sandbox_id) is None
        assert manager.get_bound_client("new-borrower", sandbox_id) is replacement
        manager.cancel("old-borrower", reset=True)
        manager.release("old-borrower")
        old_client.cancel_command_scope.assert_not_called()
        replacement.cancel_command_scope.assert_not_called()
        replacement.release_command_scope.assert_not_called()
        manager.release("new-borrower")
        replacement.release_command_scope.assert_called_once_with("new-borrower")
        release.assert_not_called()
        assert provider.get(sandbox_id) is replacement
    finally:
        provider.reset()
        provider._ownership.close()


@pytest.mark.parametrize("bind", ["retain", "acquire"])
def test_missing_local_docker_lease_client_never_creates_an_id_only_binding(tmp_path, monkeypatch, bind):
    sandbox_id = "sandbox-disappeared"
    provider, replacement, aio_mod = _make_provider_with_active_sandbox(tmp_path, sandbox_id)
    provider._sandboxes.clear()
    backend = aio_mod.LocalContainerBackend.__new__(aio_mod.LocalContainerBackend)
    backend._runtime = "docker"
    provider._backend = backend
    manager = aio_mod.get_sandbox_lease_manager(provider)
    monkeypatch.setattr(provider, "acquire", lambda *_args, **_kwargs: sandbox_id)
    try:
        with pytest.raises(aio_mod.SandboxClientUnavailableError):
            if bind == "retain":
                manager.retain("previous-execution", sandbox_id, thread_id="thread", user_id="alice")
            else:
                manager.acquire("previous-execution", "thread", user_id="alice")
        assert manager.binding_for("previous-execution") is None
        provider._sandboxes[sandbox_id] = replacement
        manager.cancel("previous-execution", reset=True)
        manager.release("previous-execution")
        replacement.cancel_command_scope.assert_not_called()
        replacement.release_command_scope.assert_not_called()
        assert provider.get(sandbox_id) is replacement
    finally:
        provider.reset()
        provider._ownership.close()


@pytest.mark.parametrize("parked", [False, True])
@pytest.mark.parametrize("presence", ["absent", "replaced", "unknown"])
def test_remote_reuse_only_discards_a_confirmed_stale_pod(tmp_path, monkeypatch, parked, presence):
    sandbox_id = "sandbox-evicted"
    provider, client, aio_mod = _make_provider_with_active_sandbox(tmp_path, sandbox_id)
    info = provider._sandbox_infos[sandbox_id]
    info.container_id = "old-pod"
    identity = ("alice", "thread-evicted")
    provider._active_sandbox_identity[sandbox_id] = identity
    provider._thread_sandboxes[identity] = sandbox_id
    provider._backend = aio_mod.RemoteSandboxBackend("http://provisioner:8002")
    monkeypatch.setattr(provider._backend, "discover", MagicMock(return_value=None))
    inspection = MagicMock()
    if presence == "unknown":
        inspection.side_effect = RuntimeError("Presence inspection failed")
    elif presence == "replaced":
        inspection.return_value = aio_mod.SandboxInfo(sandbox_id, "", container_id="replacement-pod")
    else:
        inspection.return_value = None
    monkeypatch.setattr(provider._backend, "inspect_runtime", inspection)
    destroy = MagicMock()
    monkeypatch.setattr(provider._backend, "destroy", destroy)
    if parked:
        provider.release(sandbox_id)
        client.close.reset_mock()

    def reuse():
        if parked:
            return provider._reclaim_warm_pool_sandbox(identity[1], sandbox_id, user_id=identity[0])
        return provider._reuse_in_process_sandbox(identity[1], user_id=identity[0])

    try:
        if presence == "unknown":
            with pytest.raises(RuntimeError, match="Presence inspection failed"):
                reuse()
            assert sandbox_id in (provider._warm_pool if parked else provider._sandboxes)
        else:
            assert reuse() is None
            assert sandbox_id not in provider._sandboxes
            assert sandbox_id not in provider._warm_pool
            assert identity not in provider._thread_sandboxes
            if not parked:
                client.close.assert_called_once_with(cleanup_sessions=False)
        inspection.assert_called_once_with(sandbox_id)
        destroy.assert_not_called()
    finally:
        provider.reset()
        provider._ownership.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("owned", [False, True])
@pytest.mark.parametrize("asynchronous", [False, True])
async def test_remote_lease_reacquires_an_evicted_checkpoint_candidate(tmp_path, monkeypatch, owned, asynchronous):
    sandbox_id = "sandbox-evicted"
    provider, old_client, aio_mod = _make_provider_with_active_sandbox(tmp_path, sandbox_id)
    identity = ("alice", "thread-evicted")
    user_id, thread_id = identity
    old = provider._sandbox_infos[sandbox_id]
    old.container_id = "old-pod"
    old.thread_data_directory = thread_id
    old.thread_storage_root_qualified = True
    old.runtime_running = True
    provider._active_sandbox_identity[sandbox_id] = identity
    provider._thread_sandboxes[identity] = sandbox_id
    provider._backend = aio_mod.RemoteSandboxBackend("http://provisioner:8002")
    manager = aio_mod.get_sandbox_lease_manager(provider)
    owner_id = "retained-holder"
    replacement = aio_mod.SandboxInfo(sandbox_id, old.sandbox_url, container_id="new-pod", thread_data_directory=thread_id, thread_storage_root_qualified=True, runtime_running=True)
    next_client = MagicMock()
    observed = old
    monkeypatch.setattr(provider._backend, "discover", lambda _sandbox_id: observed)
    monkeypatch.setattr(provider._backend, "inspect_runtime", lambda _sandbox_id: None)

    def replace(thread_id, *, user_id):
        nonlocal observed
        assert provider.get(sandbox_id) is None
        observed = replacement
        provider._sandboxes[sandbox_id] = next_client
        provider._sandbox_infos[sandbox_id] = replacement
        provider._active_sandbox_identity[sandbox_id] = (user_id, thread_id)
        provider._thread_sandboxes[(user_id, thread_id)] = sandbox_id
        return sandbox_id

    monkeypatch.setattr(provider, "acquire", replace)

    async def replace_async(thread_id, *, user_id):
        return replace(thread_id, user_id=user_id)

    monkeypatch.setattr(provider, "acquire_async", replace_async)
    try:
        if owned:
            await manager.retain_async(owner_id, sandbox_id, thread_id=thread_id, user_id=user_id)
        observed = None
        if asynchronous:
            assert await manager.reuse_or_acquire_async(owner_id, sandbox_id, thread_id=thread_id, user_id=user_id) == sandbox_id
        else:
            assert await asyncio.to_thread(manager.reuse_or_acquire, owner_id, sandbox_id, thread_id=thread_id, user_id=user_id) == sandbox_id
        assert provider.get(sandbox_id) is next_client
        old_client.close.assert_called_once_with(cleanup_sessions=False)
    finally:
        provider.reset()
        provider._ownership.close()


@pytest.fixture()
def failure_recovery_lifecycle(tmp_path, monkeypatch):
    """Keep server-side shell state while release/reclaim replaces SDK clients."""
    from deerflow.community.aio_sandbox import aio_sandbox as sandbox_mod

    provider, _, provider_mod = _make_provider_with_active_sandbox(tmp_path, "sandbox-failure-recovery")
    provider._backend.complete_absent_teardown = MagicMock()
    info = provider._sandbox_infos["sandbox-failure-recovery"]
    info.sandbox_url = "https://sandbox.example.test"
    info.container_id = "container-generation-1"
    info.thread_data_directory = "thread-failure-recovery"
    info.thread_storage_root_qualified = True
    info.runtime_running = True
    shell = MagicMock(spec=["exec_command", "create_session", "cleanup_session"])
    shell.exec_command.return_value = SimpleNamespace(data=SimpleNamespace(output="next-turn", exit_code=0, status="completed"))
    shell.create_session.side_effect = lambda id, **_kwargs: SimpleNamespace(data=SimpleNamespace(session_id=id))
    monkeypatch.setattr(sandbox_mod, "AioSandboxClient", lambda **_kwargs: SimpleNamespace(shell=shell, close=MagicMock()))
    # HartMesh's per-call abort (decision e) lists older abort-marked jobs on a
    # side shell before reusing a session; this shell double does not speak
    # that protocol, and no test here starts a background job.
    monkeypatch.setattr(sandbox_mod.AioSandbox, "_snapshot_existing_abort_processes", lambda _self, _client, _token: frozenset())
    sandbox = sandbox_mod.AioSandbox(id=info.sandbox_id, base_url=info.sandbox_url)
    sandbox.lark_cli_broker = info.lark_cli_broker
    provider._sandboxes[info.sandbox_id] = sandbox
    provider._thread_sandboxes[("alice", "thread-failure-recovery")] = info.sandbox_id
    provider._active_sandbox_identity[info.sandbox_id] = ("alice", "thread-failure-recovery")
    monkeypatch.setattr(provider, "_check_tracked_sandbox_alive", lambda *_args: True)
    monkeypatch.setattr(provider, "_ensure_skills_projection", lambda *_args: None)
    monkeypatch.setattr(provider, "_thread_skill_projection_active", lambda *_args: False)
    monkeypatch.setattr(provider, "_sandbox_id_for_thread", lambda *_args: info.sandbox_id)
    monkeypatch.setattr(provider_mod, "get_paths", lambda: Paths(base_dir=tmp_path / "state"))

    try:
        yield provider, sandbox, shell, info
    finally:
        for active_sandbox in list(provider._sandboxes.values()):
            active_sandbox.close()
        sandbox.close()
        provider.reset()
        provider._ownership.close()


@pytest.mark.parametrize(
    "outcome",
    [
        pytest.param(
            "read_timeout",
            id="transport-timeout",
        ),
        pytest.param(
            "no_change_timeout",
            id="no-change-timeout",
        ),
        pytest.param("hard_timeout", id="confirmed-termination-stays-warm"),
        pytest.param("completed", id="completed-command-stays-warm"),
    ],
)
def test_default_shell_outcome_release_reclaim_preserves_isolation(failure_recovery_lifecycle, outcome):
    """A new client must not revive a fenced implicit session in the same container."""
    provider, sandbox, shell, info = failure_recovery_lifecycle
    ambiguous = outcome in ("read_timeout", "no_change_timeout")
    if outcome == "read_timeout":
        first_response = httpx.ReadTimeout("command response timed out")
    else:
        first_exit_code = {"no_change_timeout": None, "hard_timeout": 124, "completed": 0}[outcome]
        first_response = SimpleNamespace(data=SimpleNamespace(output="first-turn", exit_code=first_exit_code, status=outcome))
    shell.exec_command.side_effect = [first_response, shell.exec_command.return_value]

    first_output = sandbox.execute_command("first-command")
    assert shell.exec_command.call_count == 1, "an ambiguous command must not be replayed"
    if ambiguous:
        assert "outcome is unknown" in first_output.lower()
    elif outcome == "hard_timeout":
        assert "Exit Code: 124" in first_output

    provider.release(info.sandbox_id)
    reclaimed_id = provider._reclaim_warm_pool_sandbox("thread-failure-recovery", info.sandbox_id, user_id="alice")
    if reclaimed_id is not None:
        next_sandbox = provider.get(reclaimed_id)
        assert next_sandbox is not sandbox
        assert next_sandbox.execute_command("next-command") == "next-turn"

    # HartMesh's per-call abort ownership (decision e) runs every command in its
    # own explicit session, so there is no shared implicit shell to revive; the
    # property left to pin is that an ambiguous command is never replayed.
    commands = [call.kwargs["command"].rsplit("; ", 1)[-1] for call in shell.exec_command.call_args_list]
    if ambiguous:
        assert commands.count("first-command") == 1, "release/reclaim must not replay an ambiguous command"
    else:
        assert reclaimed_id == info.sandbox_id
        assert commands == ["first-command", "next-command"]
        provider._backend.destroy.assert_not_called()


def test_failed_dirty_release_cannot_readopt_same_container(failure_recovery_lifecycle):
    """A failed stop must not make the same server generation safe to acquire."""
    provider, sandbox, shell, info = failure_recovery_lifecycle
    shell.exec_command.side_effect = httpx.ReadTimeout("command response timed out")
    assert "outcome is unknown" in sandbox.execute_command("first-command").lower()
    shell.create_session.side_effect = httpx.ReadTimeout("recovery create response timed out")
    assert "session creation outcome is unknown" in sandbox.execute_command("recovery-command")
    assert sandbox.requires_container_recycle is True
    provider._backend.destroy.side_effect = RuntimeError("container stop failed")
    provider._backend.discover = MagicMock(return_value=info)
    provider._backend.create = MagicMock(side_effect=AssertionError("the quarantined generation is still running"))

    provider.release(info.sandbox_id)
    provider._backend.destroy.assert_called_once_with(info)
    # HartMesh keeps a set whose teardown did not confirm parked with its
    # cleanup pending (retried, never reused) instead of dropping it.
    assert provider._cleanup_pending_for(info.sandbox_id) is not None

    try:
        acquired_id = provider.acquire("thread-failure-recovery", user_id="alice")
    except RuntimeError as error:
        # Unrelated acquire failures must not masquerade as a quarantine fix.
        message = str(error).lower()
        assert any(reason in message for reason in ("quarantin", "recycl", "incompatible provisioning policy", "is being destroyed"))
        return

    assert acquired_id != info.sandbox_id, "a failed destroy must not permit discovery to clear the same container's quarantine"


def test_failed_quarantine_write_keeps_dirty_container_tracked(failure_recovery_lifecycle, monkeypatch):
    from pathlib import Path

    provider, sandbox, shell, info = failure_recovery_lifecycle
    shell.exec_command.side_effect = httpx.ReadTimeout("command response timed out")
    sandbox.execute_command("uncertain-command")
    original_open = Path.open
    with monkeypatch.context() as patcher:
        patcher.setattr(Path, "open", MagicMock(side_effect=PermissionError("quarantine unavailable")))
        provider.release(info.sandbox_id)
        provider._backend.destroy.assert_not_called()
        assert provider.get(info.sandbox_id) is sandbox
        with pytest.raises(PermissionError):
            provider.destroy(info.sandbox_id)
        assert provider.get(info.sandbox_id) is sandbox
    assert Path.open is original_open
    provider._backend.destroy.side_effect = RuntimeError("stop failed")
    # The dirty client's fence was written before the stop, so the failed stop
    # (HartMesh: an incomplete cleanup) leaves the generation quarantined.
    with pytest.raises(RuntimeError, match="cleanup incomplete"):
        provider.destroy(info.sandbox_id)
    assert provider._quarantine_store().contains(info)


@pytest.mark.asyncio
@pytest.mark.parametrize("async_acquire", [False, True])
@pytest.mark.parametrize("new_generation", [None, "replacement-generation"])
async def test_unknown_generation_can_be_replaced_after_confirmed_absence(failure_recovery_lifecycle, monkeypatch, async_acquire, new_generation):
    provider, sandbox, shell, info = failure_recovery_lifecycle
    info.container_id = None  # Apple Container discovery / older provisioner.
    shell.exec_command.side_effect = httpx.ReadTimeout("command response timed out")
    sandbox.execute_command("uncertain-command")
    provider.release(info.sandbox_id)
    assert provider._quarantine_store().contains(info)
    fresh = type(info)(info.sandbox_id, info.sandbox_url, container_id=new_generation)
    provider._backend.discover = MagicMock(return_value=None)
    provider._backend.create = MagicMock(return_value=fresh)

    def confirm_absence(_sandbox_id):
        assert provider._ownership.owner(info.sandbox_id) == provider._owner_id
        assert info.sandbox_id in provider._local_teardown
        return True

    provider._backend.is_absent = MagicMock(side_effect=confirm_absence)
    monkeypatch.setattr(provider, "_get_extra_mounts", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(type(provider), "_lark_integration_active", staticmethod(lambda *_args: False))
    monkeypatch.setattr(importlib.import_module(type(provider).__module__), "wait_for_sandbox_ready", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(importlib.import_module(type(provider).__module__), "wait_for_sandbox_ready_async", AsyncMock(return_value=True))

    if async_acquire:
        acquired = await provider.acquire_async("thread-failure-recovery", user_id="alice")
    else:
        acquired = provider.acquire("thread-failure-recovery", user_id="alice")

    assert acquired == info.sandbox_id
    assert provider._sandbox_infos[acquired] is fresh
    assert not provider._quarantine_store().contains(fresh)
    provider._backend.is_absent.assert_called_once_with(info.sandbox_id)


@pytest.mark.parametrize("blocked_by", ["existing-runtime", "probe-error", "peer"])
def test_quarantine_retirement_cannot_bypass_absence_or_ownership(failure_recovery_lifecycle, monkeypatch, blocked_by):
    provider, sandbox, shell, info = failure_recovery_lifecycle
    info.container_id = None
    shell.exec_command.side_effect = httpx.ReadTimeout("command response timed out")
    sandbox.execute_command("uncertain-command")
    provider.release(info.sandbox_id)
    provider._backend.create = MagicMock(side_effect=AssertionError("quarantine must be checked before creation"))
    provider._backend.is_absent = MagicMock(return_value=blocked_by == "peer")
    if blocked_by == "probe-error":
        provider._backend.is_absent.side_effect = RuntimeError("runtime unavailable")
    if blocked_by == "peer":
        monkeypatch.setattr(provider, "_claim_ownership", lambda *_args, **_kwargs: False)
    monkeypatch.setattr(provider, "_get_extra_mounts", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(type(provider), "_lark_integration_active", staticmethod(lambda *_args: False))

    with pytest.raises(RuntimeError):
        provider._create_sandbox("thread-failure-recovery", info.sandbox_id, user_id="alice")

    provider._backend.create.assert_not_called()
    assert provider._quarantine_store().contains(info)
    assert info.sandbox_id not in provider._local_teardown
    if blocked_by == "peer":
        provider._backend.is_absent.assert_not_called()


def _prepare_quarantined_runtime_retry(lifecycle, monkeypatch, current):
    provider, sandbox, shell, old = lifecycle
    shell.exec_command.side_effect = httpx.ReadTimeout("uncertain command")
    sandbox.execute_command("uncertain-command")
    provider._backend.destroy.side_effect = RuntimeError("temporary stop failure")
    provider.release(old.sandbox_id)
    provider._backend.destroy.reset_mock()
    provider._backend.destroy.side_effect = None
    provider._backend.discover = MagicMock(return_value=None)
    provider._backend.inspect_runtime = MagicMock(return_value=current)
    provider._backend.create = MagicMock(return_value=current)
    provider._backend.is_absent = MagicMock(return_value=False)
    monkeypatch.setattr(provider, "_get_extra_mounts", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(type(provider), "_lark_integration_active", staticmethod(lambda *_args: False))
    provider_mod = importlib.import_module(type(provider).__module__)
    monkeypatch.setattr(provider_mod, "wait_for_sandbox_ready", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(provider_mod, "wait_for_sandbox_ready_async", AsyncMock(return_value=True))
    return provider, old


@pytest.mark.asyncio
@pytest.mark.parametrize("async_acquire", [False, True], ids=["sync", "async"])
@pytest.mark.parametrize("initially_absent", [False, True], ids=["after-delete", "already-absent"])
@pytest.mark.parametrize("cleanup_failure", [False, True], ids=["complete", "cleanup-failed"])
async def test_absent_teardown_completion_precedes_quarantine_retirement_under_fences(failure_recovery_lifecycle, monkeypatch, async_acquire, initially_absent, cleanup_failure):
    old = failure_recovery_lifecycle[3]
    current = type(old)(old.sandbox_id, "", container_id=old.container_id)
    provider, old = _prepare_quarantined_runtime_retry(failure_recovery_lifecycle, monkeypatch, current)
    fresh = type(old)(old.sandbox_id, old.sandbox_url, container_id="new-generation")
    provider._backend.create.return_value = fresh
    provider._backend.is_absent.side_effect = [True] if initially_absent else [False, True]
    completed = []

    def complete_absent_teardown(sandbox_id):
        assert sandbox_id == old.sandbox_id
        assert provider._backend.is_absent.call_count == (1 if initially_absent else 2)
        lease = provider._ownership._leases[sandbox_id]
        assert lease.owner_id == provider._owner_id and lease.destroying is True
        assert sandbox_id in provider._local_teardown
        assert provider._quarantine_store().contains(old)
        provider._backend.create.assert_not_called()
        completed.append(sandbox_id)
        if cleanup_failure:
            raise RuntimeError("absent runtime cleanup incomplete")

    provider._backend.complete_absent_teardown.side_effect = complete_absent_teardown

    async def acquire():
        if async_acquire:
            return await provider.acquire_async("thread-failure-recovery", user_id="alice")
        return await asyncio.to_thread(provider.acquire, "thread-failure-recovery", user_id="alice")

    if cleanup_failure:
        with pytest.raises(RuntimeError, match="absent runtime cleanup incomplete"):
            await acquire()
        assert provider._quarantine_store().contains(old)
        provider._backend.create.assert_not_called()
    else:
        assert await acquire() == old.sandbox_id
        assert provider._sandbox_infos[old.sandbox_id] is fresh
        assert not provider._quarantine_store().contains(old)
    assert completed == [old.sandbox_id]
    provider._backend.complete_absent_teardown.assert_called_once_with(old.sandbox_id)
    assert old.sandbox_id not in provider._local_teardown


@pytest.mark.asyncio
@pytest.mark.parametrize("async_acquire", [False, True], ids=["sync", "async"])
@pytest.mark.parametrize("blocked_by", ["unowned", "peer-owned", "local-reservation"])
@pytest.mark.parametrize("rejection", ["broker-mode", "missing-capacity", "insufficient-capacity", "bad-url", "adopted", "unattributed", "wrong-pod", "mount"])
async def test_remote_creation_metadata_rejection_uses_fenced_cleanup(failure_recovery_lifecycle, monkeypatch, async_acquire, blocked_by, rejection):
    import json

    import requests

    from deerflow.community.aio_sandbox import remote_backend as remote_mod

    provider, _, _, old = failure_recovery_lifecycle
    sid = "new-sandbox"
    provider._backend = remote_mod.RemoteSandboxBackend("http://provisioner:8002", max_shell_sessions=None if rejection == "broker-mode" else 13)
    monkeypatch.setattr(provider._backend, "_require_case_safe_provisioner", lambda: None)
    monkeypatch.setattr(provider, "_sandbox_id_for_thread", lambda *_args: sid)
    monkeypatch.setattr(provider, "_get_extra_mounts", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(provider, "_lark_integration_active", lambda *_args: rejection == "broker-mode")
    monkeypatch.setattr(provider, "_lark_broker_active", lambda *_args: rejection == "broker-mode")
    monkeypatch.setattr(remote_mod, "user_should_see_legacy_skills", lambda _uid: False)
    if blocked_by == "peer-owned":
        monkeypatch.setattr(provider, "_claim_ownership", lambda *_args, **_kwargs: False)

    def response(status, payload):
        result = requests.Response()
        result.status_code = status
        result._content = json.dumps(payload).encode()
        return result

    monkeypatch.setattr(requests, "get", lambda *_args, **_kwargs: response(404, {}))
    payload = {"sandbox_id": sid, "created": True, "status": "Running", "sandbox_url": "http://sandbox", "container_id": "created-pod", "lark_cli_broker": False, "thread_data_directory": "new-thread", "thread_storage_root_qualified": True}
    if rejection in {"adopted", "unattributed", "bad-url"}:
        payload["sandbox_url"] = "https:///"
    if rejection == "adopted":
        payload["created"] = False
    if rejection == "unattributed":
        del payload["created"]
    if rejection == "wrong-pod":
        payload["sandbox_id"] = "another"
    if rejection == "mount":
        payload["thread_data_directory"] = "another"
    if rejection == "insufficient-capacity":
        payload["max_shell_sessions"] = 10

    def post(*_args, **_kwargs):
        if blocked_by == "local-reservation":
            provider._local_teardown.add(sid)
        return response(200, payload)

    monkeypatch.setattr(requests, "post", post)
    deleted_under_fence = []

    def delete(*_args, **_kwargs):
        deleted_under_fence.append((provider._ownership.owner(sid), sid in provider._local_teardown))
        return response(200, {})

    monkeypatch.setattr(requests, "delete", delete)

    message = {
        "mount": "could not attest",
        "wrong-pod": "identity",
        "bad-url": "sandbox_url",
        "adopted": "sandbox_url",
        "unattributed": "sandbox_url",
        "broker-mode": "broker mode",
        "missing-capacity": "version skew",
        "insufficient-capacity": "insufficient shell-session capacity",
    }[rejection]
    with pytest.raises(RuntimeError, match=message):
        if async_acquire:
            await provider.acquire_async("new-thread", user_id="alice")
        else:
            await asyncio.to_thread(provider.acquire, "new-thread", user_id="alice")

    assert deleted_under_fence == ([(provider._owner_id, True)] if blocked_by == "unowned" and rejection not in {"adopted", "unattributed", "wrong-pod"} else [])
    assert sid not in provider._sandboxes
    assert old.sandbox_id in provider._sandboxes
    provider._local_teardown.discard(sid)


@pytest.mark.asyncio
@pytest.mark.parametrize("async_acquire", [False, True], ids=["sync", "async"])
@pytest.mark.parametrize("outcome", ["redirect", "server-error", "timeout", "invalid-json", "non-object"])
async def test_an_unconfirmed_remote_creation_never_reaches_cleanup(failure_recovery_lifecycle, monkeypatch, async_acquire, outcome):
    """No answer names a Pod that this create started, so nothing is deleted."""
    import requests

    from deerflow.community.aio_sandbox import remote_backend as remote_mod

    provider = failure_recovery_lifecycle[0]
    sid = "new-sandbox"
    provider._backend = remote_mod.RemoteSandboxBackend("http://provisioner:8002")
    monkeypatch.setattr(provider._backend, "_require_case_safe_provisioner", lambda: None)
    monkeypatch.setattr(provider, "_sandbox_id_for_thread", lambda *_args: sid)
    monkeypatch.setattr(provider, "_get_extra_mounts", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(provider, "_lark_integration_active", lambda *_args: False)
    monkeypatch.setattr(provider, "_lark_broker_active", lambda *_args: False)
    monkeypatch.setattr(remote_mod, "user_should_see_legacy_skills", lambda _uid: False)

    def response(status, body):
        result = requests.Response()
        result.status_code = status
        result._content = body
        return result

    def post(*_args, **_kwargs):
        if outcome == "timeout":
            raise requests.ReadTimeout("no answer in time")
        return {
            "redirect": response(302, b""),
            "server-error": response(500, b"raw-provisioner-body"),
            "invalid-json": response(200, b"<html>raw-provisioner-body"),
            "non-object": response(200, b'["raw-provisioner-body"]'),
        }[outcome]

    monkeypatch.setattr(requests, "get", lambda *_args, **_kwargs: response(404, b"{}"))
    monkeypatch.setattr(requests, "post", post)
    monkeypatch.setattr(requests, "delete", lambda *_args, **_kwargs: pytest.fail("an unconfirmed create must not delete by name"))

    with pytest.raises(RuntimeError) as error:
        if async_acquire:
            await provider.acquire_async("new-thread", user_id="alice")
        else:
            await asyncio.to_thread(provider.acquire, "new-thread", user_id="alice")

    assert "raw-provisioner-body" not in str(error.value)
    assert sid not in provider._sandboxes
    assert sid not in provider._local_teardown


@pytest.mark.asyncio
async def test_cancelled_remote_creation_drains_metadata_rejection_cleanup(failure_recovery_lifecycle, monkeypatch):
    import json

    import requests

    from deerflow.community.aio_sandbox import remote_backend as remote_mod

    provider = failure_recovery_lifecycle[0]
    sid = "new-sandbox"
    provider._backend = remote_mod.RemoteSandboxBackend("http://provisioner:8002")
    monkeypatch.setattr(provider._backend, "_require_case_safe_provisioner", lambda: None)
    monkeypatch.setattr(provider, "_sandbox_id_for_thread", lambda *_args: sid)
    monkeypatch.setattr(provider, "_get_extra_mounts", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(provider, "_lark_integration_active", lambda *_args: True)
    monkeypatch.setattr(provider, "_lark_broker_active", lambda *_args: True)
    monkeypatch.setattr(remote_mod, "user_should_see_legacy_skills", lambda _uid: False)
    post_started = threading.Event()
    finish_post = threading.Event()
    cleanup_started = threading.Event()
    finish_cleanup = threading.Event()
    cleanup_finished = threading.Event()

    def response(status, payload):
        result = requests.Response()
        result.status_code = status
        result._content = json.dumps(payload).encode()
        return result

    def post(*_args, **_kwargs):
        post_started.set()
        assert finish_post.wait(5)
        return response(
            200,
            {"sandbox_id": sid, "created": True, "status": "Running", "sandbox_url": "http://sandbox", "container_id": "created-pod", "lark_cli_broker": False, "thread_data_directory": "new-thread", "thread_storage_root_qualified": True},
        )

    def delete(*_args, **_kwargs):
        assert provider._ownership.owner(sid) == provider._owner_id
        assert sid in provider._local_teardown
        cleanup_started.set()
        assert finish_cleanup.wait(5)
        cleanup_finished.set()
        return response(200, {})

    monkeypatch.setattr(requests, "get", lambda *_args, **_kwargs: response(404, {}))
    monkeypatch.setattr(requests, "post", post)
    monkeypatch.setattr(requests, "delete", delete)
    task = asyncio.create_task(provider.acquire_async("new-thread", user_id="alice"))
    try:
        assert await asyncio.to_thread(post_started.wait, 5)
        task.cancel()
        finish_post.set()
        assert await asyncio.to_thread(cleanup_started.wait, 5)
        assert not task.done()
        finish_cleanup.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert cleanup_finished.is_set()
        assert sid not in provider._local_teardown
        assert sid not in provider._sandboxes
    finally:
        finish_post.set()
        finish_cleanup.set()
        if not task.done():
            task.cancel()
        with contextlib.suppress(asyncio.CancelledError, RuntimeError):
            await task


@pytest.mark.asyncio
@pytest.mark.parametrize("async_acquire", [False, True], ids=["sync", "async"])
@pytest.mark.parametrize("error_type", [PermissionError, RuntimeError], ids=["storage-error", "policy-error"])
async def test_discovery_policy_failure_after_publish_closes_client_without_destroy(failure_recovery_lifecycle, monkeypatch, async_acquire, error_type):
    provider, _, _, old = failure_recovery_lifecycle
    discovered = type(old)("discovered-sandbox", "http://sandbox", container_id="discovered-generation")
    provider._backend.discover = MagicMock(return_value=discovered)
    provider._backend.create = MagicMock(side_effect=AssertionError("discovered Pod must not be recreated"))
    monkeypatch.setattr(provider, "_sandbox_id_for_thread", lambda *_args: discovered.sandbox_id)
    monkeypatch.setattr(provider, "_lark_integration_active", lambda *_args: False)
    provider_mod = importlib.import_module(type(provider).__module__)
    client = MagicMock()
    monkeypatch.setattr(provider_mod, "AioSandbox", MagicMock(return_value=client))
    published = False
    original_publish = provider._publish_ownership

    def publish(sandbox_id):
        nonlocal published
        original_publish(sandbox_id)
        published = True

    store = provider._quarantine_store()
    original_contains = store.contains

    def contains(info):
        if published:
            raise error_type("policy check failed after ownership publish")
        return original_contains(info)

    monkeypatch.setattr(provider, "_publish_ownership", publish)
    monkeypatch.setattr(store, "contains", contains)

    with pytest.raises(error_type, match="policy check failed after ownership publish"):
        if async_acquire:
            await provider.acquire_async("new-thread", user_id="alice")
        else:
            await asyncio.to_thread(provider.acquire, "new-thread", user_id="alice")

    client.close.assert_called_once_with()
    provider._backend.destroy.assert_not_called()
    assert discovered.sandbox_id not in provider._sandboxes
    assert old.sandbox_id in provider._sandboxes


@pytest.mark.asyncio
@pytest.mark.parametrize("async_create", [False, True])
@pytest.mark.parametrize("failure", ["probe", "storage", "policy"])
@pytest.mark.parametrize("peer_owned", [False, True])
async def test_post_creation_policy_failure_uses_fenced_rollback(failure_recovery_lifecycle, monkeypatch, async_create, failure, peer_owned):
    provider, _, _, old = failure_recovery_lifecycle
    fresh = type(old)("new-sandbox", "http://fresh", container_id="fresh-generation")
    provider._backend.create = MagicMock(return_value=fresh)
    monkeypatch.setattr(provider, "_get_extra_mounts", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(type(provider), "_lark_integration_active", staticmethod(lambda *_args: False))
    monkeypatch.setattr(importlib.import_module(type(provider).__module__), "wait_for_sandbox_ready", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(importlib.import_module(type(provider).__module__), "wait_for_sandbox_ready_async", AsyncMock(return_value=True))

    def check_policy(info, _user):
        if failure == "policy":
            info.requires_replacement = True
        elif failure == "storage":
            raise PermissionError("quarantine unavailable")
        else:
            raise RuntimeError("capability unknown")

    monkeypatch.setattr(provider, "_check_sandbox_reuse_policy", check_policy)
    if peer_owned:
        monkeypatch.setattr(provider, "_claim_ownership", lambda *_args, **_kwargs: False)

    with pytest.raises((RuntimeError, PermissionError)):
        if async_create:
            await provider._create_sandbox_async("new-thread", fresh.sandbox_id, user_id="alice")
        else:
            provider._create_sandbox("new-thread", fresh.sandbox_id, user_id="alice")

    assert fresh.sandbox_id not in provider._sandbox_infos
    assert fresh.sandbox_id not in provider._local_teardown
    if peer_owned:
        provider._backend.destroy.assert_not_called()
    else:
        provider._backend.destroy.assert_called_once_with(fresh)


@pytest.mark.parametrize("source", ["active", "warm", "discovered"])
@pytest.mark.parametrize("actual_broker", [False, True])
def test_mode_mismatch_refreshes_capabilities_before_replacing_pod(failure_recovery_lifecycle, monkeypatch, source, actual_broker):
    from deerflow.community.aio_sandbox.remote_backend import RemoteSandboxBackend
    from deerflow.config import app_config
    from deerflow.integrations import lark_cli

    provider, sandbox, _, info = failure_recovery_lifecycle
    info.lark_cli_broker = sandbox.lark_cli_broker = actual_broker
    provider._backend = RemoteSandboxBackend("http://provisioner:8002")
    provider._backend.destroy = MagicMock()
    provider._backend.create = MagicMock()
    provider._backend.discover = MagicMock(return_value=info)
    monkeypatch.setattr(type(provider), "_lark_integration_active", staticmethod(lambda *_args: True))
    monkeypatch.setattr(provider, "_check_tracked_sandbox_alive", lambda *_args: True)
    config = SimpleNamespace(sandbox=SimpleNamespace(use="deerflow.community.aio_sandbox:AioSandboxProvider", provisioner_url="http://provisioner:8002"))
    monkeypatch.setattr(app_config, "get_app_config", lambda: config)
    monkeypatch.setattr(lark_cli.sandbox_lark_broker_active, "_cache", {}, raising=False)
    probe = MagicMock(side_effect=[{"lark_cli_broker_image": not actual_broker}, {"lark_cli_broker_image": actual_broker}])
    monkeypatch.setattr(lark_cli, "_probe_provisioner_capabilities", probe)
    assert lark_cli.sandbox_lark_broker_active(config) is not actual_broker
    if source != "active":
        provider.release(info.sandbox_id)
        if source == "discovered":
            provider._warm_pool.clear()

    assert provider.acquire("thread-failure-recovery", user_id="alice") == info.sandbox_id

    assert provider.get(info.sandbox_id).lark_cli_broker is actual_broker
    assert info.requires_replacement is False
    assert probe.call_count == 2
    provider._backend.destroy.assert_not_called()
    provider._backend.create.assert_not_called()


@pytest.mark.parametrize("source", ["active", "warm", "discovered"])
def test_probe_recovery_cannot_readmit_non_broker_generation(failure_recovery_lifecycle, monkeypatch, source):
    """Capability recovery must validate every reuse path before executing."""
    import json

    from deerflow.community.aio_sandbox import aio_sandbox_provider as provider_mod
    from deerflow.community.aio_sandbox import remote_backend as remote_mod
    from deerflow.config import app_config
    from deerflow.integrations import lark_cli

    provider, _, shell, info = failure_recovery_lifecycle
    provider._backend = remote_mod.RemoteSandboxBackend("http://provisioner:8002")
    monkeypatch.setattr(provider_mod.AioSandboxProvider, "_lark_integration_active", staticmethod(lambda *_args: True))
    monkeypatch.setattr(provider, "_get_extra_mounts", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(provider_mod, "wait_for_sandbox_ready", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(remote_mod, "user_should_see_legacy_skills", lambda *_args: False)
    config = SimpleNamespace(sandbox=SimpleNamespace(use="deerflow.community.aio_sandbox:AioSandboxProvider", provisioner_url="http://provisioner:8002"))
    monkeypatch.setattr(app_config, "get_app_config", lambda: config)
    capability = MagicMock()
    capability.__enter__.return_value = capability
    capability.read.return_value = json.dumps({"lark_cli_init_image": True, "lark_cli_broker_image": True}).encode()
    probe = MagicMock(side_effect=[TimeoutError("capability timeout"), capability])
    monkeypatch.setattr(lark_cli.urllib.request, "urlopen", probe)
    monkeypatch.setattr(lark_cli.sandbox_lark_broker_active, "_cache", {}, raising=False)
    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(lark_cli, "time", SimpleNamespace(monotonic=lambda: clock.now))
    old_exists = [True]

    def response(payload, status=200):
        return SimpleNamespace(status_code=status, ok=status == 200, json=lambda: payload, raise_for_status=lambda: None)

    def get(url, **_kwargs):
        if url.endswith("/api/capabilities"):
            return response({"case_safe_thread_directories": True, "thread_storage_root_qualified": True})
        if url.endswith("/presence"):
            return response({"sandbox_id": info.sandbox_id, "exists": old_exists[0]})
        return response({**info.to_dict(), "status": "Running", "thread_data_directory": info.thread_data_directory, "thread_storage_root_qualified": True}, 200 if old_exists[0] else 404)

    def delete(*_args, **_kwargs):
        assert provider._ownership.owner(info.sandbox_id) == provider._owner_id
        old_exists[0] = False
        return response({})

    def post(*_args, **kwargs):
        assert kwargs["json"]["provision_lark_cli_broker"] is True
        return response(
            {
                "sandbox_id": info.sandbox_id,
                "status": "Running",
                "sandbox_url": info.sandbox_url,
                "lark_cli_broker": True,
                "container_id": "broker-generation",
                "thread_data_directory": info.thread_data_directory,
                "thread_storage_root_qualified": True,
            }
        )

    monkeypatch.setattr(remote_mod.requests, "get", get)
    monkeypatch.setattr(remote_mod.requests, "delete", delete)
    monkeypatch.setattr(remote_mod.requests, "post", post)
    if source != "active":
        provider.release(info.sandbox_id)
        if source == "discovered":
            provider._warm_pool.clear()
    # Probe outage: the attested non-broker generation keeps serving. Its own
    # attestation outranks the unreachable deployment-level probe; execution
    # never ran, so nothing here weakens the credential-placement guarantee.
    assert provider.acquire("thread-failure-recovery", user_id="alice") == info.sandbox_id
    assert provider.get(info.sandbox_id).lark_cli_broker is False
    shell.exec_command.assert_not_called()
    clock.now += lark_cli.LARK_BROKER_MODE_PROBE_RETRY_SECONDS + 1
    # Probe recovered and now requires broker: every reuse path must replace the
    # stale generation instead of readmitting it.
    assert provider.acquire("thread-failure-recovery", user_id="alice") == info.sandbox_id
    assert provider.get(info.sandbox_id).lark_cli_broker is True
    assert provider._sandbox_infos[info.sandbox_id].container_id == "broker-generation"
    shell.exec_command.assert_not_called()
    assert probe.call_count == 2


def test_acquire_recycles_quarantined_cached_sandbox_inline(tmp_path, monkeypatch):
    """A failed release recycle must not wedge the thread: the next acquire destroys the fenced residue."""
    provider, sandbox, aio_mod = _make_provider_with_active_sandbox(tmp_path, "sandbox-q-residue")
    info = provider._sandbox_infos["sandbox-q-residue"]
    info.container_id = "generation-dirty"
    sandbox.requires_container_recycle = True
    provider._thread_sandboxes[("alice", "thread-q")] = "sandbox-q-residue"
    provider._quarantine_store().mark(info)
    provider._backend.discover = MagicMock(return_value=None)
    monkeypatch.setattr(provider, "_sandbox_id_for_thread", lambda *_args: "sandbox-q-residue")
    monkeypatch.setattr(provider, "_ensure_skills_projection", lambda *_args: None)
    monkeypatch.setattr(aio_mod, "get_paths", lambda: Paths(base_dir=tmp_path / "state"))
    monkeypatch.setattr(provider, "_create_sandbox", lambda *_args, **_kwargs: "sandbox-q-residue")

    assert provider.acquire("thread-q", user_id="alice") == "sandbox-q-residue"

    provider._backend.destroy.assert_called_once_with(info)
    assert "sandbox-q-residue" not in provider._sandboxes


def test_pending_create_allows_upload_acquire_without_recycling_live_run(failure_recovery_lifecycle, monkeypatch):
    from deerflow.sandbox.lease import discard_sandbox_lease_manager, get_sandbox_lease_manager

    provider, sandbox, shell, info = failure_recovery_lifecycle
    manager = get_sandbox_lease_manager(provider)
    manager.retain("running-agent", info.sandbox_id, thread_id="thread-failure-recovery", user_id="alice")
    entered, complete = threading.Event(), threading.Event()
    results: list[str] = []

    def create_session(id, **_kwargs):
        entered.set()
        assert complete.wait(timeout=5)
        return SimpleNamespace(data=SimpleNamespace(session_id=id))

    shell.create_session.side_effect = create_session
    runner = threading.Thread(target=lambda: results.append(sandbox.execute_command_in_scope("first", scope_id="running-agent")))
    try:
        runner.start()
        assert entered.wait(timeout=5)
        assert manager.acquire("upload", "thread-failure-recovery", user_id="alice") == info.sandbox_id
        assert provider.get(info.sandbox_id) is sandbox
        provider._backend.destroy.assert_not_called()
        assert not provider._quarantine_store().contains(info)
        complete.set()
        runner.join(timeout=5)
        assert not runner.is_alive()
        assert results == ["next-turn"]
        assert sandbox.execute_command_in_scope("second", scope_id="running-agent") == "next-turn"
        manager.release("upload")
        assert provider.get(info.sandbox_id) is sandbox
        manager.release("running-agent")
        provider._backend.destroy.assert_not_called()
    finally:
        complete.set()
        if runner.ident is not None:
            runner.join(timeout=5)
        discard_sandbox_lease_manager(provider)


def test_uncertain_runtime_preserves_live_holders_until_final_release(failure_recovery_lifecycle):
    from deerflow.sandbox.lease import discard_sandbox_lease_manager, get_sandbox_lease_manager

    provider, sandbox, _, info = failure_recovery_lifecycle
    manager = get_sandbox_lease_manager(provider)
    manager.retain("parent", info.sandbox_id, thread_id="thread-failure-recovery", user_id="alice")
    assert manager.reuse_or_acquire("fork", info.sandbox_id, thread_id="fork-thread", user_id="alice", release_on_last=False, allow_unscoped_borrow=True) == info.sandbox_id
    sandbox._default_shell_corrupted = True
    try:
        provider.release(info.sandbox_id)
        provider.destroy(info.sandbox_id)
        assert provider.get(info.sandbox_id) is sandbox
        provider._backend.destroy.assert_not_called()
        with pytest.raises(RuntimeError, match="deferred|recycle did not complete"):
            manager.acquire("upload", "thread-failure-recovery", user_id="alice")
        assert manager.binding_for("upload") is None
        provider._backend.destroy.assert_not_called()
        manager.release("parent")
        assert provider.get(info.sandbox_id) is sandbox
        provider._backend.destroy.assert_not_called()
        manager.release("fork")
        provider._backend.destroy.assert_called_once_with(info)
        assert provider.get(info.sandbox_id) is None
        assert provider._quarantine_store().contains(info)
    finally:
        discard_sandbox_lease_manager(provider)


@pytest.mark.parametrize("plane", ["shell", "bash"])
def test_idle_release_quarantines_abandoned_pending_create(failure_recovery_lifecycle, plane):
    provider, sandbox, _, info = failure_recovery_lifecycle
    sandbox._begin_session_creation(plane, "abandoned-session")
    assert sandbox.has_pending_session_creates is True
    assert sandbox.requires_container_recycle is False

    provider.release(info.sandbox_id)

    provider._backend.destroy.assert_called_once_with(info)
    assert provider.get(info.sandbox_id) is None
    assert info.sandbox_id not in provider._warm_pool
    assert provider._quarantine_store().contains(info)


@pytest.mark.asyncio
@pytest.mark.parametrize("async_acquire", [False, True], ids=["sync", "async"])
async def test_lease_acquire_can_replace_its_own_fenced_generation(failure_recovery_lifecycle, async_acquire):
    from deerflow.sandbox.lease import get_sandbox_lease_manager

    provider, sandbox, _, info = failure_recovery_lifecycle
    sandbox._default_shell_corrupted = True
    fresh = type(info)(info.sandbox_id, info.sandbox_url, container_id="container-generation-2", lark_cli_broker=False)
    provider._backend.discover = MagicMock(return_value=fresh)
    manager = get_sandbox_lease_manager(provider)

    if async_acquire:
        acquired = await manager.acquire_async("next-run", "thread-failure-recovery", user_id="alice")
    else:
        acquired = await asyncio.to_thread(manager.acquire, "next-run", "thread-failure-recovery", user_id="alice")

    assert acquired == info.sandbox_id
    assert manager.binding_for("next-run") == info.sandbox_id
    assert provider.get(acquired) is not sandbox
    assert provider._sandbox_infos[acquired].container_id == fresh.container_id
    provider._backend.destroy.assert_called_once_with(info)
    await manager.release_async("next-run")


@pytest.mark.parametrize("blocked_by", ["local", "ownership"])
def test_inline_recycle_reports_a_refused_teardown_as_deferred(failure_recovery_lifecycle, blocked_by, monkeypatch):
    provider, sandbox, _, info = failure_recovery_lifecycle
    sandbox._default_shell_corrupted = True
    if blocked_by == "local":
        provider._local_teardown.add(info.sandbox_id)
    else:
        monkeypatch.setattr(provider, "_claim_ownership", lambda *_args, **_kwargs: False)
    assert provider._recycle_fenced_tracked_sandbox(info.sandbox_id) is False
    # Still tracked either way; HartMesh's get() also hides an id a local
    # teardown holds (it refused that before the merge too).
    assert provider._sandboxes[info.sandbox_id] is sandbox
    assert provider.get(info.sandbox_id) is (None if blocked_by == "local" else sandbox)
    provider._backend.destroy.assert_not_called()


def test_acquire_recycle_failure_defers_with_quarantine_reason(tmp_path, monkeypatch):
    """When the inline recycle cannot destroy the residue, acquire defers with an accurate reason."""
    provider, sandbox, aio_mod = _make_provider_with_active_sandbox(tmp_path, "sandbox-q-stuck")
    info = provider._sandbox_infos["sandbox-q-stuck"]
    info.container_id = "generation-stuck"
    sandbox.requires_container_recycle = True
    provider._thread_sandboxes[("alice", "thread-stuck")] = "sandbox-q-stuck"
    provider._quarantine_store().mark(info)
    provider._backend.destroy = MagicMock(side_effect=RuntimeError("docker daemon down"))
    monkeypatch.setattr(provider, "_sandbox_id_for_thread", lambda *_args: "sandbox-q-stuck")
    monkeypatch.setattr(provider, "_ensure_skills_projection", lambda *_args: None)

    with pytest.raises(aio_mod.SandboxPolicyReplacementDeferredError, match="quarantined"):
        provider.acquire("thread-stuck", user_id="alice")

    provider._backend.destroy.assert_called_once_with(info)
    assert provider._quarantine_store().contains(info)


@pytest.mark.parametrize("attested", [False, True])
def test_reuse_policy_defers_to_attested_mode_when_probe_unavailable(tmp_path, monkeypatch, attested):
    """A Pod-attested mode outranks an unavailable deployment-level capabilities probe."""
    from deerflow.community.aio_sandbox.remote_backend import RemoteSandboxBackend
    from deerflow.integrations import lark_cli

    provider, _, aio_mod = _make_provider_with_active_sandbox(tmp_path, "sandbox-attested")
    provider._backend = RemoteSandboxBackend("http://provisioner:8002")
    monkeypatch.setattr(aio_mod.AioSandboxProvider, "_lark_integration_active", staticmethod(lambda *_args: True))

    def _probe_unknown(*_args, **_kwargs):
        raise lark_cli.LarkBrokerCapabilityUnknownError("capability is unknown")

    monkeypatch.setattr(aio_mod.AioSandboxProvider, "_lark_broker_active", staticmethod(_probe_unknown))
    info = provider._sandbox_infos["sandbox-attested"]
    info.lark_cli_broker = attested

    provider._check_sandbox_reuse_policy(info, "alice")

    assert info.requires_replacement is False


@pytest.mark.parametrize("source", ["active", "warm", "discovered"])
@pytest.mark.parametrize("required_broker", [False, True])
def test_unattested_broker_mode_refuses_acquire_without_deleting_pod(failure_recovery_lifecycle, monkeypatch, source, required_broker):
    """Version skew must refuse admission while preserving the existing Pod."""
    from deerflow.community.aio_sandbox import remote_backend as remote_mod

    provider, sandbox, _, info = failure_recovery_lifecycle
    info.lark_cli_broker = sandbox.lark_cli_broker = None
    if source != "active":
        provider.release(info.sandbox_id)
        if source == "discovered":
            provider._warm_pool.clear()
            provider._warm_pool_identity.clear()
    backend = remote_mod.RemoteSandboxBackend("http://provisioner:8002")
    backend.discover = MagicMock(return_value=info)
    backend.destroy = MagicMock()
    backend.create = MagicMock(side_effect=AssertionError("must preserve the existing Pod"))
    provider._backend = backend
    monkeypatch.setattr(provider, "_lark_integration_active", lambda *_args: True)
    probe = MagicMock(return_value=required_broker)
    monkeypatch.setattr(provider, "_lark_broker_active", probe)

    with pytest.raises(RuntimeError, match="broker mode is unverified"):
        provider.acquire("thread-failure-recovery", user_id="alice")

    assert info.requires_replacement is False
    backend.destroy.assert_not_called()
    backend.create.assert_not_called()
    probe.assert_not_called()


def test_reuse_policy_stays_fail_closed_for_unattested_mode_when_probe_unavailable(tmp_path, monkeypatch):
    """Without a Pod attestation there is no stronger evidence: probe failure keeps refusing reuse."""
    from deerflow.community.aio_sandbox.remote_backend import RemoteSandboxBackend
    from deerflow.integrations import lark_cli

    provider, _, aio_mod = _make_provider_with_active_sandbox(tmp_path, "sandbox-unattested")
    provider._backend = RemoteSandboxBackend("http://provisioner:8002")
    monkeypatch.setattr(aio_mod.AioSandboxProvider, "_lark_integration_active", staticmethod(lambda *_args: True))

    def _probe_unknown(*_args, **_kwargs):
        raise lark_cli.LarkBrokerCapabilityUnknownError("capability is unknown")

    monkeypatch.setattr(aio_mod.AioSandboxProvider, "_lark_broker_active", staticmethod(_probe_unknown))
    info = provider._sandbox_infos["sandbox-unattested"]
    info.lark_cli_broker = None

    with pytest.raises(aio_mod.SandboxBrokerModeUnverifiedError, match="broker mode is unverified"):
        provider._check_sandbox_reuse_policy(info, "alice")


def test_reused_active_sandbox_requires_matching_releases(tmp_path):
    """The execution lease manager keeps AIO clients active until the final holder exits."""
    from deerflow.sandbox.lease import SandboxLeaseManager

    provider, sandbox, _ = _make_provider_with_active_sandbox(tmp_path, "sandbox-lease")
    provider._active_sandbox_identity["sandbox-lease"] = ("owner-upload", "thread-lease")
    provider._thread_sandboxes[("owner-upload", "thread-lease")] = "sandbox-lease"
    manager = SandboxLeaseManager(provider)
    try:
        for owner in ("active-run", "temporary-upload"):
            manager.retain(owner, "sandbox-lease", thread_id="thread-lease", user_id="owner-upload")

        manager.release("temporary-upload")
        assert "sandbox-lease" in provider._sandboxes
        assert "sandbox-lease" not in provider._warm_pool
        sandbox.close.assert_not_called()

        manager.release("active-run")
        assert "sandbox-lease" not in provider._sandboxes
        assert "sandbox-lease" in provider._warm_pool
        sandbox.close.assert_called_once_with()
    finally:
        manager.close()


def test_release_closes_cached_sandbox_client(tmp_path):
    """release() must close the host-side client owned by the cached AioSandbox (#2872)."""
    provider, sandbox, _ = _make_provider_with_active_sandbox(tmp_path, "sandbox-rel")

    provider.release("sandbox-rel")

    sandbox.close.assert_called_once_with()
    # And the sandbox is parked in the warm pool (container still running).
    assert "sandbox-rel" in provider._warm_pool
    assert "sandbox-rel" not in provider._sandboxes


def test_warm_pool_transfers_shell_state_before_reclaim_can_observe_it(tmp_path, monkeypatch):
    provider, sandbox, aio_mod = _make_provider_with_active_sandbox(tmp_path, "shell-warm")
    info = provider._sandbox_infos["shell-warm"]
    provider._thread_sandboxes[("alice", "thread")] = "shell-warm"
    state = ("default-shell-generation", "df-session-token")

    def detach():
        assert "shell-warm" not in provider._warm_pool
        return state

    sandbox.detach_default_shell.side_effect = detach
    provider.release("shell-warm")
    assert info.default_shell_state == state
    assert "default_shell_state" not in info.to_dict()
    sandbox.close.assert_called_once_with()
    monkeypatch.setattr(provider, "_check_tracked_sandbox_alive", lambda *_a: True)
    monkeypatch.setattr(provider, "_publish_ownership", lambda *_a: None)
    reclaimed = MagicMock()
    with patch.object(aio_mod, "AioSandbox", return_value=reclaimed):
        assert provider._reclaim_warm_pool_sandbox("thread", "shell-warm", user_id="alice") == "shell-warm"
    reclaimed.restore_default_shell.assert_called_once_with(state)
    assert info.default_shell_state is None


def test_destroy_closes_cached_sandbox_client(tmp_path):
    """destroy() must close the host-side client before backend container teardown (#2872)."""
    provider, sandbox, _ = _make_provider_with_active_sandbox(tmp_path, "sandbox-destroy")
    backend_destroy = provider._backend.destroy

    provider.destroy("sandbox-destroy")

    sandbox.close.assert_called_once_with()
    backend_destroy.assert_called_once()
    assert "sandbox-destroy" not in provider._sandboxes
    assert "sandbox-destroy" not in provider._sandbox_infos


def test_destroy_reports_false_when_teardown_is_deferred(tmp_path):
    """An explicit destroy under an active execution lease must surface the
    deferral instead of letting the caller assume the container is gone."""
    import threading

    from deerflow.sandbox.lease import get_sandbox_lease_manager

    provider, sandbox, _ = _make_provider_with_active_sandbox(tmp_path, "sandbox-destroy-defer")
    manager = get_sandbox_lease_manager(provider)
    # reserve_idle_teardown is re-entrant per worker, so the competing
    # reservation must come from another thread to force the deferral.
    hold = threading.Event()
    release = threading.Event()

    def hold_teardown():
        with manager.reserve_idle_teardown("sandbox-destroy-defer") as reserved:
            assert reserved
            hold.set()
            release.wait(5)

    worker = threading.Thread(target=hold_teardown, daemon=True)
    worker.start()
    assert hold.wait(5)
    try:
        assert provider.destroy("sandbox-destroy-defer") is False
    finally:
        release.set()
        worker.join(5)

    provider._backend.destroy.assert_not_called()
    sandbox.close.assert_not_called()
    assert "sandbox-destroy-defer" in provider._sandboxes
    assert provider.destroy("sandbox-destroy-defer") is True
    provider._backend.destroy.assert_called_once()


def test_shutdown_closes_all_active_sandbox_clients(tmp_path):
    """shutdown() must close every cached AioSandbox client during teardown (#2872)."""
    provider, sandbox, _ = _make_provider_with_active_sandbox(tmp_path, "sandbox-shut")

    provider.shutdown()

    sandbox.close.assert_called_once_with()
    provider._backend.destroy.assert_called_once()
    assert provider._sandboxes == {}


@pytest.mark.asyncio
async def test_reset_closes_acquire_serializer_executor(tmp_path):
    provider = _make_provider(tmp_path)
    async with provider._acquire_serializer.hold_async(("alice", "thread-reset")):
        pass
    worker_threads = tuple(provider._acquire_serializer.executor._threads)
    assert worker_threads

    provider.reset()

    for thread in worker_threads:
        thread.join(timeout=2)
    assert all(not thread.is_alive() for thread in worker_threads)
    with pytest.raises(RuntimeError, match="closed"):
        async with provider._acquire_serializer.hold_async(("alice", "thread-after-reset")):
            pass


def test_release_dirty_sandbox_branches_before_warm_pool(
    tmp_path,
):
    provider, sandbox, _ = _make_provider_with_active_sandbox(
        tmp_path,
        "sandbox-dirty",
    )
    sandbox.requires_container_recycle = True

    observed: dict[str, bool] = {}

    def destroy_tracked(
        sandbox_id,
        *,
        still_reapable,
    ):
        observed["active_before_destroy"] = provider._sandboxes.get(sandbox_id) is sandbox
        observed["warm_before_destroy"] = sandbox_id in provider._warm_pool
        observed["still_reapable"] = still_reapable()

    provider._destroy_tracked = MagicMock(side_effect=destroy_tracked)

    provider.release("sandbox-dirty")

    assert observed == {
        "active_before_destroy": True,
        "warm_before_destroy": False,
        "still_reapable": True,
    }


def test_release_dirty_sandbox_destroys_container_instead_of_warming(
    tmp_path,
):
    provider, sandbox, _ = _make_provider_with_active_sandbox(
        tmp_path,
        "sandbox-dirty-destroy",
    )
    sandbox.requires_container_recycle = True
    info = provider._sandbox_infos["sandbox-dirty-destroy"]

    provider.release("sandbox-dirty-destroy")

    assert "sandbox-dirty-destroy" not in provider._warm_pool
    assert "sandbox-dirty-destroy" not in provider._sandboxes
    assert "sandbox-dirty-destroy" not in provider._sandbox_infos

    sandbox.close.assert_called_once_with()
    provider._backend.destroy.assert_called_once_with(info)


def test_release_dirty_sandbox_destroy_failure_is_logged_without_warming(
    tmp_path,
    caplog,
):
    provider, sandbox, _ = _make_provider_with_active_sandbox(
        tmp_path,
        "sandbox-dirty-fail",
    )
    sandbox.requires_container_recycle = True
    provider._backend.destroy.side_effect = RuntimeError("container stop failed")

    with caplog.at_level("ERROR"):
        provider.release("sandbox-dirty-fail")

    # A set whose stop did not confirm is not handed out again: it stays
    # counted against the budget, parked and marked for a cleanup retry, and
    # a reclaim of it is refused until that retry confirms it gone.
    assert "sandbox-dirty-fail" in provider._cleanup_pending
    assert "sandbox-dirty-fail" in provider._warm_pool
    assert "sandbox-dirty-fail" not in provider._sandboxes
    assert "sandbox-dirty-fail" not in provider._sandbox_infos
    assert "Failed to recycle quarantined sandbox sandbox-dirty-fail" in caplog.text
    provider._backend.destroy.assert_called_once()
    sandbox.close.assert_called_once_with()


def test_release_swallows_close_errors(tmp_path, caplog):
    """A failure inside sandbox.close() must not break provider release()."""
    provider, sandbox, _ = _make_provider_with_active_sandbox(tmp_path, "sandbox-rel-err")
    sandbox.close.side_effect = RuntimeError("boom")

    with caplog.at_level("WARNING"):
        provider.release("sandbox-rel-err")

    assert "Error closing sandbox sandbox-rel-err during release" in caplog.text
    # Still moved to warm pool: client teardown failure must not block lifecycle.
    assert "sandbox-rel-err" in provider._warm_pool


def test_get_uses_in_memory_registry_only(tmp_path):
    """get() must stay event-loop safe by avoiding backend health checks."""
    provider, sandbox, _ = _make_provider_with_active_sandbox(tmp_path, "sandbox-dead")
    provider._backend.is_alive = MagicMock(side_effect=AssertionError("get must not call backend health checks"))

    assert provider.get("sandbox-dead") is sandbox


def test_acquire_drops_dead_cached_sandbox(tmp_path, monkeypatch):
    """acquire() must replace a stale active cache entry after its container dies."""
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider, sandbox, _ = _make_provider_with_active_sandbox(tmp_path, "sandbox-dead")
    provider._thread_sandboxes = {("default", "thread-dead"): "sandbox-dead"}
    provider._config = {"command_timeout": 600.0, "replicas": 3}
    provider._backend.is_alive = MagicMock(return_value=False)
    provider._backend.discover = MagicMock(return_value=None)
    provider._backend.create = MagicMock(
        return_value=aio_mod.SandboxInfo(
            sandbox_id="sandbox-dead",
            sandbox_url="http://fresh-sandbox",
            container_name="deer-flow-sandbox-sandbox-dead",
        )
    )

    monkeypatch.setattr(aio_mod.AioSandboxProvider, "_sandbox_id_for_thread", lambda _self, _thread_id, _user_id: "sandbox-dead")
    monkeypatch.setattr(aio_mod.AioSandboxProvider, "_get_extra_mounts", lambda _self, _thread_id, *, user_id=None: [])
    monkeypatch.setattr(aio_mod, "get_paths", lambda: Paths(base_dir=tmp_path))
    monkeypatch.setattr(aio_mod, "get_effective_user_id", lambda: None)
    monkeypatch.setattr(aio_mod, "wait_for_sandbox_ready", lambda _url, timeout=60: True)

    sandbox_id = provider.acquire("thread-dead", user_id="default")

    assert sandbox_id == "sandbox-dead"
    sandbox.close.assert_called_once_with()
    provider._backend.destroy.assert_called_once()
    provider._backend.create.assert_called_once()
    assert provider._thread_sandboxes[("default", "thread-dead")] == "sandbox-dead"
    assert provider._sandboxes["sandbox-dead"].base_url == "http://fresh-sandbox"


def test_acquire_keeps_cached_sandbox_when_health_check_errors(tmp_path):
    """Transient backend health-check errors must not destroy a tracked sandbox."""
    provider, sandbox, _ = _make_provider_with_active_sandbox(tmp_path, "sandbox-transient")
    provider._thread_sandboxes = {("default", "thread-transient"): "sandbox-transient"}
    provider._backend.is_alive = MagicMock(side_effect=OSError("docker daemon busy"))

    sandbox_id = provider.acquire("thread-transient", user_id="default")

    assert sandbox_id == "sandbox-transient"
    sandbox.close.assert_not_called()
    provider._backend.destroy.assert_not_called()
    assert provider._sandboxes["sandbox-transient"] is sandbox


def test_drop_unhealthy_sandbox_skips_recreated_entry(tmp_path):
    """A stale health-check result must not delete a newly registered sandbox."""
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider = _make_provider(tmp_path)
    provider._lock = aio_mod.threading.Lock()
    provider._warm_pool = {}
    provider._last_activity = {"sandbox-toctou": 1.0}
    provider._thread_sandboxes = {("default", "thread-toctou"): "sandbox-toctou"}
    old_info = aio_mod.SandboxInfo(sandbox_id="sandbox-toctou", sandbox_url="http://old-sandbox")
    new_info = aio_mod.SandboxInfo(sandbox_id="sandbox-toctou", sandbox_url="http://new-sandbox")
    new_sandbox = MagicMock()
    provider._sandbox_infos = {"sandbox-toctou": new_info}
    provider._sandboxes = {"sandbox-toctou": new_sandbox}
    provider._backend = SimpleNamespace(destroy=MagicMock(return_value=None))

    provider._drop_unhealthy_sandbox("sandbox-toctou", "stale health check", expected_info=old_info)

    new_sandbox.close.assert_not_called()
    provider._backend.destroy.assert_not_called()
    assert provider._sandbox_infos["sandbox-toctou"] is new_info
    assert provider._sandboxes["sandbox-toctou"] is new_sandbox
    assert provider._thread_sandboxes == {("default", "thread-toctou"): "sandbox-toctou"}


def test_acquire_skips_dead_warm_pool_sandbox(tmp_path, monkeypatch):
    """acquire() must create a fresh sandbox when the warm-pool entry died."""
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider = _make_provider(tmp_path)
    provider._lock = aio_mod.threading.Lock()
    provider._sandboxes = {}
    provider._sandbox_infos = {}
    provider._thread_sandboxes = {}
    provider._last_activity = {}
    provider._warm_pool = {
        "sandbox-warm-dead": (
            aio_mod.SandboxInfo(
                sandbox_id="sandbox-warm-dead",
                sandbox_url="http://stale-sandbox",
                container_name="deer-flow-sandbox-sandbox-warm-dead",
            ),
            0.0,
        )
    }
    provider._config = {"command_timeout": 600.0, "replicas": 3}
    provider._backend = SimpleNamespace(
        is_alive=MagicMock(return_value=False),
        destroy=MagicMock(return_value=None),
        discover=MagicMock(return_value=None),
        create=MagicMock(
            return_value=aio_mod.SandboxInfo(
                sandbox_id="sandbox-warm-dead",
                sandbox_url="http://fresh-sandbox",
                container_name="deer-flow-sandbox-sandbox-warm-dead",
            )
        ),
    )

    monkeypatch.setattr(aio_mod.AioSandboxProvider, "_sandbox_id_for_thread", lambda _self, _thread_id, _user_id: "sandbox-warm-dead")
    monkeypatch.setattr(aio_mod.AioSandboxProvider, "_get_extra_mounts", lambda _self, _thread_id, *, user_id=None: [])
    monkeypatch.setattr(aio_mod, "get_paths", lambda: Paths(base_dir=tmp_path))
    monkeypatch.setattr(aio_mod, "get_effective_user_id", lambda: None)
    monkeypatch.setattr(aio_mod, "wait_for_sandbox_ready", lambda _url, timeout=60: True)

    sandbox_id = provider.acquire("thread-warm-dead", user_id="default")

    assert sandbox_id == "sandbox-warm-dead"
    provider._backend.destroy.assert_called_once()
    provider._backend.create.assert_called_once()
    assert provider._warm_pool == {}
    assert provider._thread_sandboxes[("default", "thread-warm-dead")] == "sandbox-warm-dead"
    assert provider._sandboxes["sandbox-warm-dead"].base_url == "http://fresh-sandbox"


def test_destroy_swallows_close_errors_and_still_destroys_backend(tmp_path, caplog):
    """A failure in sandbox.close() must not skip backend container destruction."""
    provider, sandbox, _ = _make_provider_with_active_sandbox(tmp_path, "sandbox-dest-err")
    sandbox.close.side_effect = RuntimeError("boom")

    with caplog.at_level("WARNING"):
        provider.destroy("sandbox-dest-err")

    assert "Error closing sandbox sandbox-dest-err during destroy" in caplog.text
    provider._backend.destroy.assert_called_once()


def _observe_destroy_target(provider, info):
    running = {info.sandbox_id: info}
    provider._backend.is_absent = MagicMock(side_effect=lambda sid: sid not in running)
    provider._backend.inspect_runtime = MagicMock(side_effect=running.get)
    provider._backend.complete_absent_teardown = MagicMock()
    return running


def test_destroy_failure_keeps_durable_runtime_target_for_cleanup_retry(tmp_path):
    provider, sandbox, _ = _make_provider_with_active_sandbox(tmp_path, "retry-stop")
    info = provider._sandbox_infos["retry-stop"]
    info.container_id = "generation-one"
    running = _observe_destroy_target(provider, info)

    def stop(target):
        if provider._backend.destroy.call_count == 1:
            raise RuntimeError("stop failed")
        running.pop(target.sandbox_id)

    provider._backend.destroy.side_effect = stop
    try:
        # HartMesh reports a failed stop as an incomplete cleanup and keeps the
        # set tracked with its cleanup pending (never handed out) for a retry.
        with pytest.raises(RuntimeError, match="cleanup incomplete"):
            provider.destroy(info.sandbox_id)
        assert provider._cleanup_pending_for(info.sandbox_id) is not None
        assert provider.get(info.sandbox_id) is None
        sandbox.close.assert_called_once()
        assert provider.destroy(info.sandbox_id) is True
        assert provider._backend.destroy.call_count == 2
        assert all(call.args[0] is info for call in provider._backend.destroy.call_args_list)
        assert info.sandbox_id not in provider._sandboxes
        assert info.sandbox_id not in provider._sandbox_infos
        assert provider._cleanup_pending_for(info.sandbox_id) is None
        sandbox.close.assert_called_once()
    finally:
        provider.reset()


def test_destroy_repeated_failure_never_turns_into_false_success(tmp_path):
    provider, _, _ = _make_provider_with_active_sandbox(tmp_path, "still-running")
    _observe_destroy_target(provider, provider._sandbox_infos["still-running"])
    provider._backend.destroy.side_effect = RuntimeError("stop still failing")
    try:
        for _ in range(2):
            # HartMesh wraps the failed stop; it must never read as success.
            with pytest.raises(RuntimeError, match="cleanup incomplete"):
                provider.destroy("still-running")
        assert provider._backend.destroy.call_count == 2
    finally:
        provider.reset()


def test_destroy_keeps_reservation_while_stop_is_pending(tmp_path):
    from deerflow.sandbox.lease import get_sandbox_lease_manager

    provider, _, _ = _make_provider_with_active_sandbox(tmp_path, "slow-stop")
    info = provider._sandbox_infos["slow-stop"]
    entered, finish = threading.Event(), threading.Event()
    errors = []

    def stop(_info):
        entered.set()
        assert finish.wait(5)

    def destroy():
        try:
            provider.destroy("slow-stop")
        except BaseException as exc:
            errors.append(exc)

    provider._backend.destroy.side_effect = stop
    worker = threading.Thread(target=destroy)
    worker.start()
    try:
        assert entered.wait(5)
        # HartMesh untracks the set before its stop; the local teardown
        # reservation is what fences the id while the stop is pending.
        assert "slow-stop" not in provider._sandboxes
        assert provider._backend.destroy.call_args.args[0] is info, "the stop targets the untracked set's own metadata"
        assert "slow-stop" in provider._local_teardown
        assert provider._lock.acquire(blocking=False), "container I/O held the metadata lock"
        provider._lock.release()
        with pytest.raises(RuntimeError, match="teardown"):
            get_sandbox_lease_manager(provider).retain("late-holder", "slow-stop", thread_id="thread", user_id="alice")
    finally:
        finish.set()
        worker.join(5)
        provider.reset()
    assert not worker.is_alive()
    assert not errors


def test_destroy_completion_does_not_remove_a_replacement_runtime(tmp_path):
    provider, old_client, module = _make_provider_with_active_sandbox(tmp_path, "same-id")
    old_info = provider._sandbox_infos["same-id"]
    old_info.container_id = "old-generation"
    replacement = module.SandboxInfo(sandbox_id="same-id", sandbox_url="http://new", container_id="new-generation")
    new_client = MagicMock()

    def stop(info):
        assert info is old_info
        # A replacement published by a stale/external callback must survive the
        # completion of destruction of the old immutable generation.
        with provider._lock:
            provider._sandbox_infos["same-id"] = replacement
            provider._sandboxes["same-id"] = new_client

    provider._backend.destroy.side_effect = stop
    try:
        assert provider.destroy("same-id") is True
        assert provider._sandbox_infos["same-id"] is replacement
        assert provider._sandboxes["same-id"] is new_client
        old_client.close.assert_called_once()
        new_client.close.assert_not_called()
    finally:
        provider.reset()


@pytest.mark.parametrize("failed_state", ["active", "warm"])
def test_shutdown_retains_only_failed_resources_and_retries_them(tmp_path, failed_state):
    provider, client, module = _make_provider_with_active_sandbox(tmp_path, "active")
    warm = module.SandboxInfo(sandbox_id="warm", sandbox_url="http://warm", container_id="warm-generation")
    provider._warm_pool["warm"] = (warm, 1.0)
    provider._warm_pool_identity["warm"] = ("alice", "thread")
    provider._stop_idle_checker = MagicMock()
    provider._stop_lease_renewal = MagicMock()
    provider._ownership.close = MagicMock()
    active = provider._sandbox_infos["active"]
    active.container_id = "active-generation"
    running = _observe_destroy_target(provider, active)
    running["warm"] = warm
    failed_id = failed_state
    failed = False

    def stop(info):
        nonlocal failed
        if info.sandbox_id == failed_id and not failed:
            failed = True
            raise RuntimeError("temporary stop failure")
        running.pop(info.sandbox_id)

    provider._backend.destroy.side_effect = stop
    try:
        with pytest.raises(RuntimeError, match="shutdown"):
            provider.shutdown()
        assert provider._shutdown_called is False
        provider._ownership.close.assert_not_called()
        assert provider._cleanup_retry_ids == {failed_id}
        # HartMesh keeps the failed set tracked with its cleanup pending; the
        # retry below completes it under the teardown lease.
        assert provider._cleanup_pending_for(failed_id) is not None
        assert provider._backend.destroy.call_count == 2, "one failed resource skipped the others"
        provider.shutdown()
        assert provider._backend.destroy.call_count == 3
        assert provider._backend.destroy.call_args.args[0].sandbox_id == failed_id
        assert not provider._sandboxes and not provider._warm_pool
        provider._ownership.close.assert_called_once()
        client.close.assert_called_once()
        provider.shutdown()
        assert provider._backend.destroy.call_count == 3
    finally:
        provider.reset()


def test_shutdown_retry_still_closes_unfinished_executions(tmp_path):
    from deerflow.sandbox.lease import get_sandbox_lease_manager

    provider, _, _ = _make_provider_with_active_sandbox(tmp_path, "unfinished")
    info = provider._sandbox_infos["unfinished"]
    info.container_id = "generation-one"
    running = _observe_destroy_target(provider, info)
    manager = get_sandbox_lease_manager(provider)
    provider._active_sandbox_identity[info.sandbox_id] = ("alice", "thread")
    provider._thread_sandboxes[("alice", "thread")] = info.sandbox_id
    manager.retain("unfinished-run", info.sandbox_id, thread_id="thread", user_id="alice")

    def stop(target):
        if provider._backend.destroy.call_count == 1:
            raise RuntimeError("stop failed")
        running.pop(target.sandbox_id)

    provider._backend.destroy.side_effect = stop
    try:
        with pytest.raises(RuntimeError, match="shutdown"):
            provider.shutdown()
        assert manager.binding_for("unfinished-run") == info.sandbox_id
        provider.shutdown()
        assert provider._backend.destroy.call_count == 2
        assert not running and not provider._cleanup_retry_ids
    finally:
        manager.close()
        provider.reset()


def test_shutdown_keeps_aio_warm_entries_owned_when_idle_checker_stop_times_out(tmp_path):
    """A failed reaper join must leave AIO warm entries available to a retry."""
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider = _make_provider(tmp_path)
    provider._lock = aio_mod.threading.Lock()
    provider._shutdown_called = False
    provider._sandboxes = {}
    provider._sandbox_infos = {}
    provider._thread_sandboxes = {}
    provider._last_activity = {}
    warm_info = aio_mod.SandboxInfo(sandbox_id="warm-retry", sandbox_url="http://warm-retry")
    provider._warm_pool = {"warm-retry": (warm_info, 1.0)}
    provider._warm_pool_identity = {"warm-retry": ("default", "thread-retry")}
    provider._stop_idle_checker = MagicMock(side_effect=[RuntimeError("reaper still alive"), None])
    provider._stop_lease_renewal = MagicMock()
    provider._destroy_warm_entry = MagicMock(wraps=provider._destroy_warm_entry)
    # A legacy backend's plain return reads as absent (HartMesh's DestroyOutcome contract).
    provider._backend.destroy = MagicMock(return_value=None)
    provider._ownership.close = MagicMock()

    with pytest.raises(RuntimeError, match="reaper still alive"):
        provider.shutdown()

    assert provider._shutdown_called is False
    assert provider._warm_pool == {"warm-retry": (warm_info, 1.0)}
    assert provider._warm_pool_identity == {"warm-retry": ("default", "thread-retry")}
    provider._destroy_warm_entry.assert_not_called()

    provider.shutdown()

    provider._destroy_warm_entry.assert_called_once_with(
        "warm-retry",
        warm_info,
        reason="shutdown",
        still_reapable=ANY,
    )
    assert provider._warm_pool == {}
    assert provider._warm_pool_identity == {}


def test_shutdown_keeps_aio_warm_entries_owned_when_lease_renewal_stop_times_out(tmp_path):
    """A live renewal worker must keep AIO ownership attached for shutdown retry."""
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider = _make_provider(tmp_path)
    provider._lock = aio_mod.threading.Lock()
    provider._shutdown_called = False
    provider._sandboxes = {}
    provider._sandbox_infos = {}
    provider._thread_sandboxes = {}
    provider._last_activity = {}
    warm_info = aio_mod.SandboxInfo(sandbox_id="warm-renewal-retry", sandbox_url="http://warm-renewal-retry")
    provider._warm_pool = {"warm-renewal-retry": (warm_info, 1.0)}
    provider._warm_pool_identity = {"warm-renewal-retry": ("default", "thread-retry")}
    provider._stop_idle_checker = MagicMock()
    provider._destroy_warm_entry = MagicMock(wraps=provider._destroy_warm_entry)
    # A legacy backend's plain return reads as absent (HartMesh's DestroyOutcome contract).
    provider._backend.destroy = MagicMock(return_value=None)
    provider._ownership.close = MagicMock()

    renewal_thread = MagicMock()
    renewal_thread.is_alive.side_effect = [True, True, False, False]
    provider._renewal_thread = renewal_thread

    with pytest.raises(RuntimeError, match="lease-renewal thread is still running after stop timeout"):
        provider.shutdown()

    assert provider._shutdown_called is False
    assert provider._warm_pool == {"warm-renewal-retry": (warm_info, 1.0)}
    assert provider._warm_pool_identity == {"warm-renewal-retry": ("default", "thread-retry")}
    renewal_thread.join.assert_called_once_with(timeout=5)
    provider._destroy_warm_entry.assert_not_called()
    provider._ownership.close.assert_not_called()

    provider.shutdown()

    provider._destroy_warm_entry.assert_called_once_with(
        "warm-renewal-retry",
        warm_info,
        reason="shutdown",
        still_reapable=ANY,
    )
    assert provider._warm_pool == {}
    assert provider._warm_pool_identity == {}


def test_signal_handler_forwards_original_signal_when_shutdown_fails(tmp_path, monkeypatch, caplog):
    """A fail-closed shutdown must not swallow or replace the process signal."""
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider = _make_provider(tmp_path)
    provider.shutdown = MagicMock(side_effect=RuntimeError("renewal worker still alive"))

    forwarded = MagicMock()
    installed = {}

    def fake_getsignal(signum):
        return forwarded if signum == aio_mod.signal.SIGTERM else aio_mod.signal.SIG_IGN

    def fake_signal(signum, handler):
        installed[signum] = handler

    monkeypatch.setattr(aio_mod.signal, "getsignal", fake_getsignal)
    monkeypatch.setattr(aio_mod.signal, "signal", fake_signal)

    provider._register_signal_handlers()

    with caplog.at_level("ERROR"):
        installed[aio_mod.signal.SIGTERM](aio_mod.signal.SIGTERM, None)

    provider.shutdown.assert_called_once_with()
    forwarded.assert_called_once_with(aio_mod.signal.SIGTERM, None)
    assert "Sandbox shutdown failed while handling signal" in caplog.text


@pytest.mark.parametrize(
    ("host_owned", "expected"),
    [(False, {"SIGTERM", "SIGINT", "SIGHUP"}), (True, {"SIGHUP"})],
    ids=["standalone", "host-owned"],
)
def test_signal_handlers_leave_stop_signals_to_a_host_that_owns_shutdown(tmp_path, monkeypatch, host_owned, expected):
    """The Gateway drains runs before sandbox shutdown; only SIGHUP, which uvicorn ignores, keeps the fallback."""
    from deerflow.sandbox import sandbox_provider as registry

    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    if not hasattr(aio_mod.signal, "SIGHUP"):
        pytest.skip("SIGHUP not available on this platform")
    provider = _make_provider(tmp_path)
    provider.shutdown = MagicMock()
    forwarded = MagicMock()
    installed = {}
    monkeypatch.setattr(aio_mod.signal, "getsignal", lambda _signum: forwarded)
    monkeypatch.setattr(aio_mod.signal, "signal", lambda signum, handler: installed.__setitem__(signum, handler))

    with registry.hold_sandbox_shutdown_ownership() if host_owned else contextlib.nullcontext():
        provider._register_signal_handlers()

    assert {aio_mod.signal.Signals(signum).name for signum in installed} == expected
    installed[aio_mod.signal.SIGHUP](aio_mod.signal.SIGHUP, None)
    provider.shutdown.assert_called_once_with()
    forwarded.assert_called_once_with(aio_mod.signal.SIGHUP, None)


def test_acquire_refuses_once_shutdown_began_even_after_a_failed_teardown(tmp_path):
    """A retryable shutdown failure reopens shutdown, not admission."""
    from deerflow.sandbox.exceptions import SandboxCapacityExceededError

    provider = _make_provider(tmp_path)
    provider._lock = threading.Lock()
    provider._warm_pool = {}
    provider._shutdown_called = False
    provider._stop_idle_checker = MagicMock(side_effect=RuntimeError("reaper still alive"))
    provider._ensure_skills_projection = MagicMock()

    with pytest.raises(RuntimeError, match="reaper still alive"):
        provider.shutdown()
    assert provider._shutdown_called is False

    with pytest.raises(SandboxCapacityExceededError) as sync_exc:
        provider.acquire("thread-late", user_id="alice")
    assert sync_exc.value.reason == "shutdown"
    with pytest.raises(SandboxCapacityExceededError) as async_exc:
        asyncio.run(provider.acquire_async("thread-late", user_id="alice"))
    assert async_exc.value.reason == "shutdown"
    # A caller already queued on the per-thread serializer rechecks after its wait.
    with pytest.raises(SandboxCapacityExceededError):
        provider._acquire_internal("thread-late", user_id="alice")
    with pytest.raises(SandboxCapacityExceededError):
        asyncio.run(provider._acquire_internal_async("thread-late", user_id="alice"))
    provider._ensure_skills_projection.assert_not_called()
    provider.reset()


def test_sandbox_created_after_shutdown_began_is_rolled_back_not_tracked(tmp_path):
    """An in-flight create that finishes after shutdown's snapshot must not leak its container."""
    from deerflow.sandbox.exceptions import SandboxCapacityExceededError

    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider = _make_provider(tmp_path)
    provider._lock = threading.Lock()
    provider._warm_pool = {}
    provider._sandbox_infos = {}
    provider._thread_sandboxes = {}
    provider._last_activity = {}
    provider._publish_ownership = MagicMock()
    provider._destroy_unready_sandbox = MagicMock()
    provider._admission_closed = True
    info = aio_mod.SandboxInfo(sandbox_id="sandbox-late", sandbox_url="http://sandbox-late")

    with pytest.raises(SandboxCapacityExceededError):
        provider._register_created_sandbox("thread-late", "sandbox-late", info, user_id="alice")

    provider._destroy_unready_sandbox.assert_called_once_with("sandbox-late", info)
    assert "sandbox-late" not in provider._sandboxes
    provider.reset()


@pytest.mark.parametrize("path", ["warm-reclaim", "discovered"])
def test_shutdown_starting_during_ownership_publish_blocks_activation(tmp_path, path):
    """Shutdown that begins during the store round trip must leave nothing active behind."""
    from deerflow.sandbox.exceptions import SandboxCapacityExceededError

    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider = _make_provider(tmp_path)
    provider._lock = threading.Lock()
    provider._sandbox_infos = {}
    provider._thread_sandboxes = {}
    provider._last_activity = {}
    provider._check_sandbox_reuse_policy = MagicMock()
    provider._check_tracked_sandbox_alive = MagicMock(return_value=True)
    provider._publish_ownership = MagicMock(side_effect=lambda _sandbox_id: setattr(provider, "_admission_closed", True))
    info = aio_mod.SandboxInfo(sandbox_id="sandbox-late", sandbox_url="http://sandbox-late")
    provider._warm_pool = {"sandbox-late": (info, 1.0)} if path == "warm-reclaim" else {}

    with pytest.raises(SandboxCapacityExceededError), patch.object(aio_mod, "AioSandbox") as sandbox_cls:
        if path == "warm-reclaim":
            provider._reclaim_warm_pool_sandbox("thread-late", "sandbox-late", user_id="alice")
        else:
            provider._register_discovered_sandbox("thread-late", info, user_id="alice")

    assert provider._sandboxes == {} and provider._thread_sandboxes == {}
    if path == "warm-reclaim":
        # Still warm, so shutdown's warm-pool pass destroys it.
        assert provider._warm_pool == {"sandbox-late": (info, 1.0)}
    else:
        sandbox_cls.return_value.close.assert_called_once_with()
    provider.reset()


def test_cleanup_idle_sandboxes_keeps_active_cleanup_and_delegates_warm_expiry(tmp_path):
    """AIO active-idle cleanup must remain local while warm expiry uses the shared lifecycle."""
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider = _make_provider(tmp_path)
    provider._lock = aio_mod.threading.Lock()
    provider._sandboxes = {"active-old": MagicMock()}
    provider._sandbox_infos = {
        "active-old": aio_mod.SandboxInfo(sandbox_id="active-old", sandbox_url="http://active-old"),
    }
    provider._thread_sandboxes = {("default", "thread-old"): "active-old"}
    provider._last_activity = {"active-old": time.monotonic() - 10_000}
    provider._warm_pool = {
        "warm-old": (
            aio_mod.SandboxInfo(sandbox_id="warm-old", sandbox_url="http://warm-old"),
            0.0,
        )
    }

    calls = []
    # The idle path destroys through `_destroy_tracked`, not `destroy()`: its
    # "still idle?" re-check has to run in the same critical section that
    # reserves the teardown, so it is passed down as a predicate. Asserting on
    # `destroy` here would pass vacuously — it is no longer on this path.
    provider._destroy_tracked = MagicMock(side_effect=lambda _sandbox_id, **_kw: calls.append("active"))
    provider._reap_expired_warm = MagicMock(side_effect=lambda _idle_timeout: calls.append("warm"))

    provider._cleanup_idle_sandboxes(1.0)

    assert provider._destroy_tracked.call_count == 1
    assert provider._destroy_tracked.call_args.args == ("active-old",)
    # The gate must actually be a live predicate, not a constant-true placeholder.
    assert provider._destroy_tracked.call_args.kwargs["still_reapable"]() is True
    provider._reap_expired_warm.assert_called_once_with(1.0)
    assert calls == ["active", "warm"]


def test_create_sandbox_evicts_oldest_warm_replica_via_shared_lifecycle(tmp_path, monkeypatch):
    """Replica enforcement must destroy the oldest warm SandboxInfo before creating another."""
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider = _make_provider(tmp_path)
    provider._lock = aio_mod.threading.Lock()
    provider._config = {"command_timeout": 600.0, "replicas": 2}
    provider._sandboxes = {}
    provider._sandbox_infos = {}
    provider._thread_sandboxes = {}
    provider._last_activity = {}

    oldest_info = aio_mod.SandboxInfo(sandbox_id="warm-oldest", sandbox_url="http://warm-oldest")
    newest_info = aio_mod.SandboxInfo(sandbox_id="warm-newest", sandbox_url="http://warm-newest")
    created_info = aio_mod.SandboxInfo(sandbox_id="created", sandbox_url="http://created")
    provider._warm_pool = {
        "warm-newest": (newest_info, 20.0),
        "warm-oldest": (oldest_info, 10.0),
    }
    provider._backend = SimpleNamespace(
        create=MagicMock(return_value=created_info),
        destroy=MagicMock(return_value=None),
    )
    monkeypatch.setattr(aio_mod.AioSandboxProvider, "_get_extra_mounts", lambda _self, _thread_id, *, user_id=None: [])
    monkeypatch.setattr(aio_mod, "wait_for_sandbox_ready", lambda _url, *, timeout=60: True)

    sandbox_id = provider._create_sandbox(None, "created", user_id="default")

    assert sandbox_id == "created"
    provider._backend.destroy.assert_called_once_with(oldest_info)
    assert "warm-oldest" not in provider._warm_pool
    assert provider._warm_pool == {"warm-newest": (newest_info, 20.0)}
    assert provider._sandbox_infos["created"] is created_info


def _make_tenant_isolation_provider(tmp_path, monkeypatch):
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider = _make_provider(tmp_path)
    provider._lock = aio_mod.threading.Lock()
    provider._sandboxes = {}
    provider._sandbox_infos = {}
    provider._thread_sandboxes = {}
    provider._last_activity = {}
    provider._warm_pool = {}
    provider._active_sandbox_identity = {}
    provider._warm_pool_identity = {}
    provider._shutdown_called = False
    provider._config = {"command_timeout": 600.0, "replicas": 3, "idle_timeout": 0}

    create_calls = []

    def _create(thread_id, sandbox_id, **kwargs):
        create_calls.append((thread_id, sandbox_id, kwargs.get("user_id")))
        return aio_mod.SandboxInfo(
            sandbox_id=sandbox_id,
            sandbox_url=f"http://sandbox-{len(create_calls)}.local",
            container_name=f"deer-flow-sandbox-{sandbox_id}",
        )

    provider._backend = SimpleNamespace(
        create=MagicMock(side_effect=_create),
        destroy=MagicMock(return_value=None),
        discover=MagicMock(return_value=None),
        is_alive=MagicMock(return_value=True),
        list_running=MagicMock(return_value=[]),
    )
    provider._claim_ownership = MagicMock(return_value=True)
    provider._held_teardown_lease = lambda _sandbox_id: contextlib.nullcontext()

    monkeypatch.setattr(aio_mod, "get_paths", lambda: Paths(base_dir=tmp_path))
    monkeypatch.setattr(
        aio_mod.AioSandboxProvider,
        "_get_extra_mounts",
        lambda self, thread_id, *, user_id=None: [],
    )
    monkeypatch.setattr(
        aio_mod,
        "wait_for_sandbox_ready",
        lambda _url, timeout=60: True,
    )
    return provider, create_calls, aio_mod


def test_aio_wider_id_separates_known_legacy_collision():
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    identity_a, identity_b = _LEGACY_COLLIDING_IDENTITIES
    user_a, thread_a = identity_a
    user_b, thread_b = identity_b

    old_a = hashlib.sha256(f"{user_a}:{thread_a}".encode()).hexdigest()[:8]
    old_b = hashlib.sha256(f"{user_b}:{thread_b}".encode()).hexdigest()[:8]

    assert old_a == old_b
    assert aio_mod.AioSandboxProvider._deterministic_sandbox_id(
        thread_a,
        user_a,
    ) != aio_mod.AioSandboxProvider._deterministic_sandbox_id(
        thread_b,
        user_b,
    )


def test_aio_forced_collision_never_overwrites_active_tenant(
    tmp_path,
    monkeypatch,
):
    provider, create_calls, aio_mod = _make_tenant_isolation_provider(
        tmp_path,
        monkeypatch,
    )
    monkeypatch.setattr(
        aio_mod.AioSandboxProvider,
        "_deterministic_sandbox_id",
        staticmethod(lambda thread_id, user_id: "deadbeefdeadbeef"),
    )

    sandbox_id = provider.acquire("thread-a", user_id="user-a")
    info_a = provider._sandbox_infos[sandbox_id]
    provider.release(sandbox_id)

    assert sandbox_id in provider._warm_pool

    with pytest.raises(aio_mod.SandboxIdentityCollisionError):
        provider.acquire("thread-b", user_id="user-b")

    assert provider._warm_pool[sandbox_id][0] is info_a
    provider._backend.destroy.assert_not_called()
    assert len(create_calls) == 1
    assert provider.acquire("thread-a", user_id="user-a") == sandbox_id
    assert provider._sandbox_infos[sandbox_id] is info_a


# --- #4248 regression: readiness-timeout destroy ownership ---


def _make_unready_destroy_provider(tmp_path, *, sandbox_id, base_url, monkeypatch, aio_mod):
    """Provider wired so ``_create_sandbox`` reaches the readiness-timeout branch.

    ``wait_for_sandbox_ready`` always returns False; the backend records what the
    destroy path did. Mirrors the fixtures used by the warm-replica eviction
    test, minus the warm pool.
    """
    provider = _make_provider(tmp_path)
    provider._lock = aio_mod.threading.Lock()
    provider._config = {"command_timeout": 600.0, "replicas": 3}
    provider._warm_pool = {}
    provider._sandbox_infos = {}
    provider._thread_sandboxes = {}
    provider._last_activity = {}
    provider._active_sandbox_identity = {}
    provider._warm_pool_identity = {}
    unready_info = aio_mod.SandboxInfo(sandbox_id=sandbox_id, sandbox_url=base_url)
    provider._backend = SimpleNamespace(
        create=MagicMock(return_value=unready_info),
        destroy=MagicMock(return_value=None),
    )
    monkeypatch.setattr(
        aio_mod.AioSandboxProvider,
        "_get_extra_mounts",
        lambda _self, _thread_id, *, user_id=None: [],
    )
    return provider, unready_info


def test_create_sandbox_claims_ownership_before_readiness_timeout_destroy(tmp_path, monkeypatch):
    """#4248: a readiness-timeout destroy must run under a `del:` teardown lease.

    Before #4248 the unready container was reaped with a bare ``destroy`` call.
    Ownership is published by ``_register_created_sandbox`` only after the
    readiness gate, so for up to 60s the container ran unowned and a peer could
    adopt it; the subsequent stop landed on whatever turn the peer had handed it.
    """
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider, unready_info = _make_unready_destroy_provider(
        tmp_path,
        sandbox_id="unready",
        base_url="http://unready",
        monkeypatch=monkeypatch,
        aio_mod=aio_mod,
    )
    monkeypatch.setattr(aio_mod, "wait_for_sandbox_ready", lambda _url, *, timeout=60: False)

    # The heartbeat releases the teardown lease on exit, so the destroy call is
    # the only place we can observe the `del:` state. Snapshot the lease at
    # the instant destroy runs.
    destroy_snapshots: list = []

    def destroy_spy(info):
        destroy_snapshots.append(provider._ownership._leases.get(info.sandbox_id))

    provider._backend.destroy.side_effect = destroy_spy

    with pytest.raises(RuntimeError, match="failed to become ready"):
        provider._create_sandbox("thread-4248", "unready", user_id="user-4248")

    provider._backend.destroy.assert_called_once_with(unready_info)
    assert destroy_snapshots, "destroy must run inside the held teardown lease"
    lease = destroy_snapshots[0]
    assert lease is not None, "teardown lease must be held while destroy runs"
    assert lease.owner_id == provider._owner_id
    assert lease.destroying is True, "destroy must run under a `del:` teardown lease"


@pytest.mark.anyio
async def test_create_sandbox_async_claims_ownership_before_readiness_timeout_destroy(tmp_path, monkeypatch):
    """#4248 (async path): same teardown-lease guard on the async readiness branch."""
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider, unready_info = _make_unready_destroy_provider(
        tmp_path,
        sandbox_id="unready-async",
        base_url="http://unready-async",
        monkeypatch=monkeypatch,
        aio_mod=aio_mod,
    )

    async def fake_wait_async(_url, *, timeout=60, poll_interval=1.0):
        return False

    monkeypatch.setattr(aio_mod, "wait_for_sandbox_ready_async", fake_wait_async)
    monkeypatch.setattr(
        aio_mod,
        "wait_for_sandbox_ready",
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("sync readiness should not be used")),
    )

    destroy_snapshots: list = []

    def destroy_spy(info):
        destroy_snapshots.append(provider._ownership._leases.get(info.sandbox_id))

    provider._backend.destroy.side_effect = destroy_spy

    with pytest.raises(RuntimeError, match="failed to become ready"):
        await provider._create_sandbox_async("thread-4248-async", "unready-async", user_id="user-4248-async")

    provider._backend.destroy.assert_called_once_with(unready_info)
    assert destroy_snapshots, "destroy must run inside the held teardown lease"
    lease = destroy_snapshots[0]
    assert lease is not None
    assert lease.owner_id == provider._owner_id
    assert lease.destroying is True, "destroy must run under a `del:` teardown lease"


def test_create_sandbox_skips_destroy_when_unready_sandbox_owned_by_peer(tmp_path, monkeypatch):
    """#4248 fail-closed: if a peer already owns the unready container, do not stop it.

    The lease refuses our teardown claim, so the container is left for the peer
    to reap via its own reconciliation. Stopping it anyway would be the
    cross-instance kill this guard exists to prevent.
    """
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider, unready_info = _make_unready_destroy_provider(
        tmp_path,
        sandbox_id="peer-owned",
        base_url="http://peer-owned",
        monkeypatch=monkeypatch,
        aio_mod=aio_mod,
    )
    monkeypatch.setattr(aio_mod, "wait_for_sandbox_ready", lambda _url, *, timeout=60: False)

    # Every claim refuses: peer holds the lease (or the store cannot answer).
    provider._ownership.claim = lambda _sid, *, for_destroy=False: False

    with pytest.raises(RuntimeError, match="failed to become ready"):
        provider._create_sandbox("thread-peer", "peer-owned", user_id="user-peer")

    provider._backend.destroy.assert_not_called()


def test_reconcile_does_not_adopt_a_container_whose_unready_teardown_is_reserved(tmp_path, monkeypatch):
    """#4248 follow-up: the readiness-timeout destroy must hold the local
    reservation, not just the cross-instance claim.

    The claim succeeds against our own lease by design, so without
    ``_reserve_local_teardown`` there is a window — readiness failed, claim not
    yet written — in which the idle checker's ``_reconcile_orphans`` sees the
    container running, untracked, and past its recovery grace, and adopts it
    into ``_warm_pool``. The claim then still succeeds (the lease is ours) and
    the stop lands on an entry this instance has just adopted, leaving a dead
    warm entry for the next reclaim to hand out. This is the same interleaving
    shape as ``test_reconcile_does_not_adopt_a_container_this_instance_is_tearing_down``
    in ``test_sandbox_orphan_reconciliation.py``.
    """
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider, unready_info = _make_unready_destroy_provider(
        tmp_path,
        sandbox_id="unready-race",
        base_url="http://unready-race",
        monkeypatch=monkeypatch,
        aio_mod=aio_mod,
    )
    provider._unowned_since = {}
    provider._backend.list_running = MagicMock(return_value=[unready_info])
    monkeypatch.setattr(aio_mod, "wait_for_sandbox_ready", lambda _url, *, timeout=60: False)

    # Park the destroy thread after it has reserved the local teardown but
    # before the `del:` claim lands — the exact window reconcile would adopt in.
    at_claim, let_claim = threading.Event(), threading.Event()
    real_claim = provider._claim_ownership

    def gated_claim(sandbox_id, *, for_destroy=False):
        if for_destroy:
            at_claim.set()
            assert let_claim.wait(timeout=5)
        return real_claim(sandbox_id, for_destroy=for_destroy)

    provider._claim_ownership = gated_claim
    reaper = threading.Thread(
        target=lambda: provider._destroy_unready_sandbox("unready-race", unready_info),
        daemon=True,
    )
    reaper.start()
    try:
        assert at_claim.wait(timeout=5), "the unready destroy never reached its claim"
        # Reserved locally, still running, untracked, and the `del:` marker is
        # not written yet — exactly the shape reconcile would have adopted
        # before the reservation wrapped this path.
        provider._reconcile_orphans()
        assert "unready-race" not in provider._warm_pool, "reconcile adopted a container this instance is tearing down"
    finally:
        let_claim.set()
        reaper.join(timeout=5)

    # The reservation is released once the stop returns, and the destroy did run.
    provider._backend.destroy.assert_called_once_with(unready_info)
    assert provider._local_teardown == set(), "a teardown reservation outlived the stop it guarded"


def test_reconcile_adopts_unready_container_when_no_teardown_is_in_flight(tmp_path, monkeypatch):
    """Mirror of the interleaving test: with no destroy running, the same
    not-yet-registered container *is* adoptable, so the guard above cannot
    over-block legitimate reconciliation of a container whose creator crashed
    before the readiness gate.
    """
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider, unready_info = _make_unready_destroy_provider(
        tmp_path,
        sandbox_id="adoptable",
        base_url="http://adoptable",
        monkeypatch=monkeypatch,
        aio_mod=aio_mod,
    )
    provider._unowned_since = {}
    provider._backend.list_running = MagicMock(return_value=[unready_info])

    provider._reconcile_orphans()

    assert "adoptable" in provider._warm_pool, "reconcile must still adopt a genuinely unowned container"


def test_deterministic_sandbox_id_matches_shared_identity():
    from deerflow.sandbox.identity import derive_sandbox_scope_token

    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    assert aio_mod.AioSandboxProvider._deterministic_sandbox_id("t-1", "u-1") == derive_sandbox_scope_token(user_id="u-1", thread_id="t-1")


# --- per-sandbox request headers take upstream's shape (session provider phase 5) ---


def _headers_provider(tmp_path, aio_mod, monkeypatch, infos: dict):
    provider = _make_provider(tmp_path)
    provider._config = {"replicas": 3}
    provider._lock = aio_mod.threading.Lock()
    provider._backend = SimpleNamespace(
        create=lambda _thread_id, sandbox_id, **_kwargs: infos[sandbox_id],
        destroy=MagicMock(return_value=None),
        discover=MagicMock(return_value=None),
    )
    monkeypatch.setattr(provider, "_get_extra_mounts", lambda *_a, **_k: [])
    monkeypatch.setattr(aio_mod.AioSandboxProvider, "_lark_integration_active", staticmethod(lambda user_id=None: False))
    monkeypatch.setattr(aio_mod.AioSandboxProvider, "_lark_broker_active", staticmethod(lambda user_id=None: False))
    monkeypatch.setattr(provider, "_register_created_sandbox", lambda _thread_id, sandbox_id, _info, **_k: sandbox_id)
    return provider


def test_register_created_sandbox_hands_request_headers_to_the_sandbox(tmp_path, monkeypatch):
    """The provider passes ``info.request_headers`` straight through, empty or
    not: one call shape, no conditional construction, exactly as upstream."""
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider = _make_provider(tmp_path)
    provider._lock = aio_mod.threading.Lock()
    constructed: list[dict] = []

    class _FakeSandbox:
        _DEFAULT_HARD_TIMEOUT = 600.0

        def __init__(self, **kwargs):
            constructed.append(kwargs)
            self.id = kwargs["id"]

    monkeypatch.setattr(aio_mod, "AioSandbox", _FakeSandbox)
    headers = {"Authorization": "Bearer attempt"}

    provider._register_created_sandbox("thread-h", "sb-h", aio_mod.SandboxInfo(sandbox_id="sb-h", sandbox_url="http://sb", request_headers=headers), user_id="alice")
    provider._register_created_sandbox("thread-p", "sb-p", aio_mod.SandboxInfo(sandbox_id="sb-p", sandbox_url="http://sb"), user_id="alice")

    assert constructed == [
        # Upstream added the Lark CLI broker flag to the same single call shape.
        {"id": "sb-h", "base_url": "http://sb", "request_headers": headers, "default_command_timeout": 600.0, "lark_cli_broker": False, "max_bash_sessions": 50},
        {"id": "sb-p", "base_url": "http://sb", "request_headers": {}, "default_command_timeout": 600.0, "lark_cli_broker": False, "max_bash_sessions": 50},
    ]


def test_create_sandbox_passes_request_headers_to_readiness_only_when_present(tmp_path, monkeypatch):
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    headers = {"Authorization": "Bearer attempt"}
    infos = {
        "sb-h": aio_mod.SandboxInfo(sandbox_id="sb-h", sandbox_url="http://sb-h", request_headers=headers),
        "sb-p": aio_mod.SandboxInfo(sandbox_id="sb-p", sandbox_url="http://sb-p"),
    }
    provider = _headers_provider(tmp_path, aio_mod, monkeypatch, infos)
    readiness_calls: list[tuple[str, dict]] = []

    def fake_ready(url, **kwargs):
        readiness_calls.append((url, kwargs))
        return True

    monkeypatch.setattr(aio_mod, "wait_for_sandbox_ready", fake_ready)

    assert provider._create_sandbox("thread-h", "sb-h", user_id="alice") == "sb-h"
    assert provider._create_sandbox("thread-p", "sb-p", user_id="alice") == "sb-p"

    assert readiness_calls == [
        ("http://sb-h", {"timeout": provider.sandbox_ready_timeout(), "headers": headers}),
        ("http://sb-p", {"timeout": provider.sandbox_ready_timeout()}),
    ]


@pytest.mark.anyio
async def test_create_sandbox_async_passes_request_headers_to_readiness_only_when_present(tmp_path, monkeypatch):
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    headers = {"Authorization": "Bearer attempt"}
    infos = {
        "sb-h": aio_mod.SandboxInfo(sandbox_id="sb-h", sandbox_url="http://sb-h", request_headers=headers),
        "sb-p": aio_mod.SandboxInfo(sandbox_id="sb-p", sandbox_url="http://sb-p"),
    }
    provider = _headers_provider(tmp_path, aio_mod, monkeypatch, infos)
    readiness_calls: list[tuple[str, dict]] = []

    async def fake_ready_async(url, **kwargs):
        readiness_calls.append((url, kwargs))
        return True

    monkeypatch.setattr(aio_mod, "wait_for_sandbox_ready_async", fake_ready_async)
    monkeypatch.setattr(aio_mod, "wait_for_sandbox_ready", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("sync readiness should not be used")))

    assert await provider._create_sandbox_async("thread-h", "sb-h", user_id="alice") == "sb-h"
    assert await provider._create_sandbox_async("thread-p", "sb-p", user_id="alice") == "sb-p"

    assert readiness_calls == [
        ("http://sb-h", {"timeout": provider.sandbox_ready_timeout(), "headers": headers}),
        ("http://sb-p", {"timeout": provider.sandbox_ready_timeout()}),
    ]


# --- P-z: the readiness budget is configured, and ownership precedes the wait ---


class _TrackedSandbox:
    """Stand-in for ``AioSandbox`` so registration builds no HTTP client."""

    _DEFAULT_HARD_TIMEOUT = 600.0

    def __init__(self, **kwargs):
        self.id = kwargs["id"]
        self.closed = False

    def close(self):
        self.closed = True


@pytest.mark.parametrize(("configured", "expected"), [(None, 60.0), (120, 120.0), (90.5, 90.5)])
def test_create_sandbox_waits_for_the_effective_budget_and_names_it_on_failure(tmp_path, monkeypatch, configured, expected):
    """The sync path hands the configured budget to the poller and says how long it waited."""
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider, unready_info = _make_unready_destroy_provider(tmp_path, sandbox_id="budget", base_url="http://budget", monkeypatch=monkeypatch, aio_mod=aio_mod)
    if configured is not None:
        provider._config["ready_timeout"] = configured
    budgets: list[float] = []

    def fake_ready(_url, *, timeout, **_kwargs):
        budgets.append(timeout)
        return False

    monkeypatch.setattr(aio_mod, "wait_for_sandbox_ready", fake_ready)

    with pytest.raises(RuntimeError, match=rf"failed to become ready within {expected:g}s"):
        provider._create_sandbox("thread-budget", "budget", user_id="user-budget")

    assert budgets == [expected]
    provider._backend.destroy.assert_called_once_with(unready_info)


@pytest.mark.anyio
@pytest.mark.parametrize(("configured", "expected"), [(None, 60.0), (120, 120.0)])
async def test_create_sandbox_async_waits_for_the_effective_budget_and_names_it_on_failure(tmp_path, monkeypatch, configured, expected):
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider, unready_info = _make_unready_destroy_provider(tmp_path, sandbox_id="budget-async", base_url="http://budget-async", monkeypatch=monkeypatch, aio_mod=aio_mod)
    if configured is not None:
        provider._config["ready_timeout"] = configured
    budgets: list[float] = []

    async def fake_ready(_url, *, timeout, **_kwargs):
        budgets.append(timeout)
        return False

    monkeypatch.setattr(aio_mod, "wait_for_sandbox_ready_async", fake_ready)
    monkeypatch.setattr(aio_mod, "wait_for_sandbox_ready", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("sync readiness should not be used")))

    with pytest.raises(RuntimeError, match=rf"failed to become ready within {expected:g}s"):
        await provider._create_sandbox_async("thread-budget", "budget-async", user_id="user-budget")

    assert budgets == [expected]
    provider._backend.destroy.assert_called_once_with(unready_info)


def test_create_sandbox_refuses_to_wait_under_a_budget_that_is_not_a_deadline(tmp_path, monkeypatch):
    """A zero budget must not become 'no deadline': nothing is created and nothing waits."""
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider, _ = _make_unready_destroy_provider(tmp_path, sandbox_id="no-deadline", base_url="http://no-deadline", monkeypatch=monkeypatch, aio_mod=aio_mod)
    provider._config["ready_timeout"] = 0
    monkeypatch.setattr(aio_mod, "wait_for_sandbox_ready", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("must not wait")))

    with pytest.raises(ValueError, match="readiness budget"):
        provider._create_sandbox("thread-no-deadline", "no-deadline", user_id="user")

    provider._backend.create.assert_not_called()
    assert provider._starting == set()


def test_create_sandbox_owns_and_marks_the_container_for_the_whole_wait(tmp_path, monkeypatch):
    """Ownership is published and the starting mark held *before* the poller
    runs, and both are gone once the container is tracked as active.

    Registration used to be the first time the store heard of the container,
    so for the whole readiness budget it looked like an orphan. On the released
    profile that budget is one lease TTL, which is exactly the adoption grace.
    """
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider, info = _make_unready_destroy_provider(tmp_path, sandbox_id="owned-early", base_url="http://owned-early", monkeypatch=monkeypatch, aio_mod=aio_mod)
    monkeypatch.setattr(aio_mod, "AioSandbox", _TrackedSandbox)
    observed: dict[str, object] = {}

    def fake_ready(_url, *, timeout, **_kwargs):
        observed["owner"] = provider._ownership.owner("owned-early")
        with provider._lock:
            observed["starting"] = "owned-early" in provider._starting
        return True

    monkeypatch.setattr(aio_mod, "wait_for_sandbox_ready", fake_ready)

    assert provider._create_sandbox("thread-early", "owned-early", user_id="user-early") == "owned-early"

    assert observed == {"owner": provider._owner_id, "starting": True}
    assert "owned-early" in provider._sandboxes and "owned-early" not in provider._warm_pool
    assert provider._starting == set()
    assert provider._ownership.owner("owned-early") == provider._owner_id
    provider._backend.destroy.assert_not_called()


def test_create_sandbox_marks_the_container_before_the_backend_starts_it(tmp_path, monkeypatch):
    """The mark must precede ``docker run``: a reconciliation that lists the
    container in the instant after it exists and before the mark would adopt it."""
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider, info = _make_unready_destroy_provider(tmp_path, sandbox_id="early-mark", base_url="http://early-mark", monkeypatch=monkeypatch, aio_mod=aio_mod)
    seen: list[bool] = []

    def create_spy(*_args, **_kwargs):
        with provider._lock:
            seen.append("early-mark" in provider._starting)
        return info

    provider._backend.create.side_effect = create_spy
    monkeypatch.setattr(aio_mod, "wait_for_sandbox_ready", lambda *_a, **_k: False)

    with pytest.raises(RuntimeError, match="failed to become ready"):
        provider._create_sandbox("thread-mark", "early-mark", user_id="user-mark")

    assert seen == [True]
    assert provider._starting == set()


def test_reconciliation_during_the_wait_defers_the_starting_container(tmp_path, monkeypatch):
    """The idle checker's reconciliation fires while the create path is still
    polling. It must neither adopt the container (a dead warm entry when the
    wait then times out, or a double-tracked one when it succeeds) nor block
    the timeout destroy that follows.

    The memory store is the sharpest case: it has no adoption grace at all.
    """
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider, info = _make_unready_destroy_provider(tmp_path, sandbox_id="starting", base_url="http://starting", monkeypatch=monkeypatch, aio_mod=aio_mod)
    provider._unowned_since = {}
    provider._backend.list_running = MagicMock(return_value=[info])
    adopted_mid_wait: list[bool] = []

    def fake_ready(_url, *, timeout, **_kwargs):
        provider._reconcile_orphans()
        adopted_mid_wait.append("starting" in provider._warm_pool)
        return False

    monkeypatch.setattr(aio_mod, "wait_for_sandbox_ready", fake_ready)

    with pytest.raises(RuntimeError, match="failed to become ready"):
        provider._create_sandbox("thread-starting", "starting", user_id="user-starting")

    assert adopted_mid_wait == [False], "reconciliation adopted a container this instance was still waiting on"
    provider._backend.destroy.assert_called_once_with(info)
    assert "starting" not in provider._warm_pool and "starting" not in provider._sandboxes
    assert provider._starting == set() and provider._local_teardown == set()
    assert provider._ownership.owner("starting") is None, "the teardown lease must be released after the stop"


def test_reconciliation_still_adopts_a_container_whose_creator_is_gone(tmp_path, monkeypatch):
    """The mark is per process and per wait: once the create path has left,
    the same container is an ordinary orphan again (the crash-before-readiness
    case ``test_reconcile_adopts_unready_container_when_no_teardown_is_in_flight`` pins)."""
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider, info = _make_unready_destroy_provider(tmp_path, sandbox_id="left-behind", base_url="http://left-behind", monkeypatch=monkeypatch, aio_mod=aio_mod)
    provider._unowned_since = {}
    provider._backend.list_running = MagicMock(return_value=[info])
    provider._mark_starting("left-behind")
    provider._reconcile_orphans()
    assert "left-behind" not in provider._warm_pool
    provider._unmark_starting("left-behind")
    provider._reconcile_orphans()
    assert "left-behind" in provider._warm_pool


def test_lease_renewal_covers_a_container_still_in_its_readiness_wait(tmp_path, monkeypatch):
    """A wait longer than the lease TTL must not let the pre-readiness lease
    lapse, or a peer's reconciliation sees an orphan mid-start."""
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider, info = _make_unready_destroy_provider(tmp_path, sandbox_id="renewing", base_url="http://renewing", monkeypatch=monkeypatch, aio_mod=aio_mod)
    renewed: list[str] = []
    real_refresh = provider._refresh_ownership

    def refresh_spy(sandbox_id):
        renewed.append(sandbox_id)
        return real_refresh(sandbox_id)

    provider._refresh_ownership = refresh_spy

    def fake_ready(_url, *, timeout, **_kwargs):
        provider._renew_owned_leases()
        return False

    monkeypatch.setattr(aio_mod, "wait_for_sandbox_ready", fake_ready)

    with pytest.raises(RuntimeError, match="failed to become ready"):
        provider._create_sandbox("thread-renew", "renewing", user_id="user-renew")

    assert renewed == ["renewing"]
    provider._backend.destroy.assert_called_once_with(info)


def test_create_sandbox_fails_before_waiting_when_ownership_cannot_be_published(tmp_path, monkeypatch):
    """Fail closed, and fail early: a wait that cannot end in a registered
    sandbox is not started, and unknown ownership is not permission to stop."""
    from deerflow.community.aio_sandbox.ownership import OwnershipBackendError

    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider, info = _make_unready_destroy_provider(tmp_path, sandbox_id="store-down", base_url="http://store-down", monkeypatch=monkeypatch, aio_mod=aio_mod)
    provider._ownership = MagicMock()
    provider._ownership.take.side_effect = OwnershipBackendError("store down")
    provider._ownership.claim.side_effect = OwnershipBackendError("store still down")
    monkeypatch.setattr(aio_mod, "wait_for_sandbox_ready", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("must not wait for a sandbox it cannot own")))

    with pytest.raises(OwnershipBackendError, match="store down"):
        provider._create_sandbox("thread-down", "store-down", user_id="user-down")

    provider._backend.create.assert_called_once()
    provider._backend.destroy.assert_not_called()
    provider._ownership.claim.assert_called_once_with("store-down", for_destroy=True)
    assert provider._starting == set()
    assert "store-down" not in provider._sandboxes and "store-down" not in provider._warm_pool


@pytest.mark.anyio
async def test_create_sandbox_async_fails_before_waiting_when_ownership_cannot_be_published(tmp_path, monkeypatch):
    from deerflow.community.aio_sandbox.ownership import OwnershipBackendError

    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider, info = _make_unready_destroy_provider(tmp_path, sandbox_id="store-down-async", base_url="http://store-down-async", monkeypatch=monkeypatch, aio_mod=aio_mod)
    provider._ownership = MagicMock()
    provider._ownership.take.side_effect = OwnershipBackendError("store down")
    provider._ownership.claim.side_effect = OwnershipBackendError("store still down")

    async def must_not_wait(*_a, **_k):
        raise AssertionError("must not wait for a sandbox it cannot own")

    monkeypatch.setattr(aio_mod, "wait_for_sandbox_ready_async", must_not_wait)

    with pytest.raises(OwnershipBackendError, match="store down"):
        await provider._create_sandbox_async("thread-down", "store-down-async", user_id="user-down")

    provider._backend.destroy.assert_not_called()
    assert provider._starting == set()


def test_create_sandbox_fails_before_waiting_when_a_peer_is_destroying_the_id(tmp_path, monkeypatch):
    """A lingering ``del:`` marker refuses the pre-readiness take, and the
    container is left for ownership-fenced reconciliation, exactly as the
    post-readiness registration already did."""
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider, info = _make_unready_destroy_provider(tmp_path, sandbox_id="peer-del", base_url="http://peer-del", monkeypatch=monkeypatch, aio_mod=aio_mod)
    provider._ownership = MagicMock()
    provider._ownership.take.return_value = False
    provider._ownership.claim.return_value = False
    monkeypatch.setattr(aio_mod, "wait_for_sandbox_ready", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("must not wait")))

    with pytest.raises(aio_mod.SandboxBeingDestroyedError):
        provider._create_sandbox("thread-del", "peer-del", user_id="user-del")

    provider._backend.destroy.assert_not_called()
    assert provider._starting == set()


def test_unready_destroy_leaves_the_container_when_the_store_cannot_answer(tmp_path, monkeypatch):
    """The timeout path on an ownership outage: the container is ours in the
    store from before the wait, but a claim that raises is 'unknown', not
    'ours', so the stop is refused and reported."""
    from deerflow.community.aio_sandbox.ownership import OwnershipBackendError

    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider, info = _make_unready_destroy_provider(tmp_path, sandbox_id="claim-down", base_url="http://claim-down", monkeypatch=monkeypatch, aio_mod=aio_mod)
    real_claim = provider._ownership.claim

    def failing_claim(sandbox_id, *, for_destroy=False):
        if for_destroy:
            raise OwnershipBackendError("store down at teardown")
        return real_claim(sandbox_id, for_destroy=for_destroy)

    provider._ownership.claim = failing_claim
    monkeypatch.setattr(aio_mod, "wait_for_sandbox_ready", lambda *_a, **_k: False)

    with pytest.raises(RuntimeError, match="failed to become ready"):
        provider._create_sandbox("thread-claim", "claim-down", user_id="user-claim")

    provider._backend.destroy.assert_not_called()
    assert provider._starting == set() and provider._local_teardown == set()


@pytest.mark.anyio
async def test_cancelling_the_async_wait_rolls_the_container_back_under_the_fences(tmp_path, monkeypatch):
    """A cancelled acquisition must not leave a running, untracked container
    for a lease TTL. The rollback is the same ownership-fenced destroy the
    timeout path uses; the starting mark outlives it; the cancellation
    propagates."""
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider, info = _make_unready_destroy_provider(tmp_path, sandbox_id="cancelled", base_url="http://cancelled", monkeypatch=monkeypatch, aio_mod=aio_mod)
    entered = asyncio.Event()

    async def hanging_wait(_url, *, timeout, **_kwargs):
        entered.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(aio_mod, "wait_for_sandbox_ready_async", hanging_wait)
    snapshots: list[tuple[object, bool]] = []

    def destroy_spy(destroyed):
        snapshots.append((provider._ownership._leases.get(destroyed.sandbox_id), destroyed.sandbox_id in provider._starting))

    provider._backend.destroy.side_effect = destroy_spy

    task = asyncio.ensure_future(provider._create_sandbox_async("thread-cancel", "cancelled", user_id="user-cancel"))
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    provider._backend.destroy.assert_called_once_with(info)
    [(lease, still_marked)] = snapshots
    assert lease is not None and lease.owner_id == provider._owner_id and lease.destroying is True
    assert still_marked is True, "the starting mark must outlive the fenced destroy"
    assert provider._starting == set() and provider._local_teardown == set()
    assert "cancelled" not in provider._sandboxes and "cancelled" not in provider._warm_pool
    assert provider._ownership.owner("cancelled") is None


@pytest.mark.anyio
async def test_a_second_cancellation_does_not_interrupt_the_rollback(tmp_path, monkeypatch):
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider, info = _make_unready_destroy_provider(tmp_path, sandbox_id="cancelled-twice", base_url="http://cancelled-twice", monkeypatch=monkeypatch, aio_mod=aio_mod)
    entered = asyncio.Event()

    async def hanging_wait(_url, *, timeout, **_kwargs):
        entered.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(aio_mod, "wait_for_sandbox_ready_async", hanging_wait)
    destroying = threading.Event()
    release_destroy = threading.Event()

    def blocking_destroy(_destroyed):
        destroying.set()
        assert release_destroy.wait(timeout=5)

    provider._backend.destroy.side_effect = blocking_destroy

    task = asyncio.ensure_future(provider._create_sandbox_async("thread-twice", "cancelled-twice", user_id="user-twice"))
    await entered.wait()
    task.cancel()
    await asyncio.to_thread(destroying.wait, 5)
    task.cancel()  # again, while the fenced destroy is mid-stop
    await asyncio.sleep(0.05)
    assert not task.done(), "the rollback must be drained before the cancellation propagates"
    release_destroy.set()
    with pytest.raises(asyncio.CancelledError):
        await task

    provider._backend.destroy.assert_called_once_with(info)
    assert provider._starting == set() and provider._local_teardown == set()


@pytest.mark.anyio
async def test_cancelling_the_async_wait_leaves_a_peer_owned_container_alone(tmp_path, monkeypatch):
    """Cancellation rollback is fenced like every other reap: if a peer took
    the container over during the wait (a retried turn that discovered it),
    the stop is refused."""
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    provider, info = _make_unready_destroy_provider(tmp_path, sandbox_id="peer-took", base_url="http://peer-took", monkeypatch=monkeypatch, aio_mod=aio_mod)
    entered = asyncio.Event()

    async def hanging_wait(_url, *, timeout, **_kwargs):
        entered.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(aio_mod, "wait_for_sandbox_ready_async", hanging_wait)
    task = asyncio.ensure_future(provider._create_sandbox_async("thread-peer", "peer-took", user_id="user-peer"))
    await entered.wait()
    # A peer takes the lease mid-wait.
    provider._ownership.claim = lambda _sid, *, for_destroy=False: False
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    provider._backend.destroy.assert_not_called()
    assert provider._starting == set()


def test_get_thread_mounts_includes_the_persons_files_read_write(tmp_path, monkeypatch):
    """Every sandbox of one person mounts the same files directory at /mnt/user-data/files."""
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    paths = Paths(base_dir=tmp_path)
    monkeypatch.setattr(aio_mod, "get_paths", lambda: paths)
    monkeypatch.setattr(aio_mod, "get_effective_user_id", lambda: "default")

    first = {container: (host, ro) for host, container, ro in aio_mod.AioSandboxProvider._get_thread_mounts("thread-a", user_id="ou-user")}
    second = {container: (host, ro) for host, container, ro in aio_mod.AioSandboxProvider._get_thread_mounts("thread-b", user_id="ou-user")}
    other = {container: (host, ro) for host, container, ro in aio_mod.AioSandboxProvider._get_thread_mounts("thread-a", user_id="someone-else")}

    expected = str(tmp_path / "users" / "ou-user" / "files")
    assert first["/mnt/user-data/files"] == (expected, False)
    assert second["/mnt/user-data/files"] == (expected, False)
    assert other["/mnt/user-data/files"] == (str(tmp_path / "users" / "someone-else" / "files"), False)
    # Created ahead of the mount, writable by the sandbox uid like the thread directories.
    assert (tmp_path / "users" / "ou-user" / "files").is_dir()


def _remote_provider_with_real_destroy(tmp_path, sandbox_id, identity, *, outcome):
    """A provider whose ``destroy`` is the real one, over a backend it can fake.

    The fake in the other helper replaces the bound method, so nothing reaches
    `_destroy_tracked`, the ownership claim, the quarantine, or the raise the
    real path produces. This one fakes only the backend.
    """
    from deerflow.community.aio_sandbox.backend import DestroyOutcome
    from deerflow.community.aio_sandbox.remote_backend import RemoteSandboxBackend

    provider, _sandbox, _aio_mod = _make_provider_with_active_sandbox(tmp_path, sandbox_id)
    provider._thread_sandboxes[identity] = sandbox_id
    provider._active_sandbox_identity[sandbox_id] = identity
    provider._accepted_only_sandbox_ids = {sandbox_id}
    backend = MagicMock(spec=RemoteSandboxBackend)
    backend.destroy.return_value = outcome if isinstance(outcome, DestroyOutcome) else None
    provider._backend = backend
    return provider


def _provider_holding_for_pat_and_sam(tmp_path):
    """Pat has a sandbox in a turn and one parked; Sam has one parked."""
    provider, sandbox, aio_mod = _make_provider_with_active_sandbox(tmp_path, "sb-pat-active")
    provider._active_sandbox_identity = {"sb-pat-active": ("pat", "thread-1")}
    for sandbox_id, identity in (("sb-pat-warm", ("pat", "thread-2")), ("sb-sam-warm", ("sam", "thread-3"))):
        provider._warm_pool[sandbox_id] = (aio_mod.SandboxInfo(sandbox_id=sandbox_id, sandbox_url="http://sandbox-host"), time.time())
        provider._warm_pool_identity[sandbox_id] = identity
    return provider, aio_mod


def test_a_turn_that_ends_for_an_owner_still_on_parks_its_sandbox_as_before(tmp_path):
    provider, _ = _provider_holding_for_pat_and_sam(tmp_path)
    provider.release("sb-pat-active")
    assert "sb-pat-active" in provider._warm_pool
    provider._backend.destroy.assert_not_called()


def test_get_extra_mounts_provisioner_payload_has_unique_container_paths(tmp_path, monkeypatch, provisioner_module):
    """Full AIO mount composition must not send duplicate paths to provisioner."""
    aio_mod = importlib.import_module("deerflow.community.aio_sandbox.aio_sandbox_provider")
    lark_cli = importlib.import_module("deerflow.integrations.lark_cli")
    remote_backend = importlib.import_module("deerflow.community.aio_sandbox.remote_backend")
    skills_root = tmp_path / "skills"
    (skills_root / "public").mkdir(parents=True)
    home = tmp_path / "home"
    config = SimpleNamespace(
        skills=SimpleNamespace(
            get_skills_path=lambda: skills_root,
            container_path="/mnt/skills",
        )
    )
    runtime_dir = home / "integrations" / "lark-cli" / "sandbox-cli"
    runtime_dir.mkdir(parents=True)

    monkeypatch.setattr(aio_mod, "get_app_config", lambda: config)
    monkeypatch.setattr(aio_mod, "get_paths", lambda: Paths(base_dir=home))
    monkeypatch.setattr(aio_mod, "get_effective_user_id", lambda: "default")
    monkeypatch.setattr(remote_backend, "user_should_see_legacy_skills", lambda *_args, **_kwargs: False)

    provider = _make_provider(tmp_path)
    provider._config["skills_container_path"] = config.skills.container_path
    mounts = provider._get_extra_mounts("thread-1", user_id="alice")
    container_paths = [container for _host, container, _read_only in mounts]

    assert len(container_paths) == len(set(container_paths))
    assert "/mnt/skills/custom" in container_paths
    assert "/mnt/skills/integrations" in container_paths
    assert lark_cli.LARK_CLI_SANDBOX_CONFIG_DIR in container_paths
    assert lark_cli.LARK_CLI_SANDBOX_LOCKS_DIR in container_paths
    assert lark_cli.LARK_CLI_SANDBOX_DATA_DIR in container_paths
    assert lark_cli.LARK_CLI_SANDBOX_RUNTIME_DIR in container_paths

    payload = remote_backend._provisioner_extra_mounts_payload(mounts)
    payload_paths = [str(item["container_path"]) for item in payload]
    assert len(payload_paths) == len(set(payload_paths))
    assert payload_paths.index(lark_cli.LARK_CLI_SANDBOX_CONFIG_DIR) < payload_paths.index(lark_cli.LARK_CLI_SANDBOX_LOCKS_DIR)

    provisioner_module.DEER_FLOW_HOST_BASE_DIR = str(home)
    validated = provisioner_module._validated_extra_mounts([provisioner_module.ExtraMount(**item) for item in payload])
    validated_paths = [mount.container_path for mount in validated]

    assert len(validated_paths) == len(set(validated_paths))
    assert set(validated_paths) == {
        "/mnt/acp-workspace",
        "/mnt/skills/public",
        "/mnt/skills/custom",
        "/mnt/skills/legacy",
        "/mnt/skills/integrations",
        lark_cli.LARK_CLI_SANDBOX_CONFIG_DIR,
        lark_cli.LARK_CLI_SANDBOX_LOCKS_DIR,
        lark_cli.LARK_CLI_SANDBOX_DATA_DIR,
        lark_cli.LARK_CLI_SANDBOX_RUNTIME_DIR,
    }


@pytest.mark.parametrize("parked", [False, True])
@pytest.mark.parametrize("failure", ["timeout", "pending", "terminating", "unknown", "service-missing", "changed-endpoint"])
def test_uncertain_remote_liveness_refuses_reuse_and_replacement(tmp_path, monkeypatch, parked, failure):
    import requests

    sid = "sandbox-evicted"
    provider, _, mod = _make_provider_with_active_sandbox(tmp_path, sid)
    info = provider._sandbox_infos[sid]
    info.container_id = "old-pod"
    identity = ("alice", "thread-evicted")
    provider._active_sandbox_identity[sid] = identity
    provider._thread_sandboxes[identity] = sid
    provider._backend = mod.RemoteSandboxBackend("http://provisioner:8002")
    monkeypatch.setattr(provider, "_lark_integration_active", lambda *_args: False)
    calls = []

    def get(url, **kwargs):
        calls.append(url)
        if len(calls) > 1:
            if failure == "timeout":
                raise requests.Timeout("timeout")
            if failure == "service-missing":
                return SimpleNamespace(status_code=404)
        payload = {
            "sandbox_id": sid,
            "container_id": info.container_id,
            "sandbox_url": info.sandbox_url if failure != "changed-endpoint" else "http://other",
            "status": {"pending": "Pending", "terminating": "Terminating", "unknown": "Unknown"}.get(failure, "Running"),
            "thread_data_directory": identity[1],
            "thread_storage_root_qualified": True,
        }
        return SimpleNamespace(status_code=200, ok=True, json=lambda: payload, raise_for_status=lambda: None)

    monkeypatch.setattr(requests, "get", get)
    destroy = MagicMock()
    monkeypatch.setattr(provider._backend, "destroy", destroy)
    try:
        if parked:
            provider.release(sid)
        with pytest.raises((RuntimeError, mod.SandboxRecoveryDeferredError), match="(verif|attest|ready)"):
            if parked:
                provider._reclaim_warm_pool_sandbox(identity[1], sid, user_id=identity[0])
            else:
                provider._reuse_in_process_sandbox(identity[1], user_id=identity[0])
        assert sid in (provider._warm_pool if parked else provider._sandboxes)
        destroy.assert_not_called()
    finally:
        provider.reset()
        provider._ownership.close()


@pytest.mark.parametrize("found", ["active", "parked", "after-restart"])
@pytest.mark.parametrize("phase", ["Failed", "Succeeded", "crash-loop"])
def test_an_ended_remote_pod_is_removed_so_the_conversation_can_go_on(tmp_path, monkeypatch, found, phase):
    """An evicted Pod keeps its UID and never runs again: waiting for it would block the conversation for good."""
    import requests

    sid, identity = "sandbox-ended", ("alice", "thread-ended")
    provider, _, mod = _make_provider_with_active_sandbox(tmp_path, sid)
    info = provider._sandbox_infos[sid]
    info.container_id = "ended-pod"
    provider._active_sandbox_identity[sid] = identity
    provider._thread_sandboxes[identity] = sid
    provider._backend = mod.RemoteSandboxBackend("http://provisioner:8002")
    monkeypatch.setattr(provider, "_lark_integration_active", lambda *_args: False)
    monkeypatch.setattr(provider, "_adoptable_after_grace", lambda *_args: True)
    payload = {
        "sandbox_id": sid,
        "container_id": "ended-pod",
        "sandbox_url": info.sandbox_url,
        "status": "Running" if phase == "crash-loop" else phase,
        "sandbox_crash_looping": phase == "crash-loop",
        "thread_data_directory": identity[1],
        "thread_storage_root_qualified": True,
    }
    monkeypatch.setattr(requests, "get", lambda url, **_kwargs: SimpleNamespace(status_code=200, ok=True, json=lambda: payload, raise_for_status=lambda: None))
    deleted = []
    monkeypatch.setattr(requests, "delete", lambda url, **kwargs: deleted.append(kwargs["params"]["pod_uid"]) or SimpleNamespace(status_code=200))
    try:
        if found == "active":
            assert provider._reuse_in_process_sandbox(identity[1], user_id=identity[0]) is None
        elif found == "parked":
            provider.release(sid)
            assert provider._reclaim_warm_pool_sandbox(identity[1], sid, user_id=identity[0]) is None
        else:
            provider._remove_tracked_sandbox(sid)
            observed = provider._discover_thread_sandbox(identity[1], sid, user_id=identity[0])
            assert observed.requires_replacement and provider._replace_incompatible_sandbox(observed, time.time())
        assert deleted == ["ended-pod"]
        assert sid not in provider._sandboxes and sid not in provider._warm_pool
    finally:
        provider.reset()
        provider._ownership.close()


def test_making_room_removes_one_remote_sandbox_even_while_its_pod_is_stopping(tmp_path, monkeypatch):
    import requests

    provider, _, mod = _make_provider_with_active_sandbox(tmp_path, "sandbox-active")
    provider._backend = mod.RemoteSandboxBackend("http://provisioner:8002")
    provider._warm_pool = {name: (mod.SandboxInfo(name, "http://sandbox", container_id=f"{name}-pod"), age) for age, name in enumerate(["oldest", "middle", "newest"])}
    deleted = []
    monkeypatch.setattr(requests, "delete", lambda url, **kwargs: deleted.append(kwargs["params"]["pod_uid"]) or SimpleNamespace(status_code=200))
    monkeypatch.setattr(provider._backend, "is_absent", lambda _sid: False)
    try:
        assert provider._evict_oldest_warm() == "oldest"
        assert deleted == ["oldest-pod"]
        assert set(provider._warm_pool) == {"middle", "newest"}
    finally:
        provider.reset()
        provider._ownership.close()


@pytest.mark.parametrize("source", ["policy", "cleanup", "old-client"])
def test_broad_remote_quarantine_cannot_authorize_a_generation(tmp_path, monkeypatch, source):
    from deerflow.community.aio_sandbox.quarantine import SandboxQuarantine

    sid = "sandbox-evicted"
    provider, _, mod = _make_provider_with_active_sandbox(tmp_path, sid)
    old = provider._sandbox_infos[sid]
    old.container_id = "old-pod"
    provider._backend = mod.RemoteSandboxBackend("http://provisioner:8002")
    replacement = mod.SandboxInfo(sid, "http://sandbox", container_id="new-pod")
    store = provider._quarantine = SandboxQuarantine(tmp_path / "quarantine", "provisioner")
    if source == "old-client":
        store.mark(old)
        store.mark(replacement)
        provider._cleanup_retry_ids = {sid}
    else:
        store.mark(mod.SandboxInfo(sid, ""))
    monkeypatch.setattr(provider._backend, "inspect_runtime", lambda _sid: replacement)
    monkeypatch.setattr(provider, "_lark_integration_active", lambda *_args: False)
    destroy = MagicMock()
    monkeypatch.setattr(provider._backend, "destroy", destroy)
    try:
        with pytest.raises(mod.SandboxPolicyReplacementDeferredError):
            if source == "policy":
                provider._check_sandbox_reuse_policy(replacement, "alice")
            elif source == "cleanup":
                provider._complete_quarantined_teardown(sid, store, retire_replaced=True)
            else:
                provider.destroy(sid)
        destroy.assert_not_called()
        assert store.contains(replacement)
    finally:
        provider.reset()
        provider._ownership.close()
