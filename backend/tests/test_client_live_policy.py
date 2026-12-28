"""Regression tests for the explicit opt-in policy of live client tests."""

from __future__ import annotations

import functools
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from support.ci_paths import trigger_paths

BACKEND_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_ROOT.parent
LIVE_TEST_PATH = BACKEND_ROOT / "tests" / "test_client_live.py"
LIVE_OPT_IN = "DEER_FLOW_RUN_LIVE_TESTS"
REPRESENTATIVE_LIVE_NODE_IDS = (
    "::TestLiveBasicChat::test_chat_returns_nonempty_string",
    "::TestLiveStreaming::test_stream_yields_messages_tuple_and_end",
)


# A Python child on Windows cannot boot from a scrubbed environment: without
# SystemRoot, `import asyncio` dies with WinError 10106 (winsock provider init),
# and tempfile cannot resolve a usable directory without TEMP/TMP/USERPROFILE.
# These base system variables carry no credentials, so passing them through
# keeps the isolation contract (no API keys, no real .env) intact while letting
# the child start at all. POSIX behavior is unchanged.
_WINDOWS_BASE_ENV_VARS = (
    "SystemRoot",
    "windir",
    "COMSPEC",
    "PATHEXT",
    "TEMP",
    "TMP",
    "USERPROFILE",
)


def _child_pytest_env(*, opt_in: bool, ci: bool) -> dict[str, str]:
    """Build the minimal pytest child env without inheriting the real one."""
    env = {
        "PATH": os.environ.get("PATH", ""),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUTF8": "1",
        "PYTHONPATH": os.pathsep.join(
            [
                str(BACKEND_ROOT),
                str(BACKEND_ROOT / "packages" / "harness"),
            ]
        ),
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
    }
    if opt_in:
        env[LIVE_OPT_IN] = "1"
    if ci:
        env["CI"] = "1"
    if os.name == "nt":
        env.update({name: os.environ[name] for name in _WINDOWS_BASE_ENV_VARS if name in os.environ})
    return env


def _collect_live_tests(
    tmp_path: Path,
    *,
    config_exists: bool,
    opt_in: bool,
    ci: bool,
) -> subprocess.CompletedProcess[str]:
    """Collect a temporary copy without inheriting credentials or a real .env."""
    temp_repo = tmp_path / "repo"
    temp_tests = temp_repo / "backend" / "tests"
    temp_tests.mkdir(parents=True)
    (temp_tests / "test_client_live.py").write_text(
        LIVE_TEST_PATH.read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    if config_exists:
        (temp_repo / "config.yaml").write_text("models: []\n", encoding="utf-8")

    env = _child_pytest_env(opt_in=opt_in, ci=ci)

    return subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-c",
            str(BACKEND_ROOT / "pyproject.toml"),
            "--collect-only",
            "-q",
            "-rs",
            "-p",
            "no:cacheprovider",
            str(temp_tests / "test_client_live.py"),
        ],
        cwd=temp_repo / "backend",
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _assert_collection_skipped(result: subprocess.CompletedProcess[str], reason: str) -> None:
    output = result.stdout + result.stderr
    assert result.returncode in {0, pytest.ExitCode.NO_TESTS_COLLECTED}, output
    assert reason in output
    assert "no tests collected" in output
    assert all(node_id not in output for node_id in REPRESENTATIVE_LIVE_NODE_IDS)


