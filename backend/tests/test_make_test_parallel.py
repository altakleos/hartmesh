"""Exercise the backend test scheduler with offline worker doubles."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

BACKEND_ROOT = Path(__file__).resolve().parents[1]
MAKE = shutil.which("make")
pytestmark = pytest.mark.skipif(MAKE is None or os.name == "nt", reason="requires POSIX make")


@pytest.fixture
def test_project(tmp_path: Path) -> Path:
    project = tmp_path / "backend"
    project.mkdir()
    shutil.copyfile(BACKEND_ROOT / "Makefile", project / "Makefile")
    (project / ".test_durations").write_text("{}\n", encoding="utf-8")
    bin_dir = project / "bin"
    bin_dir.mkdir()
    worker = project / "worker.py"
    worker.write_text(
        """import json
import os
import sys
import time
from pathlib import Path

args = sys.argv[1:]
group = args[args.index('--file-shard') + 1].partition('/')[0] if '--file-shard' in args else '0'
Path(f'{group}.started').write_text(json.dumps(args), encoding='utf-8')
if group == '0':
    sys.exit(0)
if os.environ.get('EXPECT_PARALLEL') == '1':
    deadline = time.monotonic() + 10
    while not all(Path(f'{other}.started').exists() for other in range(1, 5)):
        if time.monotonic() > deadline:
            sys.exit('workers did not start concurrently')
        time.sleep(0.01)
