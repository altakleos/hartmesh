"""The dev Gateway and provisioner receive the same operator-configured key."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from support.compose import DOCKER, requires_docker_compose
from support.shell import find_script_bash

REPO_ROOT = Path(__file__).resolve().parents[2]


BASH_EXECUTABLE = find_script_bash()


def _launcher_env(shell_var: str, shell_value: str | None) -> dict[str, str]:
    """The developer's shell without launcher state, and with ``shell_var`` exported only as given."""
    env = {key: value for key, value in os.environ.items() if not key.startswith(("DEER_FLOW_", "COMPOSE_", "AUTH_"))}
    env.pop(shell_var, None)
    if shell_value is not None:
        env[shell_var] = shell_value
    return env


def _render_services_through_docker_start(
    tmp_path: Path,
    env_file: str,
    shell_value: str | None = None,
    *,
    shell_var: str,
    config_yaml: str,
) -> dict[str, dict]:
    """Render the dev services with the exact command, cwd, and environment ``make docker-start`` uses."""
    docker_dir = tmp_path / "docker"
    shutil.copytree(REPO_ROOT / "docker", docker_dir)
    (tmp_path / "frontend-hm").mkdir()
    (tmp_path / "frontend-hm" / ".env").write_text("", encoding="utf-8")
    (tmp_path / ".env").write_text(env_file, encoding="utf-8")
    (tmp_path / "config.yaml").write_text(config_yaml, encoding="utf-8")
    (tmp_path / "extensions_config.json").write_text("{}", encoding="utf-8")
    rendered = tmp_path / "rendered.json"
    env = _launcher_env(shell_var, shell_value)
    script = f"""
source '{REPO_ROOT / "scripts" / "docker.sh"}'
PROJECT_ROOT='{tmp_path}'
DOCKER_DIR='{docker_dir}'
require_compose_version() {{ :; }}
docker() {{
    case " $* " in
        *" up "*) ;;
        *) command '{DOCKER}' "$@"; return ;;
    esac
    local args=()
    for arg in "$@"; do
        [ "$arg" = up ] && break
        args+=("$arg")
    done
    command '{DOCKER}' "${{args[@]}}" config --format json > '{rendered}'
}}
start
"""
    subprocess.run([BASH_EXECUTABLE, "-c", script], env=env, capture_output=True, text=True, timeout=120, check=True)
    return json.loads(rendered.read_text(encoding="utf-8"))["services"]


PROVISIONER_MODE_CONFIG = "sandbox:\n  use: deerflow.community.aio_sandbox:AioSandboxProvider\n  provisioner_url: http://provisioner:8002\n  provisioner_api_key: $PROVISIONER_API_KEY\n"


DOTENV_PROVISIONER_KEY = "provisioner-key-from-dotenv"


SHELL_PROVISIONER_KEY = "provisioner-key-from-shell"


def _resolved(rendered: str) -> str:
    """The value a container receives: ``config`` output writes each literal ``$`` as ``$$``."""
    return rendered.replace("$$", "$")


@requires_docker_compose
@pytest.mark.skipif(BASH_EXECUTABLE is None, reason="bash is required to run scripts/docker.sh")
@pytest.mark.parametrize(
    ("env_file", "shell_value", "expected"),
    [
        ("", None, ""),
        (f"PROVISIONER_API_KEY={DOTENV_PROVISIONER_KEY}\n", None, DOTENV_PROVISIONER_KEY),
        (f"PROVISIONER_API_KEY='{DOTENV_PROVISIONER_KEY}'\r\n", None, DOTENV_PROVISIONER_KEY),
        (f"PROVISIONER_API_KEY={DOTENV_PROVISIONER_KEY}\n", SHELL_PROVISIONER_KEY, SHELL_PROVISIONER_KEY),
        (f"export PROVISIONER_API_KEY={DOTENV_PROVISIONER_KEY}\n", None, DOTENV_PROVISIONER_KEY),
        (f"PROVISIONER_API_KEY = {DOTENV_PROVISIONER_KEY}\n", None, DOTENV_PROVISIONER_KEY),
        (f"PROVISIONER_API_KEY={DOTENV_PROVISIONER_KEY} # shared with the gateway\n", None, DOTENV_PROVISIONER_KEY),
        ("PROVISIONER_API_KEY='a&b<c>\"d\\e'\n", None, 'a&b<c>"d\\e'),
        (f"# PROVISIONER_API_KEY={DOTENV_PROVISIONER_KEY}\n", None, ""),
        ("PROVISIONER_API_KEY='k$ey$$'\n", None, "k$ey$$"),
        ('PROVISIONER_API_KEY="key\\n"\n', None, "key\n"),
        ('PROVISIONER_API_KEY="a\\tb\u2028c\u00e9"\n', None, "a\tb\u2028c\u00e9"),
    ],
    ids=[
        "unset",
        "dotenv",
        "quoted-crlf",
        "shell-export-wins",
        "export-prefix",
        "spaced-equals",
        "inline-comment",
        "special-characters",
        "commented-out",
        "literal-dollars",
        "escaped-newline",
        "json-escaped-characters",
    ],
)
def test_make_docker_start_hands_the_dotenv_provisioner_key_to_both_sides(tmp_path, env_file: str, shell_value: str | None, expected: str):
    """The provisioner rejects every /api/* request while its key is empty, and the Gateway must send the same key.

    Both services declare ``PROVISIONER_API_KEY=${PROVISIONER_API_KEY:-}``, which outranks the key their
    ``env_file`` loads, so the launcher has to hand the checkout .env key to interpolation. It must read
    the file the way Compose does, so the documented direct ``--env-file .env`` command agrees with it.
    """
    services = _render_services_through_docker_start(tmp_path, env_file, shell_value, shell_var="PROVISIONER_API_KEY", config_yaml=PROVISIONER_MODE_CONFIG)

    assert "provisioner" in services, "provisioner mode starts the provisioner profile"
    assert _resolved(services["provisioner"]["environment"]["PROVISIONER_API_KEY"]) == expected
    assert _resolved(services["gateway"]["environment"]["PROVISIONER_API_KEY"]) == expected

    direct = subprocess.run(
        [DOCKER, "compose", "-p", "deer-flow-dev", "-f", "docker/docker-compose-dev.yaml", "--env-file", ".env", "--profile", "provisioner", "config", "--format", "json"],
        cwd=tmp_path,
        env={**_launcher_env("PROVISIONER_API_KEY", shell_value), "DEER_FLOW_ROOT": str(tmp_path)},
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    direct_services = json.loads(direct.stdout)["services"]
    assert _resolved(direct_services["provisioner"]["environment"]["PROVISIONER_API_KEY"]) == expected
    assert _resolved(direct_services["gateway"]["environment"]["PROVISIONER_API_KEY"]) == expected