@functools.cache
def _dry_run_make_target(target: str, *extra: str) -> str:
    # The suite itself runs below `make test-shard ...`, and make hands its
    # command-line variables down. This reads the Makefile's own defaults.
    env = {name: value for name, value in os.environ.items() if name not in {"MAKEFLAGS", "MFLAGS", "MAKELEVEL", "MAKEOVERRIDES", "TEST_JOBS", "TEST_WORKERS", "TEST_OUTPUT", "SPLITS", "GROUP", "DURATIONS_FILE"}}
    result = subprocess.run(
        ["make", "-n", target, *extra],
        cwd=BACKEND_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    return output


def test_config_alone_does_not_enable_live_collection(tmp_path: Path) -> None:
    result = _collect_live_tests(tmp_path, config_exists=True, opt_in=False, ci=False)

    _assert_collection_skipped(result, f"Set {LIVE_OPT_IN}=1")


def test_explicit_opt_in_collects_live_tests(tmp_path: Path) -> None:
    result = _collect_live_tests(tmp_path, config_exists=True, opt_in=True, ci=False)

    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert all(node_id in output for node_id in REPRESENTATIVE_LIVE_NODE_IDS)


def test_ci_blocks_live_collection_even_with_opt_in(tmp_path: Path) -> None:
    result = _collect_live_tests(tmp_path, config_exists=True, opt_in=True, ci=True)

    _assert_collection_skipped(result, "Live tests skipped in CI")


def test_opt_in_without_config_reports_missing_config(tmp_path: Path) -> None:
    result = _collect_live_tests(tmp_path, config_exists=False, opt_in=True, ci=False)

    _assert_collection_skipped(result, "No config.yaml found")


_BASE_ENV_KEYS = frozenset(
    {
        "PATH",
        "PYTHONDONTWRITEBYTECODE",
        "PYTHONIOENCODING",
        "PYTHONUTF8",
        "PYTHONPATH",
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD",
    }
)


# Representative values for the Windows base variables. The contract test
# below seeds them so its assertions do not depend on which optional
# variables the host happens to export: a host without TEMP/TMP still lets
# CPython fall back to %USERPROFILE%\AppData\Local\Temp, so an unseeded
# assertion would fail on valid host configurations.
_SEEDED_WINDOWS_BASE_ENV = {
    "SystemRoot": r"C:\Windows",
    "windir": r"C:\Windows",
    "COMSPEC": r"C:\Windows\System32\cmd.exe",
    "PATHEXT": ".COM;.EXE;.BAT;.CMD",
    "TEMP": r"C:\Windows\Temp",
    "TMP": r"C:\Windows\Temp",
    "USERPROFILE": r"C:\Users\runneradmin",
}


def test_child_env_stays_isolated_but_bootable_on_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    """The scrubbed child env must not starve the Windows interpreter.

    A child spawned with only the pytest-relevant variables fails on Windows
    during `import asyncio` (WinError 10106, missing SystemRoot) and cannot
    resolve a temp directory, so the live-policy tests below spuriously fail.
    """
    if os.name == "nt":
        for name, value in _SEEDED_WINDOWS_BASE_ENV.items():
            monkeypatch.setenv(name, value)

    env = _child_pytest_env(opt_in=True, ci=True)

    extra = set(env) - _BASE_ENV_KEYS - {LIVE_OPT_IN, "CI"}
    if os.name == "nt":
        # Exactly the base system variables pass through — never credentials.
        # The seeded set covers the bootability-critical names: SystemRoot for
        # winsock init, TEMP/TMP/USERPROFILE for tempfile resolution.
        assert extra == set(_WINDOWS_BASE_ENV_VARS)
    else:
        assert not extra


def test_make_targets_keep_default_tests_offline_and_support_live_opt_in() -> None:
    default_command = _dry_run_make_target("test")
    live_command = _dry_run_make_target("test-live")

    assert 'pytest -m "not live and not bundled_extension and not benchmark"' in default_command
    assert "--ignore=tests/blocking_io" in default_command
    assert "tests/" in default_command
    assert LIVE_OPT_IN not in default_command

    assert f"{LIVE_OPT_IN}=1" in live_command
    assert "pytest -m live" in live_command
    assert "tests/" in live_command
    assert "tests/test_client_live.py" not in live_command


def test_live_marker_is_registered() -> None:
    pyproject = (BACKEND_ROOT / "pyproject.toml").read_text(encoding="utf-8")

    assert '"live: tests that call real external APIs and require explicit opt-in"' in pyproject


def test_documentation_matches_live_test_commands() -> None:
    contributor_docs = (REPO_ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
    backend_agent_docs = (BACKEND_ROOT / "AGENTS.md").read_text(encoding="utf-8")

    for docs in (contributor_docs, backend_agent_docs):
        assert "make test-live" in docs
        assert LIVE_OPT_IN in docs
        assert "API" in docs


def test_default_ci_workflow_does_not_opt_in_to_live_tests() -> None:
    workflow = (REPO_ROOT / ".github" / "workflows" / "backend-unit-tests.yml").read_text(encoding="utf-8")

    # Assert the exact sharded caller, not the substring `make test` (which
    # `make test-shard` also contains). Otherwise a regression that re-points the
    # workflow at live tests could slip through as a vacuous substring check.
    assert "make test-shard" in workflow
    assert LIVE_OPT_IN not in workflow


def test_ci_unit_test_workflow_runs_duration_aware_shards() -> None:
    workflow = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / "backend-unit-tests.yml").read_text(encoding="utf-8"))
    job = workflow["jobs"]["backend-unit-tests"]
    matrix = job["strategy"]["matrix"]
    assert set(matrix) == {"shard"}
    # A product UI source change runs fewer shards of fewer files. Every other caller runs the whole suite.
    lists = re.fullmatch(r"\$\{\{ fromJSON\(inputs\.sqlite_twins == 'only' && '\[[0-9, ]+\]' \|\| inputs\.repository_only && '(\[[0-9, ]+\])' \|\| '(\[[0-9, ]+\])'\) \}\}", matrix["shard"])
    assert lists, matrix["shard"]
    reduced, shards = (json.loads(text) for text in lists.groups())
    count = len(shards)
    assert count >= 2 and all(type(shard) is int for shard in shards)
    assert sorted(shards) == list(range(1, count + 1))
    assert 2 <= len(reduced) < count and reduced == list(range(1, len(reduced) + 1))
    for trigger in ("workflow_call", "workflow_dispatch"):
        assert workflow[True][trigger]["inputs"]["repository_only"]["default"] is False
    # The reduced selection is made once per job by the reviewed script, and a job that cannot make it fails.
    selection = next(step for step in job["steps"] if step.get("id") == "repository")
    assert selection["if"] == "inputs.repository_only"
    assert "python3 -I scripts/telegram_ci.py --options repository" in selection["run"] and '[[ -n "$options" ]]' in selection["run"]
    assert "!inputs.repository_only" in next(step for step in job["steps"] if step.get("id") == "telegram")["if"]

    # Validate complete group coverage and the caller together, so changing
    # parallelism cannot silently omit groups or retain an old split count.
    calls = [step["run"] for step in job["steps"] if step.get("run", "").startswith("make test-shard")]
    assert calls == ["make test-shard SPLITS=${{ strategy.job-total }} GROUP=${{ matrix.shard }} TEST_WORKERS=4"]

    # The sharded command must select the offline suite and balance the shards by
    # real wall-clock cost (duration-aware), not fall back to an even split.
    command = _dry_run_make_target("test-shard", f"SPLITS={count}", "GROUP=2", "TEST_WORKERS=4")

    # Each of a hosted runner's four cores runs a fixed part of the shard as an ordinary pytest process.
    assert f'python tests/support/shard_workers.py --shard 2/{count} --workers 4 --output "test-results" --name backend-unit-shard-2 -- ' in command
    assert '-m "not live and not bundled_extension and not benchmark"' in command
    assert "--ignore=tests/blocking_io" in command
    assert "-o faulthandler_timeout=300 -o faulthandler_exit_on_timeout=true" in command
    assert "--durations-path=.test_durations" in command
    # A shard collects only its own files; pytest-split would collect them all first.
    # Files are never handed out while the run is under way, so a process always holds the same ones.
    assert "--splits" not in command and "--splitting-algorithm" not in command and "--dist" not in command
    single = _dry_run_make_target("test-shard", f"SPLITS={count}", "GROUP=2")
    assert 'pytest -m "not live and not bundled_extension and not benchmark"' in single
    assert f"--file-shard 2/{count}" in single and "shard_workers" not in single
    # Every worker writes its own report, and the job hands all of them on.
    env = next(step["env"] for step in job["steps"] if step.get("run", "").startswith("make test-shard"))
    assert env["PYTEST_ADDOPTS"] == "${{ steps.telegram.outputs.options }}${{ steps.repository.outputs.options }}"
    upload = next(step for step in job["steps"] if step.get("uses", "").startswith("actions/upload-artifact"))
    assert upload["with"]["path"] == "backend/test-results/backend-unit-shard-${{ matrix.shard }}-*"

    # The repo must ship a duration baseline. A shard refuses to run without it
    # instead of degrading to an even (count-based) split: a fail-closed contract.
    assert (BACKEND_ROOT / ".test_durations").exists()

    # The full-suite entry point stays offline-only.
    full_command = _dry_run_make_target("test")
    assert 'pytest -m "not live and not bundled_extension and not benchmark"' in full_command
    assert "--ignore=tests/blocking_io" in full_command
    assert LIVE_OPT_IN not in full_command


