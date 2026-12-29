"""A checkout that hangs on one runner fails by itself, not at the job's limit."""

from pathlib import Path

import yaml

WORKFLOWS = Path(__file__).resolve().parents[2] / ".github" / "workflows"
GATE = "pr-gate.yml"


def _jobs(name: str) -> dict:
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))["jobs"]


def _workflows_the_queue_waits_for() -> set[str]:
    found: set[str] = set()
    wanted = [GATE]
    while wanted:
        name = wanted.pop()
        if name in found:
            continue
        found.add(name)
        wanted += [job["uses"].rpartition("/")[2] for job in _jobs(name).values() if str(job.get("uses", "")).startswith("./")]
    return found


def test_every_checkout_the_queue_waits_for_has_its_own_limit():
    names = _workflows_the_queue_waits_for()
    checkouts = [(name, job_id, step) for name in sorted(names) for job_id, job in _jobs(name).items() for step in job.get("steps", []) if step.get("uses", "").startswith("actions/checkout@")]

    assert {GATE, "backend-unit-tests.yml"} <= {name for name, _, _ in checkouts}
    # A checkout takes seconds. Without a limit of its own only the job's ends a hung one.
    assert [(name, job_id) for name, job_id, step in checkouts if step.get("timeout-minutes") != 3] == []
    # A stalled git does not exit, so checkout cannot retry it. These make git give up on a silent transfer.
    stall = {"GIT_HTTP_LOW_SPEED_LIMIT": 1000, "GIT_HTTP_LOW_SPEED_TIME": 30}
    assert [(name, job_id) for name, job_id, step in checkouts if not stall.items() <= step.get("env", {}).items()] == []
