import ast
import json
import logging
import os
import socket
import subprocess
import sys
import time
import traceback
from pathlib import Path
from types import SimpleNamespace

import pytest

from deerflow.community.aio_sandbox import backend as _backend_mod
from deerflow.community.aio_sandbox import local_backend as local_backend_module
from deerflow.community.aio_sandbox.local_backend import (
    LocalContainerBackend,
    _ContainerInspection,
    _docker_server_is_desktop,
    _format_container_command_for_log,
    _format_container_mount,
    _NetworkInspection,
    _redact_container_command_for_log,
    _resolve_docker_bind_host,
)
from deerflow.community.aio_sandbox.sandbox_info import SandboxInfo
from deerflow.utils.network import get_free_port, release_port


def test_sandbox_info_does_not_serialize_or_repr_relay_credentials():
    info = SandboxInfo(
        sandbox_id="sandbox-id",
        sandbox_url="http://localhost:8080",
        request_headers={"X-DeerFlow-Relay-Token": "secret-token"},
        requires_replacement=True,
    )

    assert "request_headers" not in info.to_dict()
    assert "requires_replacement" not in info.to_dict()
    assert "secret-token" not in repr(info)


def test_format_container_mount_uses_mount_syntax_for_docker_windows_paths():
    args = _format_container_mount("docker", "D:/deer-flow/backend/.deer-flow/threads", "/mnt/threads", False)

    assert args == [
        "--mount",
        "type=bind,src=D:/deer-flow/backend/.deer-flow/threads,dst=/mnt/threads",
    ]


def test_format_container_mount_marks_docker_readonly_mounts():
    args = _format_container_mount("docker", "/host/path", "/mnt/path", True)

    assert args == [
        "--mount",
        "type=bind,src=/host/path,dst=/mnt/path,readonly",
    ]


def test_format_container_mount_keeps_volume_syntax_for_apple_container():
    args = _format_container_mount("container", "/host/path", "/mnt/path", True)

    assert args == [
        "-v",
        "/host/path:/mnt/path:ro",
    ]


def test_redact_container_command_for_log_redacts_env_values():
    redacted = _redact_container_command_for_log(
        [
            "docker",
            "run",
            "-e",
            "API_KEY=secret-value",
            "--env=TOKEN=token-value",
            "--name",
            "sandbox",
            "image",
        ]
    )

    assert "API_KEY=<redacted>" in redacted
    assert "--env=TOKEN=<redacted>" in redacted
    assert "secret-value" not in " ".join(redacted)
    assert "token-value" not in " ".join(redacted)


def test_redact_container_command_for_log_keeps_inherited_env_names():
    redacted = _redact_container_command_for_log(
        [
            "docker",
            "run",
            "-e",
            "API_KEY",
            "--env=TOKEN",
            "--name",
            "sandbox",
            "image",
        ]
    )

    assert redacted == [
        "docker",
        "run",
        "-e",
        "API_KEY",
        "--env=TOKEN",
        "--name",
        "sandbox",
        "image",
    ]


def test_format_container_command_for_log_uses_windows_quoting(monkeypatch):
    monkeypatch.setattr(os, "name", "nt")

    command = _format_container_command_for_log(["docker", "run", "--name", "sandbox one", "image"])

    assert command == 'docker run --name "sandbox one" image'


def test_start_container_logs_redacted_env_values(monkeypatch, caplog):
    backend = LocalContainerBackend(
        image="sandbox:latest",
        base_port=8080,
        container_prefix="sandbox",
        config_mounts=[],
        environment={"API_KEY": "secret-value", "NORMAL": "visible-value"},
    )
    monkeypatch.setattr(backend, "_runtime", "docker")

    captured_cmd: list[str] = []

    def fake_run(cmd, **kwargs):
        captured_cmd.extend(cmd)
        return SimpleNamespace(stdout="container-id\n", stderr="", returncode=0)

    monkeypatch.setattr("subprocess.run", fake_run)

    with caplog.at_level(logging.INFO, logger="deerflow.community.aio_sandbox.local_backend"):
        backend._start_container("sandbox-test", 18080)

    joined_cmd = " ".join(captured_cmd)
    assert "API_KEY=secret-value" in joined_cmd
    assert "NORMAL=visible-value" in joined_cmd

    log_output = "\n".join(record.getMessage() for record in caplog.records)
    assert "API_KEY=<redacted>" in log_output
    assert "NORMAL=<redacted>" in log_output
    assert "secret-value" not in log_output
    assert "visible-value" not in log_output


def test_restricted_network_requires_docker_engine_28(monkeypatch):
    monkeypatch.setattr(LocalContainerBackend, "_detect_runtime", lambda _self: "docker")
    monkeypatch.setattr(
        "subprocess.run",
        lambda *_args, **_kwargs: SimpleNamespace(stdout="27.5.1\n", stderr="", returncode=0),
    )

    with pytest.raises(RuntimeError, match="Docker Engine 28 or newer"):
        LocalContainerBackend(
            image="sandbox:latest",
            base_port=8080,
            container_prefix="sandbox",
            config_mounts=[],
            environment={},
            network_config={"mode": "isolated"},
        )


@pytest.mark.parametrize(
    ("operating_system", "expected"),
    [
        ('"Docker Desktop"', True),
        ('"OrbStack"', False),
        ('"Ubuntu 24.04.3 LTS"', False),
    ],
)
def test_docker_desktop_detection_uses_daemon_operating_system(monkeypatch, operating_system, expected):
    backend = LocalContainerBackend(
        image="sandbox:latest",
        base_port=8080,
        container_prefix="sandbox",
        config_mounts=[],
        environment={},
    )

    def fake_run(cmd, **_kwargs):
        assert cmd == ["docker", "info", "--format", "{{json .OperatingSystem}}"]
        return SimpleNamespace(stdout=operating_system, stderr="", returncode=0)

    _docker_server_is_desktop.cache_clear()
    monkeypatch.setattr("subprocess.run", fake_run)

    try:
        assert backend._docker_server_is_desktop() is expected
    finally:
        _docker_server_is_desktop.cache_clear()


def test_docker_desktop_detection_retries_after_transient_failure(monkeypatch):
    """A transient probe failure is not cached; subsequent call can detect Desktop."""
    attempts = 0

    def fake_run(cmd, **_kwargs):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return SimpleNamespace(stdout="", stderr="daemon starting", returncode=1)
        return SimpleNamespace(stdout='"Docker Desktop"', stderr="", returncode=0)

    _docker_server_is_desktop.cache_clear()
    monkeypatch.setattr("subprocess.run", fake_run)

    try:
        assert _docker_server_is_desktop() is False
        assert _docker_server_is_desktop() is True
        assert _docker_server_is_desktop() is True
        assert attempts == 2
    finally:
        _docker_server_is_desktop.cache_clear()


def test_darwin_open_keeps_docker_to_reconcile_restricted_sandbox(monkeypatch):
    commands: list[list[str]] = []

    def fake_run(cmd, **_kwargs):
        commands.append(cmd)
        if cmd[:2] == ["docker", "ps"]:
            return SimpleNamespace(stdout="sandbox-transition\n", stderr="", returncode=0)
        if cmd == ["container", "--version"]:
            return SimpleNamespace(stdout="container 0.7.0\n", stderr="", returncode=0)
        raise AssertionError(f"unexpected command: {cmd}")

    monkeypatch.setattr("deerflow.community.aio_sandbox.local_backend.platform.system", lambda: "Darwin")
    monkeypatch.setattr("subprocess.run", fake_run)

    backend = LocalContainerBackend(
        image="sandbox:latest",
        base_port=8080,
        container_prefix="sandbox",
        config_mounts=[],
        environment={},
        network_config={"mode": "open"},
    )
    monkeypatch.setattr(
        backend,
        "_batch_inspect",
        lambda _names, **_kwargs: {
            "sandbox-transition": _ContainerInspection(
                1.0,
                None,
                {
                    "deerflow.role": "sandbox",
                    "deerflow.sandbox_id": "transition",
                    "deerflow.network_mode": "allowlist",
                },
                "sandbox:latest",
                frozenset({"deer-flow-sandbox-net-old"}),
            )
        },
    )

    infos = backend.list_running()

    assert backend.runtime == "docker"
    assert [info.sandbox_id for info in infos] == ["transition"]
    assert infos[0].requires_replacement is True
    assert ["container", "--version"] in commands
    assert any("label=deerflow.role=sandbox" in command for command in commands)


def test_darwin_open_uses_apple_container_without_managed_docker_sandboxes(monkeypatch):
    commands: list[list[str]] = []

    def fake_run(cmd, **_kwargs):
        commands.append(cmd)
        if cmd == ["container", "--version"]:
            return SimpleNamespace(stdout="container 0.7.0\n", stderr="", returncode=0)
        if cmd[:2] == ["docker", "ps"]:
            return SimpleNamespace(stdout="other-sandbox-collision\n", stderr="", returncode=0)
        raise AssertionError(f"unexpected command: {cmd}")

    monkeypatch.setattr("deerflow.community.aio_sandbox.local_backend.platform.system", lambda: "Darwin")
    monkeypatch.setattr("subprocess.run", fake_run)

    backend = LocalContainerBackend(
        image="sandbox:latest",
        base_port=8080,
        container_prefix="sandbox",
        config_mounts=[],
        environment={},
        network_config={"mode": "open"},
    )

    assert backend.runtime == "container"
    assert any("label=deerflow.role=sandbox" in command for command in commands)


def _restricted_backend() -> LocalContainerBackend:
    backend = LocalContainerBackend(
        image="sandbox:latest",
        base_port=8080,
        container_prefix="sandbox",
        config_mounts=[],
        environment={},
    )
    backend._runtime = "docker"
    backend._network_mode = "allowlist"
    backend._network_config = {
        "mode": "allowlist",
        "allow_domains": ["pypi.org", "files.pythonhosted.org"],
        "approval": "prompt",
        "temporary_grant_ttl": 300,
        "proxy_image": "proxy:latest",
    }
    return backend


def test_network_policy_digest_is_canonical_and_covers_effective_policy():
    backend = _restricted_backend()
    original = backend._network_policy_digest()

    backend._network_config["allow_domains"] = ["files.pythonhosted.org", "pypi.org"]
    assert backend._network_policy_digest() == original

    backend._network_config["allow_domains"] = ["pypi.org"]
    assert backend._network_policy_digest() != original


def test_open_create_labels_sandbox_identity_and_mode(monkeypatch):
    backend = _backend_for_inspect_tests()
    captured: dict[str, object] = {}

    def fake_start(*_args, **kwargs):
        captured.update(kwargs)
        return "container-id"

    monkeypatch.setattr(backend, "_start_container", fake_start)
    monkeypatch.setattr("deerflow.community.aio_sandbox.local_backend.get_free_port", lambda start_port=None: 18080)

    backend.create(thread_id="thread", sandbox_id="labelled-open")

    labels = captured["labels"]
    # The per-start token identifies this exact start to a later reconcile.
    start_token = labels.pop("deerflow.start_token")
    assert labels == {
        "deerflow.sandbox_id": "labelled-open",
        "deerflow.role": "sandbox",
        "deerflow.network_mode": "open",
    }
    assert len(start_token) == 32


def test_create_internal_network_isolates_both_gateway_families_and_labels_policy(monkeypatch):
    backend = _restricted_backend()
    commands: list[list[str]] = []
    monkeypatch.setattr(backend, "_inspect_network", lambda _name: None)

    def fake_run(cmd, **_kwargs):
        commands.append(cmd)
        return SimpleNamespace(stdout="network-id\n", stderr="", returncode=0)

    monkeypatch.setattr("subprocess.run", fake_run)
    backend._create_internal_network("sandbox-network", "sandbox-id")

    create = commands[0]
    assert "com.docker.network.bridge.gateway_mode_ipv4=isolated" in create
    assert "com.docker.network.bridge.gateway_mode_ipv6=isolated" in create
    assert f"deerflow.network_policy_digest={backend._network_policy_digest()}" in create


def test_create_egress_network_is_per_sandbox_and_disables_inter_container_traffic(monkeypatch):
    backend = _restricted_backend()
    commands: list[list[str]] = []
    monkeypatch.setattr(backend, "_inspect_network", lambda _name: None)

    def fake_run(cmd, **_kwargs):
        commands.append(cmd)
        return SimpleNamespace(stdout="network-id\n", stderr="", returncode=0)

    monkeypatch.setattr("subprocess.run", fake_run)
    backend._create_egress_network("sandbox-egress", "sandbox-id")

    create = commands[0]
    assert "--internal" not in create
    assert "com.docker.network.bridge.enable_icc=false" in create
    assert "deerflow.role=egress-network" in create
    assert f"deerflow.network_policy_digest={backend._network_policy_digest()}" in create


def test_restricted_resource_status_requires_matching_policy_image_and_network():
    backend = _restricted_backend()
    sandbox_id = "existing"
    container_name = "sandbox-existing"
    proxy_name, network_name = backend._resource_names(sandbox_id)
    egress_network_name = backend._egress_network_name(sandbox_id)
    inspections = {
        container_name: _ContainerInspection(
            created_at=1.0,
            host_port=None,
            labels=backend._restricted_labels(sandbox_id, "sandbox"),
            image="sandbox:latest",
            networks=frozenset({network_name}),
        ),
        proxy_name: _ContainerInspection(
            created_at=1.0,
            host_port=18080,
            labels=backend._restricted_labels(sandbox_id, "network-proxy"),
            image="proxy:latest",
            networks=frozenset({egress_network_name, network_name}),
            relay_token="test-relay-token-that-is-at-least-32-bytes",
        ),
    }
    network = _NetworkInspection(
        driver="bridge",
        internal=True,
        labels=backend._restricted_labels(sandbox_id, "network"),
        options={
            "com.docker.network.bridge.gateway_mode_ipv4": "isolated",
            "com.docker.network.bridge.gateway_mode_ipv6": "isolated",
        },
    )
    egress_network = _NetworkInspection(
        driver="bridge",
        internal=False,
        labels=backend._restricted_labels(sandbox_id, "egress-network"),
        options={"com.docker.network.bridge.enable_icc": "false"},
    )
    backend._inspect_network = lambda name: network if name == network_name else egress_network

    assert backend._restricted_resources_status(sandbox_id, inspections=inspections) == "compatible"

    compatible_proxy = inspections[proxy_name]
    inspections[proxy_name] = _ContainerInspection(
        created_at=compatible_proxy.created_at,
        host_port=compatible_proxy.host_port,
        labels=compatible_proxy.labels,
        image=compatible_proxy.image,
        networks=compatible_proxy.networks,
    )
    assert backend._restricted_resources_status(sandbox_id, inspections=inspections) == "mismatch"
    inspections[proxy_name] = compatible_proxy

    egress_network = _NetworkInspection(
        driver="bridge",
        internal=False,
        labels=backend._restricted_labels(sandbox_id, "egress-network"),
        options={"com.docker.network.bridge.enable_icc": "true"},
    )
    assert backend._restricted_resources_status(sandbox_id, inspections=inspections) == "mismatch"

    egress_network = _NetworkInspection(
        driver="bridge",
        internal=False,
        labels=backend._restricted_labels(sandbox_id, "egress-network"),
        options={"com.docker.network.bridge.enable_icc": "false"},
    )
    inspections[proxy_name] = _ContainerInspection(
        created_at=1.0,
        host_port=18080,
        labels={**backend._restricted_labels(sandbox_id, "network-proxy"), "deerflow.network_policy_digest": "stale"},
        image="proxy:latest",
        networks=frozenset({egress_network_name, network_name}),
        relay_token="test-relay-token-that-is-at-least-32-bytes",
    )
    assert backend._restricted_resources_status(sandbox_id, inspections=inspections) == "mismatch"


def test_restricted_sandbox_has_no_published_port_and_forces_proxy_env(monkeypatch):
    backend = LocalContainerBackend(
        image="sandbox:latest",
        base_port=8080,
        container_prefix="sandbox",
        config_mounts=[],
        environment={"HTTP_PROXY": "http://operator-proxy:3128"},
    )
    monkeypatch.setattr(backend, "_runtime", "docker")
    captured_cmd: list[str] = []

    def fake_run(cmd, **kwargs):
        captured_cmd.extend(cmd)
        return SimpleNamespace(stdout="container-id\n", stderr="", returncode=0)

    monkeypatch.setattr("subprocess.run", fake_run)
    backend._start_container(
        "sandbox-test",
        18080,
        network_override="deer-flow-sandbox-net-test",
        publish_port=False,
        extra_environment={"HTTP_PROXY": "http://deer-flow-netproxy-test:3128"},
    )

    assert "-p" not in captured_cmd
    assert captured_cmd[captured_cmd.index("--network") + 1] == "deer-flow-sandbox-net-test"
    proxy_values = [captured_cmd[index + 1] for index, value in enumerate(captured_cmd) if value == "-e" and captured_cmd[index + 1].startswith("HTTP_PROXY=")]
    assert proxy_values[-1] == "HTTP_PROXY=http://deer-flow-netproxy-test:3128"


def test_restricted_start_pins_the_proxy_name_in_the_sandbox_hosts_file(monkeypatch):
    """A sandbox under its own network stack (gVisor) cannot use Docker's
    embedded DNS, so the proxy name it is told to use must also resolve from
    /etc/hosts with the address Docker assigned on the internal network."""
    backend = LocalContainerBackend(
        image="sandbox:latest",
        base_port=8080,
        container_prefix="sandbox",
        config_mounts=[],
        environment={},
    )
    backend._network_mode = "allowlist"
    backend._network_config = {"mode": "allowlist", "allow_domains": [], "approval": "prompt", "proxy_image": "proxy:latest"}
    monkeypatch.setattr(backend, "_restricted_resources_status", lambda *_args, **_kwargs: "missing")
    monkeypatch.setattr(backend, "_create_internal_network", lambda *_args: None)
    monkeypatch.setattr(backend, "_create_egress_network", lambda *_args: None)
    monkeypatch.setattr(backend, "_start_network_proxy", lambda *_args, **_kwargs: "172.24.0.2")
    captured: dict[str, object] = {}

    def fake_start(container_name, port, extra_mounts, **kwargs):
        captured.update(kwargs)
        return "container-id"

    monkeypatch.setattr(backend, "_start_container", fake_start)

    backend._start_restricted_sandbox("sandbox-id", "sandbox-name", 18080, None, config_mount_exclusion_root=None, relay_token="test-relay-token")

    proxy_name, _ = backend._resource_names("sandbox-id")
    assert captured["extra_hosts"] == {proxy_name: "172.24.0.2"}
    assert captured["extra_environment"]["HTTPS_PROXY"] == f"http://{proxy_name}:3128"


def test_start_container_emits_add_host_entries_for_docker_only(monkeypatch):
    backend = LocalContainerBackend(
        image="sandbox:latest",
        base_port=8080,
        container_prefix="sandbox",
        config_mounts=[],
        environment={},
    )
    _clear_hardening_env(monkeypatch)
    captured_cmd: list[str] = []

    def fake_run(cmd, **_kwargs):
        captured_cmd.extend(cmd)
        return SimpleNamespace(stdout="container-id\n", stderr="", returncode=0)

    monkeypatch.setattr("subprocess.run", fake_run)
    backend._start_container("sandbox-test", 18080, extra_hosts={"proxy-name": "172.24.0.2"})
    assert captured_cmd[captured_cmd.index("--add-host") + 1] == "proxy-name:172.24.0.2"

    captured_cmd.clear()
    monkeypatch.setattr(backend, "_runtime", "container")
    backend._start_container("sandbox-test", 18080, extra_hosts={"proxy-name": "172.24.0.2"})
    assert "--add-host" not in captured_cmd