def test_duration_baseline_target_replaces_stale_entries() -> None:
    command = _dry_run_make_target("test-shard-durations")

    assert "--store-durations" in command
    assert "--clean-durations" in command
    assert "--durations-path=.test_durations" in command


def test_blocking_io_ci_workflow_owns_dedicated_suite() -> None:
    command = _dry_run_make_target("test-blocking-io")
    workflow = (REPO_ROOT / ".github" / "workflows" / "backend-blocking-io-tests.yml").read_text(encoding="utf-8")

    assert "pytest tests/blocking_io" in command
    assert "make test-blocking-io" in workflow


def test_blocking_io_shards_cover_every_group_and_preserve_the_required_gate() -> None:
    workflow = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / "backend-blocking-io-tests.yml").read_text(encoding="utf-8"))
    shard = workflow["jobs"]["blocking-io-shard"]
    assert shard["timeout-minutes"] == 25
    assert shard["strategy"]["fail-fast"] is False
    import json
    import re

    matrix = shard["strategy"]["matrix"]["shard"]
    assert "inputs.shards == '28'" in matrix
    assert [json.loads(array) for array in re.findall(r"'(\[[^']+\])'", matrix)] == [list(range(1, 29)), [1, 2]]
    # Two jobs of three groups make the six groups; the comparison runs one per job.
    assert shard["env"] == {"GROUPS_PER_JOB": "${{ inputs.shards == '28' && 1 || 3 }}"}
    step = next(step for step in shard["steps"] if "make test-blocking-io" in step.get("run", ""))
    assert step["env"]["JOB"] == "${{ matrix.shard }}" and step["env"]["JOBS"] == "${{ strategy.job-total }}"
    assert "${{" not in step["run"]
    for group in range(1, 7):
        command = _dry_run_make_target("test-blocking-io", "SPLITS=6", f"GROUP={group}")
        assert "pytest tests/blocking_io" in command
        assert "--splits 6" in command and f"--group {group}" in command
        assert "--splitting-algorithm least_duration" in command
        assert "--durations-path=.test_durations" in command
        assert "--store-durations" not in command
        assert "-o faulthandler_timeout=300 -o faulthandler_exit_on_timeout=true" in command
    gate = workflow["jobs"]["backend-blocking-io"]
    assert gate["needs"] == ["blocking-io-shard"]
    assert "always()" in gate["if"]
    verify = next(step["run"] for step in gate["steps"] if "blocking_io_evidence.py verify" in step.get("run", ""))
    upload = next(step["with"] for step in gate["steps"] if step.get("uses", "").startswith("actions/upload-artifact@"))
    assert upload["name"] == "strict-io-outcomes-${{ github.run_attempt }}"
    assert upload["if-no-files-found"] == "error"
    assert upload["path"] == "outcomes.json" and f"--write-summary {upload['path']}" in verify
    events = workflow.get("on", workflow.get(True))
    assert set(events) == {"workflow_call", "workflow_dispatch", "push"}
    assert events["workflow_dispatch"]["inputs"]["shards"]["options"] == ["6", "28"]


