"""A unit test shard on a very slow runner fails by itself, not at the job's 45 minutes."""

from pathlib import Path

import yaml

WORKFLOW = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "backend-unit-tests.yml"


def test_the_shard_test_step_has_its_own_limit():
    job = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["backend-unit-tests"]
    [step] = [step for step in job["steps"] if "make test-shard" in step.get("run", "")]
    # PR and queue runs skip the SQLite twins and take under 15 minutes; a run that keeps them has taken 21.
    assert step["timeout-minutes"] == "${{ inputs.sqlite_twins == 'skip' && 25 || 35 }}"
    assert job["timeout-minutes"] == 45
