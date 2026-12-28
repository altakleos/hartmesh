"""A release job that hangs must end by itself, not at GitHub's six-hour default."""

from pathlib import Path

import pytest
import yaml

WORKFLOWS = Path(__file__).resolve().parents[2] / ".github" / "workflows"


@pytest.mark.parametrize("name", ["container.yaml", "verify-versions.yml", "release-manifest.yaml", "chart.yaml", "sandbox-image-mirror.yaml"])
def test_every_release_job_with_steps_has_a_time_limit(name):
    jobs = yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))["jobs"]
    # A job that calls another workflow cannot carry a limit of its own.
    unlimited = [job for job, body in jobs.items() if "uses" not in body and not 0 < body.get("timeout-minutes", 0) <= 30]
    assert unlimited == []


def test_the_image_build_step_has_its_own_time_limit():
    # The build takes about 3 minutes; one has sat for 17 until it was cancelled.
    steps = yaml.safe_load((WORKFLOWS / "container.yaml").read_text(encoding="utf-8"))["jobs"]["container"]["steps"]
    [build] = [step for step in steps if step.get("uses", "").startswith("docker/build-push-action@")]
    assert build.get("timeout-minutes") == 10