def _run_blocking_io_step(tmp_path: Path, job: int, jobs: int, per_job: int | str, failing: set[int] = frozenset(), linger: dict[int, float] | None = None) -> tuple[subprocess.CompletedProcess[str], list[dict[str, str]]]:
    """Run the workflow's group step with a `make` that records each call."""
    workflow = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / "backend-blocking-io-tests.yml").read_text(encoding="utf-8"))
    step = next(step for step in workflow["jobs"]["blocking-io-shard"]["steps"] if "make test-blocking-io" in step.get("run", ""))
    bin_dir, work, calls = tmp_path / "bin", tmp_path / "backend", tmp_path / "calls.jsonl"
    bin_dir.mkdir(parents=True)
    work.mkdir()
    make = bin_dir / "make"
    make.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, sys, time\n"
        "args = dict(arg.split('=', 1) for arg in sys.argv[2:])\n"
        "calls = os.environ['CALLS']\n"
        "with open(calls, 'a') as out:\n"
        "    out.write(json.dumps({'target': sys.argv[1], **args, 'report': os.environ['BLOCKING_IO_REPORT'], 'addopts': os.environ['PYTEST_ADDOPTS']}) + '\\n')\n"
        "if args['GROUP'] in os.environ['FAILING'].split():\n"
        "    # A failing group ends first, while the others still run.\n"
        "    print('output of group', args['GROUP'])\n"
        "    sys.exit(1)\n"
        "# Every group of the job must have started before any ends.\n"
        "deadline = time.monotonic() + 10\n"
        "while len(open(calls).read().splitlines()) < int(os.environ['GROUPS_PER_JOB']) and time.monotonic() < deadline:\n"
        "    time.sleep(0.05)\n"
        "time.sleep(json.loads(os.environ['LINGER']).get(args['GROUP'], 0))\n"
        "print('output of group', args['GROUP'], 'beside', len(open(calls).read().splitlines()))\n",
        encoding="utf-8",
    )
    make.chmod(0o755)
    env = {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "CALLS": str(calls),
        "FAILING": " ".join(map(str, failing)),
        "LINGER": json.dumps({str(group): seconds for group, seconds in (linger or {}).items()}),
        "RUNNER_TEMP": "/runner-temp",
        "PYTEST_ADDOPTS": step["env"]["PYTEST_ADDOPTS"],
        "JOB": str(job),
        "JOBS": str(jobs),
        "GROUPS_PER_JOB": str(per_job),
    }
    result = subprocess.run(["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", step["run"]], cwd=work, env=env, capture_output=True, text=True, check=False)
    recorded = [json.loads(line) for line in calls.read_text(encoding="utf-8").splitlines()] if calls.exists() else []
    return result, sorted(recorded, key=lambda call: int(call["GROUP"]))