def test_start_network_proxy_returns_its_internal_network_address(monkeypatch):
    backend = LocalContainerBackend(
        image="sandbox:latest",
        base_port=8080,
        container_prefix="sandbox",
        config_mounts=[],
        environment={},
    )
    backend._network_mode = "allowlist"
    backend._network_config = {"mode": "allowlist", "allow_domains": [], "approval": "prompt", "proxy_image": "proxy:latest"}
    commands: list[list[str]] = []

    def fake_run(cmd, **_kwargs):
        commands.append(cmd)
        if cmd[:2] == ["docker", "inspect"]:
            assert "network-name" in cmd[3]
            return SimpleNamespace(stdout="172.24.0.2\n", stderr="", returncode=0)
        return SimpleNamespace(stdout="proxy-id\n", stderr="", returncode=0)

    monkeypatch.setattr("subprocess.run", fake_run)

    address = backend._start_network_proxy("proxy-name", "network-name", "egress-network-name", "sandbox-name", 18080, "sandbox-id", "test-relay-token")

    assert address == "172.24.0.2"
    assert commands[-1][:2] == ["docker", "inspect"] and commands[-1][-1] == "proxy-name"


def test_proxy_create_timeout_does_not_carry_the_relay_token(monkeypatch):
    backend = LocalContainerBackend(image="sandbox:latest", base_port=8080, container_prefix="sandbox", config_mounts=[], environment={})
    backend._runtime = "docker"
    backend._network_config = {"mode": "allowlist", "allow_domains": [], "approval": "prompt", "proxy_image": "proxy:latest"}

    def hang(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd, kwargs["timeout"], output="test-relay-token", stderr="test-relay-token")

    monkeypatch.setattr("subprocess.run", hang)
    with pytest.raises(subprocess.TimeoutExpired) as timeout:
        backend._start_network_proxy("proxy-name", "network-name", "egress-network-name", "sandbox-name", 18080, "sandbox-id", "test-relay-token")
    assert "test-relay-token" not in f"{timeout.value} {timeout.value.args} {timeout.value.output} {timeout.value.stderr}"
    assert timeout.value.cmd == ["docker", "create"]


def test_container_network_address_reports_inspect_failures_as_none(monkeypatch):
    backend = LocalContainerBackend(
        image="sandbox:latest",
        base_port=8080,
        container_prefix="sandbox",
        config_mounts=[],
        environment={},
    )
    monkeypatch.setattr("subprocess.run", lambda *_args, **_kwargs: SimpleNamespace(stdout="not-an-address\n", stderr="", returncode=0))
    assert backend._container_network_address("proxy-name", "network-name") is None
    monkeypatch.setattr("subprocess.run", lambda *_args, **_kwargs: SimpleNamespace(stdout="", stderr="No such object", returncode=1))
    assert backend._container_network_address("proxy-name", "network-name") is None


def test_restricted_start_refuses_a_proxy_without_an_address_and_tears_down(monkeypatch):
    backend = LocalContainerBackend(
        image="sandbox:latest",
        base_port=8080,
        container_prefix="sandbox",
        config_mounts=[],
        environment={},
    )
    backend._network_mode = "allowlist"
    monkeypatch.setattr(backend, "_restricted_resources_status", lambda _sandbox_id: "missing")
    monkeypatch.setattr(backend, "_create_internal_network", lambda *_args: None)
    monkeypatch.setattr(backend, "_create_egress_network", lambda *_args: None)
    monkeypatch.setattr(backend, "_start_network_proxy", lambda *_args, **_kwargs: None)
    started: list[str] = []
    monkeypatch.setattr(backend, "_start_container", lambda *_args, **_kwargs: started.append("started") or "container-id")
    cleaned: list[str] = []
    monkeypatch.setattr(backend, "_cleanup_restricted_resources", lambda sandbox_id, **_kwargs: cleaned.append(sandbox_id))

    with pytest.raises(RuntimeError, match="reported no address .* without a resolvable proxy"):
        backend._start_restricted_sandbox("id", "sandbox-id", 18080, None, config_mount_exclusion_root=None, relay_token="test-relay-token")

    assert started == [], "a sandbox must never start without its proxy pinned in /etc/hosts"
    assert cleaned == ["id"]


def test_restricted_start_configures_shell_and_aio_browser_proxy(monkeypatch):
    backend = LocalContainerBackend(
        image="sandbox:latest",
        base_port=8080,
        container_prefix="sandbox",
        config_mounts=[],
        environment={},
    )
    backend._network_mode = "allowlist"
    monkeypatch.setattr(backend, "_restricted_resources_status", lambda _sandbox_id: "missing")
    monkeypatch.setattr(backend, "_create_internal_network", lambda *_args: None)
    monkeypatch.setattr(backend, "_create_egress_network", lambda *_args: None)
    monkeypatch.setattr(backend, "_start_network_proxy", lambda *_args, **_kwargs: "172.24.0.2")
    captured: dict[str, object] = {}

    def fake_start(*_args, **kwargs):
        captured.update(kwargs)
        return "container-id"

    monkeypatch.setattr(backend, "_start_container", fake_start)

    assert (
        backend._start_restricted_sandbox(
            "id",
            "sandbox-id",
            18080,
            None,
            config_mount_exclusion_root=None,
            relay_token="test-relay-token",
        )
        == "container-id"
    )

    proxy_name, network_name = backend._resource_names("id")
    assert captured["network_override"] == network_name
    assert captured["publish_port"] is False
    environment = captured["extra_environment"]
    assert environment["HTTPS_PROXY"] == f"http://{proxy_name}:3128"
    assert environment["ALL_PROXY"] == f"http://{proxy_name}:3128"
    assert environment["PROXY_SERVER"] == f"{proxy_name}:3128"


def test_restricted_start_refuses_to_remove_resources_with_stale_policy(monkeypatch):
    backend = _restricted_backend()
    cleaned: list[str] = []
    created: list[tuple[str, str]] = []
    monkeypatch.setattr(backend, "_restricted_resources_status", lambda _sandbox_id: "mismatch")
    monkeypatch.setattr(backend, "_cleanup_restricted_resources", cleaned.append)
    monkeypatch.setattr(backend, "_create_internal_network", lambda name, sandbox_id: created.append((name, sandbox_id)))
    monkeypatch.setattr(backend, "_create_egress_network", lambda name, sandbox_id: created.append((name, sandbox_id)))
    monkeypatch.setattr(backend, "_start_network_proxy", lambda *_args, **_kwargs: "172.24.0.2")
    monkeypatch.setattr(backend, "_start_container", lambda *_args, **_kwargs: "container-id")

    with pytest.raises(RuntimeError, match="requires ownership-fenced replacement"):
        backend._start_restricted_sandbox(
            "stale",
            "sandbox-stale",
            18080,
            None,
            config_mount_exclusion_root=None,
            relay_token="test-relay-token",
        )

    assert cleaned == []
    assert created == []


def test_network_proxy_uses_read_only_root_and_bounded_policy_storage(monkeypatch):
    backend = LocalContainerBackend(
        image="sandbox:latest",
        base_port=8080,
        container_prefix="sandbox",
        config_mounts=[],
        environment={},
    )
    backend._network_mode = "allowlist"
    backend._network_config = {
        "mode": "allowlist",
        "allow_domains": [],
        "approval": "prompt",
        "proxy_image": "proxy:latest",
    }
    commands: list[list[str]] = []

    def fake_run(cmd, **_kwargs):
        commands.append(cmd)
        return SimpleNamespace(stdout="proxy-id\n", stderr="", returncode=0)

    monkeypatch.setattr("subprocess.run", fake_run)

    backend._start_network_proxy(
        "proxy-name",
        "network-name",
        "egress-network-name",
        "sandbox-name",
        18080,
        "sandbox-id",
        "test-relay-token",
    )

    create = commands[0]
    assert create[create.index("--network") + 1] == "egress-network-name"
    assert "bridge" not in create
    assert "--read-only" in create
    assert create[create.index("--tmpfs") + 1] == "/tmp:rw,noexec,nosuid,size=16m"
    assert "--cap-drop=ALL" in create
    assert "no-new-privileges" in create
    assert "DEERFLOW_RELAY_TOKEN=test-relay-token" in create
    # The sidecar keeps the daemon's default OCI runtime: it is the trusted
    # policy enforcement point, runs no model-authored code, and the sandbox
    # runtime seam must not leak into it.
    assert "--runtime" not in create


def _capture_proxy_create_command(monkeypatch, backend: LocalContainerBackend) -> list[str]:
    backend._network_mode = "allowlist"
    backend._network_config = {
        "mode": "allowlist",
        "allow_domains": [],
        "approval": "prompt",
        "proxy_image": "proxy:latest",
    }
    commands: list[list[str]] = []

    def fake_run(cmd, **_kwargs):
        commands.append(cmd)
        return SimpleNamespace(stdout="proxy-id\n", stderr="", returncode=0)

    monkeypatch.setattr("subprocess.run", fake_run)
    backend._start_network_proxy("proxy-name", "network-name", "egress-network-name", "sandbox-name", 18080, "sandbox-id", "test-relay-token")
    return commands[0]


def test_network_proxy_memory_limit_defaults_to_256m_with_equal_swap(monkeypatch):
    backend = LocalContainerBackend(
        image="sandbox:latest",
        base_port=8080,
        container_prefix="sandbox",
        config_mounts=[],
        environment={},
    )
    _clear_hardening_env(monkeypatch)
    monkeypatch.setenv("DEER_FLOW_SANDBOX_RUNTIME", "runsc")

    create = _capture_proxy_create_command(monkeypatch, backend)

    assert create[create.index("--memory") + 1] == "256m"
    assert create[create.index("--memory-swap") + 1] == "256m"
    assert create[create.index("--cpus") + 1] == "1"
    assert create[create.index("--pids-limit") + 1] == "128"
    assert "--runtime" not in create


def test_network_proxy_memory_limit_is_tunable(monkeypatch):
    backend = LocalContainerBackend(
        image="sandbox:latest",
        base_port=8080,
        container_prefix="sandbox",
        config_mounts=[],
        environment={},
    )
    _clear_hardening_env(monkeypatch)
    monkeypatch.setenv("DEER_FLOW_SANDBOX_PROXY_MEMORY", "96m")

    create = _capture_proxy_create_command(monkeypatch, backend)

    assert create[create.index("--memory") + 1] == "96m"
    assert create[create.index("--memory-swap") + 1] == "96m"


def test_network_proxy_memory_limit_can_be_disabled(monkeypatch):
    backend = LocalContainerBackend(
        image="sandbox:latest",
        base_port=8080,
        container_prefix="sandbox",
        config_mounts=[],
        environment={},
    )
    _clear_hardening_env(monkeypatch)
    monkeypatch.setenv("DEER_FLOW_SANDBOX_PROXY_MEMORY", "none")

    create = _capture_proxy_create_command(monkeypatch, backend)

    assert "--memory" not in create
    assert "--memory-swap" not in create


def test_start_container_filters_nested_config_mounts_for_policy_scoped_skills(
    monkeypatch,
):
    backend = LocalContainerBackend(
        image="sandbox:latest",
        base_port=8080,
        container_prefix="sandbox",
        config_mounts=[
            SimpleNamespace(
                host_path="/host/excluded-skill",
                container_path="/mnt/skills/public/excluded-skill",
                read_only=True,
            ),
            SimpleNamespace(
                host_path="/host/unrelated",
                container_path="/mnt/unrelated",
                read_only=True,
            ),
            SimpleNamespace(
                host_path="/host/sibling",
                container_path="/mnt/skills-extra",
                read_only=True,
            ),
        ],
        environment={},
    )
    monkeypatch.setattr(backend, "_runtime", "docker")
    captured_cmd: list[str] = []

    def fake_run(cmd, **kwargs):
        captured_cmd.extend(cmd)
        return SimpleNamespace(stdout="container-id\n", stderr="", returncode=0)

    monkeypatch.setattr("subprocess.run", fake_run)

    backend._start_container(
        "sandbox-test",
        18080,
        extra_mounts=[
            (
                "/host/thread-view/public",
                "/mnt/skills/public",
                True,
            )
        ],
        config_mount_exclusion_root="/mnt/skills",
    )

    command = " ".join(captured_cmd)
    assert "/host/excluded-skill" not in command
    assert "/host/unrelated" in command
    assert "/host/sibling" in command
    assert "/host/thread-view/public" in command


def _capture_start_container_command(monkeypatch, backend: LocalContainerBackend, runtime: str = "docker") -> list[str]:
    monkeypatch.setattr(backend, "_runtime", runtime)
    captured_cmd: list[str] = []

    def fake_run(cmd, **kwargs):
        captured_cmd.extend(cmd)
        return SimpleNamespace(stdout="container-id\n", stderr="", returncode=0)

    monkeypatch.setattr("subprocess.run", fake_run)
    backend._start_container("sandbox-test", 18080)
    return captured_cmd


def test_storage_preparation_reuses_builder_without_starting_environment(monkeypatch):
    backend = _restricted_backend()
    captured = []

    def fake_run(command, **kwargs):
        captured.append((command, kwargs))
        return SimpleNamespace(stdout="a" * 64, stderr="", returncode=0)

    monkeypatch.setattr("subprocess.run", fake_run)
    identity = backend._start_container("prepared-space", 0, [("/provider/data", "/mnt/spaces/home", False)], publish_port=False, network_override="bridge", start=False)
    assert identity == "a" * 64
    command, kwargs = captured[-1]
    assert command[:2] == ["docker", "create"] and "-d" not in command
    assert "--cap-drop=ALL" in command and kwargs["timeout"] == 30
    assert "type=bind,src=/provider/data,dst=/mnt/spaces/home" in command


def test_resolve_docker_bind_host_defaults_loopback_for_localhost(monkeypatch):
    monkeypatch.delenv("DEER_FLOW_SANDBOX_BIND_HOST", raising=False)
    monkeypatch.delenv("DEER_FLOW_SANDBOX_HOST", raising=False)

    assert _resolve_docker_bind_host() == "127.0.0.1"


def test_resolve_docker_bind_host_follows_host_gateway_mapping_for_dood(monkeypatch):
    """The bind follows what host.docker.internal actually resolves to."""
    monkeypatch.delenv("DEER_FLOW_SANDBOX_BIND_HOST", raising=False)
    monkeypatch.setenv("DEER_FLOW_SANDBOX_HOST", "host.docker.internal")
    monkeypatch.setattr(
        "deerflow.community.aio_sandbox.local_backend._docker_server_uses_loopback_bind",
        lambda: False,
    )
    monkeypatch.setattr(
        "deerflow.community.aio_sandbox.local_backend._resolve_sandbox_host_address",
        lambda host: "192.168.64.1",
    )

    assert _resolve_docker_bind_host() == "192.168.64.1"


@pytest.mark.parametrize(
    "sandbox_host",
    [
        "host.docker.internal",
        "gateway.docker.internal",
        "Host.Docker.Internal.",
        "docker.for.mac.host.internal",
        "docker.for.win.localhost",
    ],
)
def test_resolve_docker_bind_host_uses_loopback_on_docker_desktop(monkeypatch, sandbox_host):
    """Docker Desktop cannot bind to internal VM gateway IPs, so default to 127.0.0.1."""
    monkeypatch.delenv("DEER_FLOW_SANDBOX_BIND_HOST", raising=False)
    monkeypatch.setenv("DEER_FLOW_SANDBOX_HOST", sandbox_host)
    monkeypatch.setattr(
        "deerflow.community.aio_sandbox.local_backend._docker_server_is_desktop",
        lambda: True,
    )
    monkeypatch.setattr(
        "deerflow.community.aio_sandbox.local_backend._resolve_sandbox_host_address",
        lambda host: "192.168.65.254",
    )

    assert _resolve_docker_bind_host() == "127.0.0.1"


def test_resolve_docker_bind_host_uses_loopback_on_orbstack(monkeypatch):
    """OrbStack binds host.docker.internal to 127.0.0.1 while restricted mode keeps synthetic DNS disabled."""
    monkeypatch.delenv("DEER_FLOW_SANDBOX_BIND_HOST", raising=False)
    monkeypatch.setenv("DEER_FLOW_SANDBOX_HOST", "host.docker.internal")

    def fake_run(cmd, **_kwargs):
        if cmd[:2] == ["docker", "info"]:
            return SimpleNamespace(stdout='"OrbStack"\n', stderr="", returncode=0)
        if cmd[:2] == ["docker", "version"]:
            return SimpleNamespace(stdout="28.0.0\n", stderr="", returncode=0)
        raise AssertionError(f"unexpected subprocess command: {cmd}")

    monkeypatch.setattr("subprocess.run", fake_run)
    monkeypatch.setattr(
        "deerflow.community.aio_sandbox.local_backend._resolve_sandbox_host_address",
        lambda host: "0.250.250.254",
    )
    monkeypatch.setattr(LocalContainerBackend, "_detect_runtime", lambda self: "docker")

    _docker_server_is_desktop.cache_clear()
    try:
        assert _resolve_docker_bind_host() == "127.0.0.1"
        backend = LocalContainerBackend(
            image="sandbox:latest",
            base_port=8080,
            container_prefix="sandbox",
            config_mounts=[],
            environment={},
            network_config={"mode": "restricted"},
        )
        assert backend._allow_synthetic_dns is False
    finally:
        _docker_server_is_desktop.cache_clear()


def test_resolve_docker_bind_host_preserves_custom_host_on_docker_desktop(monkeypatch):
    """Custom non-loopback sandbox host on Docker Desktop binds the resolved address."""
    monkeypatch.delenv("DEER_FLOW_SANDBOX_BIND_HOST", raising=False)
    monkeypatch.setenv("DEER_FLOW_SANDBOX_HOST", "desktop-box")
    monkeypatch.setattr(
        "deerflow.community.aio_sandbox.local_backend._docker_server_is_desktop",
        lambda: True,
    )
    monkeypatch.setattr(
        "deerflow.community.aio_sandbox.local_backend._resolve_sandbox_host_address",
        lambda host: "192.0.2.55",
    )

    assert _resolve_docker_bind_host() == "192.0.2.55"


def test_resolve_docker_bind_host_explicit_override_precedes_desktop_detection(monkeypatch):
    """Explicit DEER_FLOW_SANDBOX_BIND_HOST takes precedence even on Docker Desktop."""
    monkeypatch.setenv("DEER_FLOW_SANDBOX_BIND_HOST", "192.0.2.10")
    monkeypatch.setenv("DEER_FLOW_SANDBOX_HOST", "host.docker.internal")
    monkeypatch.setattr(
        "deerflow.community.aio_sandbox.local_backend._docker_server_is_desktop",
        lambda: True,
    )

    assert _resolve_docker_bind_host() == "192.0.2.10"


def test_resolve_docker_bind_host_brackets_ipv6_host_gateway(monkeypatch):
    """An IPv6 host-gateway mapping binds the bracketed IPv6 address."""
    monkeypatch.delenv("DEER_FLOW_SANDBOX_BIND_HOST", raising=False)
    monkeypatch.setenv("DEER_FLOW_SANDBOX_HOST", "host.docker.internal")
    monkeypatch.setattr(
        "deerflow.community.aio_sandbox.local_backend._docker_server_uses_loopback_bind",
        lambda: False,
    )
    monkeypatch.setattr(
        "deerflow.community.aio_sandbox.local_backend._resolve_sandbox_host_address",
        lambda host: "[fd00::1]",
    )

    assert _resolve_docker_bind_host() == "[fd00::1]"