Path(f'{group}.finished').write_text('done', encoding='utf-8')
sys.exit(7 if group == os.environ.get('FAIL_GROUP') else 0)
""",
        encoding="utf-8",
    )
    uv = bin_dir / "uv"
    uv.write_text('#!/bin/sh\nexec "$TEST_WORKER_PYTHON" "$TEST_WORKER_SCRIPT" "$@"\n', encoding="utf-8")
    uv.chmod(0o755)
    return project


def run_make(project: Path, *args: str, fail_group: str = "", parallel: bool = True) -> subprocess.CompletedProcess[str]:
    env = {
        **os.environ,
        "PATH": str(project / "bin") + os.pathsep + os.environ.get("PATH", ""),
        "TEST_WORKER_PYTHON": sys.executable,
        "TEST_WORKER_SCRIPT": str(project / "worker.py"),
        "EXPECT_PARALLEL": "1" if parallel else "0",
        "FAIL_GROUP": fail_group,
    }
    # Make exports command-line variables to pytest. This copied project must
    # exercise its own defaults, not the outer test runner's shard/job settings.
    for name in ("MAKEFLAGS", "MFLAGS", "MAKELEVEL", "MAKEOVERRIDES", "TEST_JOBS", "TEST_WORKERS", "TEST_OUTPUT", "SPLITS", "GROUP", "WORKER", "DURATIONS_FILE"):
        env.pop(name, None)
    return subprocess.run([MAKE, *args], cwd=project, env=env, capture_output=True, text=True, encoding="utf-8", check=False, timeout=30)


@pytest.mark.parametrize("fail_group", ["", "1"])
def test_make_test_runs_all_four_shards_and_reports_any_failure(test_project: Path, fail_group: str, monkeypatch) -> None:
    monkeypatch.setenv("TEST_JOBS", "2")
    result = run_make(test_project, "test", fail_group=fail_group)

    assert (result.returncode == 0) == (not fail_group), result.stdout + result.stderr
    assert {path.stem for path in test_project.glob("*.finished")} == {"1", "2", "3", "4"}
    for group in range(1, 5):
        args = json.loads((test_project / f"{group}.started").read_text(encoding="utf-8"))
        assert args[:3] == ["run", "pytest", "-m"]
        assert args[args.index("-m") + 1] == "not live and not bundled_extension and not benchmark"
        assert "--ignore=tests/blocking_io" in args
        assert args[args.index("--file-shard") + 1] == f"{group}/4"
        assert "--durations-path=.test_durations" in args
        # Four shards already run at once here. Several processes inside a shard are for CI.
        assert "tests/support/shard_workers.py" not in args
        assert "--splits" not in args and "--group" not in args
        assert "--store-durations" not in args


def test_make_test_runs_whole_shards_even_when_one_process_is_named(test_project: Path) -> None:
    result = run_make(test_project, "test", "WORKER=1")

    assert result.returncode == 0, result.stdout + result.stderr
    for group in range(1, 5):
        assert "--file-worker" not in json.loads((test_project / f"{group}.started").read_text(encoding="utf-8"))


def test_ci_can_still_run_one_shard(test_project: Path) -> None:
    result = run_make(test_project, "test-shard", "SPLITS=4", "GROUP=2", parallel=False)

    assert result.returncode == 0, result.stdout + result.stderr
    assert {path.stem for path in test_project.glob("*.finished")} == {"2"}


def test_ci_can_run_one_shard_as_several_processes_that_each_hold_a_fixed_part(test_project: Path) -> None:
    result = run_make(test_project, "test-shard", "SPLITS=16", "GROUP=2", "TEST_WORKERS=4", parallel=False)

    assert result.returncode == 0, result.stdout + result.stderr
    # The stand-in for uv records the one command that starts the four processes.
    args = json.loads((test_project / "0.started").read_text(encoding="utf-8"))
    assert args[: args.index("--")] == ["run", "python", "tests/support/shard_workers.py", "--shard", "2/16", "--workers", "4", "--output", "test-results", "--name", "backend-unit-shard-2"]
    selection = args[args.index("--") + 1 :]
    assert selection[:2] == ["-m", "not live and not bundled_extension and not benchmark"]
    assert "--ignore=tests/blocking_io" in selection and "--durations-path=.test_durations" in selection and "tests/" in selection
    # Each process is given its own part of the shard by the command it starts under.
    assert "--file-shard" not in selection and "-n" not in selection and "--dist" not in selection


def test_the_documented_command_for_one_ci_process_differs_from_that_process_only_in_the_files_that_run_alone(test_project: Path) -> None:
    from support import shard_workers

    # The documented counts are the ones CI runs, four processes to a shard.
    workflow = (BACKEND_ROOT.parent / ".github/workflows/backend-unit-tests.yml").read_text(encoding="utf-8")
    (matrix,) = [line for line in workflow.splitlines() if line.strip().startswith("shard: ${{ fromJSON(") and "inputs.repository_only" in line]
    shards = len(json.loads(matrix.rpartition("|| '")[2].partition("'")[0]))
    contributing = (BACKEND_ROOT.parent / "CONTRIBUTING.md").read_text(encoding="utf-8")
    assert f"make test-shard SPLITS={shards} GROUP=n WORKER=w`" in contributing
    assert f"(`make test-shard SPLITS={shards} GROUP=n TEST_WORKERS=4`)" in contributing

    # Shard 4, process 3.
    assert run_make(test_project, "test-shard", f"SPLITS={shards}", "GROUP=4", "WORKER=3", parallel=False).returncode == 0
    by_hand = json.loads((test_project / "4.started").read_text(encoding="utf-8"))
    assert run_make(test_project, "test-shard", f"SPLITS={shards}", "GROUP=4", "TEST_WORKERS=4", parallel=False).returncode == 0
    launcher = json.loads((test_project / "0.started").read_text(encoding="utf-8"))
    process = shard_workers.Worker("worker 3 of 4", f"4/{shards}", 3, "unit-3", "skip", 4, 3).command(Path("out"), launcher[launcher.index("--") + 1 :])

    # The plan is made from these arguments, so one that differs would name other files.
    assert by_hand[:2] == ["run", "pytest"] and process[1:3] == ["-m", "pytest"]
    assert sorted(process[3:]) == sorted([*by_hand[2:], "--alone-files", "skip", "--test-record=out/unit-3.json", "--junitxml=out/unit-3.xml"])


def test_make_test_keeps_one_process_a_shard_when_asked_for_several(test_project: Path) -> None:
    # Its four shards run at once, and the processes of two shards would be given the same databases.
    result = run_make(test_project, "test", "TEST_WORKERS=4")

    assert result.returncode == 0, result.stdout + result.stderr
    assert {path.stem for path in test_project.glob("*.finished")} == {"1", "2", "3", "4"}
    assert not (test_project / "0.started").exists()


def test_make_test_can_limit_concurrency(test_project: Path) -> None:
    result = run_make(test_project, "test", "TEST_JOBS=1", parallel=False)

    assert result.returncode == 0, result.stdout + result.stderr
    assert {path.stem for path in test_project.glob("*.finished")} == {"1", "2", "3", "4"}


def test_make_test_reports_missing_durations(test_project: Path) -> None:
    (test_project / ".test_durations").unlink()

    result = run_make(test_project, "test")

    assert result.returncode != 0
    assert "make test-shard-durations" in result.stdout + result.stderr
    assert not list(test_project.glob("*.started"))