@pytest.mark.skipif(sys.platform == "win32", reason="The workflow step runs in bash on Linux runners")
def test_blocking_io_jobs_run_every_group_once_each_in_its_own_process(tmp_path: Path) -> None:
    seen = []
    for job in (1, 2):
        result, calls = _run_blocking_io_step(tmp_path / str(job), job, 2, 3)
        assert result.returncode == 0, result.stdout + result.stderr
        for call in calls:
            group = call["GROUP"]
            assert call["target"] == "test-blocking-io" and call["SPLITS"] == "6"
            assert call["report"] == f"shard-{group}.json"
            assert call["addopts"] == f"-p scripts.blocking_io_evidence --basetemp=/runner-temp/blocking-io-{group}"
            # The group's process saw all three of its job's groups started.
            assert f"::group::Group {group} of 6\noutput of group {group} beside 3\n::endgroup::" in result.stdout
        seen.append([int(call["GROUP"]) for call in calls])
    assert seen == [[1, 2, 3], [4, 5, 6]]
    # The hosted comparison: job 17 of 28 runs group 17 alone.
    result, calls = _run_blocking_io_step(tmp_path / "28", 17, 28, 1)
    assert result.returncode == 0 and [(call["GROUP"], call["SPLITS"]) for call in calls] == [("17", "28")]


@pytest.mark.skipif(sys.platform == "win32", reason="The workflow step runs in bash on Linux runners")
def test_a_failed_blocking_io_group_fails_its_job_after_every_group_has_run(tmp_path: Path) -> None:
    # Group 5 fails at once, group 4 passes next and group 6 still runs then.
    result, calls = _run_blocking_io_step(tmp_path, 2, 2, 3, failing={5}, linger={6: 1.5})
    assert result.returncode != 0
    assert [call["GROUP"] for call in calls] == ["4", "5", "6"]
    for group in (4, 6):
        assert f"::group::Group {group} of 6\noutput of group {group} beside 3\n::endgroup::" in result.stdout
    assert "::group::Group 5 of 6\noutput of group 5\n::endgroup::" in result.stdout
    assert "::error::Group 5 of 6 of the strict blocking IO tests failed" in result.stdout
    assert "Group 5 of 6 failed. Its last lines:\noutput of group 5" in result.stdout
    assert "Group 4 of 6 failed" not in result.stdout and "Group 6 of 6 failed" not in result.stdout