def test_resolve_docker_bind_host_brackets_bare_ipv6_override(monkeypatch):
    """A bare IPv6 literal in the override becomes a valid Docker publish host.

    Docker's ``-p`` syntax requires bracketed IPv6 literals
    (``[fd00::1]:port:8080``); operators writing the escape hatch naturally
    give the bare address, so it must be normalized before use.
    """
    monkeypatch.setenv("DEER_FLOW_SANDBOX_BIND_HOST", "fd00::1")
    assert _resolve_docker_bind_host() == "[fd00::1]"

    monkeypatch.setenv("DEER_FLOW_SANDBOX_BIND_HOST", "[fd00::1]")
    assert _resolve_docker_bind_host() == "[fd00::1]"

    # IPv4 literals pass through unchanged.
    monkeypatch.setenv("DEER_FLOW_SANDBOX_BIND_HOST", "192.168.64.1")
    assert _resolve_docker_bind_host() == "192.168.64.1"
    monkeypatch.setenv("DEER_FLOW_SANDBOX_BIND_HOST", "0.0.0.0")
    assert _resolve_docker_bind_host() == "0.0.0.0"


def test_resolve_docker_bind_host_resolves_hostname_override(monkeypatch):
    """-p requires an IP literal as the host part, so a hostname override
    resolves to the address the daemon actually maps before use."""
    monkeypatch.setenv("DEER_FLOW_SANDBOX_BIND_HOST", "host.docker.internal")
    monkeypatch.setattr(
        "deerflow.community.aio_sandbox.local_backend._resolve_sandbox_host_address",
        lambda host: "192.168.64.1" if host == "host.docker.internal" else None,
    )
    assert _resolve_docker_bind_host() == "192.168.64.1"


def test_resolve_docker_bind_host_rejects_unresolvable_hostname_override(monkeypatch):
    monkeypatch.setenv("DEER_FLOW_SANDBOX_BIND_HOST", "not-a-resolvable-host.invalid")
    monkeypatch.setattr(
        "deerflow.community.aio_sandbox.local_backend._resolve_sandbox_host_address",
        lambda host: None,
    )
    with pytest.raises(RuntimeError, match="DEER_FLOW_SANDBOX_BIND_HOST"):
        _resolve_docker_bind_host()


def test_resolve_docker_bind_host_uses_discovered_bridge_gateway_when_resolution_fails(monkeypatch):
    monkeypatch.delenv("DEER_FLOW_SANDBOX_BIND_HOST", raising=False)
    monkeypatch.setenv("DEER_FLOW_SANDBOX_HOST", "host.docker.internal")
    monkeypatch.setattr(
        "deerflow.community.aio_sandbox.local_backend._docker_server_uses_loopback_bind",
        lambda: False,
    )
    monkeypatch.setattr(
        "deerflow.community.aio_sandbox.local_backend._resolve_sandbox_host_address",
        lambda host: None,
    )
    monkeypatch.setattr(
        "deerflow.community.aio_sandbox.local_backend._docker_bridge_gateway_ip",
        lambda: "192.168.64.1",
    )

    assert _resolve_docker_bind_host() == "192.168.64.1"


def test_resolve_docker_bind_host_falls_back_to_static_bridge_gateway(monkeypatch):
    monkeypatch.delenv("DEER_FLOW_SANDBOX_BIND_HOST", raising=False)
    monkeypatch.setenv("DEER_FLOW_SANDBOX_HOST", "host.docker.internal")
    monkeypatch.setattr(
        "deerflow.community.aio_sandbox.local_backend._docker_server_uses_loopback_bind",
        lambda: False,
    )
    monkeypatch.setattr(
        "deerflow.community.aio_sandbox.local_backend._resolve_sandbox_host_address",
        lambda host: None,
    )
    monkeypatch.setattr(
        "deerflow.community.aio_sandbox.local_backend._docker_bridge_gateway_ip",
        lambda: None,
    )

    assert _resolve_docker_bind_host() == "172.17.0.1"


def test_resolve_docker_bind_host_uses_ipv6_loopback_for_ipv6_sandbox_host(monkeypatch):
    monkeypatch.delenv("DEER_FLOW_SANDBOX_BIND_HOST", raising=False)
    monkeypatch.setenv("DEER_FLOW_SANDBOX_HOST", "[::1]")

    assert _resolve_docker_bind_host() == "[::1]"


def test_resolve_docker_bind_host_logs_selected_bind_reason(caplog):
    with caplog.at_level(logging.DEBUG, logger="deerflow.community.aio_sandbox.local_backend"):
        assert _resolve_docker_bind_host(sandbox_host="localhost", bind_host="") == "127.0.0.1"

    messages = "\n".join(record.getMessage() for record in caplog.records)
    assert "Docker sandbox bind: 127.0.0.1 (loopback default)" in messages


def test_resolve_docker_bind_host_allows_explicit_override(monkeypatch):
    monkeypatch.setenv("DEER_FLOW_SANDBOX_HOST", "localhost")
    monkeypatch.setenv("DEER_FLOW_SANDBOX_BIND_HOST", "192.0.2.10")

    assert _resolve_docker_bind_host() == "192.0.2.10"


def test_resolve_docker_bind_host_allows_restoring_legacy_broad_bind(monkeypatch):
    """DEER_FLOW_SANDBOX_BIND_HOST=0.0.0.0 restores the pre-hardening bind."""
    monkeypatch.setenv("DEER_FLOW_SANDBOX_HOST", "host.docker.internal")
    monkeypatch.setenv("DEER_FLOW_SANDBOX_BIND_HOST", "0.0.0.0")

    assert _resolve_docker_bind_host() == "0.0.0.0"


def _clear_hardening_env(monkeypatch):
    for var in (
        "DEER_FLOW_SANDBOX_HOST",
        "DEER_FLOW_SANDBOX_BIND_HOST",
        "DEER_FLOW_SANDBOX_SECCOMP_UNCONFINED",
        "DEER_FLOW_SANDBOX_SECCOMP_PROFILE",
        "DEER_FLOW_SANDBOX_MEMORY",
        "DEER_FLOW_SANDBOX_CPUS",
        "DEER_FLOW_SANDBOX_PIDS_LIMIT",
        "DEER_FLOW_SANDBOX_CONTAINER_USER",
        "DEER_FLOW_SANDBOX_NETWORK",
        "DEER_FLOW_SANDBOX_IMAGE_STARTUP_CAPS",
        "DEER_FLOW_SANDBOX_RUNTIME",
        "DEER_FLOW_SANDBOX_PROXY_MEMORY",
    ):
        monkeypatch.delenv(var, raising=False)


def test_start_container_binds_local_docker_port_to_loopback_by_default(monkeypatch):
    backend = LocalContainerBackend(
        image="sandbox:latest",
        base_port=8080,
        container_prefix="sandbox",
        config_mounts=[],
        environment={},
    )
    monkeypatch.delenv("DEER_FLOW_SANDBOX_HOST", raising=False)
    monkeypatch.delenv("DEER_FLOW_SANDBOX_BIND_HOST", raising=False)

    captured_cmd = _capture_start_container_command(monkeypatch, backend)

    assert captured_cmd[captured_cmd.index("-p") + 1] == "127.0.0.1:18080:8080"


def test_start_container_brackets_bare_ipv6_bind_override(monkeypatch):
    """A bare IPv6 override reaches -p as a bracketed, valid publish host."""
    backend = LocalContainerBackend(
        image="sandbox:latest",
        base_port=8080,
        container_prefix="sandbox",
        config_mounts=[],
        environment={},
    )
    monkeypatch.setenv("DEER_FLOW_SANDBOX_HOST", "host.docker.internal")
    monkeypatch.setenv("DEER_FLOW_SANDBOX_BIND_HOST", "fd00::1")

    captured_cmd = _capture_start_container_command(monkeypatch, backend)

    assert captured_cmd[captured_cmd.index("-p") + 1] == "[fd00::1]:18080:8080"


def test_start_container_binds_dood_port_to_bridge_gateway(monkeypatch):
    """Force resolver failure so host DNS cannot bypass the bridge-gateway fallback."""
    backend = LocalContainerBackend(
        image="sandbox:latest",
        base_port=8080,
        container_prefix="sandbox",
        config_mounts=[],
        environment={},
    )
    monkeypatch.setenv("DEER_FLOW_SANDBOX_HOST", "host.docker.internal")
    monkeypatch.delenv("DEER_FLOW_SANDBOX_BIND_HOST", raising=False)
    monkeypatch.setattr(
        "deerflow.community.aio_sandbox.local_backend._resolve_sandbox_host_address",
        lambda host: None,
    )
    monkeypatch.setattr(
        "deerflow.community.aio_sandbox.local_backend._docker_bridge_gateway_ip",
        lambda: "172.17.0.1",
    )

    captured_cmd = _capture_start_container_command(monkeypatch, backend)

    assert captured_cmd[captured_cmd.index("-p") + 1] == "172.17.0.1:18080:8080"


def test_start_container_binds_ipv6_sandbox_host_to_ipv6_loopback(monkeypatch):
    backend = LocalContainerBackend(
        image="sandbox:latest",
        base_port=8080,
        container_prefix="sandbox",
        config_mounts=[],
        environment={},
    )
    monkeypatch.setenv("DEER_FLOW_SANDBOX_HOST", "[::1]")
    monkeypatch.delenv("DEER_FLOW_SANDBOX_BIND_HOST", raising=False)

    captured_cmd = _capture_start_container_command(monkeypatch, backend)

    assert captured_cmd[captured_cmd.index("-p") + 1] == "[::1]:18080:8080"


def test_start_container_keeps_apple_container_port_format(monkeypatch):
    backend = LocalContainerBackend(
        image="sandbox:latest",
        base_port=8080,
        container_prefix="sandbox",
        config_mounts=[],
        environment={},
    )
    monkeypatch.setenv("DEER_FLOW_SANDBOX_BIND_HOST", "127.0.0.1")

    captured_cmd = _capture_start_container_command(monkeypatch, backend, runtime="container")

    assert captured_cmd[captured_cmd.index("-p") + 1] == "18080:8080"


def test_start_container_hardens_docker_run_by_default(monkeypatch):
    backend = LocalContainerBackend(
        image="sandbox:latest",
        base_port=8080,
        container_prefix="sandbox",
        config_mounts=[],
        environment={},
    )
    _clear_hardening_env(monkeypatch)

    captured_cmd = _capture_start_container_command(monkeypatch, backend)

    assert "--cap-drop=ALL" in captured_cmd
    # The shipped image's entrypoint starts as root, creates the gem user,
    # chowns /opt/jupyter, prepares /run/user/1000 with chmod, and drops to
    # that user via su. CHOWN/FOWNER/SETUID/SETGID must survive the drop or
    # the container exits before readiness. The root nginx master also writes
    # gem-owned logs under /var/log/nginx for the container's lifetime, which
    # needs DAC_OVERRIDE.
    cap_adds = [arg.split("=", 1)[1] for arg in captured_cmd if arg.startswith("--cap-add=")]
    assert cap_adds == ["CHOWN", "FOWNER", "SETUID", "SETGID", "DAC_OVERRIDE"]
    security_opts = [captured_cmd[i + 1] for i, arg in enumerate(captured_cmd) if arg == "--security-opt"]
    assert "no-new-privileges" in security_opts
    # The shipped AIO image needs seccomp=unconfined for its Chromium
    # browser (upstream FAQ), so that option stays the default; the
    # hardening that does not break the shipped image is kept.
    assert "seccomp=unconfined" in security_opts
    assert captured_cmd[captured_cmd.index("--memory") + 1] == "2g"
    # Swap is capped at the memory limit so the budget is the whole budget.
    assert captured_cmd[captured_cmd.index("--memory-swap") + 1] == "2g"
    assert captured_cmd[captured_cmd.index("--cpus") + 1] == "2"
    assert captured_cmd[captured_cmd.index("--pids-limit") + 1] == "512"
    # Opt-in-only knobs stay absent unless explicitly configured.
    assert "--user" not in captured_cmd
    assert "--network" not in captured_cmd
    assert "--runtime" not in captured_cmd


def test_start_container_passes_oci_runtime_with_builtin_seccomp(monkeypatch):
    """The gVisor profile needs both flags on the sandbox's docker run.

    Asserting only that ``seccomp=unconfined`` is absent would pass on a
    regression that emits no seccomp option at all and silently inherits the
    daemon default, which is exactly what the explicit opt-out exists to
    prevent. The OCI runtime is the daemon-registered name, distinct from the
    container CLI that ``backend.runtime`` reports.
    """
    backend = LocalContainerBackend(
        image="sandbox:latest",
        base_port=8080,
        container_prefix="sandbox",
        config_mounts=[],
        environment={},
    )
    _clear_hardening_env(monkeypatch)
    monkeypatch.setenv("DEER_FLOW_SANDBOX_RUNTIME", "runsc")
    monkeypatch.setenv("DEER_FLOW_SANDBOX_SECCOMP_UNCONFINED", "0")

    captured_cmd = _capture_start_container_command(monkeypatch, backend)

    assert captured_cmd[captured_cmd.index("--runtime") + 1] == "runsc"
    security_opts = [captured_cmd[i + 1] for i, arg in enumerate(captured_cmd) if arg == "--security-opt"]
    assert "seccomp=builtin" in security_opts
    assert "seccomp=unconfined" not in security_opts
    assert "no-new-privileges" in security_opts
    assert backend.runtime == "docker"


def test_start_container_emits_no_runtime_when_unset(monkeypatch):
    """Unset or blank keeps the upstream self-host path byte-for-byte."""
    backend = LocalContainerBackend(
        image="sandbox:latest",
        base_port=8080,
        container_prefix="sandbox",
        config_mounts=[],
        environment={},
    )
    _clear_hardening_env(monkeypatch)
    monkeypatch.setenv("DEER_FLOW_SANDBOX_RUNTIME", "   ")

    captured_cmd = _capture_start_container_command(monkeypatch, backend)

    assert "--runtime" not in captured_cmd
    assert "runsc" not in captured_cmd


def test_start_container_does_not_pass_runtime_to_apple_container(monkeypatch):
    backend = LocalContainerBackend(
        image="sandbox:latest",
        base_port=8080,
        container_prefix="sandbox",
        config_mounts=[],
        environment={},
    )
    _clear_hardening_env(monkeypatch)
    monkeypatch.setenv("DEER_FLOW_SANDBOX_RUNTIME", "runsc")

    captured_cmd = _capture_start_container_command(monkeypatch, backend, runtime="container")

    assert "--runtime" not in captured_cmd
    assert "--memory-swap" not in captured_cmd


def test_start_container_seccomp_can_opt_out_to_default_profile(monkeypatch):
    backend = LocalContainerBackend(
        image="sandbox:latest",
        base_port=8080,
        container_prefix="sandbox",
        config_mounts=[],
        environment={},
    )
    _clear_hardening_env(monkeypatch)
    monkeypatch.setenv("DEER_FLOW_SANDBOX_SECCOMP_UNCONFINED", "0")

    captured_cmd = _capture_start_container_command(monkeypatch, backend)

    security_opts = [captured_cmd[i + 1] for i, arg in enumerate(captured_cmd) if arg == "--security-opt"]
    assert "seccomp=unconfined" not in security_opts
    # The opt-out must select the built-in profile explicitly: omitting the
    # option would inherit the daemon's (possibly unconfined) default.
    assert "seccomp=builtin" in security_opts
    assert "no-new-privileges" in security_opts


def test_start_container_seccomp_profile_env_selects_custom_profile(monkeypatch):
    backend = LocalContainerBackend(
        image="sandbox:latest",
        base_port=8080,
        container_prefix="sandbox",
        config_mounts=[],
        environment={},
    )
    _clear_hardening_env(monkeypatch)
    monkeypatch.setenv("DEER_FLOW_SANDBOX_SECCOMP_PROFILE", "/etc/docker/chromium-seccomp.json")

    captured_cmd = _capture_start_container_command(monkeypatch, backend)

    security_opts = [captured_cmd[i + 1] for i, arg in enumerate(captured_cmd) if arg == "--security-opt"]
    assert "seccomp=/etc/docker/chromium-seccomp.json" in security_opts
    assert "seccomp=unconfined" not in security_opts
    assert "no-new-privileges" in security_opts


def test_resolve_sandbox_host_address_formats_and_filters(monkeypatch):
    import socket as socket_module

    def fake_getaddrinfo(host, port):
        if host == "v4host":
            return [(socket_module.AF_INET, None, None, "", ("203.0.113.7", 0))]
        if host == "v6host":
            return [(socket_module.AF_INET6, None, None, "", ("fd00::1%eth0", 0, 0, 0))]
        if host == "wildcard":
            return [(socket_module.AF_INET, None, None, "", ("0.0.0.0", 0))]
        raise OSError("no such host")

    monkeypatch.setattr("deerflow.community.aio_sandbox.local_backend.socket.getaddrinfo", fake_getaddrinfo)

    from deerflow.community.aio_sandbox.local_backend import _resolve_sandbox_host_address

    assert _resolve_sandbox_host_address("v4host") == "203.0.113.7"
    # zone ids are stripped and IPv6 is bracketed for docker -p syntax
    assert _resolve_sandbox_host_address("v6host") == "[fd00::1]"
    # wildcard resolutions are not bindable choices
    assert _resolve_sandbox_host_address("wildcard") is None
    assert _resolve_sandbox_host_address("unknown.invalid") is None


def test_start_container_resource_limits_env_override(monkeypatch):
    backend = LocalContainerBackend(
        image="sandbox:latest",
        base_port=8080,
        container_prefix="sandbox",
        config_mounts=[],
        environment={},
    )
    _clear_hardening_env(monkeypatch)
    monkeypatch.setenv("DEER_FLOW_SANDBOX_MEMORY", "4g")
    monkeypatch.setenv("DEER_FLOW_SANDBOX_CPUS", "4")
    monkeypatch.setenv("DEER_FLOW_SANDBOX_PIDS_LIMIT", "1024")

    captured_cmd = _capture_start_container_command(monkeypatch, backend)

    assert captured_cmd[captured_cmd.index("--memory") + 1] == "4g"
    assert captured_cmd[captured_cmd.index("--memory-swap") + 1] == "4g"
    assert captured_cmd[captured_cmd.index("--cpus") + 1] == "4"
    assert captured_cmd[captured_cmd.index("--pids-limit") + 1] == "1024"


def test_start_container_resource_limits_can_be_disabled(monkeypatch):
    backend = LocalContainerBackend(
        image="sandbox:latest",
        base_port=8080,
        container_prefix="sandbox",
        config_mounts=[],
        environment={},
    )
    _clear_hardening_env(monkeypatch)
    monkeypatch.setenv("DEER_FLOW_SANDBOX_MEMORY", "0")
    monkeypatch.setenv("DEER_FLOW_SANDBOX_CPUS", "none")
    monkeypatch.setenv("DEER_FLOW_SANDBOX_PIDS_LIMIT", "0")

    captured_cmd = _capture_start_container_command(monkeypatch, backend)

    assert "--memory" not in captured_cmd
    assert "--memory-swap" not in captured_cmd
    assert "--cpus" not in captured_cmd
    assert "--pids-limit" not in captured_cmd


def test_start_container_passes_through_user_and_network(monkeypatch):
    backend = LocalContainerBackend(
        image="sandbox:latest",
        base_port=8080,
        container_prefix="sandbox",
        config_mounts=[],
        environment={},
    )
    _clear_hardening_env(monkeypatch)
    monkeypatch.setenv("DEER_FLOW_SANDBOX_CONTAINER_USER", "1000:1000")
    monkeypatch.setenv("DEER_FLOW_SANDBOX_NETWORK", "deer-flow-sandbox-egress")

    captured_cmd = _capture_start_container_command(monkeypatch, backend)

    assert captured_cmd[captured_cmd.index("--user") + 1] == "1000:1000"
    assert captured_cmd[captured_cmd.index("--network") + 1] == "deer-flow-sandbox-egress"


