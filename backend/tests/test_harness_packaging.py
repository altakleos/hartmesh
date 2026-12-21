from __future__ import annotations

import tomllib
from pathlib import Path

import pytest
import yaml


def test_boxlite_is_optional_harness_dependency() -> None:
    """BoxLite should not make core harness installs platform-dependent."""
    pyproject_path = Path(__file__).resolve().parents[1] / "packages" / "harness" / "pyproject.toml"
    pyproject = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))

    core_dependencies = pyproject["project"]["dependencies"]
    optional_dependencies = pyproject["project"]["optional-dependencies"]

    assert not any(dep.startswith("boxlite") for dep in core_dependencies)
    assert any(dep.startswith("boxlite>=0.9.7") for dep in optional_dependencies["boxlite"])


def test_opensandbox_is_optional_harness_dependency() -> None:
    """OpenSandbox should be installed only when its provider is selected."""
    pyproject_path = Path(__file__).resolve().parents[1] / "packages" / "harness" / "pyproject.toml"
    pyproject = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))

    core_dependencies = pyproject["project"]["dependencies"]
    optional_dependencies = pyproject["project"]["optional-dependencies"]

    assert not any(dep.startswith("opensandbox") for dep in core_dependencies)
    assert optional_dependencies["opensandbox"] == ["opensandbox>=1.1.0,<2.0.0"]


@pytest.mark.parametrize("extra", ["opensandbox", "tenki"])
def test_backend_reexports_remote_sandbox_extra_for_uv_extras(extra: str) -> None:
    """Source installs and image builds select provider SDKs by backend extra."""
    backend = Path(__file__).resolve().parents[1]
    backend_extras = tomllib.loads((backend / "pyproject.toml").read_text(encoding="utf-8"))["project"]["optional-dependencies"]
    harness_extras = tomllib.loads((backend / "packages" / "harness" / "pyproject.toml").read_text(encoding="utf-8"))["project"]["optional-dependencies"]

    assert backend_extras.get(extra) == [f"deerflow-harness[{extra}]"]
    assert extra in harness_extras


@pytest.mark.parametrize(("workflow", "job"), [("container.yaml", "container"), ("nightly.yaml", "build-images")])
def test_published_backend_build_uses_postgres_profile(workflow: str, job: str) -> None:
    """Remote SDKs are available for custom builds, outside the published profile."""
    workflows = Path(__file__).resolve().parents[2] / ".github" / "workflows"
    build_job = yaml.safe_load((workflows / workflow).read_text(encoding="utf-8"))["jobs"][job]
    (backend_build,) = [entry for entry in build_job["strategy"]["matrix"]["include"] if entry["file"] == "backend/Dockerfile"]
    (build_args,) = [step["with"]["build-args"] for step in build_job["steps"] if step.get("with", {}).get("file") == "${{ matrix.file }}"]

    resolved_args = build_args.replace("${{ matrix.build-args }}", backend_build["build-args"]).splitlines()
    assert [arg for arg in resolved_args if arg.startswith("UV_EXTRAS=")] == ["UV_EXTRAS=postgres"]
