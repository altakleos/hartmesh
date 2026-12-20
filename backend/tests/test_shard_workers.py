"""One shard runs as several pytest processes that each hold a fixed run of its files."""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from support import shard_workers

TESTS_ROOT = Path(__file__).resolve().parent

CASE = """import os
from pathlib import Path


def test_first():
    Path(os.environ["SEEN"], Path(__file__).stem).write_text(os.environ["HARTMESH_TEST_WORKER"], encoding="utf-8")


def test_second():
    assert {outcome}
"""


def _project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, files: int = 8, failing: int | None = None) -> Path:
    project = tmp_path / "project"
    tests = project / "tests"
    tests.mkdir(parents=True)
    (tmp_path / "seen").mkdir()
    (project / "pyproject.toml").write_text("[tool.pytest.ini_options]\n", encoding="utf-8")
    (tests / "conftest.py").write_text("from support.file_shards import pytest_addoption, pytest_configure, pytest_ignore_collect, pytest_report_header  # noqa: F401\n", encoding="utf-8")
    for index in range(files):
        (tests / f"test_m{index}.py").write_text(CASE.format(outcome=index != failing), encoding="utf-8")
    (project / ".test_durations").write_text(json.dumps({f"tests/test_m{index}.py::test_first": 1.0 for index in range(files)}), encoding="utf-8")
    monkeypatch.chdir(project)
    monkeypatch.setenv("PYTHONPATH", str(TESTS_ROOT))
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
    monkeypatch.setenv("SEEN", str(tmp_path / "seen"))
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    return project


def _cases(report: Path) -> list[str]:
    return sorted(f"{case.get('classname')}::{case.get('name')}" for case in ET.parse(report).iter("testcase"))


def test_a_worker_takes_its_consecutive_part_of_the_shard() -> None:
    assert [shard_workers.worker_shard("3/16", 4, worker) for worker in (1, 2, 3, 4)] == ["9/64", "10/64", "11/64", "12/64"]
    assert [shard_workers.worker_shard("1/1", 2, worker) for worker in (1, 2)] == ["1/2", "2/2"]
    assert shard_workers.worker_shard("16/16", 4, 4) == "64/64"


@pytest.mark.parametrize(
    ("codes", "expected"),
    [([0, 0, 0, 0], 0), ([0, 5, 0, 5], 0), ([5, 5], 5), ([0, 1, 0, 0], 1), ([5, 2], 1), ([0, -15], 1), ([0, 3], 1)],
)
def test_the_shard_passes_only_when_no_worker_failed_and_one_ran_a_test(codes: list[int], expected: int) -> None:
    assert shard_workers.verdict(codes) == expected


def test_the_workers_together_run_every_case_once_each_as_its_own_numbered_process(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _project(tmp_path, monkeypatch)
    output = tmp_path / "results"
    lines: list[str] = []

    result = shard_workers.run("1/2", 2, output, "unit-shard-1", ["-p", "no:cacheprovider", "tests/", "-v"], heartbeat=0.05, write=lines.append)

    printed = "\n".join(lines)
    assert result == 0, printed
    # Shard 1 of 2 is the first four files. Its two workers hold two consecutive files each.
    assert _cases(output / "unit-shard-1-1.xml") == [f"tests.test_m{index}::{name}" for index in (0, 1) for name in ("test_first", "test_second")]
    assert _cases(output / "unit-shard-1-2.xml") == [f"tests.test_m{index}::{name}" for index in (2, 3) for name in ("test_first", "test_second")]
    assert {path.name: path.read_text(encoding="utf-8") for path in (tmp_path / "seen").iterdir()} == {"test_m0": "1", "test_m1": "1", "test_m2": "2", "test_m3": "2"}
    assert "worker 1 of 2: file shard 1/4" in printed and "worker 2 of 2: file shard 2/4" in printed
    # Each worker's output is printed whole, after both are done.
    first, second = printed.index("===== worker 1 of 2"), printed.index("===== worker 2 of 2")
    assert first < printed.index("tests/test_m1.py::test_second PASSED", first) < second < printed.index("tests/test_m2.py::test_first PASSED", first)
    assert "tests/test_m2.py::test_first PASSED" not in printed[first:second]
    assert "exit code 0 after" in printed[:first]


def test_a_failing_worker_fails_the_shard_and_the_other_workers_still_finish(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _project(tmp_path, monkeypatch, failing=1)
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    lines: list[str] = []

    result = shard_workers.run("1/1", 4, tmp_path / "results", "unit", ["-p", "no:cacheprovider", "tests/"], heartbeat=0.05, write=lines.append)

    printed = "\n".join(lines)
    assert result == 1, printed
    assert "===== failed: worker 1 of 4" in printed
    assert sorted(path.name for path in (tmp_path / "seen").iterdir()) == [f"test_m{index}" for index in range(8)]
    # In the Actions log a passed worker folds away and the failed one stays open.
    assert "===== worker 1 of 4: file shard 1/4, exit code 1" in printed
    assert "::group::worker 2 of 4: file shard 2/4, exit code 0" in printed and printed.count("::endgroup::") == 3


def test_a_worker_without_a_file_does_not_fail_the_shard_but_a_shard_that_runs_nothing_does(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _project(tmp_path, monkeypatch, files=1)
    lines: list[str] = []

    assert shard_workers.run("1/1", 2, tmp_path / "results", "unit", ["-p", "no:cacheprovider", "tests/"], heartbeat=0.05, write=lines.append) == 0, "\n".join(lines)
    assert "exit code 5" in "\n".join(lines)

    lines.clear()
    assert shard_workers.run("1/1", 2, tmp_path / "nothing", "unit", ["-p", "no:cacheprovider", "-k", "no_such_case", "tests/"], heartbeat=0.05, write=lines.append) == 5
    assert "===== failed: no worker selected a test" in lines


def test_a_long_running_worker_reports_the_line_it_is_on(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = _project(tmp_path, monkeypatch, files=1)
    (project / "tests" / "test_m0.py").write_text("import time\n\n\ndef test_slow():\n    time.sleep(1.5)\n", encoding="utf-8")
    lines: list[str] = []

    assert shard_workers.run("1/1", 1, tmp_path / "results", "unit", ["-p", "no:cacheprovider", "tests/", "-v"], heartbeat=0.3, write=lines.append) == 0, "\n".join(lines)

    assert any(line.startswith("worker 1 of 1: running after") and line.endswith("tests/test_m0.py::test_slow") for line in lines), lines


@pytest.mark.parametrize("arguments", [["--shard", "5/4", "--workers", "4"], ["--shard", "0/4", "--workers", "4"], ["--shard", "a/4", "--workers", "4"], ["--shard", "1/4", "--workers", "0"]])
def test_a_shard_or_worker_count_that_cannot_be_read_stops_before_any_process_starts(arguments: list[str], tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as stopped:
        shard_workers.main([*arguments, "--output", str(tmp_path / "results"), "--name", "unit", "--", "tests/"])

    assert stopped.value.code == 2
    assert not (tmp_path / "results").exists()


def test_arguments_after_the_separator_reach_pytest_unchanged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    received: list[tuple] = []
    monkeypatch.setattr(shard_workers, "run", lambda *args: received.append(args) or 0)

    assert shard_workers.main(["--shard", "3/16", "--workers", "4", "--output", str(tmp_path), "--name", "unit-shard-3", "--", "-m", "not live", "--ignore=tests/blocking_io", "tests/", "-v"]) == 0

    assert received == [("3/16", 4, tmp_path, "unit-shard-3", ["-m", "not live", "--ignore=tests/blocking_io", "tests/", "-v"])]