def test_start_container_rejects_host_networking(monkeypatch):
    """host mode discards -p/--publish, voiding the hardened bind and
    re-exposing the unauthenticated exec API on the host's interfaces."""
    backend = LocalContainerBackend(
        image="sandbox:latest",
        base_port=8080,
        container_prefix="sandbox",
        config_mounts=[],
        environment={},
    )
    _clear_hardening_env(monkeypatch)
    monkeypatch.setenv("DEER_FLOW_SANDBOX_NETWORK", "host")

    with pytest.raises(RuntimeError, match="DEER_FLOW_SANDBOX_NETWORK"):
        _capture_start_container_command(monkeypatch, backend)


def test_start_container_rejects_shared_container_network_namespace(monkeypatch):
    backend = LocalContainerBackend(
        image="sandbox:latest",
        base_port=8080,
        container_prefix="sandbox",
        config_mounts=[],
        environment={},
    )
    _clear_hardening_env(monkeypatch)
    monkeypatch.setenv("DEER_FLOW_SANDBOX_NETWORK", "container:gateway")

    with pytest.raises(RuntimeError, match="DEER_FLOW_SANDBOX_NETWORK"):
        _capture_start_container_command(monkeypatch, backend)


def test_start_container_rejects_none_network(monkeypatch):
    """The none driver leaves the container loopback-only, so the published
    sandbox API port cannot receive traffic: readiness would time out and
    every acquisition would fail. Fail fast at start-up instead."""
    backend = LocalContainerBackend(
        image="sandbox:latest",
        base_port=8080,
        container_prefix="sandbox",
        config_mounts=[],
        environment={},
    )
    _clear_hardening_env(monkeypatch)
    monkeypatch.setenv("DEER_FLOW_SANDBOX_NETWORK", "none")

    with pytest.raises(RuntimeError, match="loopback-only"):
        _capture_start_container_command(monkeypatch, backend)


def test_start_container_does_not_add_docker_hardening_to_apple_container(monkeypatch):
    """Apple Container's CLI does not support the Docker hardening flags."""
    backend = LocalContainerBackend(
        image="sandbox:latest",
        base_port=8080,
        container_prefix="sandbox",
        config_mounts=[],
        environment={},
    )
    _clear_hardening_env(monkeypatch)
    monkeypatch.setenv("DEER_FLOW_SANDBOX_BIND_HOST", "127.0.0.1")

    captured_cmd = _capture_start_container_command(monkeypatch, backend, runtime="container")

    assert "--cap-drop=ALL" not in captured_cmd
    assert "--security-opt" not in captured_cmd
    assert "--memory" not in captured_cmd
    assert "--memory-swap" not in captured_cmd
    assert "--cpus" not in captured_cmd
    assert "--pids-limit" not in captured_cmd


def _backend_for_inspect_tests() -> LocalContainerBackend:
    backend = LocalContainerBackend(
        image="sandbox:latest",
        base_port=8080,
        container_prefix="sandbox",
        config_mounts=[],
        environment={},
    )
    backend._runtime = "docker"
    return backend


def test_is_container_running_false_when_container_missing(monkeypatch):
    backend = _backend_for_inspect_tests()

    def fake_run(cmd, **kwargs):
        return SimpleNamespace(stdout="", stderr="Error: No such object: sandbox-missing", returncode=1)

    monkeypatch.setattr("subprocess.run", fake_run)

    assert backend._is_container_running("sandbox-missing") is False


def test_is_container_running_raises_on_runtime_error(monkeypatch):
    backend = _backend_for_inspect_tests()

    def fake_run(cmd, **kwargs):
        return SimpleNamespace(stdout="", stderr="Cannot connect to the Docker daemon", returncode=1)

    monkeypatch.setattr("subprocess.run", fake_run)

    with pytest.raises(RuntimeError, match="Failed to inspect container sandbox-busy"):
        backend._is_container_running("sandbox-busy")


def test_is_container_running_raises_on_timeout(monkeypatch):
    backend = _backend_for_inspect_tests()

    def fake_run(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=kwargs["timeout"])

    monkeypatch.setattr("subprocess.run", fake_run)

    with pytest.raises(RuntimeError, match="Timed out checking container sandbox-timeout"):
        backend._is_container_running("sandbox-timeout")


def test_discover_returns_none_when_runtime_check_fails(monkeypatch):
    """A transient daemon error during discovery must fall through to create, not fail acquire."""
    backend = _backend_for_inspect_tests()

    def fake_run(cmd, **kwargs):
        return SimpleNamespace(stdout="", stderr="Cannot connect to the Docker daemon", returncode=1)

    monkeypatch.setattr("subprocess.run", fake_run)

    assert backend.discover("sandbox-blip") is None


def test_discover_returns_none_when_runtime_check_times_out(monkeypatch):
    """An inspect timeout during discovery must not propagate out of discover()."""
    backend = _backend_for_inspect_tests()

    def fake_run(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=kwargs["timeout"])

    monkeypatch.setattr("subprocess.run", fake_run)

    assert backend.discover("sandbox-timeout") is None


def test_discover_replaces_container_with_insufficient_shell_capacity(monkeypatch):
    backend = _backend_for_inspect_tests()
    backend._environment["MAX_SHELL_SESSIONS"] = "13"
    container_name = "sandbox-existing"
    monkeypatch.setattr(backend, "_is_container_running", lambda _name: True)
    monkeypatch.setattr(
        backend,
        "_batch_inspect",
        lambda *_args, **_kwargs: {
            container_name: _ContainerInspection(
                created_at=1.0,
                host_port=18080,
                labels={
                    "deerflow.role": "sandbox",
                    "deerflow.sandbox_id": "existing",
                    "deerflow.network_mode": "open",
                },
                image="sandbox:latest",
                networks=frozenset({"bridge"}),
                max_shell_sessions=10,
            )
        },
    )

    info = backend.discover("existing")

    assert info is not None
    assert info.requires_replacement is True
    assert info.sandbox_url == ""


def test_list_running_marks_insufficient_shell_capacity_for_fenced_replacement(monkeypatch):
    backend = _backend_for_inspect_tests()
    backend._environment["MAX_SHELL_SESSIONS"] = "13"
    container_name = "sandbox-existing"

    def fake_run(cmd, **kwargs):
        assert cmd[:2] == ["docker", "ps"]
        return SimpleNamespace(stdout=f"{container_name}\n", stderr="", returncode=0)

    monkeypatch.setattr("subprocess.run", fake_run)
    monkeypatch.setattr(
        backend,
        "_batch_inspect",
        lambda *_args, **_kwargs: {
            container_name: _ContainerInspection(
                created_at=1.0,
                host_port=18080,
                labels={
                    "deerflow.role": "sandbox",
                    "deerflow.sandbox_id": "existing",
                    "deerflow.network_mode": "open",
                },
                image="sandbox:latest",
                networks=frozenset({"bridge"}),
                max_shell_sessions=10,
            )
        },
    )

    infos = backend.list_running()

    assert len(infos) == 1
    assert infos[0].requires_replacement is True
    assert infos[0].sandbox_url == ""


def test_restricted_discovery_uses_proxy_relay_port(monkeypatch):
    backend = _backend_for_inspect_tests()
    backend._network_mode = "allowlist"
    container_name = "sandbox-existing"
    proxy_name, _ = backend._resource_names("existing")
    monkeypatch.setattr(backend, "_is_container_running", lambda _name: True)
    inspections = {
        container_name: _ContainerInspection(
            1.0,
            None,
            {
                "deerflow.role": "sandbox",
                "deerflow.sandbox_id": "existing",
                "deerflow.network_mode": "allowlist",
            },
            "sandbox:latest",
            frozenset(),
        ),
        proxy_name: _ContainerInspection(
            1.0,
            18080,
            {},
            "proxy:latest",
            frozenset(),
            "test-relay-token-that-is-at-least-32-bytes",
        ),
    }
    monkeypatch.setattr(backend, "_batch_inspect", lambda *_args, **_kwargs: inspections)
    monkeypatch.setattr(backend, "_restricted_resources_status", lambda _sandbox_id, **_kwargs: "compatible")
    readiness: list[dict[str, object]] = []

    def fake_ready(_url, **kwargs):
        readiness.append(kwargs)
        return True

    monkeypatch.setattr("deerflow.community.aio_sandbox.local_backend.wait_for_sandbox_ready", fake_ready)

    info = backend.discover("existing")

    assert info is not None
    assert info.container_name == "sandbox-existing"
    assert info.sandbox_url == "http://localhost:18080"
    assert info.request_headers == {"X-DeerFlow-Relay-Token": "test-relay-token-that-is-at-least-32-bytes"}
    assert readiness == [{"timeout": 5, "headers": info.request_headers}]


def test_restricted_discovery_reports_stale_policy_without_removing_resources(monkeypatch):
    backend = _backend_for_inspect_tests()
    backend._network_mode = "allowlist"
    cleaned: list[str] = []
    container_name = "sandbox-stale"
    monkeypatch.setattr(backend, "_is_container_running", lambda _name: True)
    monkeypatch.setattr(
        backend,
        "_batch_inspect",
        lambda *_args, **_kwargs: {
            container_name: _ContainerInspection(
                1.0,
                None,
                {
                    "deerflow.role": "sandbox",
                    "deerflow.sandbox_id": "stale",
                    "deerflow.network_mode": "allowlist",
                },
                "sandbox:latest",
                frozenset(),
            )
        },
    )
    monkeypatch.setattr(backend, "_restricted_resources_status", lambda _sandbox_id, **_kwargs: "mismatch")
    monkeypatch.setattr(backend, "_cleanup_restricted_resources", cleaned.append)

    info = backend.discover("stale")

    assert info is not None
    assert info.sandbox_id == "stale"
    assert info.container_name == "sandbox-stale"
    assert info.requires_replacement is True
    assert cleaned == []


def test_restricted_discovery_reports_legacy_open_sandbox_for_fenced_replacement(monkeypatch):
    backend = _restricted_backend()
    container_name = "sandbox-legacy-open"
    inspected_batches: list[list[str]] = []
    monkeypatch.setattr(backend, "_is_container_running", lambda _name: True)

    def fake_batch_inspect(names, **_kwargs):
        inspected_batches.append(list(names))
        return {
            container_name: _ContainerInspection(
                1.0,
                18080,
                {},
                "sandbox:latest",
                frozenset({"bridge"}),
            )
        }

    monkeypatch.setattr(backend, "_batch_inspect", fake_batch_inspect)

    info = backend.discover("legacy-open")

    assert info is not None
    assert info.requires_replacement is True
    assert info.sandbox_url == ""
    assert inspected_batches == [[container_name]]


def test_restricted_discovery_reports_labelled_open_sandbox_for_fenced_replacement(monkeypatch):
    backend = _restricted_backend()
    container_name = "sandbox-labelled-open"
    monkeypatch.setattr(backend, "_is_container_running", lambda _name: True)
    monkeypatch.setattr(
        backend,
        "_batch_inspect",
        lambda *_args, **_kwargs: {
            container_name: _ContainerInspection(
                1.0,
                18080,
                {
                    "deerflow.role": "sandbox",
                    "deerflow.sandbox_id": "labelled-open",
                    "deerflow.network_mode": "open",
                },
                "sandbox:latest",
                frozenset({"bridge"}),
            )
        },
    )
    monkeypatch.setattr(
        backend,
        "_restricted_resources_status",
        lambda *_args, **_kwargs: pytest.fail("a mode mismatch must be reported before restricted resource inspection"),
    )

    info = backend.discover("labelled-open")

    assert info is not None
    assert info.requires_replacement is True
    assert info.sandbox_url == ""


def test_open_discovery_reports_restricted_sandbox_for_fenced_replacement(monkeypatch):
    backend = _backend_for_inspect_tests()
    container_name = "sandbox-old-restricted"
    monkeypatch.setattr(backend, "_is_container_running", lambda _name: True)
    monkeypatch.setattr(
        backend,
        "_batch_inspect",
        lambda *_args, **_kwargs: {
            container_name: _ContainerInspection(
                1.0,
                None,
                {
                    "deerflow.role": "sandbox",
                    "deerflow.sandbox_id": "old-restricted",
                    "deerflow.network_mode": "allowlist",
                },
                "sandbox:latest",
                frozenset({"deer-flow-sandbox-net-old"}),
            )
        },
    )

    info = backend.discover("old-restricted")

    assert info is not None
    assert info.requires_replacement is True
    assert info.sandbox_url == ""


def test_restricted_discovery_leaves_unlabelled_name_collision_unmanaged(monkeypatch):
    backend = _backend_for_inspect_tests()
    backend._network_mode = "allowlist"
    container_name = "sandbox-foreign"
    cleaned: list[str] = []
    monkeypatch.setattr(backend, "_is_container_running", lambda _name: True)
    monkeypatch.setattr(
        backend,
        "_batch_inspect",
        lambda *_args, **_kwargs: {
            container_name: _ContainerInspection(
                1.0,
                None,
                {},
                "foreign:latest",
                frozenset(),
            )
        },
    )
    monkeypatch.setattr(backend, "_restricted_resources_status", lambda _sandbox_id, **_kwargs: "mismatch")
    monkeypatch.setattr(backend, "_cleanup_restricted_resources", cleaned.append)

    assert backend.discover("foreign") is None
    assert cleaned == []


def test_restricted_discovery_leaves_unlabelled_published_foreign_image_unmanaged(monkeypatch):
    backend = _restricted_backend()
    container_name = "sandbox-foreign-published"
    monkeypatch.setattr(backend, "_is_container_running", lambda _name: True)
    monkeypatch.setattr(
        backend,
        "_batch_inspect",
        lambda *_args, **_kwargs: {
            container_name: _ContainerInspection(
                1.0,
                18080,
                {},
                "foreign:latest",
                frozenset({"bridge"}),
            )
        },
    )

    assert backend.discover("foreign-published") is None


def test_restricted_health_rejects_resources_with_stale_policy(monkeypatch):
    backend = _backend_for_inspect_tests()
    backend._network_mode = "allowlist"
    monkeypatch.setattr(backend, "_is_container_running", lambda _name: True)
    monkeypatch.setattr(backend, "_restricted_resources_status", lambda _sandbox_id: "mismatch")

    assert not backend.is_alive(
        SandboxInfo(
            sandbox_id="stale",
            sandbox_url="http://localhost:18080",
            container_name="sandbox-stale",
        )
    )


def test_restricted_list_reconciliation_reports_stale_policy_without_removing_resources(monkeypatch):
    backend = _backend_for_inspect_tests()
    backend._network_mode = "allowlist"
    proxy_name, _ = backend._resource_names("stale")
    cleaned: list[str] = []
    monkeypatch.setattr(
        "subprocess.run",
        lambda *_args, **_kwargs: SimpleNamespace(stdout="sandbox-stale\n", stderr="", returncode=0),
    )
    monkeypatch.setattr(
        backend,
        "_batch_inspect",
        lambda _names, **_kwargs: {
            "sandbox-stale": _ContainerInspection(
                1.0,
                None,
                {
                    "deerflow.role": "sandbox",
                    "deerflow.sandbox_id": "stale",
                    "deerflow.network_mode": "allowlist",
                },
                "sandbox:latest",
                frozenset(),
            ),
            proxy_name: _ContainerInspection(
                1.0,
                18080,
                {"deerflow.role": "network-proxy", "deerflow.sandbox_id": "stale"},
                "proxy:latest",
                frozenset(),
            ),
        },
    )
    monkeypatch.setattr(backend, "_restricted_resources_status", lambda _sandbox_id, **_kwargs: "mismatch")
    monkeypatch.setattr(backend, "_cleanup_restricted_resources", cleaned.append)

    infos = backend.list_running()

    assert len(infos) == 1
    assert infos[0].sandbox_id == "stale"
    assert infos[0].requires_replacement is True
    assert cleaned == []


def test_restricted_list_reports_legacy_open_sandbox_for_fenced_replacement(monkeypatch):
    backend = _restricted_backend()
    commands: list[list[str]] = []

    def fake_run(cmd, **_kwargs):
        commands.append(cmd)
        return SimpleNamespace(stdout="sandbox-legacy-open\n", stderr="", returncode=0)

    monkeypatch.setattr("subprocess.run", fake_run)
    monkeypatch.setattr(
        backend,
        "_batch_inspect",
        lambda _names, **_kwargs: {
            "sandbox-legacy-open": _ContainerInspection(
                1.0,
                18080,
                {},
                "sandbox:latest",
                frozenset({"bridge"}),
            )
        },
    )

    infos = backend.list_running()

    assert len(infos) == 1
    assert infos[0].requires_replacement is True
    assert infos[0].sandbox_url == ""
    assert "label=deerflow.role=sandbox" not in commands[0]


def test_open_list_reports_restricted_sandbox_for_fenced_replacement(monkeypatch):
    backend = _backend_for_inspect_tests()
    monkeypatch.setattr(
        "subprocess.run",
        lambda *_args, **_kwargs: SimpleNamespace(stdout="sandbox-old-restricted\n", stderr="", returncode=0),
    )
    monkeypatch.setattr(
        backend,
        "_batch_inspect",
        lambda _names, **_kwargs: {
            "sandbox-old-restricted": _ContainerInspection(
                1.0,
                None,
                {
                    "deerflow.role": "sandbox",
                    "deerflow.sandbox_id": "old-restricted",
                    "deerflow.network_mode": "isolated",
                },
                "sandbox:latest",
                frozenset({"deer-flow-sandbox-net-old"}),
            )
        },
    )

    infos = backend.list_running()

    assert len(infos) == 1
    assert infos[0].requires_replacement is True
    assert infos[0].sandbox_url == ""


def test_restricted_list_running_excludes_sidecars_for_overlapping_custom_prefix(monkeypatch):
    backend = _backend_for_inspect_tests()
    backend._network_mode = "allowlist"
    backend._container_prefix = "deer-flow"
    sandbox_id = "live"
    sandbox_name = "deer-flow-live"
    proxy_name, _ = backend._resource_names(sandbox_id)
    commands: list[list[str]] = []

    def fake_run(cmd, **_kwargs):
        commands.append(cmd)
        return SimpleNamespace(
            stdout=f"{sandbox_name}\n{proxy_name}\n",
            stderr="",
            returncode=0,
        )

    monkeypatch.setattr("subprocess.run", fake_run)
    inspected_batches: list[list[str]] = []

    def fake_batch_inspect(names, **_kwargs):
        inspected_batches.append(list(names))
        return {
            sandbox_name: _ContainerInspection(
                1.0,
                None,
                {
                    "deerflow.role": "sandbox",
                    "deerflow.sandbox_id": sandbox_id,
                    "deerflow.network_mode": "allowlist",
                },
                "sandbox:latest",
                frozenset(),
            ),
            proxy_name: _ContainerInspection(
                1.0,
                18080,
                {"deerflow.role": "network-proxy", "deerflow.sandbox_id": sandbox_id},
                "proxy:latest",
                frozenset(),
                "test-relay-token-that-is-at-least-32-bytes",
            ),
        }

    monkeypatch.setattr(backend, "_batch_inspect", fake_batch_inspect)
    checked: list[str] = []

    def compatible(current_sandbox_id, **_kwargs):
        checked.append(current_sandbox_id)
        return "compatible"

    monkeypatch.setattr(backend, "_restricted_resources_status", compatible)

    infos = backend.list_running()

    assert [info.sandbox_id for info in infos] == [sandbox_id]
    assert checked == [sandbox_id]
    assert "label=deerflow.role=sandbox" not in commands[0]
    sidecar_as_sandbox_id = proxy_name[len(backend._container_prefix) + 1 :]
    fabricated_proxy_name, _ = backend._resource_names(sidecar_as_sandbox_id)
    assert fabricated_proxy_name not in {name for batch in inspected_batches for name in batch}


