"""Only an identical, already tested GitHub PR merge can avoid main's repeat run."""

import importlib.util
import json
import re
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github/workflows"
REPO = "owner/repo"
BEFORE, HEAD, AFTER, TESTED, TREE = [c * 40 for c in "abcde"]


def unit_shards():
    """The shard numbers of the reduced backend run and of the whole suite, as the workflow lists them."""
    workflow = yaml.load((WORKFLOWS / "backend-unit-tests.yml").read_text(), Loader=yaml.BaseLoader)
    matrix = workflow["jobs"]["backend-unit-tests"]["strategy"]["matrix"]["shard"]
    lists = re.fullmatch(r"\$\{\{ fromJSON\(inputs\.sqlite_twins == 'only' && '\[[0-9, ]+\]' \|\| inputs\.repository_only && '(\[[0-9, ]+\])' \|\| '(\[[0-9, ]+\])'\) \}\}", matrix)
    return [json.loads(text) for text in lists.groups()]


def blocking_io_jobs():
    """The strict I/O job numbers of a queue or main run, as the workflow lists them."""
    workflow = yaml.load((WORKFLOWS / "backend-blocking-io-tests.yml").read_text(), Loader=yaml.BaseLoader)
    matrix = workflow["jobs"]["blocking-io-shard"]["strategy"]["matrix"]["shard"]
    lists = re.fullmatch(r"\$\{\{ fromJSON\(inputs\.shards == '28' && '(\[[0-9,]+\])' \|\| '(\[[0-9, ]+\])'\) \}\}", matrix)
    return json.loads(lists.group(2))


@pytest.fixture
def reuse():
    spec = importlib.util.spec_from_file_location("backend_reuse", ROOT / "scripts/check_backend_reuse.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def evidence():
    _, shards = unit_shards()
    names = ["PR gate", "backend-unit-tests / default-install-collection", *(f"backend-unit-tests / backend-unit-tests ({n})" for n in shards)]
    names += [
        "scope / Classify PR paths",
        "lint / agent-guidance",
        "lint / label-declarations",
        "lint / lint-frontend",
        "lint / lint-backend",
        "frontend-unit-tests / frontend-unit-tests",
        "backend-blocking-io-tests / backend-blocking-io",
        *(f"backend-blocking-io-tests / backend-blocking-io ({n})" for n in blocking_io_jobs()),
        "docker-acceptance / Managed storage hard limits (Linux Docker)",
        "docker-acceptance / Production Docker acceptance (postgres-redis)",
        "docker-acceptance / Production Docker acceptance (sqlite)",
        "storage-init-memory / Storage startup memory (31 real spaces)",
    ]
    pull = {"number": 10, "merged_at": "2026-12-01T00:00:00Z", "merge_commit_sha": AFTER, "head": {"sha": HEAD, "repo": {"full_name": REPO}}, "base": {"ref": "main"}}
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
        "referenced_workflows": [
            called | {"path": called["path"].replace("backend-unit-tests", name)}
            for name in ["backend-unit-tests", "backend-blocking-io-tests", "lint-check", "frontend-unit-tests", "docker-acceptance", "storage-init-memory", "pr-check-scope"]
        ],
    }
    jobs = [{"name": name, "conclusion": "success"} for name in names]
    return {
        f"commits/{AFTER}/pulls": [pull],
        f"actions/workflows/pr-gate.yml/runs?event=pull_request&head_sha={HEAD}": {"workflow_runs": [run]},
        f"git/commits/{TESTED}": {"sha": TESTED, "tree": {"sha": TREE}, "parents": [{"sha": BEFORE}, {"sha": HEAD}]},
        "actions/runs/77/jobs?per_page=100": {"jobs": jobs, "total_count": len(jobs)},
        "actions/workflows/pr-gate.yml/runs?event=merge_group&per_page=30": {"workflow_runs": []},
    }


