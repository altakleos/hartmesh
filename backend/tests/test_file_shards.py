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


def test_plan_cuts_the_files_in_path_order_into_shards_of_about_equal_recorded_time() -> None:
    files = [f"tests/test_{name}.py" for name in "abcdefgh"]
    durations = {f"{path}::test_one": seconds for path, seconds in zip(files, (40.0, 30.0, 20.0, 10.0, 10.0, 10.0, 10.0, 10.0), strict=True)}
    durations["tests/test_a.py::test_two"] = 20.0

    assignment = file_shards.plan(files, durations, 3)

    # 160 seconds in all. The first file alone is 60, and an even split by count would give it two neighbours.
    assert [assignment[path] for path in files] == [1, 2, 2, 3, 3, 3, 3, 3]


def test_a_shard_is_a_run_of_consecutive_files_so_no_file_runs_before_an_earlier_one() -> None:
    files = [f"tests/test_{index:03}.py" for index in range(200)]
    durations = {f"{path}::test": float(1 + index * 37 % 11) for index, path in enumerate(files)}

    assignment = file_shards.plan(files, durations, 16)

    shards = [assignment[path] for path in sorted(files)]
    assert shards == sorted(shards)
    assert set(shards) == set(range(1, 17))


@pytest.mark.parametrize("workers", [2, 4])
def test_a_shard_holds_exactly_its_consecutive_finer_shards(workers: int) -> None:
    files = [f"tests/test_{index:03}.py" for index in range(300)]
    durations = {f"{path}::test": 0.001 * (1 + index * 7919 % 997) for index, path in enumerate(files)}

    coarse = file_shards.plan(files, durations, 16)
    fine = file_shards.plan(files, durations, 16 * workers)

    assert {path: (shard - 1) // workers + 1 for path, shard in fine.items()} == coarse


def test_one_more_file_moves_only_files_beside_a_cut() -> None:
    files = [f"tests/test_{index:03}.py" for index in range(400)]
    durations = {f"{path}::test": 1.0 for path in files}

    before = file_shards.plan(files, durations, 16)
    after = file_shards.plan([*files, "tests/test_000_new.py"], durations, 16)

    moved = [path for path in files if before[path] != after[path]]
    assert len(moved) <= 15
    assert all(after[path] == before[path] + 1 for path in moved)


def test_plan_does_not_depend_on_the_order_files_were_found() -> None:
    files = [f"tests/test_{index}.py" for index in range(40)]
    durations = {f"{path}::test": float(index % 7) for index, path in enumerate(files)}

    assert file_shards.plan(files, durations, 5) == file_shards.plan(reversed(files), durations, 5)


def test_a_file_without_a_recorded_time_weighs_the_mean_and_is_still_planned() -> None:
    files = ["tests/test_known_a.py", "tests/test_known_b.py", "tests/test_new_a.py", "tests/test_new_b.py"]
    durations = {"tests/test_known_a.py::test": 30.0, "tests/test_known_b.py::test": 10.0, "tests/test_gone.py::test": 500.0}

    assignment = file_shards.plan(files, durations, 2)

    assert set(assignment) == set(files)
    # Weighing nothing, both new files would share a shard with the lighter known file. At the mean of 20 they fill one.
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
    weights = file_shards.file_weights(files, durations)
    loads = dict.fromkeys(range(1, 65), 0.0)
    for path, shard in file_shards.plan(files, durations, 64).items():
        loads[shard] += weights[path]
    # A cut falls inside a file, so a shard is at most one file away from its share.
    share = sum(weights.values()) / 64
    assert all(abs(load - share) <= max(weights.values()) for load in loads.values())
    assert {path: (shard - 1) // 4 + 1 for path, shard in file_shards.plan(files, durations, 64).items()} == assignment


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
    env.pop("PYTEST_ADDOPTS", None)
    return subprocess.run([sys.executable, "-m", "pytest", "-p", "no:cacheprovider", *args], cwd=project, env=env, capture_output=True, text=True, encoding="utf-8", check=False, timeout=120)


def _cases(report: Path) -> list[str]:
    return sorted(f"{case.get('classname')}::{case.get('name')}" for case in ET.parse(report).iter("testcase"))


def test_shards_together_run_every_selected_case_once(tmp_path: Path) -> None:
    project = _project(tmp_path)
    ran: list[str] = []
    for index, kept in ((1, 3), (2, 2), (3, 1)):
        report = tmp_path / f"shard-{index}.xml"
        result = _run(project, "--ignore=tests/strict", "--file-shard", f"{index}/3", f"--junitxml={report}", "tests/")
        assert result.returncode == 0, result.stdout + result.stderr
        assert f"file shard {index}/3: {kept} of 6 test files" in result.stdout
        cases = _cases(report)
        assert len(cases) == 2 * kept
        ran += cases

    # Recorded seconds 1 to 6: the cuts at 7 and 14 of 21 fall inside the fourth and fifth file.
    assert ran == sorted(f"tests.test_m{index}::{name}" for index in range(6) for name in ("test_first", "test_second"))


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