def test_restricted_destroy_stops_pair_and_removes_both_networks(monkeypatch):
    backend = _backend_for_inspect_tests()
    backend._network_mode = "isolated"
    proxy_name, network_name = backend._resource_names("existing")
    egress_network_name = backend._egress_network_name("existing")
    stopped: list[str] = []
    commands: list[list[str]] = []
    monkeypatch.setattr(backend, "_stop_container", stopped.append)

    def fake_run(cmd, **_kwargs):
        commands.append(cmd)
        return SimpleNamespace(stdout="", stderr="", returncode=0)

    monkeypatch.setattr("subprocess.run", fake_run)
    backend.destroy(
        SandboxInfo(
            sandbox_id="existing",
            sandbox_url="http://localhost:18080",
            container_name="sandbox-existing",
            container_id="sandbox-container-id",
        )
    )

    assert stopped == ["sandbox-container-id", proxy_name]
    assert ["docker", "rm", "-f", proxy_name] in commands
    assert ["docker", "network", "rm", network_name] in commands
    assert ["docker", "network", "rm", egress_network_name] in commands


def test_open_mode_replacement_destroy_removes_restricted_sidecar_and_networks(monkeypatch):
    backend = _backend_for_inspect_tests()
    stopped: list[str] = []
    cleaned: list[tuple[str, bool]] = []
    monkeypatch.setattr(backend, "_stop_container", stopped.append)
    monkeypatch.setattr(
        backend,
        "_cleanup_restricted_resources",
        lambda sandbox_id, *, stop_sandbox=True: cleaned.append((sandbox_id, stop_sandbox)),
    )

    backend.destroy(
        SandboxInfo(
            sandbox_id="old-restricted",
            sandbox_url="",
            container_name="sandbox-old-restricted",
            requires_replacement=True,
        )
    )

    assert stopped == ["sandbox-old-restricted"]
    assert cleaned == [("old-restricted", False)]


def test_deny_pending_network_policy_events_uses_atomic_proxy_command(monkeypatch):
    backend = _restricted_backend()
    commands: list[list[str]] = []

    def fake_run(cmd, **_kwargs):
        commands.append(cmd)
        return SimpleNamespace(stdout="17\n", stderr="", returncode=0)

    monkeypatch.setattr("subprocess.run", fake_run)

    assert backend.deny_pending_network_policy_events("existing") is True
    proxy_name, _ = backend._resource_names("existing")
    assert commands == [["docker", "exec", proxy_name, "python", "/tmp/deerflow-network-proxy.py", "deny-pending"]]


def test_network_policy_helpers_route_through_proxy_commands(monkeypatch):
    backend = _restricted_backend()
    commands: list[list[str]] = []
    responses = iter(
        [
            SimpleNamespace(stdout=json.dumps([{"request_id": "req-1"}, "ignored"]), stderr="", returncode=0),
            SimpleNamespace(stdout="", stderr="", returncode=0),
            SimpleNamespace(stdout="", stderr="", returncode=0),
        ]
    )

    def fake_run(cmd, **_kwargs):
        commands.append(cmd)
        return next(responses)

    monkeypatch.setattr("subprocess.run", fake_run)

    assert backend.consume_network_policy_events("existing") == [{"request_id": "req-1"}]
    assert backend.deny_pending_network_policy_events("existing") is True
    assert backend.decide_network_policy_request("existing", "req-1", "allow_temporary") is True

    proxy_name, _ = backend._resource_names("existing")
    script = "/tmp/deerflow-network-proxy.py"
    assert commands == [
        ["docker", "exec", proxy_name, "python", script, "pending"],
        ["docker", "exec", proxy_name, "python", script, "deny-pending"],
        ["docker", "exec", proxy_name, "python", script, "decide", "req-1", "allow_temporary", "--ttl", "300"],
    ]


@pytest.mark.parametrize(
    "failure_factory",
    [
        lambda cmd: subprocess.TimeoutExpired(cmd=cmd, timeout=10),
        lambda cmd: FileNotFoundError("docker"),
        lambda cmd: OSError("docker daemon unavailable"),
        lambda cmd: ValueError("embedded null byte"),
    ],
    ids=["timeout-expired", "file-not-found", "os-error", "invalid-argument"],
)
def test_network_policy_helpers_degrade_when_docker_exec_fails(monkeypatch, caplog, failure_factory):
    backend = _restricted_backend()
    calls: list[list[str]] = []
    raised: list[BaseException] = []
    script = "/tmp/deerflow-network-proxy.py"
    request_id = "request-secret"

    def fake_run(cmd, **_kwargs):
        calls.append(cmd)
        error = failure_factory(cmd)
        raised.append(error)
        raise error

    def proxy_args(cmd: list[str]) -> list[str]:
        return cmd[cmd.index(script) + 1 :]

    monkeypatch.setattr("subprocess.run", fake_run)

    with caplog.at_level(logging.WARNING, logger="deerflow.community.aio_sandbox.local_backend"):
        assert backend.consume_network_policy_events("existing") == []
        assert backend.deny_pending_network_policy_events("existing") is False
        assert backend.decide_network_policy_request("existing", request_id, "allow_temporary") is False
        # An unread receipt is unknown, never "closed".
        with pytest.raises(RuntimeError, match="Could not read") as unread:
            backend.network_policy_request_pending("existing", request_id)

    assert request_id not in "".join(traceback.format_exception(unread.value))
    assert [proxy_args(call) for call in calls[:3]] == [
        ["pending"],
        ["deny-pending"],
        ["decide", request_id, "allow_temporary", "--ttl", "300"],
    ]
    warnings = [record for record in caplog.records if record.name == "deerflow.community.aio_sandbox.local_backend" and record.levelno == logging.WARNING]
    assert len(warnings) == len(calls)
    # TimeoutExpired carries the full command line, including the request id,
    # so the fixture is adversarial: the warning must not echo the arguments.
    assert request_id in calls[2]
    assert "--ttl" in calls[2]
    if isinstance(raised[2], subprocess.TimeoutExpired):
        assert request_id in str(raised[2])
        assert "--ttl" in str(raised[2])
    assert request_id not in caplog.text
    assert "--ttl" not in caplog.text


def test_network_card_reads_the_existing_proxy_receipt_after_a_gateway_restart(tmp_path, monkeypatch):
    from deerflow.community.aio_sandbox import network_proxy

    path = tmp_path / "policy.sqlite"
    monkeypatch.setattr(network_proxy, "POLICY_DB", path)
    monkeypatch.setenv("DEERFLOW_POLICY_DB", str(path))
    request = network_proxy.record_denial("itinerary.example", 443, "CONNECT")

    def pending():
        backend = _restricted_backend()
        proxy_name, _ = backend._resource_names("itinerary")

        def exec_in_proxy(cmd, **options):
            assert cmd[:4] == ["docker", "exec", proxy_name, "python"]
            return subprocess.run([sys.executable, *cmd[4:]], **options)

        monkeypatch.setattr(backend, "_run", exec_in_proxy)
        return backend.network_policy_request_pending("itinerary", request)

    assert not pending()
    assert network_proxy.pending_events()[0]["request_id"] == request
    assert pending()
    assert network_proxy.decide(request, "allow_temporary", 300)
    assert not pending()
    path.unlink()
    with pytest.raises(RuntimeError, match="Could not read"):
        pending()
    assert not path.exists()


def test_is_container_running_false_on_apple_container_not_found(monkeypatch):
    """Apple Container's generic "not found" is trusted when it names the container."""
    backend = _backend_for_inspect_tests()
    backend._runtime = "container"

    def fake_run(cmd, **kwargs):
        return SimpleNamespace(stdout="", stderr='Error: not found: "sandbox-apple"', returncode=1)

    monkeypatch.setattr("subprocess.run", fake_run)

    assert backend._is_container_running("sandbox-apple") is False


def test_is_container_running_raises_on_unrelated_not_found_error(monkeypatch):
    """Transient errors whose text contains "not found" must not be misread as a dead container."""
    backend = _backend_for_inspect_tests()

    def fake_run(cmd, **kwargs):
        return SimpleNamespace(stdout="", stderr="Error: credential helper not found in $PATH", returncode=1)

    monkeypatch.setattr("subprocess.run", fake_run)

    with pytest.raises(RuntimeError, match="Failed to inspect container sandbox-busy"):
        backend._is_container_running("sandbox-busy")


@pytest.mark.parametrize("runtime", ["docker", "container"])
def test_absence_does_not_treat_stopped_container_as_missing(monkeypatch, runtime):
    backend = _backend_for_inspect_tests()
    backend._runtime = runtime
    name = "sandbox-stopped"
    entry = {"Name": f"/{name}", "Id": "stopped-generation", "State": {"Running": False}} if runtime == "docker" else {"configuration": {"id": name}, "status": "stopped"}
    monkeypatch.setattr("subprocess.run", lambda *_args, **_kwargs: SimpleNamespace(stdout=json.dumps([entry]), stderr="", returncode=0))
    assert backend.is_absent("stopped") is False


@pytest.mark.parametrize("runtime", ["docker", "container"])
def test_absence_requires_runtime_confirmation(monkeypatch, runtime):
    backend = _backend_for_inspect_tests()
    backend._runtime = runtime
    name = f"{backend._container_prefix}-missing"
    error = f"Error: No such container: {name}" if runtime == "docker" else f'Error: not found: "{name}"'
    monkeypatch.setattr("subprocess.run", lambda *_args, **_kwargs: SimpleNamespace(stdout="", stderr=error, returncode=1))
    assert backend.is_absent("missing") is True
    monkeypatch.setattr("subprocess.run", lambda *_args, **_kwargs: SimpleNamespace(stdout="", stderr="daemon unavailable", returncode=1))
    with pytest.raises(RuntimeError):
        backend.is_absent("missing")


@pytest.mark.parametrize("operation", ["is_absent", "_is_container_running"])
@pytest.mark.parametrize(
    "error",
    [
        'Failed to initialize: unable to resolve docker endpoint: context "deerflow-container-review-missing": context not found: open /synthetic-home/.docker/contexts/meta/context/meta.json: no such file or directory',
        'unable to resolve docker endpoint: context "sandbox-missing": context not found',
        "Error: container runtime not found while inspecting sandbox-missing",
        "OCI runtime failed for container sandbox-missing: executable file not found in $PATH",
        "Error: No such object: sandbox-other",
        "Error response from daemon: No such container: sandbox-missing-extra",
        # Docker 29 lowercases the client-side scaffolding; the near-miss and
        # case-sensitivity rules must survive the normalization.
        "error: no such object: sandbox-other",
        "error response from daemon: no such container: sandbox-missing-extra",
        "error: no such object: Sandbox-Missing",
        "error: no such object",
        "error: no such image: sandbox-missing",
        "prefix error: no such object: sandbox-missing",
        "error: no such object: sandbox-missing suffix",
        "error: no such object: sandbox-missing\nError response from daemon: permission denied",
        "warning: using default context\nerror: no such object: sandbox-missing",
    ],
)
def test_runtime_absence_rejects_errors_not_about_the_requested_container(monkeypatch, operation, error):
    backend = _backend_for_inspect_tests()

    def failed(cmd, **kwargs):
        if kwargs.get("check"):
            raise subprocess.CalledProcessError(1, cmd, stderr=error)
        return SimpleNamespace(stdout="", stderr=error, returncode=1)

    monkeypatch.setattr("subprocess.run", failed)
    target = "missing" if operation == "is_absent" else "sandbox-missing"
    with pytest.raises((RuntimeError, subprocess.CalledProcessError)):
        getattr(backend, operation)(target)


@pytest.mark.parametrize("operation", ["is_absent", "_is_container_running", "_stop_container"])
@pytest.mark.parametrize(
    ("runtime", "error"),
    [
        ("docker", "Error: No such object: sandbox-missing"),
        ("docker", "Error response from daemon: No such container: sandbox-missing"),
        # Docker CLI v29 lowercases the client-side error scaffolding
        # ("error: no such object: <name>"); the name stays byte-exact.
        ("docker", "error: no such object: sandbox-missing"),
        ("docker", "error response from daemon: no such container: sandbox-missing"),
        # ArgumentParser prefers ContainerizationError.errorDescription, so
        # ContainerInspect's missing-resource message has no type or quotes.
        ("container", "Error: container not found: sandbox-missing"),
        ("container", 'Error: notFound: "container not found: sandbox-missing"'),
        ("container", 'notFound: "container not found: sandbox-missing"'),
        ("container", 'Error: not found: "sandbox-missing"'),
    ],
)
def test_runtime_absence_accepts_exact_missing_container_responses(monkeypatch, operation, runtime, error):
    backend = _backend_for_inspect_tests()
    backend._runtime = runtime

    def missing(cmd, **kwargs):
        if kwargs.get("check"):
            raise subprocess.CalledProcessError(1, cmd, stderr=error)
        return SimpleNamespace(stdout="[]", stderr=error, returncode=1)

    monkeypatch.setattr("subprocess.run", missing)
    target = "missing" if operation == "is_absent" else "sandbox-missing"
    result = getattr(backend, operation)(target)
    assert result is (True if operation == "is_absent" else False if operation == "_is_container_running" else None)


@pytest.mark.parametrize("state", ["created", "exited", "running", "dead"])
def test_inspect_runtime_observes_docker_generation_without_health_or_port(monkeypatch, state):
    backend = _backend_for_inspect_tests()
    commands = []
    entry = {"Id": "immutable-docker-generation", "Name": "/sandbox-existing", "Created": "2026-04-08T01:22:50Z", "State": {"Status": state, "Running": state == "running"}}

    def inspect(cmd, **kwargs):
        commands.append(cmd)
        assert 0 < kwargs["timeout"] <= 15
        return SimpleNamespace(stdout=json.dumps([entry]), stderr="", returncode=0)

    monkeypatch.setattr("subprocess.run", inspect)
    monkeypatch.setattr(backend, "_is_container_running", lambda *_args: pytest.fail("runtime inspection must not require running"))
    monkeypatch.setattr(backend, "_get_container_port", lambda *_args: pytest.fail("runtime inspection must not require a port"))
    monkeypatch.setattr(local_backend_module, "wait_for_sandbox_ready", lambda *_args, **_kwargs: pytest.fail("runtime inspection must not require health"))

    info = backend.inspect_runtime("existing")

    assert info is not None
    assert info.sandbox_id == "existing"
    assert info.container_name == "sandbox-existing"
    assert info.container_id == "immutable-docker-generation"
    assert info.created_at == 1775611370.0
    assert commands == [["docker", "inspect", "sandbox-existing"]]


def test_inspect_runtime_keeps_apple_resource_with_unknown_generation(monkeypatch):
    backend = _backend_for_inspect_tests()
    backend._runtime = "container"
    # ManagedContainer serializes configuration.id, which is the user-selected
    # logical name rather than an immutable generation; it cannot fence teardown.
    entry = {"id": "sandbox-existing", "configuration": {"id": "sandbox-existing"}, "status": {"state": "stopped"}}
    monkeypatch.setattr("subprocess.run", lambda *_args, **_kwargs: SimpleNamespace(stdout=json.dumps([entry]), stderr="", returncode=0))

    info = backend.inspect_runtime("existing")

    assert info is not None
    assert info.container_name == "sandbox-existing"
    assert info.container_id is None
    assert backend.is_absent("existing") is False


@pytest.mark.parametrize("proxy_missing", [False, True])
@pytest.mark.parametrize("persisted_mode", ["allowlist", "isolated"])
def test_inspect_runtime_recovers_restricted_proxy_port_without_losing_main_identity(monkeypatch, proxy_missing, persisted_mode):
    backend = _backend_for_inspect_tests()
    proxy_name, _ = backend._resource_names("existing")
    entry = {"Id": "main-generation", "Name": "/sandbox-existing", "Config": {"Labels": {"deerflow.network_mode": persisted_mode}}}
    proxy = {"Id": "proxy-generation", "Name": f"/{proxy_name}", "HostConfig": {"PortBindings": {"8080/tcp": [{"HostPort": "18080"}]}}}

    def runtime(cmd, **kwargs):
        if cmd[-1] == proxy_name:
            return SimpleNamespace(stdout="[]" if proxy_missing else json.dumps([proxy]), stderr=f"Error: No such object: {proxy_name}" if proxy_missing else "", returncode=1 if proxy_missing else 0)
        return SimpleNamespace(stdout=json.dumps([entry]), stderr="", returncode=0)

    monkeypatch.setattr("subprocess.run", runtime)
    info = backend.inspect_runtime("existing")
    assert info is not None
    assert info.container_id == "main-generation"
    assert info.sandbox_url == ("" if proxy_missing else "http://localhost:18080")


def test_inspect_runtime_propagates_unknown_proxy_port_probe(monkeypatch):
    backend = _backend_for_inspect_tests()
    proxy_name, _ = backend._resource_names("existing")
    entry = {"Id": "main-generation", "Name": "/sandbox-existing", "Config": {"Labels": {"deerflow.network_mode": "allowlist"}}}

    def runtime(cmd, **kwargs):
        if cmd[-1] == proxy_name:
            return SimpleNamespace(stdout="", stderr="daemon unavailable", returncode=1)
        return SimpleNamespace(stdout=json.dumps([entry]), stderr="", returncode=0)

    monkeypatch.setattr("subprocess.run", runtime)
    with pytest.raises(RuntimeError, match="daemon unavailable"):
        backend.inspect_runtime("existing")


def test_inspect_runtime_retains_direct_binding_during_network_mode_transition(monkeypatch):
    backend = _backend_for_inspect_tests()
    backend._network_mode = "allowlist"
    proxy_name, _ = backend._resource_names("existing")
    entry = {"Id": "legacy-generation", "Name": "/sandbox-existing", "HostConfig": {"PortBindings": {"8080/tcp": [{"HostPort": "18080"}]}}}

    def runtime(cmd, **kwargs):
        if cmd[-1] == proxy_name:
            return SimpleNamespace(stdout="[]", stderr=f"Error: No such object: {proxy_name}", returncode=1)
        return SimpleNamespace(stdout=json.dumps([entry]), stderr="", returncode=0)

    monkeypatch.setattr("subprocess.run", runtime)
    assert backend.inspect_runtime("existing").sandbox_url == "http://localhost:18080"


def test_inspect_runtime_does_not_inherit_another_generations_pending_port(monkeypatch):
    backend = _backend_for_inspect_tests()
    backend._pending_cleanup_ports["old-generation"] = ("existing", 18080)
    entry = {"Id": "replacement-generation", "Name": "/sandbox-existing"}
    monkeypatch.setattr("subprocess.run", lambda *_args, **_kwargs: SimpleNamespace(stdout=json.dumps([entry]), stderr="", returncode=0))
    info = backend.inspect_runtime("existing")
    assert info.container_id == "replacement-generation"
    assert info.sandbox_url == ""
    assert backend._pending_cleanup_ports == {"old-generation": ("existing", 18080)}


@pytest.mark.parametrize(
    "stderr, absent",
    [
        ("Error response from daemon: network sandbox-net-x not found", True),
        ("error: network sandbox-net-x not found", True),  # Docker 29 lowercase
        ("Error: No such network: sandbox-net-x", True),
        # A different network's absence, a context failure, or a lookalike
        # must raise instead of reading as absent.
        ("Error response from daemon: network sandbox-net-x-extra not found", False),
        ('context "sandbox-net-x": context not found', False),
        ("command not found: docker network inspect", False),
    ],
)
def test_inspect_network_uses_strict_missing_network_parser(monkeypatch, stderr, absent):
    """The non-strict inspect path shares the strict parser: context-name
    collisions and wrong-target errors raise instead of reading as absent."""
    backend = _restricted_backend()
    monkeypatch.setattr(
        "subprocess.run",
        lambda *a, **k: SimpleNamespace(stdout="[]", stderr=stderr, returncode=1),
    )

    if absent:
        assert backend._inspect_network("sandbox-net-x") is None
    else:
        with pytest.raises(RuntimeError):
            backend._inspect_network("sandbox-net-x")