def verify(reuse, evidence, **changes):
    params = {"repository": REPO, "before": BEFORE, "after": AFTER, "parents": [BEFORE, HEAD], "tree": TREE, "api": evidence.__getitem__, "scope": {"backend": True, "frontend": True, "docker": True, "compose": True, "specialized": []}}
    return reuse.verified_run(**(params | changes))


def test_reuse_only_for_exact_merge_with_every_backend_job(reuse, evidence):
    assert verify(reuse, evidence) == 77
    for changes in ({"parents": [BEFORE]}, {"parents": [BEFORE, HEAD, TESTED]}, {"before": HEAD}, {"tree": TESTED}, {"repository": "fork/repo"}):
        assert verify(reuse, evidence, **changes) is None


def test_a_product_ui_source_change_is_proven_by_the_reduced_backend_run_or_by_every_backend_test(reuse, evidence):
    reduced, _ = unit_shards()
    scope = {"backend": True, "frontend": True, "docker": True, "compose": True, "specialized": [], "repository_only": True}
    page = evidence["actions/runs/77/jobs?per_page=100"]
    # The repository variable was off: the queue ran every backend test.
    assert verify(reuse, evidence, scope=scope) == 77

    def left_out(name):
        workflow, _, job = name.partition(" / ")
        return workflow == "backend-blocking-io-tests" or (workflow == "backend-unit-tests" and job.startswith("backend-unit-tests (") and int(job[20:-1]) not in reduced)

    page["jobs"] = [job for job in page["jobs"] if not left_out(job["name"])]
    page["total_count"] = len(page["jobs"])
    assert len(reduced) < len(unit_shards()[1]) and sum(job["name"].startswith("backend-unit-tests / backend-unit-tests (") for job in page["jobs"]) == len(reduced)
    assert verify(reuse, evidence, scope=scope) == 77
    # The same jobs prove nothing for a change the policy gives every backend test.
    assert verify(reuse, evidence, scope=scope | {"repository_only": False}) is None
    assert verify(reuse, evidence, scope={key: value for key, value in scope.items() if key != "repository_only"}) is None
    assert verify(reuse, evidence, scope=scope | {"repository_only": "true"}) is None
    # The backend lint and every reduced shard are still required.
    for name in ("lint / lint-backend", f"backend-unit-tests / backend-unit-tests ({reduced[-1]})", "backend-unit-tests / default-install-collection"):
        kept = [job for job in page["jobs"] if job["name"] != name]
        assert len(kept) == len(page["jobs"]) - 1
        without = evidence | {"actions/runs/77/jobs?per_page=100": {"jobs": kept, "total_count": len(kept)}}
        assert verify(reuse, without, scope=scope) is None
    page["jobs"][-1]["conclusion"] = "failure"
    assert verify(reuse, evidence, scope=scope) is None


@pytest.mark.parametrize("field,value", [("event", "push"), ("path", "other.yml"), ("status", "in_progress"), ("conclusion", "cancelled"), ("head_sha", BEFORE), ("run_attempt", 2), ("referenced_workflows", [])])
def test_unqualified_gate_is_not_evidence(reuse, evidence, field, value, monkeypatch):
    monkeypatch.setattr(reuse.time, "sleep", lambda seconds: None)
    run = list(evidence.values())[1]["workflow_runs"][0]
    run[field] = value
    evidence["actions/runs/77"] = run
    assert verify(reuse, evidence) is None


def test_a_run_that_is_closing_is_waited_for_and_one_that_stays_open_is_not_evidence(reuse, evidence, monkeypatch):
    # The queue merges on the gate job. The run itself closes some seconds later.
    waited = []
    monkeypatch.setattr(reuse.time, "sleep", waited.append)
    runs = evidence[f"actions/workflows/pr-gate.yml/runs?event=pull_request&head_sha={HEAD}"]["workflow_runs"]
    done = runs[0]
    closing = done | {"status": "in_progress", "conclusion": None}
    runs[0] = closing
    answers = [closing, closing, done]
    assert verify(reuse, evidence, api=lambda endpoint: answers.pop(0) if endpoint == "actions/runs/77" else evidence[endpoint]) == 77
    assert len(waited) == 3 and not answers

    # A run that closes as failed, is replaced by another attempt, or never closes proves nothing.
    for last in (done | {"conclusion": "failure"}, done | {"run_attempt": 2}, done | {"head_sha": BEFORE}):
        assert verify(reuse, evidence | {"actions/runs/77": last}) is None
    waited.clear()
    assert verify(reuse, evidence | {"actions/runs/77": closing}) is None
    assert 60 <= sum(waited) <= 120


