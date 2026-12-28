import importlib.util
import json
import os
import re
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def gate():
    spec = importlib.util.spec_from_file_location("pr_results", ROOT / "scripts/check_pr_results.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_docs_gate_requires_lint_and_rejects_unexpected_skips(gate):
    lanes = {"backend": "false", "compose": "false", "frontend": "false", "docker": "false", "specialized": "[]"}
    jobs = gate.expected_results(lanes, {"example.yml"})
    assert jobs["lint"] == "success"
    assert jobs["backend-unit-tests"] == jobs["example"] == "skipped"
    gate.check_results(lanes, {"example.yml"}, {name: {"result": result} for name, result in jobs.items()})
    for result in ("failure", "cancelled", "skipped"):
        actual = {name: {"result": value} for name, value in jobs.items()}
        actual["lint"]["result"] = result
        with pytest.raises(ValueError):
            gate.check_results(lanes, {"example.yml"}, actual)


def test_the_reduced_backend_run_requires_the_unit_tests_and_no_strict_io(gate):
    lanes = dict.fromkeys(("backend", "compose", "frontend", "docker"), "true") | {"specialized": '["e2e-tests.yml"]', "backend_repository": "true"}
    manifest = {"e2e-tests.yml", "windows.yml"}
    expected = gate.expected_results(lanes, manifest)
    assert expected["backend-unit-tests"] == expected["lint"] == expected["e2e-tests"] == "success"
    assert expected["backend-blocking-io-tests"] == expected["windows"] == "skipped"
    passed = {name: {"result": result} for name, result in expected.items()}
    gate.check_results(lanes, manifest, passed)
    # Strict I/O that ran anyway, or unit tests that did not, is not the plan the gate was given.
    for job, result in (("backend-blocking-io-tests", "success"), ("backend-unit-tests", "skipped"), ("backend-unit-tests", "failure")):
        with pytest.raises(ValueError):
            gate.check_results(lanes, manifest, passed | {job: {"result": result}})
    # Without the reduction, or with the repository variable off, strict I/O is required again.
    for value in ("false", "", None):
        full = gate.expected_results({key: item for key, item in (lanes | {"backend_repository": value}).items() if item is not None}, manifest)
        assert full["backend-blocking-io-tests"] == "success"
    for overrides in ({"backend_repository": "yes"}, {"backend_repository": "true", "backend": "false"}):
        with pytest.raises(ValueError):
            gate.expected_results(lanes | overrides, manifest)


def test_a_product_ui_source_change_does_not_wait_for_compose_and_still_needs_docker_acceptance(gate):
    outputs = yaml.safe_load((ROOT / ".github/workflows/pr-check-scope.yml").read_text(encoding="utf-8"))["jobs"]["scope"]["outputs"]
    # The switch of the reduced backend run decides it. Without the switch, or without a
    # plan, the value is the plan's own, and an empty one still selects Compose below.
    assert outputs["compose"] == "${{ steps.plan.outputs.backend_repository == 'true' && vars.HARTMESH_BACKEND_REPOSITORY == 'v1' && 'false' || steps.plan.outputs.compose }}"
    assert outputs["docker"] == "${{ steps.plan.outputs.docker }}"
    jobs = yaml.safe_load((ROOT / ".github/workflows/pr-gate.yml").read_text(encoding="utf-8"))["jobs"]
    assert jobs["compose-instances"]["if"] == "needs.scope.outputs.compose != 'false'"
    assert jobs["docker-acceptance"]["if"] == "needs.scope.outputs.docker != 'false'"

    lanes = {"backend": "true", "compose": "false", "frontend": "true", "docker": "true", "specialized": "[]", "backend_repository": "true"}
    expected = gate.expected_results(lanes, set())
    assert expected["compose-instances"] == "skipped"
    assert expected["docker-acceptance"] == expected["storage-init-memory"] == expected["frontend-unit-tests"] == expected["backend-unit-tests"] == "success"
    ran = {name: {"result": result} for name, result in expected.items()}
    gate.check_results(lanes, set(), ran)
    with pytest.raises(ValueError, match="docker-acceptance"):
        gate.check_results(lanes, set(), ran | {"docker-acceptance": {"result": "skipped"}})


def test_the_queued_compose_lanes_never_read_the_product_ui_source():
    """Why a product UI source change may skip them: they start the released UI image."""
    workflow = yaml.safe_load((ROOT / ".github/workflows/compose-instances.yml").read_text(encoding="utf-8"))
    queued, dispatched = [], []
    for job in workflow["jobs"].values():
        for step in job.get("steps", []):
            text = "\n".join(str(step.get(key) or "") for key in ("run", "with", "env", "uses"))
            only_by_hand = str(step.get("if") or "").startswith("github.event_name == 'workflow_dispatch' && ")
            (dispatched if only_by_hand else queued).append(text)
    assert queued and any("frontend-hm" in text for text in dispatched)
    # What every step gets: the settings of the workflow and its jobs.
    queued += [str(scope.get("env")) for scope in (workflow, *workflow["jobs"].values())]
    assert not [text for text in queued if "frontend-hm" in text or "frontend_hm" in text]
    # The test files and scripts those steps run, and the helpers beside the tests, do not read it either.
    modules = {name for text in queued for name in re.findall(r"tests/(test_compose_\w+\.py)", text)}
    scripts = {name for text in queued for name in re.findall(r"docker/acceptance/(\w+\.py)", text)}
    assert "test_compose_instance_acceptance.py" in modules and "provider.py" in scripts
    tests = ROOT / "backend/tests"
    for path in [*(tests / name for name in sorted(modules)), *sorted(tests.glob("_compose*.py")), *(ROOT / "docker/acceptance" / name for name in sorted(scripts))]:
        assert not re.search(r"frontend[-_]hm", path.read_text(encoding="utf-8")), path.name
    # The offline catalogue check shares the Compose renderer. Both inputs
    # must stay independent of UI sources, and the bundle pins the UI by digest.
    dockerfile = (ROOT / "backend/Dockerfile").read_text(encoding="utf-8")
    assert not re.search(r"frontend[-_]hm", dockerfile)
    renderer = "deploy/compose/gateway/render_config.py"
    assert re.findall(r"^COPY (?!--from=)(\S+)", dockerfile, re.MULTILINE) == ["backend", renderer, "skills/public"]
    assert not re.search(r"frontend[-_]hm", (ROOT / renderer).read_text(encoding="utf-8"))
    bundle = (ROOT / "deploy/compose/compose.yaml").read_text(encoding="utf-8")
    assert len(re.findall(r"image: ghcr\.io/[\w./-]+/hartmesh-frontend@sha256:[0-9a-f]{64}\n", bundle)) == 1
    assert not re.search(r"^\s+build:", bundle, re.MULTILINE)


def test_queue_admission_does_not_wait_for_the_frontend_job_and_the_queue_requires_it():
    def workflow(name):
        return yaml.load((ROOT / ".github/workflows" / name).read_text(encoding="utf-8"), Loader=yaml.BaseLoader)

    lint = workflow("pr-gate.yml")["jobs"]["lint"]["with"]
    assert lint["frontend_build"] == "${{ needs.scope.outputs.admission != 'true' }}"
    assert "guidance" not in lint
    # The same job formats, lints and type checks the product UI, unless the policy selects no frontend.
    assert lint["frontend"] == "${{ needs.scope.outputs.frontend != 'false' }}"
    called = workflow("lint-check.yml")
    inputs = called["on"]["workflow_call"]["inputs"]
    assert inputs["guidance"]["default"] == inputs["frontend_build"]["default"] == "true"
    jobs = called["jobs"]
    assert jobs["agent-guidance"]["if"] == jobs["label-declarations"]["if"] == "github.event_name == 'push' || inputs.guidance"
    assert jobs["lint-backend"]["if"] == "github.event_name == 'push' || inputs.backend"
    assert jobs["lint-frontend"]["if"] == "github.event_name == 'push' || inputs.frontend_build"
    # The job admission leaves out still reports on the pull request, where no rule requires it.
    beside = workflow("pr-lint.yml")
    assert set(beside["on"]) == {"pull_request"} and beside["permissions"] == {"contents": "read"}
    assert beside["jobs"].keys() == {"lint"}
    assert beside["jobs"]["lint"]["uses"] == "./.github/workflows/lint-check.yml"
    assert beside["jobs"]["lint"]["with"] == {"guidance": "false", "backend": "false"}
    assert beside["name"] != workflow("pr-gate.yml")["name"]
    assert beside["on"]["pull_request"]["types"] == ["opened", "synchronize", "reopened", "ready_for_review", "converted_to_draft"]
    assert beside["jobs"]["lint"]["if"] == "github.event.pull_request.draft == false"
    # A newer push ends this run and no other workflow's.
    assert beside["concurrency"] == {
        "group": "pr-lint-${{ github.event.pull_request.number }}${{ github.event.pull_request.draft && (github.event.action != 'converted_to_draft' || github.event.pull_request.head.repo.fork) && '-draft' || '' }}",
        "cancel-in-progress": "true",
    }


def test_a_queue_entry_leaves_at_its_first_failed_job():
    workflow = yaml.load((ROOT / ".github/workflows/pr-gate.yml").read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
    watcher = workflow["jobs"]["fail-fast"]
    # Pull request runs keep every result. Only the queue, which builds one entry at a time, stops early.
    assert watcher["if"] == "github.event_name == 'merge_group'"
    assert watcher["needs"] == "scope" and "uses" not in watcher
    assert watcher["permissions"] == {"actions": "write"}
    # A broken watcher must not cost main the reuse of a run whose gate passed.
    assert watcher["continue-on-error"] == "true"
    assert workflow["permissions"] == {"contents": "read", "packages": "read", "attestations": "read"}
    assert "fail-fast" not in workflow["jobs"]["gate"]["needs"]
    (step,) = watcher["steps"]
    assert step["env"]["SELF"] == watcher["name"] and "uses" not in step
    # A forced cancel bypasses always(), so the gate might never report and the queue would wait hours for the check.
    assert "force-cancel" not in step["run"]
    assert "actions/runs/$GITHUB_RUN_ID/attempts/$GITHUB_RUN_ATTEMPT/jobs" in step["run"]
    assert 'gh api -X POST "repos/$GITHUB_REPOSITORY/actions/runs/$GITHUB_RUN_ID/cancel"' in step["run"]
    # The cancelled run fails the required check, which runs whatever happens to the others.
    gate = workflow["jobs"]["gate"]
    assert gate["if"].startswith("always() &&") and "contains(needs.*.result, 'cancelled')" in gate["steps"][0]["if"]
    # The watcher knows the gate by its name in the queue.
    assert f"'merge_group' || needs.scope.outputs.queue == 'true') && '{step['env']['GATE']}'" in gate["name"]


def watch(tmp_path, looks, *, cancel=(0,)):
    """Run the watcher's own script against scripted job lists. Returns the process, looks taken and cancel calls."""
    workflow = yaml.load((ROOT / ".github/workflows/pr-gate.yml").read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
    (step,) = workflow["jobs"]["fail-fast"]["steps"]
    state = tmp_path / "state"
    state.mkdir()
    for index, rows in enumerate(looks, 1):
        text = None if rows is None else "".join("\t".join(row) + "\n" for row in rows)
        (state / f"look-{index}{'.fails' if text is None else ''}").write_text(text or "", encoding="utf-8")
    (state / "cancel").write_text(" ".join(map(str, cancel)), encoding="utf-8")
    fake = tmp_path / "bin/gh"
    fake.parent.mkdir()
    fake.write_text(
        """#!/usr/bin/env bash
count() { local n; n=$(cat "$STATE/$1" 2>/dev/null || echo 0); echo $((n + 1)) | tee "$STATE/$1"; }
if [[ "$*" == *"/cancel"* ]]; then
  n=$(count cancels); read -ra codes < "$STATE/cancel"; exit "${codes[n - 1]:-0}"
fi
n=$(count looks)
[[ -e "$STATE/look-$n" ]] || exit 1
cat "$STATE/look-$n"
""",
        encoding="utf-8",
    )
    fake.chmod(0o755)
    settings = {**os.environ, **step["env"], "PATH": f"{fake.parent}:{os.environ['PATH']}", "STATE": str(state), "INTERVAL": "0", "GITHUB_STEP_SUMMARY": str(tmp_path / "summary")}
    settings |= {"GITHUB_REPOSITORY": "o/r", "GITHUB_RUN_ID": "1", "GITHUB_RUN_ATTEMPT": "1"}
    result = subprocess.run(["bash", "-e", "-c", step["run"]], env=settings, capture_output=True, text=True, timeout=60, check=False)

    def counted(name):
        return int((state / name).read_text()) if (state / name).exists() else 0

    return result, counted("looks"), counted("cancels")


SELF = ("Stop at the first failed job", "in_progress", "")
PASSED = ("lint / lint-backend", "completed", "success")
RUNNING = ("backend-unit-tests / backend-unit-tests (1)", "in_progress", "")


def test_the_watcher_ends_as_soon_as_the_gate_job_exists(tmp_path):
    # The gate is created when every other job is done. A watcher that outlives the gate keeps
    # the run open, and main then finds no completed run to reuse.
    skipped = ("compose-instances", "completed", "skipped")
    result, looks, cancels = watch(tmp_path, [[SELF, PASSED], [SELF, PASSED, skipped, RUNNING], [SELF, PASSED, ("Queue gate", "queued", "")], [SELF]])
    assert (result.returncode, looks, cancels) == (0, 3, 0), result.stderr


@pytest.mark.parametrize("conclusion", ["failure", "cancelled", "timed_out", "startup_failure"])
def test_the_watcher_cancels_the_run_once_at_the_first_failed_job(tmp_path, conclusion):
    result, looks, cancels = watch(tmp_path, [[SELF, PASSED, RUNNING], [SELF, RUNNING, ("docker-acceptance / x", "completed", conclusion)], [SELF]])
    assert (result.returncode, looks, cancels) == (0, 2, 1), result.stderr
    assert f"docker-acceptance / x ({conclusion})" in (tmp_path / "summary").read_text(encoding="utf-8")


def test_the_watcher_tries_again_after_an_error_and_gives_up_when_errors_persist(tmp_path):
    failed = [SELF, RUNNING, ("lint / lint-backend", "completed", "failure")]
    (tmp_path / "a").mkdir()
    result, looks, cancels = watch(tmp_path / "a", [None, failed, failed, [SELF]], cancel=(1, 0))
    assert (result.returncode, looks, cancels) == (0, 3, 2), result.stderr
    (tmp_path / "b").mkdir()
    result, looks, cancels = watch(tmp_path / "b", [None] * 40)
    # A watcher that cannot see the jobs must not hold a runner, or fail a run that passed.
    assert (result.returncode, cancels) == (0, 0) and looks < 40


def test_a_job_still_running_ten_minutes_after_a_failed_step_counts_as_failed(tmp_path):
    # A runner that lost contact after a failed step left its job open for 45 minutes.
    lost = ("compose-instances / Compose bundle (chat-recovery)", "in_progress", "", "600")
    result, looks, cancels = watch(tmp_path, [[SELF, PASSED, RUNNING], [SELF, RUNNING, lost], [SELF]])
    assert (result.returncode, looks, cancels) == (0, 2, 1), result.stderr
    assert "Compose bundle (chat-recovery) (a step failed 600s ago and the job has not ended)" in (tmp_path / "summary").read_text(encoding="utf-8")
    # Ages are compared as numbers, not text.
    (tmp_path / "long").mkdir()
    result, looks, cancels = watch(tmp_path / "long", [[SELF, RUNNING, (*lost[:3], "2700")], [SELF]])
    assert (result.returncode, looks, cancels) == (0, 1, 1), result.stderr


def test_a_failed_step_inside_the_grace_or_in_a_job_that_passed_cancels_nothing(tmp_path):
    # A step that may fail lets its job go on, and that job ends soon after.
    recent = ("backend-unit-tests / backend-unit-tests (2)", "in_progress", "", "599")
    allowed = ("scope / Classify PR paths", "completed", "success", "4000")
    result, looks, cancels = watch(tmp_path, [[SELF, recent, allowed], [SELF, PASSED, allowed, ("Queue gate", "queued", "")], [SELF]])
    assert (result.returncode, looks, cancels) == (0, 2, 0), result.stderr


def test_every_step_that_may_fail_ends_its_job_soon_after():
    # The watcher counts a job as failed ten minutes after a failed step. A step that
    # may fail lets its job go on, so each one must sit where its job ends soon after.
    places = set()
    for path in sorted((ROOT / ".github/workflows").glob("*.y*ml")):
        for name, job in (yaml.safe_load(path.read_text(encoding="utf-8")).get("jobs") or {}).items():
            for step in job.get("steps") or []:
                if "continue-on-error" in step:
                    places.add((path.name, name, step.get("name") or step.get("uses", "").split("@")[0]))
    for path in sorted((ROOT / ".github/actions").glob("**/action.y*ml")):
        for step in (yaml.safe_load(path.read_text(encoding="utf-8")).get("runs") or {}).get("steps") or []:
            assert "continue-on-error" not in step, path
    # The watcher needs scope, so scope has ended before the watcher looks.
    assert places == {
        ("pr-check-scope.yml", "scope", "actions/checkout"),
        ("backend-unit-tests.yml", "backend-unit-tests", "Report backend test time by area"),
    }, "a new continue-on-error step must end its job within seconds, or the watcher cancels the run"
    unit = yaml.safe_load((ROOT / ".github/workflows/backend-unit-tests.yml").read_text(encoding="utf-8"))["jobs"]["backend-unit-tests"]["steps"]
    assert unit[-1]["name"] == "Report backend test time by area"


def test_the_job_list_gives_the_age_of_each_jobs_first_failed_step(tmp_path):
    # The same filter, run by jq over a job list shaped like the API's.
    workflow = yaml.load((ROOT / ".github/workflows/pr-gate.yml").read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
    (step,) = workflow["jobs"]["fail-fast"]["steps"]
    query = re.search(r"--jq '(.*?)'\);", step["run"], re.S).group(1)
    jobs = {
        "jobs": [
            {
                "name": "lost",
                "status": "in_progress",
                "conclusion": None,
                "steps": [
                    {"conclusion": "success", "completed_at": "2026-12-21T00:32:41Z"},
                    {"conclusion": "failure", "completed_at": "2026-12-21T00:33:22Z"},
                    {"conclusion": "failure", "completed_at": "2026-12-21T00:35:00Z"},
                    {"conclusion": None, "completed_at": None},
                ],
            },
            {"name": "fine", "status": "in_progress", "conclusion": None, "steps": [{"conclusion": "success", "completed_at": "2026-12-21T00:32:41.000Z"}]},
            {"name": "queued", "status": "queued", "conclusion": None, "steps": []},
            {"name": "fraction", "status": "completed", "conclusion": "failure", "steps": [{"conclusion": "failure", "completed_at": "2026-12-21T00:40:00.123Z"}]},
            # A date the filter cannot read only leaves the age out; the other columns still come.
            {"name": "odd", "status": "in_progress", "conclusion": None, "steps": [{"conclusion": "failure", "completed_at": "not a date"}]},
        ]
    }
    result = subprocess.run(["jq", "-r", query], input=json.dumps(jobs), capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
    rows = [line.split("\t") for line in result.stdout.splitlines()]
    assert [row[:3] for row in rows] == [["lost", "in_progress", ""], ["fine", "in_progress", ""], ["queued", "queued", ""], ["fraction", "completed", "failure"], ["odd", "in_progress", ""]]
    assert rows[1][3] == rows[2][3] == rows[4][3] == ""
    lost, fraction = int(rows[0][3]), int(rows[3][3])
    # jq reads the clock once per row, so the two ages can straddle a second.
    assert lost > 0 and lost - fraction in (397, 398)


def test_full_gate_rejects_missing_jobs_or_invalid_scope(gate):
    lanes = dict.fromkeys(("backend", "compose", "frontend", "docker"), "true") | {"specialized": '["*"]'}
    expected = gate.expected_results(lanes, {"windows.yml"})
    assert set(expected.values()) == {"success"}
    actual = {key: {"result": result} for key, result in expected.items() if key != "windows"}
    with pytest.raises(ValueError):
        gate.check_results(lanes, {"windows.yml"}, actual)
    for overrides in ({"compose": ""}, {"specialized": "null"}, {"specialized": '["unknown.yml"]'}):
        with pytest.raises(ValueError):
            gate.expected_results(lanes | overrides, {"windows.yml"})


def test_gate_accounts_for_every_selected_workflow(gate):
    manifest = json.loads((ROOT / ".github/pr-check-paths.json").read_text())
    workflow = yaml.load((ROOT / ".github/workflows/pr-gate.yml").read_text(), Loader=yaml.BaseLoader)
    jobs = workflow["jobs"]
    final = jobs["gate"]
    assert "github.event.pull_request.draft && 'Draft preview'" in final["name"]
    assert "github.event_name == 'merge_group' || needs.scope.outputs.queue == 'true'" in final["name"]
    assert "&& 'Queue gate' || 'PR gate'" in final["name"]
    assert "needs.scope.outputs.lint_backend" in jobs["lint"]["with"]["backend"]
    assert final["if"].startswith("always() &&")
    assert "needs.scope.result != 'success'" in final["steps"][0]["if"]
    assert 'git show "$BASE_SHA:scripts/check_pr_results.py"' in final["steps"][-1]["run"]
    # The watcher can only cancel the run. The gate does not wait for it.
    assert set(final["needs"]) == jobs.keys() - {"gate", "fail-fast"}
    lanes = dict.fromkeys(("backend", "compose", "frontend", "docker"), "true") | {"specialized": '["*"]'}
    assert gate.expected_results(lanes, set(manifest)).keys() == set(final["needs"])
    for name in manifest:
        assert jobs[Path(name).stem]["uses"] == "./.github/workflows/" + name
    for job in jobs.values():
        if "uses" in job:
            called = yaml.load((ROOT / job["uses"]).read_text(), Loader=yaml.BaseLoader)
            assert "workflow_call" in called["on"]
            assert "pull_request" not in called["on"]


def concurrency_group(name: str, event_name: str, *, action: str = "", draft: bool | None = None, fork: bool = False) -> str:
    """Evaluate a workflow's concurrency group as GitHub does for this event."""
    pull_request = SimpleNamespace(number=None if draft is None else 7, draft=draft, head=SimpleNamespace(repo=SimpleNamespace(fork=fork)))
    github = SimpleNamespace(event_name=event_name, ref="refs/heads/entry", event=SimpleNamespace(action=action, pull_request=pull_request))

    def value(match: re.Match) -> str:
        expression = match[1].replace("&&", " and ").replace("||", " or ")
        return str(eval(expression, {"__builtins__": {}}, {"github": github}) or "")

    return re.sub(r"\$\{\{(.*?)\}\}", value, yaml.load((ROOT / ".github/workflows" / name).read_text(encoding="utf-8"), Loader=yaml.BaseLoader)["concurrency"]["group"])


@pytest.mark.parametrize("name", ["pr-gate.yml", "pr-lint.yml"])
def test_a_late_draft_run_cannot_cancel_the_ready_checks(name):
    # Approval can release a fork's draft run after its ready run has started. GitHub applies
    # concurrency before the draft guard skips the jobs, so a shared group would cancel the checks.
    ready = concurrency_group(name, "pull_request", action="ready_for_review", draft=False, fork=True)
    assert concurrency_group(name, "pull_request", action="synchronize", draft=False, fork=True) == ready
    for action in ("opened", "synchronize", "reopened", "converted_to_draft"):
        assert concurrency_group(name, "pull_request", action=action, draft=True, fork=True) != ready
    # Runs from this repository need no approval, so converting to draft still ends the running checks.
    assert concurrency_group(name, "pull_request", action="converted_to_draft", draft=True) == ready
    for action in ("opened", "synchronize", "reopened"):
        assert concurrency_group(name, "pull_request", action=action, draft=True) != ready


def test_every_queue_entry_keeps_its_own_group():
    assert concurrency_group("pr-gate.yml", "merge_group") == "pr-checks-refs/heads/entry"


def test_every_pull_request_workflow_that_skips_drafts_is_checked_above():
    skipping = set()
    for path in (ROOT / ".github/workflows").glob("*.y*ml"):
        workflow = yaml.load(path.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
        if "pull_request" in workflow["on"] and any("github.event.pull_request.draft" in job.get("if", "") for job in workflow["jobs"].values()):
            skipping.add(path.name)
    assert skipping == {"pr-gate.yml", "pr-lint.yml"}


def test_short_jobs_leave_the_runners_to_the_long_ones_at_first():
    # A full queue run wants more jobs at once than the 60 runners the organisation has, and GitHub
    # picks which wait. A long job that waits ends the run that much later; a short one does not.
    def jobs(name):
        return yaml.load((ROOT / ".github/workflows" / name).read_text(encoding="utf-8"), Loader=yaml.BaseLoader)["jobs"]

    gate = jobs("pr-gate.yml")
    for name in ("frontend-unit-tests", "replay-e2e", "title-search-measurement"):
        assert gate[name]["needs"] == ["scope", "lint"], name
    # lint runs in every run that gets this far, so waiting for it skips nothing.
    assert gate["lint"]["needs"] == "scope" and "if" not in gate["lint"]
    strategy = jobs("e2e-tests.yml")["e2e-tests"]["strategy"]
    assert strategy["max-parallel"] == "6" and strategy["fail-fast"] == "false"
    # The four long parts come first, so they are not the ones held back.
    assert strategy["matrix"]["shard"] == ["1", "2", "3", "4"]
    assert [entry["shard"] for entry in strategy["matrix"]["include"]] == ["sign-in", "services-1", "services-2", "slack-app-1", "slack-app-2"]
