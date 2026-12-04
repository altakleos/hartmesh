"""Locate a Docker CLI whose Compose plugin can render the repo's compose files.

Tests that hand a compose file to the real client prove what Compose itself
accepts, which a YAML-shape assertion cannot. They skip without a compatible client.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from support.shell import require_script_bash

MIN_COMPOSE_VERSION = (2, 24)


def find_docker_compose() -> tuple[str | None, str]:
    """Return a compatible ``docker`` executable and an empty or actionable skip reason."""
    docker = shutil.which("docker")
    if docker is None:
        return None, "no docker compose client installed"
    try:
        probe = subprocess.run([docker, "compose", "version", "--short"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None, "no docker compose client installed"
    if probe.returncode != 0:
        return None, "no docker compose client installed"

    version = probe.stdout.strip()
    requirement = f"Compose {MIN_COMPOSE_VERSION[0]}.{MIN_COMPOSE_VERSION[1]}+ required"
    match = re.fullmatch(r"v?(\d+)\.(\d+)(?:\.\d+)?(?:[-+][a-zA-Z0-9.-]+)?", version)
    if match is None:
        return None, f"{requirement}, could not determine version from {version!r}"
    if tuple(int(part) for part in match.groups()) < MIN_COMPOSE_VERSION:
        return None, f"{requirement}, found {version}"
    return docker, ""


DOCKER, _skip_reason = find_docker_compose()
requires_docker_compose = pytest.mark.skipif(DOCKER is None, reason=_skip_reason)


def docker_start_env(shell_var: str, shell_value: str | None) -> dict[str, str]:
    """The developer's shell without launcher state, and with ``shell_var`` exported only as given."""
    env = {key: value for key, value in os.environ.items() if not key.startswith(("DEER_FLOW_", "COMPOSE_", "AUTH_"))}
    env.pop(shell_var, None)
    if shell_value is not None:
        env[shell_var] = shell_value
    return env


def render_services_through_docker_start(
    tmp_path: Path,
    env_file: str,
    shell_value: str | None = None,
    *,
    shell_var: str,
    config_yaml: str = "sandbox:\n  use: deerflow.sandbox.local:LocalSandboxProvider\n",
) -> dict[str, dict]:
    """Render the dev services with the exact command, cwd, and environment ``make docker-start`` uses."""
    bash = require_script_bash()
    docker_dir = tmp_path / "docker"
    repo_root = Path(__file__).resolve().parents[3]
    shutil.copytree(repo_root / "docker", docker_dir)
    (tmp_path / "frontend-hm").mkdir()
    (tmp_path / "frontend-hm" / ".env").write_text("", encoding="utf-8")
    (tmp_path / ".env").write_text(env_file, encoding="utf-8")
    (tmp_path / "config.yaml").write_text(config_yaml, encoding="utf-8")
    (tmp_path / "extensions_config.json").write_text("{}", encoding="utf-8")
    script = """
source "$1"
PROJECT_ROOT="$2"
DOCKER_DIR="$PROJECT_ROOT/docker"
compose_cli="$3"
require_compose_version() { :; }
docker() {
    local args=()
    while (( $# )); do
        case "$1" in
            config) command "$compose_cli" "${args[@]}" "$@"; return ;;
            up) command "$compose_cli" "${args[@]}" config --format json > "$PROJECT_ROOT/rendered.json"; return ;;
            compose) args+=("$1"); shift ;;
            -p|-f|--env-file|--project-directory|--profile) args+=("$1" "$2"); shift 2 ;;
            *) echo "Unexpected launcher command argument: $1" >&2; return 1 ;;
        esac
    done
    return 1
}
start
"""
    subprocess.run(
        [bash, "-c", script, "render-docker-start", str(repo_root / "scripts" / "docker.sh"), str(tmp_path), DOCKER],
        env=docker_start_env(shell_var, shell_value),
        capture_output=True,
        text=True,
        timeout=120,
        check=True,
    )
    return json.loads((tmp_path / "rendered.json").read_text(encoding="utf-8"))["services"]