@pytest.mark.skipif(sys.platform == "win32", reason="The workflow step runs in bash on Linux runners")
def test_a_blocking_io_job_without_groups_fails(tmp_path: Path) -> None:
    result, calls = _run_blocking_io_step(tmp_path, 1, 2, "")
    assert result.returncode != 0 and not calls
    assert "::error::Job 1 of 2 has no groups to run" in result.stdout


def test_blocking_io_logs_are_uploaded_even_when_a_job_hangs_or_is_cancelled() -> None:
    workflow = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / "backend-blocking-io-tests.yml").read_text(encoding="utf-8"))
    steps = workflow["jobs"]["blocking-io-shard"]["steps"]
    run = next(index for index, step in enumerate(steps) if "make test-blocking-io" in step.get("run", ""))
    logs = steps[run + 1]
    assert logs["if"] == "always()" and logs["uses"].startswith("actions/upload-artifact@")
    assert logs["with"]["path"] == "backend/blocking-io-*.log" and logs["with"]["if-no-files-found"] == "ignore"
    # Not a strict-io-shard-* name, which the gate merges as evidence.
    assert logs["with"]["name"] == "strict-io-logs-${{ matrix.shard }}-${{ github.run_attempt }}"


def test_windows_workflow_selects_long_skill_path_changes() -> None:
    paths = trigger_paths("backend-windows-live-policy.yml", "pull_request")
    assert {
        "backend/packages/harness/deerflow/config/runtime_paths.py",
        "backend/packages/harness/deerflow/skills/**",
        "backend/packages/harness/deerflow/utils/host_paths.py",
        "backend/tests/test_runtime_paths.py",
        "backend/tests/test_skill_projection.py",
    } <= set(paths)


def test_windows_workflow_collects_all_five_policy_checks() -> None:
    """Execute CI's selection so missing cases or accidental make tests fail."""
    import shlex

    import yaml

    workflow = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / "backend-windows-live-policy.yml").read_text(encoding="utf-8"))
    events = workflow.get("on", workflow.get(True))
    assert set(events) == {"workflow_call", "workflow_dispatch", "schedule"}
    assert events["schedule"] == [{"cron": "17 6 * * 1"}]
    job = workflow["jobs"]["windows-live-policy"]
    assert job["runs-on"] == "windows-latest"
    assert workflow["permissions"] == {"contents": "read"}
    assert job["defaults"]["run"]["working-directory"] == "backend"
    assert not job.get("services")
    step = next(step for step in job["steps"] if "python -m pytest" in step.get("run", ""))
    command = shlex.split(step["run"])
    assert command[:5] == ["uv", "run", "python", "-m", "pytest"]

    result = subprocess.run(
        [sys.executable, "-m", "pytest", *command[5:], "--collect-only", "-p", "no:cacheprovider"],
        cwd=BACKEND_ROOT,
        env=_child_pytest_env(opt_in=False, ci=True),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    collected = {line.strip() for line in output.splitlines() if line.startswith("tests/test_client_live_policy.py::")}
    assert collected == {
        "tests/test_client_live_policy.py::test_child_env_stays_isolated_but_bootable_on_windows",
        "tests/test_client_live_policy.py::test_config_alone_does_not_enable_live_collection",
        "tests/test_client_live_policy.py::test_explicit_opt_in_collects_live_tests",
        "tests/test_client_live_policy.py::test_ci_blocks_live_collection_even_with_opt_in",
        "tests/test_client_live_policy.py::test_opt_in_without_config_reports_missing_config",
    }, output
    long_path_checks = {
        "tests/test_skill_projection.py::test_thread_projection_handles_long_paths",
        "tests/test_skill_projection.py::test_catalog_handles_long_paths",
        "tests/test_skill_projection.py::test_owner_projection_honors_long_path_state",
        "tests/test_runtime_paths.py::test_long_skill_root_retains_canonical_drive_or_share",
    }
    assert long_path_checks <= set(command)
    assert long_path_checks <= {line.partition("[")[0] for line in output.splitlines()}, output
