"""Only an identical, already tested GitHub PR merge can avoid main's repeat run."""

import importlib.util
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github/workflows"
REPO = "owner/repo"
BEFORE, HEAD, AFTER, TESTED, TREE = [c * 40 for c in "abcde"]


@pytest.fixture
def reuse():
    spec = importlib.util.spec_from_file_location("backend_reuse", ROOT / "scripts/check_backend_reuse.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def evidence():
    workflow = yaml.load((WORKFLOWS / "backend-unit-tests.yml").read_text(), Loader=yaml.BaseLoader)
    shards = workflow["jobs"]["backend-unit-tests"]["strategy"]["matrix"]["shard"]
    names = ["PR gate", "backend-unit-tests / default-install-collection", *(f"backend-unit-tests / backend-unit-tests ({n})" for n in shards)]
    pull = {"number": 10, "merged_at": "2026-12-01T00:00:00Z", "merge_commit_sha": AFTER, "head": {"sha": HEAD}, "base": {"ref": "main"}}
    called = {"sha": TESTED, "path": f"{REPO}/.github/workflows/backend-unit-tests.yml@{TESTED}", "ref": "refs/pull/10/merge"}
    run = {
        "event": "pull_request",
        "path": ".github/workflows/pr-gate.yml",
        "id": 77,
        "head_sha": HEAD,
        "head_repository": {"full_name": REPO},
        "status": "completed",
        "conclusion": "success",
        "run_attempt": 1,
        "referenced_workflows": [called],
    }
    jobs = [{"name": name, "conclusion": "success"} for name in names]
    return {
        f"commits/{AFTER}/pulls": [pull],
        f"actions/workflows/pr-gate.yml/runs?event=pull_request&head_sha={HEAD}": {"workflow_runs": [run]},
        f"git/commits/{TESTED}": {"sha": TESTED, "tree": {"sha": TREE}, "parents": [{"sha": BEFORE}, {"sha": HEAD}]},
        "actions/runs/77/jobs?per_page=100": {"jobs": jobs, "total_count": len(jobs)},
    }


def verify(reuse, evidence, **changes):
    params = {"repository": REPO, "before": BEFORE, "after": AFTER, "parents": [BEFORE, HEAD], "tree": TREE, "api": evidence.__getitem__}
    return reuse.verified_run(**(params | changes))


def test_reuse_only_for_exact_merge_with_every_backend_job(reuse, evidence):
    assert verify(reuse, evidence) == 77
    for changes in ({"parents": [BEFORE]}, {"parents": [BEFORE, HEAD, TESTED]}, {"before": HEAD}, {"tree": TESTED}, {"repository": "fork/repo"}):
        assert verify(reuse, evidence, **changes) is None


@pytest.mark.parametrize("field,value", [("event", "push"), ("path", "other.yml"), ("status", "in_progress"), ("conclusion", "cancelled"), ("head_sha", BEFORE), ("run_attempt", 2), ("referenced_workflows", [])])
def test_unqualified_gate_is_not_evidence(reuse, evidence, field, value):
    run = list(evidence.values())[1]["workflow_runs"][0]
    run[field] = value
    assert verify(reuse, evidence) is None


@pytest.mark.parametrize("case", ["direct", "other-pr", "open", "old-base", "other-head", "missing", "skipped", "failure", "duplicate", "truncated"])
def test_ambiguous_or_incomplete_evidence_requires_tests(reuse, evidence, case):
    pulls, runs, commit, page = evidence.values()
    if case == "direct":
        pulls.clear()
    elif case == "other-pr":
        runs["workflow_runs"][0]["referenced_workflows"][0]["ref"] = "refs/pull/11/merge"
    elif case == "open":
        pulls[0]["merged_at"] = None
    elif case == "old-base":
        commit["parents"][0]["sha"] = AFTER
    elif case == "other-head":
        commit["parents"][1]["sha"] = BEFORE
    elif case == "missing":
        page["jobs"].pop()
        page["total_count"] -= 1
    elif case == "duplicate":
        page["jobs"][-1] = page["jobs"][1]
    elif case == "truncated":
        page["total_count"] += 1
    else:
        page["jobs"][1]["conclusion"] = case
    assert verify(reuse, evidence) is None


def test_main_reuse_is_isolated_from_prs_and_scheduled_regression():
    main = yaml.load((WORKFLOWS / "main-backend.yml").read_text(), Loader=yaml.BaseLoader)
    unit = yaml.load((WORKFLOWS / "backend-unit-tests.yml").read_text(), Loader=yaml.BaseLoader)
    assert unit["on"]["push"]["branches"] == ["*-dev"]
    assert "workflow_call" in unit["on"]
    assert set(main["on"]) == {"push", "schedule", "workflow_dispatch"}
    assert main["on"]["push"]["branches"] == ["main"]
    assert main["permissions"] == {"contents": "read", "actions": "read", "pull-requests": "read"}
    proof = main["jobs"]["evidence"]
    assert "github.event_name == 'push'" in proof["if"]
    assert "github.run_attempt == 1" in proof["if"]
    assert "github.event.forced" in proof["if"]
    job = main["jobs"]["regression"]
    assert job["uses"] == "./.github/workflows/backend-unit-tests.yml"
    assert "!cancelled()" in job["if"] and "needs.evidence.result != 'success'" in job["if"] and "needs.evidence.outputs.run == ''" in job["if"]
    assert job["permissions"] == {"contents": "read"}
    assert "github.run_id" in unit["concurrency"]["group"]
