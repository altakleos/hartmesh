"""CI fetches a build's base images first, with retries: ``docker build`` asks a registry once."""

import os
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts/pull_base_images.sh"

FAKE_DOCKER = """#!/usr/bin/env bash
if [ "$1" = image ]; then exit 1; fi
ref="${@: -1}"
echo "$ref" >> "$CALLS"
if [ "$ref" = "$FAIL_ONCE" ] && [ "$(grep -cxF "$ref" "$CALLS")" = 1 ]; then exit 1; fi
"""


def pull(tmp_path, *dockerfiles, fail_once=""):
    docker = tmp_path / "bin/docker"
    docker.parent.mkdir()
    docker.write_text(FAKE_DOCKER)
    docker.chmod(0o755)
    calls = tmp_path / "calls"
    env = os.environ | {"PATH": f"{docker.parent}:{os.environ['PATH']}", "CALLS": str(calls), "FAIL_ONCE": fail_once, "PULL_PINNED_PAUSES": "0"}
    result = subprocess.run(["bash", str(SCRIPT), *map(str, dockerfiles)], cwd=ROOT, env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    return calls.read_text().split()


def test_the_images_a_dockerfile_takes_from_a_registry_are_pulled_once_each(tmp_path):
    dockerfile = tmp_path / "Dockerfile"
    lines = [
        "ARG UV=ghcr.io/x/uv:1",
        "FROM ${UV} AS uv",
        "FROM --platform=linux/amd64 python:3 AS builder",
        "COPY --from=uv /uv /bin/",
        "FROM builder AS dev",
        "COPY --from=docker:cli /d /d",
        "FROM python:3",
        "COPY --from=0 /a /a",
    ]
    dockerfile.write_text("\n".join(lines))
    assert sorted(pull(tmp_path, dockerfile)) == ["docker:cli", "ghcr.io/x/uv:1", "python:3"]


def test_a_pull_that_fails_is_tried_again(tmp_path):
    assert pull(tmp_path, "frontend-hm/Dockerfile", fail_once="node:22-alpine") == ["node:22-alpine", "node:22-alpine"]


def test_the_product_images_resolve_to_their_bases(tmp_path):
    bases = sorted(pull(tmp_path, "backend/Dockerfile", "frontend-hm/Dockerfile"))
    assert bases == ["docker:cli", "ghcr.io/astral-sh/uv:0.11.1", "node:22-alpine", "python:3.12-slim-bookworm"]


@pytest.mark.parametrize(
    ("workflow", "job", "build"),
    [
        ("compose-instances.yml", None, "docker build --build-arg UV_EXTRAS=postgres"),
        ("compose-instances.yml", None, "docker build --target prod"),
        ("storage-init-memory.yml", "storage-memory", "docker build --build-arg UV_EXTRAS=postgres"),
        ("docker-acceptance.yml", "acceptance", "python3 scripts/docker_acceptance.py"),
        ("file-browser-qualification.yml", "browse", "python3 scripts/docker_acceptance.py"),
        ("message-search-measurement.yml", None, "python3 scripts/docker_acceptance.py"),
        ("title-search-measurement.yml", None, "python3 scripts/docker_acceptance.py"),
    ],
)
def test_queue_jobs_pull_the_bases_before_they_build(workflow, job, build):
    jobs = yaml.safe_load((ROOT / ".github/workflows" / workflow).read_text(encoding="utf-8"))["jobs"]
    runs = [step.get("run", "") for name, body in jobs.items() if job in (None, name) for step in body.get("steps", [])]
    text = "\n".join(runs)
    assert build in text
    assert "scripts/pull_base_images.sh" in text[: text.index(build)]