@pytest.mark.parametrize("error_kind", ["context", "wrong-target", "wrong-target-lowercase", "case-drift", "active-endpoint", "prefix", "suffix", "mixed-stderr", "empty"])
def test_absent_teardown_preserves_pending_port_on_unknown_network_cleanup_error(monkeypatch, error_kind):
    backend = _restricted_backend()
    backend._pending_cleanup_ports["old-generation"] = ("existing", 18080)
    proxy_name, network_name = backend._resource_names("existing")
    errors = {
        "context": f'context "{network_name}": context not found',
        "wrong-target": f"Error response from daemon: network {network_name}-extra not found",
        "wrong-target-lowercase": f"error: network {network_name}-extra not found",
        "case-drift": f"error: network {network_name.upper()} not found",
        "active-endpoint": f"Error response from daemon: network {network_name} has active endpoints",
        "prefix": f"prefix error: network {network_name} not found",
        "suffix": f"error: network {network_name} not found suffix",
        "mixed-stderr": f"error: network {network_name} not found\nError response from daemon: permission denied",
        "empty": "",
    }
    released = []
    monkeypatch.setattr(local_backend_module, "release_port", released.append)
    monkeypatch.setattr(backend, "_stop_container", lambda *_args: None)

    def runtime(cmd, **kwargs):
        if cmd == ["docker", "rm", "-f", proxy_name]:
            return SimpleNamespace(stdout="", stderr="", returncode=0)
        return SimpleNamespace(stdout="", stderr=errors[error_kind], returncode=1)

    monkeypatch.setattr("subprocess.run", runtime)
    with pytest.raises(RuntimeError):
        backend.complete_absent_teardown("existing")
    assert released == []
    assert backend._pending_cleanup_ports == {"old-generation": ("existing", 18080)}


@pytest.mark.parametrize("error_style", ["legacy", "lowercase-scaffolding", "uppercase-scaffolding", "cli-exit-status"])
@pytest.mark.parametrize("sandbox_id", ["existing", "Mixed-Case"])
def test_absent_teardown_accepts_only_exact_missing_networks(monkeypatch, error_style, sandbox_id):
    backend = _restricted_backend()
    backend._pending_cleanup_ports["old-generation"] = (sandbox_id, 18080)
    released = []
    monkeypatch.setattr(local_backend_module, "release_port", released.append)
    monkeypatch.setattr(backend, "_stop_container", lambda *_args: None)
    commands = []
    # Docker CLI v29 lowercases client-side error scaffolding; the daemon-side
    # wrapper is stable, but both shapes must prove absence identically.
    error_formats = {
        "legacy": ("Error: No such container: {}", "Error response from daemon: network {} not found"),
        "lowercase-scaffolding": ("error: no such object: {}", "error: network {} not found"),
        "uppercase-scaffolding": ("ERROR: NO SUCH OBJECT: {}", "ERROR: NETWORK {} NOT FOUND"),
        "cli-exit-status": ("Error: No such container: {}", "Error response from daemon: network {} not found\nexit status 1\n"),
    }
    container_error, network_error = error_formats[error_style]

    def runtime(cmd, **kwargs):
        commands.append(cmd)
        if cmd[:3] == ["docker", "rm", "-f"]:
            return SimpleNamespace(stdout="", stderr=container_error.format(cmd[-1]), returncode=1)
        return SimpleNamespace(stdout="", stderr=network_error.format(cmd[-1]), returncode=1)

    monkeypatch.setattr("subprocess.run", runtime)
    backend.complete_absent_teardown(sandbox_id)
    assert released == [18080]
    assert backend._pending_cleanup_ports == {}
    assert ["docker", "network", "rm", backend._resource_names(sandbox_id)[1]] in commands
    assert ["docker", "network", "rm", backend._egress_network_name(sandbox_id)] in commands


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("Error response from daemon: network sandbox-net not found", True),
        ("error response from daemon: network sandbox-net not found", True),
        ("error: network sandbox-net not found", True),
        ("Error: No such network: sandbox-net", True),
        ("error: no such network: sandbox-net", True),
        ("No such network: sandbox-net", True),
        ("network sandbox-net not found", True),
        ("Error response from daemon: network sandbox-net not found\nexit status 1\n", True),
        ("Error response from daemon: network sandbox-net-extra not found\nexit status 1", False),
        ("Error response from daemon: network Sandbox-Net not found\nexit status 1", False),
        ("Error response from daemon: network sandbox-net not found\nexit status 2", False),
        ("Error response from daemon: network sandbox-net not found\npermission denied\nexit status 1", False),
        ("Error response from daemon: network sandbox-net not found\nexit status 1\nunknown failure", False),
        ("error: network sandbox-net-extra not found", False),
        ("error: network Sandbox-Net not found", False),
        ("error: no such network: sandbox-other", False),
        ("error: network sandbox-net has active endpoints", False),
        ('context "sandbox-net": context not found', False),
        ("", False),
    ],
)
def test_is_no_such_network_error_matches_scaffolding_case_insensitively(message, expected):
    assert local_backend_module._is_no_such_network_error(message, "sandbox-net") is expected


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        # Docker <=28 client-side and daemon-side forms.
        ("Error: No such object: sandbox-x", True),
        ("Error response from daemon: No such container: sandbox-x", True),
        ("No such object: sandbox-x", True),
        # Docker 29 lowercases the client-side scaffolding.
        ("error: no such object: sandbox-x", True),
        ("error response from daemon: no such container: sandbox-x", True),
        # Scaffolding is normalized; the name stays byte-exact and the whole
        # message must match.
        ("error: no such object: Sandbox-X", False),
        ("error: no such object: sandbox-x-extra", False),
        ("error: no such object", False),
        ("error: no such image: sandbox-x", False),
        ("prefix error: no such object: sandbox-x", False),
        ("error: no such object: sandbox-x suffix", False),
        # Apple Container forms stay exact-match.
        ("Error: container not found: sandbox-x", True),
        ('notFound: "container not found: sandbox-x"', True),
        ('Error: not found: "sandbox-x"', True),
        ("error: container not found: sandbox-x", False),
        ("", False),
    ],
)
def test_is_no_such_container_error_matches_scaffolding_case_insensitively(message, expected):
    assert local_backend_module._is_no_such_container_error(message, "sandbox-x") is expected


def test_apple_list_does_not_mark_unsupported_runtime_metadata_for_replacement(monkeypatch):
    backend = _backend_for_inspect_tests()
    backend._runtime = "container"
    entry = {"configuration": {"id": "sandbox-existing"}, "status": "running"}

    def runtime(cmd, **kwargs):
        return SimpleNamespace(stdout="sandbox-existing\n" if "ps" in cmd else json.dumps([entry]), stderr="", returncode=0)

    monkeypatch.setattr("subprocess.run", runtime)
    assert backend.list_running() == []
    assert backend.inspect_runtime("existing") is not None


def test_apple_batch_preserves_legacy_docker_shaped_metadata(monkeypatch):
    backend = _backend_for_inspect_tests()
    backend._runtime = "container"
    entry = {"Name": "/sandbox-existing", "NetworkSettings": {"Ports": {"8080/tcp": [{"HostPort": "18080"}]}}}
    monkeypatch.setattr("subprocess.run", lambda *_args, **_kwargs: SimpleNamespace(stdout=json.dumps([entry]), stderr="", returncode=0))
    assert backend._batch_inspect(["sandbox-existing"], strict=True)["sandbox-existing"].host_port == 18080


@pytest.mark.parametrize("runtime", ["docker", "container"])
def test_inspect_runtime_only_returns_none_for_authoritative_absence(monkeypatch, runtime):
    backend = _backend_for_inspect_tests()
    backend._runtime = runtime
    error = "Error: No such object: sandbox-missing" if runtime == "docker" else "Error: container not found: sandbox-missing"
    monkeypatch.setattr("subprocess.run", lambda *_args, **_kwargs: SimpleNamespace(stdout="[]", stderr=error, returncode=1))

    assert backend.inspect_runtime("missing") is None


@pytest.mark.parametrize(
    "payload",
    [
        "",
        "[]",
        "{}",
        "not JSON",
        json.dumps([{"Name": "/sandbox-other", "Id": "generation"}]),
        json.dumps([{"Name": "/sandbox-existing"}]),
        json.dumps([{"Name": "/sandbox-existing", "Id": 42}]),
        json.dumps([{"Name": "/sandbox-existing", "Id": "generation"}, {"Name": "/sandbox-existing", "Id": "other-generation"}]),
    ],
)
def test_inspect_runtime_fails_closed_on_incomplete_or_invalid_docker_response(monkeypatch, payload):
    backend = _backend_for_inspect_tests()
    monkeypatch.setattr("subprocess.run", lambda *_args, **_kwargs: SimpleNamespace(stdout=payload, stderr="", returncode=0))

    with pytest.raises(RuntimeError):
        backend.inspect_runtime("existing")
    with pytest.raises(RuntimeError):
        backend.is_absent("existing")


@pytest.mark.parametrize("failure", [OSError("runtime unavailable"), subprocess.TimeoutExpired("inspect", 5)])
def test_inspect_runtime_propagates_runtime_failures(monkeypatch, failure):
    backend = _backend_for_inspect_tests()

    def failed(*_args, **_kwargs):
        raise failure

    monkeypatch.setattr("subprocess.run", failed)
    with pytest.raises(RuntimeError):
        backend.inspect_runtime("existing")


def test_batch_inspect_keeps_present_generations_with_exact_partial_absence(monkeypatch):
    backend = _backend_for_inspect_tests()
    entry = {"Name": "/sandbox-existing", "Id": "immutable-generation"}
    monkeypatch.setattr("subprocess.run", lambda *_args, **_kwargs: SimpleNamespace(stdout=json.dumps([entry]), stderr="Error: No such object: sandbox-missing", returncode=1))

    inspections = backend._batch_inspect(["sandbox-existing", "sandbox-missing"], strict=True)

    assert list(inspections) == ["sandbox-existing"]
    assert inspections["sandbox-existing"].container_id == "immutable-generation"


def test_batch_inspect_does_not_accept_absence_of_an_unrequested_resource(monkeypatch):
    backend = _backend_for_inspect_tests()
    monkeypatch.setattr("subprocess.run", lambda *_args, **_kwargs: SimpleNamespace(stdout="[]", stderr="Error: No such object: sandbox-other", returncode=1))

    with pytest.raises(RuntimeError):
        backend._batch_inspect(["sandbox-existing"], strict=True)


def test_stop_container_passes_a_timeout(monkeypatch):
    """An unbounded `stop` can outlive the teardown lease that guards it.

    The `del:` marker keeps a peer from re-acquiring the container during the
    stop, but a lease can lapse (a store outage longer than the TTL) while a
    wedged daemon leaves `docker stop` blocked forever — and the stop then lands
    on a container the peer has since been handed. Bounding the call caps that
    exposure independently of the ownership layer.
    """
    backend = _backend_for_inspect_tests()
    seen = {}

    def fake_run(cmd, **kwargs):
        seen.update(kwargs)
        return SimpleNamespace(stdout="", stderr="", returncode=0)

    monkeypatch.setattr("subprocess.run", fake_run)
    backend._stop_container("sandbox-slow")

    assert seen.get("timeout") == backend._STOP_TIMEOUT_SECONDS


def test_failed_stop_is_not_reported_as_destroyed(monkeypatch):
    backend = _backend_for_inspect_tests()

    def denied(cmd, **_kwargs):
        raise subprocess.CalledProcessError(1, cmd, stderr="daemon denied stop")

    monkeypatch.setattr("subprocess.run", denied)
    with pytest.raises(subprocess.CalledProcessError):
        backend.destroy(SandboxInfo("sandbox", "http://localhost:18080", container_id="generation"))


def test_docker_discovery_preserves_runtime_generation(monkeypatch):
    import json

    import requests

    backend = _backend_for_inspect_tests()
    payload = [
        {
            "Id": "docker-generation",
            "Name": "/sandbox-existing",
            "Config": {"Image": "sandbox:latest", "Labels": {"deerflow.role": "sandbox", "deerflow.sandbox_id": "existing", "deerflow.network_mode": "open"}},
            "NetworkSettings": {"Ports": {"8080/tcp": [{"HostPort": "18080"}]}},
        }
    ]

    def runtime(cmd, **_kwargs):
        return SimpleNamespace(returncode=0, stdout="true" if "-f" in cmd else json.dumps(payload), stderr="")

    monkeypatch.setattr("subprocess.run", runtime)
    monkeypatch.setattr(requests.Session, "get", lambda *_args, **_kwargs: SimpleNamespace(status_code=200))

    info = backend.discover("existing")
    assert info is not None
    assert info.container_id == "docker-generation"


def test_stop_container_propagates_a_timeout_instead_of_reporting_success(monkeypatch):
    """A timed-out stop must not be swallowed like a failed one.

    `CalledProcessError` means the runtime answered "I could not stop it"; a
    timeout means we do not know, and the container is probably still running.
    Returning normally would let `_destroy_warm_entry` report a clean stop and
    drop the warm entry, leaking a running container nothing tracks.
    """
    backend = _backend_for_inspect_tests()

    def fake_run(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=kwargs["timeout"])

    monkeypatch.setattr("subprocess.run", fake_run)

    with pytest.raises(subprocess.TimeoutExpired):
        backend._stop_container("sandbox-wedged")


# ── Extended network syntax and IPv6 host normalization ──────────────────────


def test_start_container_rejects_extended_network_syntax_host(monkeypatch):
    """name=host attaches the host network namespace exactly like `host`;
    the raw string must not dodge the rejection."""
    backend = _backend_for_inspect_tests()
    _clear_hardening_env(monkeypatch)
    monkeypatch.setenv("DEER_FLOW_SANDBOX_NETWORK", "name=host")

    with pytest.raises(RuntimeError, match="DEER_FLOW_SANDBOX_NETWORK"):
        _capture_start_container_command(monkeypatch, backend)


def test_start_container_rejects_extended_network_syntax_none(monkeypatch):
    backend = _backend_for_inspect_tests()
    _clear_hardening_env(monkeypatch)
    monkeypatch.setenv("DEER_FLOW_SANDBOX_NETWORK", "name=none")

    with pytest.raises(RuntimeError, match="loopback-only"):
        _capture_start_container_command(monkeypatch, backend)


def test_start_container_rejects_extended_network_syntax_container(monkeypatch):
    backend = _backend_for_inspect_tests()
    _clear_hardening_env(monkeypatch)
    monkeypatch.setenv("DEER_FLOW_SANDBOX_NETWORK", "name=container:gateway")

    with pytest.raises(RuntimeError, match="DEER_FLOW_SANDBOX_NETWORK"):
        _capture_start_container_command(monkeypatch, backend)


def test_start_container_passes_extended_network_syntax_for_custom_networks(monkeypatch):
    """The legit name=<custom-net> long form (and network IDs) keep working."""
    backend = _backend_for_inspect_tests()
    _clear_hardening_env(monkeypatch)
    monkeypatch.setenv("DEER_FLOW_SANDBOX_NETWORK", "name=deer-flow-sandbox-egress")

    captured_cmd = _capture_start_container_command(monkeypatch, backend)

    assert captured_cmd[captured_cmd.index("--network") + 1] == "name=deer-flow-sandbox-egress"


@pytest.mark.parametrize("sandbox_host", ["fd00::1", "[fd00::1]"])
def test_discover_brackets_ipv6_sandbox_host_for_url(monkeypatch, sandbox_host):
    """Both IPv6 input forms must yield the same bracketed URL authority:
    the bare form used to produce the malformed http://fd00::1:<port>."""
    backend = _backend_for_inspect_tests()
    monkeypatch.setenv("DEER_FLOW_SANDBOX_HOST", sandbox_host)
    monkeypatch.setattr(backend, "_is_container_running", lambda name: True)
    monkeypatch.setattr(
        backend,
        "_batch_inspect",
        lambda *_args, **_kwargs: {
            "sandbox-sbx-ipv6": _ContainerInspection(
                1.0,
                18081,
                {},
                "sandbox:latest",
                frozenset({"bridge"}),
            )
        },
    )

    seen_urls = []

    def fake_ready(url, timeout):
        seen_urls.append(url)
        return True

    monkeypatch.setattr("deerflow.community.aio_sandbox.local_backend.wait_for_sandbox_ready", fake_ready)

    info = backend.discover("sbx-ipv6")

    assert info.sandbox_url == "http://[fd00::1]:18081"
    assert seen_urls == ["http://[fd00::1]:18081"]


@pytest.mark.parametrize("sandbox_host", ["fd00::1", "[fd00::1]"])
def test_create_brackets_ipv6_sandbox_host_for_url(monkeypatch, sandbox_host):
    backend = _backend_for_inspect_tests()
    monkeypatch.setenv("DEER_FLOW_SANDBOX_HOST", sandbox_host)
    monkeypatch.setattr(
        backend,
        "_start_container",
        lambda name, port, mounts=None, **_kwargs: "container-id",
    )
    monkeypatch.setattr("deerflow.community.aio_sandbox.local_backend.get_free_port", lambda start_port=None: 18082)

    info = backend.create(thread_id="t", sandbox_id="sbx-ipv6")

    assert info.sandbox_url == "http://[fd00::1]:18082"


def test_resolve_sandbox_host_address_accepts_bracketed_ipv6(monkeypatch):
    """The bracketed form must resolve (unbracketed for getaddrinfo) instead
    of failing through to the IPv4 bridge fallback."""
    from deerflow.community.aio_sandbox.local_backend import _resolve_sandbox_host_address

    infos = [(socket.AF_INET6, socket.SOCK_STREAM, 0, "", ("fd00::1", 0, 0, 0))]

    def fake_getaddrinfo(host, port, *args, **kwargs):
        assert host == "fd00::1", f"getaddrinfo must receive the unbracketed form, got {host!r}"
        return infos

    monkeypatch.setattr("deerflow.community.aio_sandbox.local_backend.socket.getaddrinfo", fake_getaddrinfo)

    assert _resolve_sandbox_host_address("[fd00::1]") == "[fd00::1]"


# ── Long-syntax fields in any position (Docker opts/network.go semantics) ────


@pytest.mark.parametrize(
    "network",
    [
        "name=host,gw-priority=0",
        "gw-priority=0,name=host",
        "name=host,alias=sbx",
    ],
)
def test_start_container_rejects_host_with_additional_long_syntax_fields(monkeypatch, network):
    """Docker accepts comma-separated fields in any order; both orderings
    select the host network and must not dodge the rejection."""
    backend = _backend_for_inspect_tests()
    _clear_hardening_env(monkeypatch)
    monkeypatch.setenv("DEER_FLOW_SANDBOX_NETWORK", network)

    with pytest.raises(RuntimeError, match="DEER_FLOW_SANDBOX_NETWORK"):
        _capture_start_container_command(monkeypatch, backend)


def test_start_container_rejects_none_with_additional_long_syntax_fields(monkeypatch):
    backend = _backend_for_inspect_tests()
    _clear_hardening_env(monkeypatch)
    monkeypatch.setenv("DEER_FLOW_SANDBOX_NETWORK", "gw-priority=0,name=none")

    with pytest.raises(RuntimeError, match="loopback-only"):
        _capture_start_container_command(monkeypatch, backend)


def test_start_container_rejects_container_mode_with_additional_long_syntax_fields(monkeypatch):
    backend = _backend_for_inspect_tests()
    _clear_hardening_env(monkeypatch)
    monkeypatch.setenv("DEER_FLOW_SANDBOX_NETWORK", "name=container:gateway,gw-priority=0")

    with pytest.raises(RuntimeError, match="DEER_FLOW_SANDBOX_NETWORK"):
        _capture_start_container_command(monkeypatch, backend)