@pytest.mark.parametrize("case", ["direct", "other-pr", "open", "old-base", "other-head", "missing", "skipped", "failure", "duplicate", "truncated"])
def test_ambiguous_or_incomplete_evidence_requires_tests(reuse, evidence, case):
    pulls, runs, commit, page, _ = evidence.values()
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


@pytest.mark.parametrize("case", ["exact", "rewritten", "different-tree", "other-before", "admission", "rerun", "missing", "different-call", "other-branch"])
def test_only_qualified_group_for_this_merge_can_be_reused(reuse, evidence, case):
    pulls, runs, commit, page, groups = evidence.values()
    run = runs["workflow_runs"].pop()
    groups["workflow_runs"].append(run)
    sha = AFTER if case == "exact" else TESTED
    branch = f"gh-readonly-queue/main/pr-10-{HEAD}"
    run.update(event="merge_group", head_sha=sha, head_branch=branch)
    evidence[f"git/commits/{sha}"] = commit
    commit["sha"] = sha
    for call in run["referenced_workflows"]:
        call.update(sha=sha, path=call["path"].replace(TESTED, sha), ref="refs/heads/" + branch)
    page["jobs"][0]["name"] = "Queue gate"
    if case == "different-tree":
        commit["tree"]["sha"] = BEFORE
    elif case == "other-before":
        commit["parents"][0]["sha"] = AFTER
    elif case == "admission":
        run["event"] = "pull_request"
    elif case == "rerun":
        run["run_attempt"] = 2
    elif case == "missing":
        page["jobs"][-1]["conclusion"] = "skipped"
    elif case == "different-call":
        run["referenced_workflows"][-1]["sha"] = HEAD
    elif case == "other-branch":
        run["head_branch"] = branch.replace("main", "dev")
    assert verify(reuse, evidence) == (77 if case in {"exact", "rewritten"} else None)


def test_docs_reuse_needs_the_full_docs_policy_and_cannot_qualify_a_product_change(reuse, evidence):
    _, runs, _, page, _ = evidence.values()
    page["jobs"] = [j for j in page["jobs"] if j["name"] in {"PR gate", "scope / Classify PR paths", "lint / agent-guidance", "lint / label-declarations"}]
    page["total_count"] = len(page["jobs"])
    scope = dict.fromkeys(("backend", "frontend", "docker", "compose"), False) | {"specialized": []}
    assert verify(reuse, evidence, scope=scope) == 77
    assert verify(reuse, evidence) is None
    assert verify(reuse, evidence, scope=scope | {"specialized": ["e2e-tests.yml"]}) is None
    page["jobs"][0]["name"] = "Queue gate"
    assert verify(reuse, evidence, scope=scope) is None


def test_reuse_names_every_unit_shard_the_workflow_runs(reuse):
    # A count that differs makes main repeat every backend test after each merge.
    reduced, shards = unit_shards()
    for listed, numbers in ((reuse.REPOSITORY, reduced), (reuse.BACKEND, shards)):
        assert listed["backend-unit-tests"] == ["default-install-collection", *(f"backend-unit-tests ({n})" for n in numbers)]


def test_reuse_names_every_strict_io_job_the_workflow_runs(reuse):
    # A count that differs makes main repeat every backend test after each merge.
    assert reuse.BACKEND["backend-blocking-io-tests"] == ["backend-blocking-io", *(f"backend-blocking-io ({n})" for n in blocking_io_jobs())]


