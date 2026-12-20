"""Each backend test file runs in exactly one shard, and shards are weighed by recorded time."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from support import file_shards

TESTS_ROOT = Path(__file__).resolve().parent
BACKEND_ROOT = TESTS_ROOT.parent
PATTERNS = ("test_*.py", "*_test.py")


def test_plan_puts_every_file_in_one_shard_and_balances_recorded_time() -> None:
    files = [f"tests/test_{name}.py" for name in "abcdefgh"]
    durations = {f"{path}::test_one": seconds for path, seconds in zip(files, (40.0, 30.0, 20.0, 10.0, 10.0, 10.0, 10.0, 10.0), strict=True)}
    durations["tests/test_a.py::test_two"] = 20.0

    assignment = file_shards.plan(files, durations, 3)

    assert set(assignment) == set(files)
    assert set(assignment.values()) == {1, 2, 3}
    loads = {shard: 0.0 for shard in (1, 2, 3)}
    for node, seconds in durations.items():
        loads[assignment[node.partition("::")[0]]] += seconds
    # The heaviest file takes a shard to itself. An even split by count would not.
    assert [path for path, shard in assignment.items() if shard == assignment["tests/test_a.py"]] == ["tests/test_a.py"]
    assert max(loads.values()) - min(loads.values()) <= 10.0


def test_plan_does_not_depend_on_the_order_files_were_found() -> None:
    files = [f"tests/test_{index}.py" for index in range(40)]
    durations = {f"{path}::test": float(index % 7) for index, path in enumerate(files)}

    assert file_shards.plan(files, durations, 5) == file_shards.plan(reversed(files), durations, 5)


def test_a_file_without_a_recorded_time_weighs_the_mean_and_is_still_planned() -> None:
    files = ["tests/test_known_a.py", "tests/test_known_b.py", "tests/test_new_a.py", "tests/test_new_b.py"]
    durations = {"tests/test_known_a.py::test": 30.0, "tests/test_known_b.py::test": 10.0, "tests/test_gone.py::test": 500.0}

    assignment = file_shards.plan(files, durations, 2)

    assert set(assignment) == set(files)
    # Weighing nothing, both new files would join the lighter known file. At the mean of 20 they fill a shard.
    assert sorted(sorted(path for path, shard in assignment.items() if shard == index) for index in (1, 2)) == [
        ["tests/test_known_a.py", "tests/test_known_b.py"],
        ["tests/test_new_a.py", "tests/test_new_b.py"],
    ]


def test_discovery_lists_test_files_below_the_targets_and_leaves_ignored_directories_out(tmp_path: Path) -> None:
    for relative in ("tests/test_a.py", "tests/unit_test.py", "tests/helper.py", "tests/deep/test_b.py", "tests/strict/test_c.py", "tests/__pycache__/test_d.py", "tests/.hidden/test_e.py", "other/test_f.py"):
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("", encoding="utf-8")

    found = file_shards.discover(tmp_path, [tmp_path / "tests"], PATTERNS, ignored=[tmp_path / "tests" / "strict"])

    assert found == ["tests/deep/test_b.py", "tests/test_a.py", "tests/unit_test.py"]


def test_a_file_the_plan_never_saw_still_belongs_to_exactly_one_shard(tmp_path: Path) -> None:
    selections = [file_shards.Selection(index=index, count=4, root=tmp_path, assignment={"tests/test_a.py": 2}) for index in range(1, 5)]

    assert [selection.keeps(tmp_path / "tests" / "test_a.py") for selection in selections] == [False, True, False, False]
    assert [selection.keeps(tmp_path / "tests" / "test_unplanned.py") for selection in selections].count(True) == 1


@pytest.mark.parametrize("value", ["", "0/4", "5/4", "2", "2/", "/4", "a/4", "2/4/1", "-1/4", "1/0"])
def test_a_malformed_shard_is_refused(value: str) -> None:
    with pytest.raises(ValueError):
        file_shards.parse_shard(value)


def test_shard_is_read_as_index_of_count() -> None:
    assert file_shards.parse_shard("2/16") == (2, 16)
    assert file_shards.parse_shard("1/1") == (1, 1)


def test_the_repository_plan_covers_every_unit_test_file_once_with_balanced_recorded_time() -> None:
    files = file_shards.discover(BACKEND_ROOT, [TESTS_ROOT], PATTERNS, ignored=[TESTS_ROOT / "blocking_io"])
    durations = json.loads((BACKEND_ROOT / ".test_durations").read_text(encoding="utf-8"))

    assignment = file_shards.plan(files, durations, 16)

    assert f"tests/{Path(__file__).name}" in files
    assert not any(path.startswith("tests/blocking_io/") for path in files)
    assert set(assignment) == set(files) and len(files) == len(set(files))
    loads = dict.fromkeys(range(1, 17), 0.0)
    for path, seconds in file_shards.file_weights(files, durations).items():
        loads[assignment[path]] += seconds
    assert min(loads.values()) > 0
    assert max(loads.values()) <= 1.02 * min(loads.values())


def _project(tmp_path: Path) -> Path:
    project = tmp_path / "project"
    tests = project / "tests"
    tests.mkdir(parents=True)
    (project / "pyproject.toml").write_text("[tool.pytest.ini_options]\n", encoding="utf-8")
    (tests / "conftest.py").write_text("from support.file_shards import pytest_addoption, pytest_configure, pytest_ignore_collect, pytest_report_header  # noqa: F401\n", encoding="utf-8")
    durations = {}
    for index in range(6):
        (tests / f"test_m{index}.py").write_text("def test_first():\n    pass\n\n\ndef test_second():\n    pass\n", encoding="utf-8")
        durations[f"tests/test_m{index}.py::test_first"] = float(index + 1)
    (tests / "strict").mkdir()
    (tests / "strict" / "test_strict.py").write_text("def test_strict():\n    pass\n", encoding="utf-8")
    (project / ".test_durations").write_text(json.dumps(durations), encoding="utf-8")
    return project


def _run(project: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONPATH": str(TESTS_ROOT), "PYTHONDONTWRITEBYTECODE": "1"}
    for name in ("PYTEST_ADDOPTS", "PYTEST_XDIST_WORKER", "PYTEST_XDIST_WORKER_COUNT", "PYTEST_XDIST_TESTRUNUID"):
        env.pop(name, None)
    return subprocess.run([sys.executable, "-m", "pytest", "-p", "no:cacheprovider", *args], cwd=project, env=env, capture_output=True, text=True, encoding="utf-8", check=False, timeout=120)


def _cases(report: Path) -> list[str]:
    return sorted(f"{case.get('classname')}::{case.get('name')}" for case in ET.parse(report).iter("testcase"))


@pytest.mark.parametrize("workers", [(), ("-n", "2", "--dist", "loadfile")], ids=["one-process", "two-workers"])
def test_shards_together_run_every_selected_case_once(tmp_path: Path, workers: tuple[str, ...]) -> None:
    project = _project(tmp_path)
    ran: list[str] = []
    for index in (1, 2, 3):
        report = tmp_path / f"shard-{index}.xml"
        result = _run(project, *workers, "--ignore=tests/strict", "--file-shard", f"{index}/3", f"--junitxml={report}", "tests/")
        assert result.returncode == 0, result.stdout + result.stderr
        assert f"file shard {index}/3: 2 of 6 test files" in result.stdout
        cases = _cases(report)
        assert len(cases) == 4
        ran += cases

    assert sorted(ran) == sorted(f"tests.test_m{index}::{name}" for index in range(6) for name in ("test_first", "test_second"))


def test_without_the_option_every_file_is_collected(tmp_path: Path) -> None:
    project = _project(tmp_path)
    report = tmp_path / "all.xml"

    result = _run(project, f"--junitxml={report}", "tests/")

    assert result.returncode == 0, result.stdout + result.stderr
    assert len(_cases(report)) == 13
    assert "file shard" not in result.stdout


def test_a_shard_needs_the_recorded_times(tmp_path: Path) -> None:
    project = _project(tmp_path)
    (project / ".test_durations").unlink()

    result = _run(project, "--file-shard", "1/3", "tests/")

    assert result.returncode == 4, result.stdout + result.stderr
    assert "--file-shard" in result.stderr and ".test_durations" in result.stderr


def test_a_malformed_shard_stops_the_run(tmp_path: Path) -> None:
    result = _run(_project(tmp_path), "--file-shard", "4/3", "tests/")

    assert result.returncode == 4, result.stdout + result.stderr
    assert "--file-shard" in result.stderr
