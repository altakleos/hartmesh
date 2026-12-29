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


def test_files_the_plan_never_saw_are_spread_over_every_shard_and_stay_in_the_same_job(tmp_path: Path) -> None:
    coarse = file_shards.Selection(index=1, count=16, root=tmp_path, assignment={})
    fine = file_shards.Selection(index=1, count=64, root=tmp_path, assignment={})
    paths = [tmp_path / "tests" / f"test_unplanned_{index}.py" for index in range(4000)]

    # Every shard number from 1 to the count is used, so no file belongs to a shard nobody runs.
    assert {coarse.shard_of(path) for path in paths} == set(range(1, 17))
    assert {fine.shard_of(path) for path in paths} == set(range(1, 65))
    # A job runs its shard as four finer ones. The file lands in one of those four.
    assert all((fine.shard_of(path) - 1) // 4 + 1 == coarse.shard_of(path) for path in paths)
    # The place comes from the path alone, so every process agrees on it.
    assert coarse.shard_of(tmp_path / "tests" / "test_unplanned_7.py") == file_shards.Selection(index=9, count=16, root=tmp_path, assignment={}).shard_of(tmp_path / "tests" / "test_unplanned_7.py")
    # Fixed numbers: a place taken from Python's per-process string hash would differ between processes.
    assert [fine.shard_of(tmp_path / "tests" / name) for name in ("test_a.py", "test_b.py", "test_c.py")] == [56, 52, 30]


def test_a_file_that_runs_alone_is_left_by_the_processes_that_run_together_and_kept_by_the_one_after_them(tmp_path: Path) -> None:
    assignment = {"tests/test_a.py": 1, "tests/test_live.py": 2, "tests/test_z.py": 2}
    alone = frozenset({"tests/test_live.py"})

    def kept(index: int, phase: str | None) -> list[str]:
        selection = file_shards.Selection(index=index, count=2, root=tmp_path, assignment=assignment, alone=alone, phase=phase)
        assert selection.kept == sum(selection.keeps(tmp_path / path) for path in assignment)
        return [path for path in assignment if selection.keeps(tmp_path / path)]

    assert [kept(index, "skip") for index in (1, 2)] == [["tests/test_a.py"], ["tests/test_z.py"]]
    assert [kept(index, "only") for index in (1, 2)] == [[], ["tests/test_live.py"]]
    # A run that names no phase is one process, which has nothing to keep apart.
    assert [kept(index, None) for index in (1, 2)] == [["tests/test_a.py"], ["tests/test_live.py", "tests/test_z.py"]]


def test_a_shards_files_are_dealt_heaviest_first_to_the_process_with_the_least() -> None:
    # The weights rise in path order, so dealing by path alone would differ.
    assignment = {"tests/test_a.py": 1, "tests/test_b.py": 1, "tests/test_c.py": 1, "tests/test_d.py": 1, "tests/test_e.py": 2}
    weights = {"tests/test_a.py": 1.0, "tests/test_b.py": 2.0, "tests/test_c.py": 8.0, "tests/test_d.py": 9.0, "tests/test_e.py": 5.0}

    dealt = file_shards.deal(assignment, weights, 2)

    assert dealt == {"tests/test_d.py": 1, "tests/test_c.py": 2, "tests/test_b.py": 2, "tests/test_a.py": 1, "tests/test_e.py": 1}
    assert dealt == file_shards.deal(dict(reversed(assignment.items())), weights, 2)


def test_a_run_deals_its_files_by_their_recorded_time(tmp_path: Path) -> None:
    project = _project(tmp_path)
    ran: list[list[str]] = []
    for worker in (1, 2):
        report = tmp_path / f"worker-{worker}.xml"
        result = _run(project, "--ignore=tests/strict", "--file-shard", "1/1", "--file-workers", "2", "--file-worker", str(worker), f"--junitxml={report}", "tests/")
        assert result.returncode == 0, result.stdout + result.stderr
        ran.append(sorted({case.partition("::")[0] for case in _cases(report)}))

    # Recorded seconds 1 to 6. Files of equal weight would alternate by path instead.
    assert ran == [["tests.test_m1", "tests.test_m2", "tests.test_m5"], ["tests.test_m0", "tests.test_m3", "tests.test_m4"]]


def test_the_cuts_of_a_run_with_several_processes_weigh_a_listed_file_once_for_each(tmp_path: Path) -> None:
    project = _project(tmp_path, alone=("tests/test_m0.py",))

    def first_shard(*arguments: str) -> str:
        result = _run(project, "--ignore=tests/strict", "--file-shard", "1/3", "--alone-files", "skip", *arguments, "tests/")
        assert result.returncode == 0, result.stdout + result.stderr
        return result.stdout

    # The listed file weighs 1 of 21 seconds. As 6 of 26 it moves the third file past the first cut.
    assert "without the files that run alone: 2 of 6 test files" in first_shard()
    assert "without the files that run alone: 1 of 6 test files" in first_shard("--file-workers", "6")


def test_the_processes_of_a_shard_hold_each_of_its_files_once_the_unplanned_ones_included(tmp_path: Path) -> None:
    assignment = {"tests/test_a.py": 1, "tests/test_b.py": 1, "tests/test_z.py": 2}
    paths = [*assignment, *(f"tests/test_new_{index}.py" for index in range(20))]
    selections = [file_shards.Selection(index=1, count=2, root=tmp_path, assignment=assignment, worker=worker, workers=4, dealt={"tests/test_a.py": 3, "tests/test_b.py": 1}) for worker in (1, 2, 3, 4)]
    whole = file_shards.Selection(index=1, count=2, root=tmp_path, assignment=assignment)

    for path in paths:
        assert sum(selection.keeps(tmp_path / path) for selection in selections) == int(whole.keeps(tmp_path / path)), path
    assert [selection.kept for selection in selections] == [1, 0, 1, 0]


@pytest.mark.parametrize(
    "arguments",
    [("--file-workers", "4"), ("--file-shard", "1/3", "--file-worker", "1"), ("--file-shard", "1/3", "--file-workers", "2", "--file-worker", "3"), ("--file-shard", "1/3", "--file-workers", "0")],
)
def test_a_process_of_a_shard_needs_the_shard_and_how_many_there_are(tmp_path: Path, arguments: tuple[str, ...]) -> None:
    result = _run(_project(tmp_path), *arguments, "tests/")

    assert result.returncode == 4, result.stdout + result.stderr
    assert "--file-worker" in result.stderr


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

    # The count CI runs, four processes to a shard.
    workflow = (BACKEND_ROOT.parent / ".github/workflows/backend-unit-tests.yml").read_text(encoding="utf-8")
    (matrix,) = [line for line in workflow.splitlines() if line.strip().startswith("shard: ${{ fromJSON(") and "inputs.repository_only" in line]
    shards = len(json.loads(matrix.rpartition("|| '")[2].partition("'")[0]))
    processes = 4 * shards
    assignment = file_shards.plan(files, durations, shards)

    assert f"tests/{Path(__file__).name}" in files
    assert not any(path.startswith("tests/blocking_io/") for path in files)
    assert set(assignment) == set(files) and len(files) == len(set(files))
    weights = file_shards.file_weights(files, durations)
    loads = dict.fromkeys(range(1, processes + 1), 0.0)
    for path, shard in file_shards.plan(files, durations, processes).items():
        loads[shard] += weights[path]
    # A cut falls inside a file, so a shard is at most one file away from its share.
    share = sum(weights.values()) / processes
    assert all(abs(load - share) <= max(weights.values()) for load in loads.values())
    # No process is left without a file.
    assert set(file_shards.plan(files, durations, processes).values()) == set(range(1, processes + 1))
    assert {path: (shard - 1) // 4 + 1 for path, shard in file_shards.plan(files, durations, processes).items()} == assignment


def test_every_file_listed_to_run_alone_is_a_unit_test_file_of_the_repository() -> None:
    lines = (TESTS_ROOT / "alone_files.txt").read_text(encoding="utf-8").splitlines()
    listed = [line for line in lines if line and not line.startswith("#")]
    files = file_shards.discover(BACKEND_ROOT, [TESTS_ROOT], PATTERNS, ignored=[TESTS_ROOT / "blocking_io"])

    assert file_shards.alone_files(BACKEND_ROOT) == frozenset(listed)
    assert listed == sorted(set(listed)) and set(listed) <= set(files)
    # Each listed file follows the comment that says why it is there.
    assert all(lines[lines.index(path) - 1].startswith("# ") for path in listed)
    # The list is for files that fail beside busy neighbours. It must stay a small part of the suite.
    assert 1 <= len(listed) <= 10


def _project(tmp_path: Path, *, alone: tuple[str, ...] = ()) -> Path:
    project = tmp_path / "project"
    tests = project / "tests"
    tests.mkdir(parents=True)
    (project / "pyproject.toml").write_text("[tool.pytest.ini_options]\n", encoding="utf-8")
    if alone:
        (tests / "alone_files.txt").write_text("# Why these run alone.\n\n" + "".join(f"{path}\n" for path in alone), encoding="utf-8")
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


def test_a_file_ignored_by_name_is_left_out_of_the_plan_and_of_every_shard(tmp_path: Path) -> None:
    project = _project(tmp_path)
    ran: list[str] = []
    for index in (1, 2, 3):
        report = tmp_path / f"shard-{index}.xml"
        result = _run(project, "--ignore=tests/strict", "--ignore=tests/test_m5.py", "--file-shard", f"{index}/3", f"--junitxml={report}", "tests/")
        assert result.returncode == 0, result.stdout + result.stderr
        assert f"file shard {index}/3: " in result.stdout and " of 5 test files" in result.stdout
        ran += _cases(report)

    assert ran == sorted(f"tests.test_m{index}::{name}" for index in range(5) for name in ("test_first", "test_second"))


def test_a_listed_file_runs_once_in_the_process_that_follows_the_ones_running_together(tmp_path: Path) -> None:
    project = _project(tmp_path, alone=("tests/test_m3.py",))
    together: list[str] = []
    after: list[str] = []
    for index in (1, 2, 3):
        report = tmp_path / f"together-{index}.xml"
        result = _run(project, "--ignore=tests/strict", "--file-shard", f"{index}/3", "--alone-files", "skip", f"--junitxml={report}", "tests/")
        assert result.returncode == 0, result.stdout + result.stderr
        assert f"file shard {index}/3, without the files that run alone: " in result.stdout
        together += _cases(report)
        report = tmp_path / f"after-{index}.xml"
        result = _run(project, "--ignore=tests/strict", "--file-shard", f"{index}/3", "--alone-files", "only", f"--junitxml={report}", "tests/")
        # The fourth file is in shard 2 of 3. The other shards have no file that runs alone.
        assert result.returncode == (0 if index == 2 else 5), result.stdout + result.stderr
        assert f"file shard {index}/3, only the files that run alone: {int(index == 2)} of 6 test files" in result.stdout
        after += _cases(report)

    assert together == sorted(f"tests.test_m{index}::{name}" for index in (0, 1, 2, 4, 5) for name in ("test_first", "test_second"))
    assert after == ["tests.test_m3::test_first", "tests.test_m3::test_second"]


def test_a_job_shard_finds_its_listed_file_whichever_of_its_processes_the_plan_gave_it_to(tmp_path: Path) -> None:
    project = _project(tmp_path, alone=("tests/test_m3.py",))
    owners = []
    for index in (1, 2, 3, 4, 5, 6):
        result = _run(project, "--ignore=tests/strict", "--file-shard", f"{index}/6", "--alone-files", "only", "tests/")
        owners.append(result.returncode)
    # One of six fine shards owns the file. The coarse shard it nests in owns it too.
    assert sorted(owners) == [0, 5, 5, 5, 5, 5]
    coarse = [_run(project, "--ignore=tests/strict", "--file-shard", f"{index}/3", "--alone-files", "only", "tests/").returncode for index in (1, 2, 3)]
    assert coarse.index(0) == owners.index(0) // 2 and sorted(coarse) == [0, 5, 5]


@pytest.mark.parametrize(
    ("alone", "arguments", "message"),
    [
        (("tests/test_m3.py",), ("--alone-files", "only"), "--alone-files needs --file-shard"),
        (("tests/test_gone.py",), ("--file-shard", "1/3", "--alone-files", "skip"), "tests/test_gone.py"),
        (("tests/conftest.py",), ("--file-shard", "1/3", "--alone-files", "skip"), "tests/conftest.py"),
        # Another spelling of a real file would never equal the path the plan knows it by.
        (("./tests/test_m3.py",), ("--file-shard", "1/3", "--alone-files", "skip"), "./tests/test_m3.py"),
        (("tests//test_m3.py",), ("--file-shard", "1/3", "--alone-files", "skip"), "tests//test_m3.py"),
        (("tests/strict/../test_m3.py",), ("--file-shard", "1/3", "--alone-files", "skip"), "tests/strict/../test_m3.py"),
    ],
)
def test_a_phase_without_a_shard_or_a_listed_file_that_is_no_test_file_stops_the_run(tmp_path: Path, alone: tuple[str, ...], arguments: tuple[str, ...], message: str) -> None:
    result = _run(_project(tmp_path, alone=alone), *arguments, "tests/")

    assert result.returncode == 4, result.stdout + result.stderr
    assert message in result.stderr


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
