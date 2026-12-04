"""The dev Gateway and provisioner receive the same operator-configured key."""

from __future__ import annotations

import json
import subprocess

import pytest
from support.compose import DOCKER, docker_start_env, render_services_through_docker_start, requires_docker_compose

PROVISIONER_MODE_CONFIG = "sandbox:\n  use: deerflow.community.aio_sandbox:AioSandboxProvider\n  provisioner_url: http://provisioner:8002\n  provisioner_api_key: $PROVISIONER_API_KEY\n"


DOTENV_PROVISIONER_KEY = "provisioner-key-from-dotenv"


SHELL_PROVISIONER_KEY = "provisioner-key-from-shell"


def _resolved(rendered: str) -> str:
    """The value a container receives: ``config`` output writes each literal ``$`` as ``$$``."""
    return rendered.replace("$$", "$")


@requires_docker_compose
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
    services = render_services_through_docker_start(tmp_path, env_file, shell_value, shell_var="PROVISIONER_API_KEY", config_yaml=PROVISIONER_MODE_CONFIG)

    assert "provisioner" in services, "provisioner mode starts the provisioner profile"
    assert _resolved(services["provisioner"]["environment"]["PROVISIONER_API_KEY"]) == expected
    assert _resolved(services["gateway"]["environment"]["PROVISIONER_API_KEY"]) == expected

    direct = subprocess.run(
        [DOCKER, "compose", "-p", "deer-flow-dev", "-f", "docker/docker-compose-dev.yaml", "--env-file", ".env", "--profile", "provisioner", "config", "--format", "json"],
        cwd=tmp_path,
        env={**docker_start_env("PROVISIONER_API_KEY", shell_value), "DEER_FLOW_ROOT": str(tmp_path)},
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    direct_services = json.loads(direct.stdout)["services"]
    assert _resolved(direct_services["provisioner"]["environment"]["PROVISIONER_API_KEY"]) == expected
    assert _resolved(direct_services["gateway"]["environment"]["PROVISIONER_API_KEY"]) == expected