def test_start_container_passes_long_syntax_custom_network_with_fields(monkeypatch):
    """A legit long-syntax value with extra fields keeps passing through verbatim."""
    backend = _backend_for_inspect_tests()
    _clear_hardening_env(monkeypatch)
    monkeypatch.setenv("DEER_FLOW_SANDBOX_NETWORK", "name=egressnet,gw-priority=1")

    captured_cmd = _capture_start_container_command(monkeypatch, backend)

    assert captured_cmd[captured_cmd.index("--network") + 1] == "name=egressnet,gw-priority=1"


def test_effective_network_target_last_name_field_wins():
    """Docker's parser lets a later name= field overwrite an earlier one."""
    from deerflow.community.aio_sandbox.local_backend import _effective_docker_network_target as target

    assert target("name=host,name=egressnet") == "egressnet"
    assert target("name=egressnet,name=host") == "host"
    assert target("gw-priority=0") == "gw-priority=0"  # no name= field: Docker errors itself
    assert target("bridge") == "bridge"
    assert target("1f2a" * 16) == "1f2a" * 16  # network ID passes through


# ── Real-image startup smoke tests (docker-gated) ────────────────────────────
# Keep the baseline default in sync with aio_sandbox_provider.DEFAULT_IMAGE.
_DEFAULT_AIO_IMAGE = "enterprise-public-cn-beijing.cr.volces.com/vefaas-public/all-in-one-sandbox:latest"
# Dedicated regression target for #5161. The workflow resolves this tag to an
# immutable digest before pytest runs so the CI result records the exact image.
_FOWNER_REGRESSION_AIO_IMAGE = "enterprise-public-cn-beijing.cr.volces.com/vefaas-public/all-in-one-sandbox:1.11.0"


def _docker_daemon_available() -> bool:
    try:
        subprocess.run(["docker", "info"], capture_output=True, timeout=30, check=True)
        return True
    except Exception:
        return False


def _assert_image_starts_under_hardened_capabilities(
    monkeypatch,
    *,
    image: str,
    sandbox_id: str,
    failure_label: str,
) -> None:
    from deerflow.community.aio_sandbox.backend import SANDBOX_LOCAL_PROVIDER_READY_TIMEOUT
    from deerflow.community.aio_sandbox.local_backend import wait_for_sandbox_ready

    if not _docker_daemon_available():
        pytest.skip("requires a running Docker daemon")

    backend = LocalContainerBackend(
        image=image,
        base_port=18210,
        container_prefix="sandbox-smoke",
        config_mounts=[],
        environment={},
    )
    _clear_hardening_env(monkeypatch)

    info = backend.create(thread_id="smoke", sandbox_id=sandbox_id)
    try:
        # The production deadline, single-sourced: the sync and async
        # provider paths destroy the container after exactly this budget, so
        # a longer one here could pass while every real acquisition fails.
        # (create() completes docker run — including the image pull — before
        # this timer starts, so the pull is not part of the budget.)
        ready = wait_for_sandbox_ready(info.sandbox_url, timeout=SANDBOX_LOCAL_PROVIDER_READY_TIMEOUT)
        if not ready:
            # Fail diagnosably: the entrypoint's own log tells us whether the
            # capability set is still incomplete (chown/chmod/useradd/su
            # errors) or the services are merely slow.
            logs = subprocess.run(
                ["docker", "logs", info.container_name],
                capture_output=True,
                text=True,
                timeout=30,
            )
            # supervisord only reports exit codes in the container log; the
            # failing program's own stderr goes to files inside the container.
            # Pull the usual suspects so the failure is actionable in CI.
            prog_logs = subprocess.run(
                [
                    "docker",
                    "exec",
                    info.container_name,
                    "sh",
                    "-c",
                    "cat /var/log/supervisor/* 2>/dev/null | tail -n 40; echo '--- nginx -t ---'; nginx -t 2>&1; echo '--- nginx error.log ---'; tail -n 20 /var/log/nginx/error.log 2>/dev/null",
                ],
                capture_output=True,
                text=True,
                timeout=30,
            )
            tail = "\n".join((logs.stdout + logs.stderr).splitlines()[-40:]) + "\n" + (prog_logs.stdout or "")
            pytest.fail(f"{failure_label} never became ready under the hardened capabilities: {info.sandbox_url}\n--- last 40 container log lines ---\n{tail}")
        assert backend.is_alive(info)
    finally:
        backend.destroy(info)


# `live`: pulls and runs external images, so the default offline suite
# (`make test` = `-m "not live"`) never touches the network. The daemon probe
# happens inside the helper — never at collection time.
@pytest.mark.live
def test_default_image_starts_under_hardened_capabilities(monkeypatch):
    """Preserve real-image coverage for the configured/default AIO image.

    This stays separate from the 1.11.0 regression because older images may
    not execute the FOWNER-gated chmod added by the newer startup path.
    """
    _assert_image_starts_under_hardened_capabilities(
        monkeypatch,
        image=os.environ.get("DEER_FLOW_SANDBOX_SMOKE_IMAGE", _DEFAULT_AIO_IMAGE),
        sandbox_id="caps-smoke-default",
        failure_label="configured/default image",
    )


@pytest.mark.live
def test_aio_1_11_image_starts_with_fowner_capability(monkeypatch):
    """Regression smoke for #5161 against the recommended AIO 1.11.0 image.

    Its entrypoint chmods /run/user/1000 after capabilities are dropped.
    Without FOWNER that startup path exits before readiness; reaching the
    endpoint proves the five-capability compatibility set covers the bug.
    """
    _assert_image_starts_under_hardened_capabilities(
        monkeypatch,
        image=os.environ.get("DEER_FLOW_SANDBOX_FOWNER_SMOKE_IMAGE", _FOWNER_REGRESSION_AIO_IMAGE),
        sandbox_id="caps-smoke-fowner-1-11",
        failure_label="AIO 1.11.0 FOWNER regression image",
    )


@pytest.mark.live
@pytest.mark.parametrize(
    ("variable", "default"),
    [("DEER_FLOW_SANDBOX_SMOKE_IMAGE", _DEFAULT_AIO_IMAGE), ("DEER_FLOW_SANDBOX_FOWNER_SMOKE_IMAGE", _FOWNER_REGRESSION_AIO_IMAGE)],
    ids=["default", "1.11.0"],
)
def test_aio_image_creates_a_new_file_through_the_write_gate(monkeypatch, variable, default):
    """Each supported image must confirm an absent file, in its own words or by
    the shell check. Otherwise ``write_file`` can create nothing on it."""
    from _aio_new_file_contract import assert_gated_write_creates_only_new_files

    from deerflow.community.aio_sandbox.aio_sandbox import AioSandbox
    from deerflow.community.aio_sandbox.backend import SANDBOX_LOCAL_PROVIDER_READY_TIMEOUT
    from deerflow.community.aio_sandbox.local_backend import wait_for_sandbox_ready

    if not _docker_daemon_available():
        pytest.skip("requires a running Docker daemon")
    backend = LocalContainerBackend(image=os.environ.get(variable, default), base_port=18410, container_prefix="sandbox-smoke", config_mounts=[], environment={})
    _clear_hardening_env(monkeypatch)
    info = backend.create(thread_id="smoke", sandbox_id="new-file-smoke")
    try:
        assert wait_for_sandbox_ready(info.sandbox_url, timeout=SANDBOX_LOCAL_PROVIDER_READY_TIMEOUT)
        sandbox = AioSandbox(id=info.sandbox_id, base_url=info.sandbox_url)
        try:
            assert_gated_write_creates_only_new_files(sandbox, "/tmp")
        finally:
            sandbox.close()
    finally:
        backend.destroy(info)