def test_reuse_names_every_browser_job_the_workflow_runs(reuse):
    # A name that differs makes main repeat the checks after every product UI merge.
    jobs = yaml.load((WORKFLOWS / "e2e-tests.yml").read_text(encoding="utf-8"), Loader=yaml.BaseLoader)["jobs"]
    projects = [entry["name"] for entry in jobs["browser-project"]["strategy"]["matrix"]["include"]]
    matrix = jobs["e2e-tests"]["strategy"]["matrix"]
    shards = [f"e2e-tests ({n})" for n in [*matrix["shard"], *(entry["shard"] for entry in matrix.get("include", []))]]
    assert sorted(reuse.SPECIALIZED["e2e-tests"]) == sorted(projects + shards)


@pytest.mark.parametrize(
    "workflow",
    [
        "lint-check",
        "frontend-unit-tests",
        "backend-blocking-io-tests",
        "docker-acceptance",
        "storage-init-memory",
        "e2e-tests",
        "replay-e2e",
        "backend-benchmark-tests",
        "bundled-extension-tests",
        "extension-package-check",
        "jev-plugin-package",
        "skill-script-tests",
    ],
)
def test_main_runs_each_equivalent_workflow_once_on_unproven_pushes(workflow):
    main = yaml.load((WORKFLOWS / "main-backend.yml").read_text(), Loader=yaml.BaseLoader)
    target = yaml.load((WORKFLOWS / f"{workflow}.yml").read_text(), Loader=yaml.BaseLoader)
    assert "main" not in target["on"].get("push", {}).get("branches", [])
    job = main["jobs"][workflow]
    assert job["uses"] == f"./.github/workflows/{workflow}.yml"
    assert "needs.evidence.outputs.run == ''" in job["if"] and "!cancelled()" in job["if"]
    assert "github.event_name == 'push'" in job["if"]
    assert job["permissions"] == {"contents": "read"}
    if "paths" in target["on"].get("push", {}) and workflow != "backend-blocking-io-tests":
        import json

        assert workflow + ".yml" in job["if"]
        manifest = json.loads((ROOT / ".github/pr-check-paths.json").read_text(encoding="utf-8"))
        assert set(manifest[workflow + ".yml"]) == set(target["on"]["push"]["paths"])


def test_unrelated_push_cannot_cancel_an_unproven_main_regression():
    main = yaml.load((WORKFLOWS / "main-backend.yml").read_text(), Loader=yaml.BaseLoader)
    # Let each individual workflow supersede only an older run of the same suite.
    assert "concurrency" not in main


@pytest.mark.parametrize(
    "path,fresh",
    [
        ("scripts/check_backend_reuse.py", True),
        ("scripts/pr_check_scope.py", True),
        (".github/workflows/main-backend.yml", True),
        (".github/workflows/backend-unit-tests.yml", False),
        (".github/workflows/pr-gate.yml", False),
        (".github/pr-check-paths.json", False),
        ("scripts/serve.sh", False),
    ],
)
def test_only_a_change_to_what_judges_the_reuse_needs_fresh_runs(reuse, tmp_path, monkeypatch, path, fresh):
    monkeypatch.chdir(tmp_path)

    def git(*args):
        return subprocess.check_output(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], text=True).strip()

    def commit():
        git("add", "-A")
        git("commit", "-qm", "c", "--allow-empty")
        return git("rev-parse", "HEAD")

    git("init", "-q")
    stub = tmp_path / "scripts/pr_check_scope.py"
    stub.parent.mkdir()
    stub.write_text("print('{}')\n", encoding="utf-8")
    before = commit()
    changed = tmp_path / path
    changed.parent.mkdir(parents=True, exist_ok=True)
    changed.write_text("print('{}')  # changed\n", encoding="utf-8")
    after = commit()
    monkeypatch.setattr(reuse, "verified_run", lambda **_: 77)
    assert reuse.check(REPO, before, after) == (None if fresh else 77)