@pytest.mark.live
def test_restricted_network_proxy_enforces_and_approves_real_traffic(monkeypatch):
    """Exercise the Engine-28 bridge, API relay, proxy, event, and grant path."""
    if not _docker_daemon_available():
        pytest.skip("requires a running Docker daemon")

    image = os.environ.get("DEER_FLOW_SANDBOX_NETWORK_SMOKE_IMAGE", "python:3.12-alpine")
    backend = LocalContainerBackend(
        image=image,
        base_port=18310,
        container_prefix="sandbox-policy-smoke",
        config_mounts=[],
        environment={},
        network_config={
            "mode": "allowlist",
            "allow_domains": ["pypi.org"],
            "approval": "prompt",
            "temporary_grant_ttl": 300,
            "proxy_image": image,
        },
    )
    monkeypatch.delenv("DEER_FLOW_SANDBOX_BIND_HOST", raising=False)
    sandbox_id = "network-live"
    container_name = f"sandbox-policy-smoke-{sandbox_id}"
    proxy_name, network_name = backend._resource_names(sandbox_id)
    egress_network_name = backend._egress_network_name(sandbox_id)
    port = get_free_port(start_port=18310)
    relay_token = "live-relay-token-that-is-at-least-32-bytes"
    proxy_url = f"http://{proxy_name}:3128"

    try:
        assert backend._restricted_resources_status(sandbox_id) == "missing"
        backend._create_internal_network(network_name, sandbox_id)
        backend._create_egress_network(egress_network_name, sandbox_id)
        backend._start_network_proxy(proxy_name, network_name, egress_network_name, container_name, port, sandbox_id, relay_token)

        proxy_inspect = subprocess.run(
            ["docker", "inspect", proxy_name],
            capture_output=True,
            text=True,
            timeout=15,
        )
        assert proxy_inspect.returncode == 0, proxy_inspect.stderr
        proxy_networks = json.loads(proxy_inspect.stdout)[0]["NetworkSettings"]["Networks"]
        assert set(proxy_networks) == {network_name, egress_network_name}
        assert "bridge" not in proxy_networks
        proxy_egress_ip = proxy_networks[egress_network_name]["IPAddress"]
        outside = subprocess.run(
            [
                "docker",
                "run",
                "--rm",
                "--network",
                "bridge",
                image,
                "python",
                "-c",
                (f"import socket,sys\ntry:\n    socket.create_connection(({proxy_egress_ip!r}, 8080), timeout=2)\nexcept OSError:\n    sys.exit(0)\nsys.exit(42)"),
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
        assert outside.returncode == 0, outside.stderr or "a container on Docker's shared bridge reached the sandbox API relay"
        sandbox_labels = backend._restricted_labels(sandbox_id, "sandbox")
        sandbox = subprocess.run(
            [
                "docker",
                "run",
                "--rm",
                "-d",
                "--network",
                network_name,
                "--name",
                container_name,
                *(item for key, value in sandbox_labels.items() for item in ("--label", f"{key}={value}")),
                "-e",
                f"HTTP_PROXY={proxy_url}",
                "-e",
                f"HTTPS_PROXY={proxy_url}",
                "-e",
                f"http_proxy={proxy_url}",
                "-e",
                f"https_proxy={proxy_url}",
                image,
                "python",
                "-m",
                "http.server",
                "8080",
            ],
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert sandbox.returncode == 0, sandbox.stderr
        assert backend._restricted_resources_status(sandbox_id) == "compatible"
        backend._network_config["allow_domains"] = ["changed.example"]
        assert backend._restricted_resources_status(sandbox_id) == "mismatch"
        backend._network_config["allow_domains"] = ["pypi.org"]

        sandbox_url = f"http://127.0.0.1:{port}"
        unauthenticated = subprocess.run(
            ["curl", "--fail", "--silent", "--max-time", "2", sandbox_url],
            capture_output=True,
            text=True,
        )
        assert unauthenticated.returncode != 0
        deadline = time.time() + 20
        while time.time() < deadline:
            relay = subprocess.run(
                [
                    "curl",
                    "--fail",
                    "--silent",
                    "--max-time",
                    "2",
                    "-H",
                    f"X-DeerFlow-Relay-Token: {relay_token}",
                    sandbox_url,
                ],
                capture_output=True,
                text=True,
            )
            if relay.returncode == 0:
                break
            time.sleep(0.25)
        assert relay.returncode == 0, relay.stderr

        def sandbox_fetch(url: str, *, use_proxy: bool = True) -> subprocess.CompletedProcess[str]:
            proxy_handler = "urllib.request.ProxyHandler()" if use_proxy else "urllib.request.ProxyHandler({})"
            code = f"import urllib.request; opener=urllib.request.build_opener({proxy_handler}); print(opener.open({url!r}, timeout=15).status)"
            return subprocess.run(
                ["docker", "exec", container_name, "python", "-c", code],
                capture_output=True,
                text=True,
                timeout=25,
            )

        allowed = sandbox_fetch("https://pypi.org/simple/")
        assert allowed.returncode == 0, allowed.stderr
        assert allowed.stdout.strip() == "200"

        denied = sandbox_fetch("https://example.com/")
        assert denied.returncode != 0
        events = backend.consume_network_policy_events(sandbox_id)
        assert [(event["host"], event["port"]) for event in events] == [("example.com", 443)]

        request_id = str(events[0]["request_id"])
        assert backend.decide_network_policy_request(sandbox_id, request_id, "allow_temporary")
        approved = sandbox_fetch("https://example.com/")
        assert approved.returncode == 0, approved.stderr
        assert approved.stdout.strip() == "200"

        metadata = sandbox_fetch("http://169.254.169.254/latest/meta-data/")
        assert metadata.returncode != 0
        assert backend.consume_network_policy_events(sandbox_id) == []

        direct = sandbox_fetch("https://example.com/", use_proxy=False)
        assert direct.returncode != 0
    finally:
        # This test builds the sidecar set by hand, so it has no start token to
        # authorize the rollback's gated stop; stop its own container directly.
        backend._stop_container(container_name)
        backend._cleanup_restricted_resources(sandbox_id, stop_sandbox=False)
        release_port(port)


def test_start_container_preinitialized_image_can_drop_startup_caps(monkeypatch):
    """A custom, pre-initialized non-root image never runs the root handoff,
    so CHOWN/FOWNER/SETUID/SETGID/DAC_OVERRIDE must not stay available for
    the container's lifetime (chown/chmod on bind mounts, UID/GID
    impersonation). Opting out with DEER_FLOW_SANDBOX_IMAGE_STARTUP_CAPS=0
    drops every capability."""
    backend = LocalContainerBackend(
        image="my-preinitialized-sandbox:latest",
        base_port=8080,
        container_prefix="sandbox",
        config_mounts=[],
        environment={},
    )
    _clear_hardening_env(monkeypatch)
    monkeypatch.setenv("DEER_FLOW_SANDBOX_IMAGE_STARTUP_CAPS", "0")

    captured_cmd = _capture_start_container_command(monkeypatch, backend)

    assert "--cap-drop=ALL" in captured_cmd
    assert not [arg for arg in captured_cmd if arg.startswith("--cap-add=")]
    security_opts = [captured_cmd[i + 1] for i, arg in enumerate(captured_cmd) if arg == "--security-opt"]
    assert "no-new-privileges" in security_opts


# ── Provenance: what ``create`` returned, in the backend's own words ─────


def test_open_create_reports_a_fresh_start_as_created(monkeypatch):
    backend = _backend_for_inspect_tests()
    monkeypatch.setattr(backend, "_start_container", lambda *_args, **_kwargs: "container-id")
    monkeypatch.setattr("deerflow.community.aio_sandbox.local_backend.get_free_port", lambda start_port=None: 18080)

    info = backend.create(thread_id="thread", sandbox_id="fresh-open")

    assert info.provenance == "created"
    assert "provenance" not in info.to_dict()


def test_open_create_reports_a_name_conflict_adoption_as_rediscovered(monkeypatch):
    """The ordinary name-conflict return path through the real control flow."""
    backend = _backend_for_inspect_tests()
    existing = SandboxInfo(sandbox_id="conflicted", sandbox_url="http://localhost:18081", container_name="sandbox-conflicted")

    def _conflict(*_args, **_kwargs):
        raise RuntimeError('docker: Error response from daemon: Conflict. The container name "/sandbox-conflicted" is already in use by container "abc".')

    monkeypatch.setattr(backend, "_start_container", _conflict)
    monkeypatch.setattr(backend, "discover", lambda _sandbox_id: existing)
    monkeypatch.setattr("deerflow.community.aio_sandbox.local_backend.get_free_port", lambda start_port=None: 18080)

    info = backend.create(thread_id="thread", sandbox_id="conflicted")

    assert info.sandbox_id == "conflicted"
    assert info.sandbox_url == existing.sandbox_url
    assert info.provenance == "rediscovered"
    assert existing.provenance == "unknown", "discovery's own record is left as it was"


def test_open_create_name_conflict_without_an_adoptable_container_still_raises(monkeypatch):
    backend = _backend_for_inspect_tests()

    def _conflict(*_args, **_kwargs):
        raise RuntimeError('Conflict. The container name "/sandbox-x" is already in use by container "abc".')

    monkeypatch.setattr(backend, "_start_container", _conflict)
    monkeypatch.setattr(backend, "discover", lambda _sandbox_id: None)
    monkeypatch.setattr("deerflow.community.aio_sandbox.local_backend.get_free_port", lambda start_port=None: 18080)

    with pytest.raises(RuntimeError, match="already in use"):
        backend.create(thread_id="thread", sandbox_id="x")


def test_restricted_create_reports_a_compatible_existing_set_as_rediscovered(monkeypatch):
    """The ``_ExistingRestrictedSandbox`` return path through the real control flow."""
    backend = _restricted_backend()
    existing = SandboxInfo(
        sandbox_id="restricted-existing",
        sandbox_url="http://localhost:18082",
        container_name="sandbox-restricted-existing",
        request_headers={"X-DeerFlow-Relay-Token": "relay"},
    )
    monkeypatch.setattr(backend, "_restricted_resources_status", lambda *_args, **_kwargs: "compatible")
    monkeypatch.setattr(backend, "discover", lambda _sandbox_id: existing)
    monkeypatch.setattr("deerflow.community.aio_sandbox.local_backend.get_free_port", lambda start_port=None: 18080)

    info = backend.create(thread_id="thread", sandbox_id="restricted-existing")

    assert info.provenance == "rediscovered"
    assert info.request_headers == existing.request_headers


def test_restricted_create_reports_a_fresh_set_as_created(monkeypatch):
    backend = _restricted_backend()
    monkeypatch.setattr(backend, "_restricted_resources_status", lambda *_args, **_kwargs: "missing")
    monkeypatch.setattr(backend, "_create_internal_network", lambda *_args: None)
    monkeypatch.setattr(backend, "_create_egress_network", lambda *_args: None)
    monkeypatch.setattr(backend, "_start_network_proxy", lambda *_args, **_kwargs: "172.24.0.2")
    monkeypatch.setattr(backend, "_start_container", lambda *_args, **_kwargs: "container-id")
    monkeypatch.setattr("deerflow.community.aio_sandbox.local_backend.get_free_port", lambda start_port=None: 18080)

    info = backend.create(thread_id="thread", sandbox_id="restricted-fresh")

    assert info.provenance == "created"


# ── Destroy reports what is established absent, never what was attempted ─

# Lenient so the file collects on a tree without the contract; the outcome
# tests then fail on ``None`` coming back rather than on an import.
DestroyOutcome = getattr(_backend_mod, "DestroyOutcome", None)


def _destroy_probe(monkeypatch, backend, *, containers: set[str], networks: set[str], faults: dict[str, str] | None = None):
    """Inventory-backed subprocess stand-in for one restricted destroy.

    Successful stop/rm/network rm commands remove from the inventory; a
    ``refuse`` fault leaves the resource and answers non-zero; a ``daemon``
    fault makes every command fail with the daemon's error and every
    inspection unanswerable.
    """
    faults = faults or {}
    calls: list[list[str]] = []
    daemon_down = "Cannot connect to the Docker daemon at unix:///var/run/docker.sock. Is the docker daemon running?"

    def fake_run(cmd, **kwargs):
        calls.append(list(cmd))
        verb = cmd[1]
        if faults.get("daemon"):
            if verb == "stop":
                raise subprocess.CalledProcessError(1, cmd, stderr=daemon_down)
            return SimpleNamespace(stdout="", stderr=daemon_down, returncode=1)
        if verb == "inspect":
            name = cmd[-1]
            return SimpleNamespace(stdout="id\n", stderr="", returncode=0) if name in containers else SimpleNamespace(stdout="", stderr=f"Error: No such object: {name}", returncode=1)
        if verb == "network" and cmd[2] == "inspect":
            name = cmd[3]
            return SimpleNamespace(stdout='[{"Driver":"bridge","Internal":true,"Labels":{},"Options":{}}]', stderr="", returncode=0) if name in networks else SimpleNamespace(stdout="", stderr=f"Error: No such network: {name}", returncode=1)
        if verb == "stop":
            # `docker stop` carries a grace flag before the name; the name is last.
            name = cmd[-1]
            if faults.get(f"stop:{name}") == "refuse":
                raise subprocess.CalledProcessError(1, cmd, stderr="synthetic Docker daemon refusal")
            if faults.get(f"stop:{name}") == "timeout":
                raise subprocess.TimeoutExpired(cmd=cmd, timeout=1)
            containers.discard(name)
            return SimpleNamespace(stdout="", stderr="", returncode=0)
        if verb == "rm":
            name = cmd[-1]
            if faults.get(f"rm:{name}") == "refuse":
                return SimpleNamespace(stdout="", stderr="synthetic Docker daemon refusal", returncode=1)
            present = name in containers
            containers.discard(name)
            return SimpleNamespace(stdout="", stderr="" if present else f"Error: No such container: {name}", returncode=0 if present else 1)
        if verb == "network" and cmd[2] == "rm":
            name = cmd[3]
            if faults.get(f"network_rm:{name}") == "refuse":
                return SimpleNamespace(stdout="", stderr="synthetic Docker daemon refusal", returncode=1)
            present = name in networks
            networks.discard(name)
            return SimpleNamespace(stdout="", stderr="" if present else f"Error: No such network: {name} not found", returncode=0 if present else 1)
        raise AssertionError(cmd)

    monkeypatch.setattr("subprocess.run", fake_run)
    return calls


def _restricted_set(backend, sandbox_id: str) -> tuple[set[str], set[str]]:
    proxy, network = backend._resource_names(sandbox_id)
    return {f"sandbox-{sandbox_id}", proxy}, {network, backend._egress_network_name(sandbox_id)}


def _info(sandbox_id: str) -> SandboxInfo:
    return SandboxInfo(sandbox_id=sandbox_id, sandbox_url="http://localhost:18080", container_name=f"sandbox-{sandbox_id}")


def test_restricted_destroy_reports_absent_only_when_every_member_is_gone(monkeypatch):
    backend = _restricted_backend()
    containers, networks = _restricted_set(backend, "gone")
    _destroy_probe(monkeypatch, backend, containers=containers, networks=networks)

    assert backend.destroy(_info("gone")) is DestroyOutcome.ABSENT
    assert containers == set() and networks == set()


def test_restricted_destroy_with_every_command_refused_is_failed_not_absent(monkeypatch):
    backend = _restricted_backend()
    containers, networks = _restricted_set(backend, "stuck")
    proxy, network = backend._resource_names("stuck")
    faults = {"stop:sandbox-stuck": "refuse", f"stop:{proxy}": "refuse", f"rm:{proxy}": "refuse", f"network_rm:{network}": "refuse", f"network_rm:{backend._egress_network_name('stuck')}": "refuse"}
    _destroy_probe(monkeypatch, backend, containers=containers, networks=networks, faults=faults)

    assert backend.destroy(_info("stuck")) is DestroyOutcome.FAILED
    assert len(containers) == 2 and len(networks) == 2, "nothing was removed, and nothing was reported removed"


def test_restricted_destroy_with_a_sidecar_left_behind_is_partial(monkeypatch):
    backend = _restricted_backend()
    containers, networks = _restricted_set(backend, "half")
    proxy, _network = backend._resource_names("half")
    _destroy_probe(monkeypatch, backend, containers=containers, networks=networks, faults={f"stop:{proxy}": "refuse", f"rm:{proxy}": "refuse"})

    assert backend.destroy(_info("half")) is DestroyOutcome.PARTIAL
    assert containers == {proxy} and networks == set()


def test_restricted_destroy_with_the_daemon_down_is_unknown_not_absent(monkeypatch):
    """Every command fails with the daemon's error and nothing can be observed: unknown, nothing reported removed."""
    backend = _restricted_backend()
    containers, networks = _restricted_set(backend, "blind")
    proxy, _network = backend._resource_names("blind")
    calls = _destroy_probe(monkeypatch, backend, containers=containers, networks=networks, faults={"daemon": "1"})

    assert backend.destroy(_info("blind")) is DestroyOutcome.UNKNOWN
    assert ["docker", "stop", "-t", str(backend._STOP_GRACE_SECONDS), "sandbox-blind"] in calls and ["docker", "rm", "-f", proxy] in calls, "the commands were attempted"
    assert len(containers) == 2 and len(networks) == 2


def test_restricted_destroy_stop_timeout_is_unknown_and_still_attempts_the_rest(monkeypatch):
    backend = _restricted_backend()
    containers, networks = _restricted_set(backend, "slow")
    proxy, _network = backend._resource_names("slow")
    calls = _destroy_probe(monkeypatch, backend, containers=containers, networks=networks, faults={"stop:sandbox-slow": "timeout"})

    assert backend.destroy(_info("slow")) is DestroyOutcome.UNKNOWN
    assert ["docker", "stop", "-t", str(backend._STOP_GRACE_SECONDS), proxy] in calls, "the sidecar was still stopped"
    assert "sandbox-slow" in containers


def test_restricted_destroy_of_an_already_absent_set_is_absent_and_idempotent(monkeypatch):
    backend = _restricted_backend()
    _destroy_probe(monkeypatch, backend, containers=set(), networks=set())

    assert backend.destroy(_info("never")) is DestroyOutcome.ABSENT


def test_open_mode_destroy_reports_absent_only_when_the_container_is_gone(monkeypatch):
    backend = _backend_for_inspect_tests()
    containers: set[str] = {"sandbox-open"}
    _destroy_probe(monkeypatch, backend, containers=containers, networks=set())
    assert backend.destroy(_info("open")) is DestroyOutcome.ABSENT

    containers.add("sandbox-open")
    _destroy_probe(monkeypatch, backend, containers=containers, networks=set(), faults={"stop:sandbox-open": "refuse"})
    assert backend.destroy(_info("open")) is DestroyOutcome.FAILED
    assert containers == {"sandbox-open"}


@pytest.mark.parametrize(
    ("observation", "expected"),
    [
        ("removing", DestroyOutcome.ABSENT),
        ("replacement", DestroyOutcome.UNKNOWN),
        ("renamed", DestroyOutcome.UNKNOWN),
        ("probe-failed", DestroyOutcome.UNKNOWN),
        ("malformed", DestroyOutcome.UNKNOWN),
        ("running", DestroyOutcome.FAILED),
        ("not-auto-remove", DestroyOutcome.FAILED),
        ("still-removing", DestroyOutcome.FAILED),
    ],
)
def test_open_docker_stop_waits_only_for_its_exact_auto_removal(monkeypatch, observation, expected):
    backend = _backend_for_inspect_tests()
    info = _info("open")
    cid = info.container_id = "a" * 64
    name = info.container_name
    commands = []

    def docker(cmd, **kwargs):
        commands.append(cmd)
        if cmd[1] == "stop":
            return SimpleNamespace(returncode=0)
        assert cmd[1] == "inspect"
        ref = cmd[-1]
        assert ref in (name, cid)
        if observation == "probe-failed":
            return SimpleNamespace(returncode=1, stdout="[]", stderr="Docker unavailable")
        if (observation == "removing" and len(commands) > 2) or (observation == "renamed" and ref == name):
            return SimpleNamespace(returncode=1, stdout="[]", stderr=f"error: no such object: {ref}")
        entry = {
            "Id": "b" * 64 if observation == "replacement" else cid,
            "Name": "/renamed" if observation == "renamed" else "/" + name,
            "State": {"Running": observation == "running", "Status": "running" if observation == "running" else "removing"},
            "HostConfig": {"AutoRemove": observation != "not-auto-remove"},
        }
        if observation == "malformed":
            entry["State"] = {}
        return SimpleNamespace(returncode=0, stdout=json.dumps([entry]), stderr="")

    monkeypatch.setattr(backend, "_run", docker)
    monkeypatch.setattr(local_backend_module, "_OPEN_REMOVAL_SECONDS", 0.15)
    assert backend.destroy(info) is expected
    assert [cmd for cmd in commands if cmd[1] != "inspect"] == [["docker", "stop", "-t", str(backend._STOP_GRACE_SECONDS), cid]]
    if expected is DestroyOutcome.ABSENT:
        assert [cmd[-1] for cmd in commands[-2:]] == [name, cid]


def test_stop_container_asks_for_a_short_grace_period(monkeypatch):
    """A person waits through this stop, and the grace period buys nothing.

    Capacity eviction stops a parked container in the foreground of somebody's
    next message: `_evict_oldest_warm` runs inside the acquisition, before the
    turn's first model request. Both members of the set ignore SIGTERM — the
    sandbox's init is a bash script with no trap, the sidecar a Python server
    that installs no handler — so every stop already ends in the runtime's
    SIGKILL, and the default ten-second grace is ten seconds of waiting that
    changes nothing about how the container dies. Measured on the released
    images at the profile's limits: 10.94s + 10.68s with the default grace,
    1.74s + 1.63s at `-t 1`, both exiting 137 either way.

    The flag is what makes the escalation prompt, so it is asserted on the
    command rather than inferred from the wall clock.
    """
    backend = _backend_for_inspect_tests()
    seen: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        seen.append(list(cmd))
        return SimpleNamespace(stdout="", stderr="", returncode=0)

    monkeypatch.setattr("subprocess.run", fake_run)
    backend._stop_container("sandbox-parked")

    assert seen == [["docker", "stop", "-t", str(backend._STOP_GRACE_SECONDS), "sandbox-parked"]]
    assert backend._STOP_GRACE_SECONDS < backend._STOP_TIMEOUT_SECONDS


def test_stop_container_leaves_a_runtime_that_is_not_docker_on_its_own_default(monkeypatch):
    """Apple Container's `stop` grace flag is not verified here, so it is not sent.

    The tenant profile and CI are Docker, where the flag is measured. The macOS
    developer runtime keeps the behaviour it has rather than gaining a spelling
    nobody in this repository has run.
    """
    backend = _backend_for_inspect_tests()
    backend._runtime = "container"
    seen: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        seen.append(list(cmd))
        return SimpleNamespace(stdout="", stderr="", returncode=0)

    monkeypatch.setattr("subprocess.run", fake_run)
    backend._stop_container("sandbox-parked")

    assert seen == [["container", "stop", "sandbox-parked"]]


def test_a_sandbox_is_labelled_with_whose_it_is_so_a_restarted_gateway_can_attribute_it(monkeypatch):
    """Adopted after a restart, a sandbox whose owner is unknown cannot be stopped when that owner is turned off."""
    backend = _backend_for_inspect_tests()
    captured: dict[str, object] = {}

    def fake_start(*_args, **kwargs):
        captured.update(kwargs)
        return "container-id"

    monkeypatch.setattr(backend, "_start_container", fake_start)
    monkeypatch.setattr("deerflow.community.aio_sandbox.local_backend.get_free_port", lambda start_port=None: 18080)

    backend.create(thread_id="thread-1", sandbox_id="owned-open", user_id="user-1")

    assert len(captured["labels"].pop("deerflow.start_token")) == 32
    assert captured["labels"] == {
        "deerflow.sandbox_id": "owned-open",
        "deerflow.role": "sandbox",
        "deerflow.network_mode": "open",
        "deerflow.owner_user_id": "user-1",
        "deerflow.thread_id": "thread-1",
    }


def test_a_helper_s_sandbox_also_says_which_conversation_it_belongs_to(monkeypatch):
    from deerflow.config.paths import SkillSandboxScope

    backend, captured = _backend_for_inspect_tests(), {}
    monkeypatch.setattr(backend, "_start_container", lambda *_args, **kwargs: captured.update(kwargs["labels"]) or "container-id")
    monkeypatch.setattr("deerflow.community.aio_sandbox.local_backend.get_free_port", lambda start_port=None: 18080)
    scope = SkillSandboxScope("thread-1", {"docx"})

    created = backend.create(thread_id=scope, sandbox_id="helper", user_id="user-1")

    assert captured["deerflow.thread_id"] == str(scope) and captured["deerflow.data_thread_id"] == "thread-1"
    assert created.owner == ("user-1", str(scope)) and created.conversation == ("user-1", "thread-1")
    monkeypatch.setattr(
        backend,
        "_batch_inspect",
        lambda *_args, **_kwargs: {
            "sandbox-helper": _ContainerInspection(1.0, 18080, captured, "sandbox:latest", frozenset({"bridge"})),
            "sandbox-older": _ContainerInspection(1.0, 18081, {key: value for key, value in captured.items() if key != "deerflow.data_thread_id"} | {"deerflow.sandbox_id": "older"}, "sandbox:latest", frozenset({"bridge"})),
            "sandbox-chat": _ContainerInspection(1.0, 18082, {**captured, "deerflow.sandbox_id": "chat", **backend._owner_labels("user-1", "thread-1")}, "sandbox:latest", frozenset({"bridge"})),
        },
    )
    monkeypatch.setattr("subprocess.run", lambda *_args, **_kwargs: SimpleNamespace(stdout="sandbox-helper\nsandbox-older\nsandbox-chat\n", stderr="", returncode=0))
    assert {info.sandbox_id: info.conversation for info in backend.list_running()} == {"helper": ("user-1", "thread-1"), "older": None, "chat": ("user-1", "thread-1")}


def test_a_restricted_sandbox_is_labelled_with_its_owner_and_stays_compatible(monkeypatch):
    backend = _restricted_backend()
    started: dict[str, dict] = {}

    def fake_start(container_name, *_args, **kwargs):
        started[container_name] = kwargs["labels"]
        return "container-id"

    monkeypatch.setattr(backend, "_restricted_resources_status", lambda *_args, **_kwargs: "missing")
    monkeypatch.setattr(backend, "_create_internal_network", lambda *_args: None)
    monkeypatch.setattr(backend, "_create_egress_network", lambda *_args: None)
    monkeypatch.setattr(backend, "_start_network_proxy", lambda *_args, **_kwargs: "10.0.0.2")
    monkeypatch.setattr(backend, "_start_container", fake_start)
    monkeypatch.setattr("deerflow.community.aio_sandbox.local_backend.get_free_port", lambda start_port=None: 18080)

    backend.create(thread_id="thread-1", sandbox_id="owned-restricted", user_id="user-1")

    labels = started["sandbox-owned-restricted"]
    assert labels["deerflow.owner_user_id"] == "user-1" and labels["deerflow.thread_id"] == "thread-1"
    assert backend._labels_match(labels, backend._restricted_labels("owned-restricted", "sandbox")), "the owner is not part of the policy identity"


def test_listing_running_sandboxes_reads_whose_each_is_and_none_for_an_unlabelled_one(monkeypatch):
    backend = _backend_for_inspect_tests()
    identity = {"deerflow.role": "sandbox", "deerflow.network_mode": "open"}
    monkeypatch.setattr(
        backend,
        "_batch_inspect",
        lambda *_args, **_kwargs: {
            "sandbox-owned": _ContainerInspection(1.0, 18080, {**identity, "deerflow.sandbox_id": "owned", "deerflow.owner_user_id": "user-1", "deerflow.thread_id": "thread-1"}, "sandbox:latest", frozenset({"bridge"})),
            "sandbox-older": _ContainerInspection(1.0, 18081, {**identity, "deerflow.sandbox_id": "older"}, "sandbox:latest", frozenset({"bridge"})),
            "sandbox-half": _ContainerInspection(1.0, 18082, {**identity, "deerflow.sandbox_id": "half", "deerflow.owner_user_id": "user-1"}, "sandbox:latest", frozenset({"bridge"})),
        },
    )
    monkeypatch.setattr("subprocess.run", lambda *_args, **_kwargs: SimpleNamespace(stdout="sandbox-owned\nsandbox-older\nsandbox-half\n", stderr="", returncode=0))

    owners = {info.sandbox_id: info.owner for info in backend.list_running()}

    assert owners == {"owned": ("user-1", "thread-1"), "older": None, "half": None}, "half an owner is no owner: it stays unattributed"


def test_a_sandbox_without_a_thread_or_a_user_carries_no_owner_label():
    assert LocalContainerBackend._owner_labels("user-1", None) == {}
    assert LocalContainerBackend._owner_labels(None, "thread-1") == {}


def test_the_owner_is_not_part_of_a_restricted_sandbox_s_identity_labels():
    """Older unlabelled sets must stay compatible: the expected set names identity and policy only."""
    backend = _restricted_backend()

    assert set(backend._restricted_labels("x", "sandbox")) == {"deerflow.sandbox_id", "deerflow.role", "deerflow.network_mode", "deerflow.network_policy_digest"}


def test_docker_subprocess_calls_pin_utf8_decoding(monkeypatch):
    """Locale-default text decoding silently loses docker CLI output on hosts
    whose ANSI code page is not UTF-8 (e.g. cp936 Chinese Windows): the decode
    error surfaces inside subprocess's reader thread, so ``stdout``/``stderr``
    come back ``None``, and JSON-parsing call sites either crash on ``None``
    or silently mis-parse. Every text-mode call in this module must therefore
    pin ``encoding="utf-8"`` with ``errors="replace"``.
    """
    seen: list[dict] = []

    def fake_run(cmd, **kwargs):
        seen.append(kwargs)
        return SimpleNamespace(stdout='"Debian GNU/Linux 15"\n', stderr="", returncode=0)

    _docker_server_is_desktop.cache_clear()
    monkeypatch.setattr("subprocess.run", fake_run)
    try:
        backend = LocalContainerBackend(
            image="sandbox:latest",
            base_port=8080,
            container_prefix="sandbox",
            config_mounts=[],
            environment={},
        )
        assert backend._docker_server_is_desktop() is False
    finally:
        _docker_server_is_desktop.cache_clear()

    assert seen, "expected the docker detection path to shell out"
    for kwargs in seen:
        assert kwargs.get("encoding") == "utf-8", kwargs
        assert kwargs.get("errors") == "replace", kwargs


def test_every_text_mode_subprocess_call_pins_utf8():
    """Check each text-mode subprocess call's encoding and error handling.

    A text-mode call without ``encoding=`` decodes with the platform's
    preferred encoding, which loses output entirely on non-UTF-8 locales.
    ``errors="replace"`` also keeps malformed bytes from discarding a stream.
    """
    source = Path(local_backend_module.__file__).read_text(encoding="utf-8")

    def runs_a_child(node):
        # subprocess.run directly, or HartMesh's self._run (the deadline-bounded wrapper).
        func = node.func
        return isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and ((func.value.id == "subprocess" and func.attr == "run") or (func.value.id == "self" and func.attr == "_run"))

    calls = [node for node in ast.walk(ast.parse(source)) if isinstance(node, ast.Call) and runs_a_child(node)]
    assert calls, "expected subprocess.run calls in the local backend"
    assert any(isinstance(call.func.value, ast.Name) and call.func.value.id == "self" for call in calls), "expected self._run calls in the local backend"
    for call in calls:
        keywords = {keyword.arg: keyword.value for keyword in call.keywords}
        text_mode = keywords.get("text")
        if not isinstance(text_mode, ast.Constant) or text_mode.value is not True:
            continue
        for name, expected in (("encoding", "utf-8"), ("errors", "replace")):
            value = keywords.get(name)
            assert isinstance(value, ast.Constant) and value.value == expected, f"line {call.lineno}: text-mode subprocess.run must pass {name}={expected!r}"
