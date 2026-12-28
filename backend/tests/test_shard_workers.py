"""One shard runs as several pytest processes that each hold a fixed run of its files."""

from __future__ import annotations

import json
import os
import shlex
import signal
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from support import one_test, shard_workers

TESTS_ROOT = Path(__file__).resolve().parent

CASE = """import os
from pathlib import Path


def test_first():
    Path(os.environ["SEEN"], Path(__file__).stem).write_text(os.environ["HARTMESH_TEST_WORKER"], encoding="utf-8")


def test_second():
    assert {outcome}
"""


def _project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, files: int = 8, failing: int | None = None, alone: tuple[str, ...] = ()) -> Path:
    project = tmp_path / "project"
    tests = project / "tests"
    tests.mkdir(parents=True)
    (tmp_path / "seen").mkdir()
    (project / "pyproject.toml").write_text("[tool.pytest.ini_options]\n", encoding="utf-8")
    (tests / "alone_files.txt").write_text("".join(f"{path}\n" for path in alone), encoding="utf-8")
    (tests / "conftest.py").write_text("from support.file_shards import pytest_addoption, pytest_configure, pytest_ignore_collect, pytest_report_header  # noqa: F401\n", encoding="utf-8")
    for index in range(files):
        (tests / f"test_m{index}.py").write_text(CASE.format(outcome=index != failing), encoding="utf-8")
    (project / ".test_durations").write_text(json.dumps({f"tests/test_m{index}.py::test_first": 1.0 for index in range(files)}), encoding="utf-8")
    monkeypatch.chdir(project)
    monkeypatch.setenv("PYTHONPATH", str(TESTS_ROOT))
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
    monkeypatch.setenv("SEEN", str(tmp_path / "seen"))
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    # CI sets it, and a run prints it in its reproduce commands.
    monkeypatch.delenv("HARTMESH_SQLITE_TWINS", raising=False)
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    # These runs must not add to the summary of the CI job they are part of.
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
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
    # Each process starts with the command that repeats it.
    command = next(line for line in lines if line.startswith("worker 2 of 2: file shard 2/4, HARTMESH_TEST_WORKER=2 "))
    assert f"-m pytest --file-shard 2/4 --alone-files skip --test-record={output / 'unit-shard-1-2.json'} --junitxml={output / 'unit-shard-1-2.xml'} -p no:cacheprovider tests/ -v" in command
    # Each worker's output is printed whole, after both are done.
    first, second = printed.index("===== worker 1 of 2"), printed.index("===== worker 2 of 2")
    assert first < printed.index("tests/test_m1.py::test_second PASSED", first) < second < printed.index("tests/test_m2.py::test_first PASSED", first)
    assert "tests/test_m2.py::test_first PASSED" not in printed[first:second]
    assert "exit code 0 after" in printed[:first]


def test_the_logs_are_printed_in_worker_order_whichever_worker_finished_first(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = _project(tmp_path, monkeypatch, files=2)
    (project / "tests" / "test_m0.py").write_text(WAITING, encoding="utf-8")
    lines: list[str] = []

    def write(line: str) -> None:
        lines.append(line)
        # The first worker's test ends only once the second worker is reported as done.
        if line.startswith("worker 2 of 2: exit code 0"):
            (tmp_path / "seen" / "release").touch()

    assert shard_workers.run("1/1", 2, tmp_path / "results", "unit", ["-p", "no:cacheprovider", "tests/", "-v"], heartbeat=0.05, write=write) == 0, "\n".join(lines)

    titles = [line.removeprefix("===== ").partition(":")[0] for line in lines if line.startswith("===== ")]
    assert titles == ["worker 1 of 2", "worker 2 of 2", "files that run alone"]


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
    # The three passed workers fold away, and so does the process that found no file to run alone.
    # The retry of the failed test failed as well and stays open.
    assert "::group::worker 2 of 4: file shard 2/4, exit code 0" in printed and printed.count("::endgroup::") == 4


def test_a_listed_file_runs_after_the_workers_in_a_process_of_its_own(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _project(tmp_path, monkeypatch, alone=("tests/test_m5.py",))
    output = tmp_path / "results"
    lines: list[str] = []

    result = shard_workers.run("2/2", 2, output, "unit-shard-2", ["-p", "no:cacheprovider", "tests/", "-v"], heartbeat=0.05, write=lines.append)

    printed = "\n".join(lines)
    assert result == 0, printed
    # Shard 2 of 2 is the last four files. The plan gave the listed one to the first worker, which leaves it.
    assert _cases(output / "unit-shard-2-1.xml") == ["tests.test_m4::test_first", "tests.test_m4::test_second"]
    assert _cases(output / "unit-shard-2-2.xml") == [f"tests.test_m{index}::{name}" for index in (6, 7) for name in ("test_first", "test_second")]
    assert _cases(output / "unit-shard-2-alone.xml") == ["tests.test_m5::test_first", "tests.test_m5::test_second"]
    # It has a worker number, and so databases, that no worker of the shard used.
    assert {path.name: path.read_text(encoding="utf-8") for path in (tmp_path / "seen").iterdir()} == {"test_m4": "1", "test_m5": "3", "test_m6": "2", "test_m7": "2"}
    starts = [index for index, line in enumerate(lines) if line.startswith("files that run alone: file shard 2/2, HARTMESH_TEST_WORKER=3 ")]
    exits = [index for index, line in enumerate(lines) if line.startswith("worker ") and ": exit code " in line]
    assert len(starts) == 1 and len(exits) == 2 and max(exits) < starts[0]
    assert "--file-shard 2/2 --alone-files only" in lines[starts[0]]
    assert "===== files that run alone: file shard 2/2, exit code 0" in printed

    # The other shard of the two has no listed file, and passes on what its workers ran.
    lines.clear()
    assert shard_workers.run("1/2", 2, tmp_path / "other", "unit-shard-1", ["-p", "no:cacheprovider", "tests/"], heartbeat=0.05, write=lines.append) == 0, "\n".join(lines)
    assert "files that run alone: exit code 5 after" in "\n".join(lines)
    assert sorted(path.name for path in (tmp_path / "seen").iterdir()) == [f"test_m{index}" for index in range(8)]


def test_a_failure_in_the_file_that_runs_alone_fails_the_shard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _project(tmp_path, monkeypatch, failing=5, alone=("tests/test_m5.py",))
    lines: list[str] = []

    assert shard_workers.run("1/1", 2, tmp_path / "results", "unit", ["-p", "no:cacheprovider", "tests/"], heartbeat=0.05, write=lines.append) == 1, "\n".join(lines)

    assert "===== failed: files that run alone" in lines
    assert "===== files that run alone: file shard 1/1, exit code 1" in lines


def test_a_worker_without_a_file_does_not_fail_the_shard_but_a_shard_that_runs_nothing_does(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _project(tmp_path, monkeypatch, files=1)
    lines: list[str] = []

    assert shard_workers.run("1/1", 2, tmp_path / "results", "unit", ["-p", "no:cacheprovider", "tests/"], heartbeat=0.05, write=lines.append) == 0, "\n".join(lines)
    assert "exit code 5" in "\n".join(lines)

    lines.clear()
    assert shard_workers.run("1/1", 2, tmp_path / "nothing", "unit", ["-p", "no:cacheprovider", "-k", "no_such_case", "tests/"], heartbeat=0.05, write=lines.append) == 5
    assert "===== failed: no process selected a test" in lines


WAITING = """import os
import time
from pathlib import Path


def test_waits():
    Path(os.environ["SEEN"], "pid").write_text(str(os.getpid()), encoding="utf-8")
    while not Path(os.environ["SEEN"], "release").exists():
        time.sleep(0.05)
"""


def test_a_long_running_worker_reports_the_test_it_is_on(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = _project(tmp_path, monkeypatch, files=1)
    (project / "tests" / "test_m0.py").write_text(WAITING, encoding="utf-8")
    lines: list[str] = []

    def write(line: str) -> None:
        lines.append(line)
        # The test ends only once the launcher has reported it as running.
        if line.startswith("worker 1 of 1: running after") and line.endswith("tests/test_m0.py::test_waits"):
            (tmp_path / "seen" / "release").touch()

    assert shard_workers.run("1/1", 1, tmp_path / "results", "unit", ["-p", "no:cacheprovider", "tests/", "-v"], heartbeat=0.2, write=write) == 0, "\n".join(lines)

    assert (tmp_path / "seen" / "release").exists()


def test_the_reported_line_names_the_test_when_a_stack_dump_follows_it(tmp_path: Path) -> None:
    log = tmp_path / "worker.log"
    dump = ["Thread 0x00007f (most recent call first):", '  File "/usr/lib/python3.12/threading.py", line 355 in wait', '  File "<frozen runpy>", line 198 in _run_module_as_main']
    log.write_text("\n".join(["tests/test_a.py::test_done PASSED [ 50%]", "tests/test_b.py::test_stuck Timeout (0:02:00)!", *dump, ""]), encoding="utf-8")

    assert shard_workers.last_line(log) == "tests/test_b.py::test_stuck Timeout (0:02:00)!"
    log.write_text("collecting ...\n\n", encoding="utf-8")
    assert shard_workers.last_line(log) == "collecting ..."
    assert shard_workers.last_line(tmp_path / "absent.log") == ""


def test_a_test_that_hangs_ends_its_worker_with_a_stack_and_fails_the_shard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = _project(tmp_path, monkeypatch, files=2)
    (project / "tests" / "test_m0.py").write_text(WAITING, encoding="utf-8")
    lines: list[str] = []

    # The options of the Makefile's TEST_STALL, with a shorter wait.
    limit = ["-o", "faulthandler_timeout=2", "-o", "faulthandler_exit_on_timeout=true"]
    result = shard_workers.run("1/1", 2, tmp_path / "results", "unit", ["-p", "no:cacheprovider", "tests/", "-v", *limit], heartbeat=0.2, write=lines.append)

    assert result == 1
    log = "\n".join(lines)
    assert "tests/test_m0.py::test_waits Timeout" in log and " in test_waits" in log
    # A hang is not retried: it would only take the same time again.
    assert any(line.startswith("===== not retried: worker 1 of 2 ended with exit code 1") for line in lines)


def test_a_stopped_launcher_ends_its_workers_and_prints_what_they_wrote(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = _project(tmp_path, monkeypatch, files=2)
    for index in (0, 1):
        (project / "tests" / f"test_m{index}.py").write_text(WAITING.replace('"pid"', f'"pid{index}"'), encoding="utf-8")
    launcher = subprocess.Popen(
        [sys.executable, str(TESTS_ROOT / "support" / "shard_workers.py"), "--shard", "1/1", "--workers", "2", "--output", str(tmp_path / "results"), "--name", "unit", "--", "-p", "no:cacheprovider", "tests/", "-v"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
    )
    try:
        deadline = time.monotonic() + 60
        while not all((tmp_path / "seen" / f"pid{index}").exists() for index in (0, 1)):
            assert launcher.poll() is None and time.monotonic() < deadline, "the workers never started their tests"
            time.sleep(0.05)
        pids = [int((tmp_path / "seen" / f"pid{index}").read_text(encoding="utf-8")) for index in (0, 1)]
        # Asked twice, as a caller that follows an interrupt with a termination does.
        launcher.send_signal(signal.SIGINT)
        launcher.send_signal(signal.SIGTERM)
        printed, _ = launcher.communicate(timeout=60)
    finally:
        (tmp_path / "seen" / "release").touch()
        if launcher.poll() is None:
            launcher.kill()

    assert launcher.returncode == 1, printed
    assert "===== stopped before every process had finished" in printed
    # Both workers were ended, and each one's log was still printed.
    assert "tests/test_m0.py::test_waits" in printed and "tests/test_m1.py::test_waits" in printed
    for pid in pids:
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)
    # The process for the files that run alone was never started.
    assert not any(line.startswith("files that run alone:") for line in printed.splitlines())


def test_the_printed_command_carries_the_options_the_environment_adds(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _project(tmp_path, monkeypatch)
    # The reduced Telegram run passes its deselected files this way.
    monkeypatch.setenv("PYTEST_ADDOPTS", "--deselect=tests/test_m6.py:: --deselect=tests/test_m7.py::")
    lines: list[str] = []

    assert shard_workers.run("1/1", 2, tmp_path / "results", "unit", ["-p", "no:cacheprovider", "tests/"], heartbeat=0.05, write=lines.append) == 0, "\n".join(lines)

    # Only the value is quoted, so a shell reads the line as two settings and a command.
    start = "worker 2 of 2: file shard 2/2, "
    printed = next(line.removeprefix(start) for line in lines if line.startswith(start))
    assert printed.startswith("PYTEST_ADDOPTS='--deselect=tests/test_m6.py:: --deselect=tests/test_m7.py::' HARTMESH_TEST_WORKER=2 ")
    assert shlex.split(printed)[:3] == ["PYTEST_ADDOPTS=--deselect=tests/test_m6.py:: --deselect=tests/test_m7.py::", "HARTMESH_TEST_WORKER=2", sys.executable]
    assert sorted(path.name for path in (tmp_path / "seen").iterdir()) == [f"test_m{index}" for index in range(6)]


def test_the_most_workers_leave_numbers_for_the_processes_that_follow_them() -> None:
    from support import worker_services

    # Worker numbers stop where Redis databases do. The last ones are not a worker's.
    last = shard_workers.MOST_WORKERS + 1 + shard_workers.MOST_RETRIES
    assert last == worker_services.REDIS_DATABASES
    assert worker_services.worker_number(str(last)) == last


@pytest.mark.parametrize(
    "arguments",
    [["--shard", "5/4", "--workers", "4"], ["--shard", "0/4", "--workers", "4"], ["--shard", "a/4", "--workers", "4"], ["--shard", "1/4", "--workers", "0"], ["--shard", "1/4", "--workers", "16"]],
)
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


# Fails the first time it runs and passes from then on, as a test that lost a race does.
FAILS_ONCE = """    marker = Path(os.environ["SEEN"], {marker!r})
    runs = marker.read_text(encoding="utf-8") if marker.exists() else ""
    marker.write_text(runs + os.environ["HARTMESH_TEST_WORKER"], encoding="utf-8")
    assert runs
"""
IMPORTS = "import os\nfrom pathlib import Path\n\nimport pytest\n\n\n"


def _run_shard(tmp_path: Path, workers: int = 2, *arguments: str) -> tuple[int, list[str]]:
    lines: list[str] = []
    result = shard_workers.run("1/1", workers, tmp_path / "results", "unit", ["-p", "no:cacheprovider", "tests/", "-v", *arguments], heartbeat=0.05, write=lines.append)
    return result, lines


def _runs(tmp_path: Path, marker: str) -> str:
    return (tmp_path / "seen" / marker).read_text(encoding="utf-8")


def test_a_test_that_fails_once_runs_again_alone_and_the_shard_passes_and_lists_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = _project(tmp_path, monkeypatch, files=4, alone=("tests/test_m3.py",))
    (project / "tests" / "test_m1.py").write_text(IMPORTS + "def test_before():\n    Path(os.environ['SEEN'], 'before').open('a').write('x')\n\n\ndef test_race():\n" + FAILS_ONCE.format(marker="race"), encoding="utf-8")
    (project / "tests" / "test_m3.py").write_text(IMPORTS + "@pytest.mark.parametrize('share', ['50%'])\ndef test_timed(share):\n" + FAILS_ONCE.format(marker="timed"), encoding="utf-8")
    # A retry does not import the other files: this one fails where a retry would meet it.
    (project / "tests" / "test_m2.py").write_text("import os\n\nassert int(os.environ['HARTMESH_TEST_WORKER']) <= 3\n\n\ndef test_other():\n    pass\n", encoding="utf-8")
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary.md"))
    (tmp_path / "summary.md").write_text("earlier\n", encoding="utf-8")

    result, lines = _run_shard(tmp_path)

    printed = "\n".join(lines)
    assert result == 0, printed
    # Each ran twice. The second run had a worker number, and so databases, that no process had used.
    assert _runs(tmp_path, "race") == "14" and _runs(tmp_path, "timed") == "35"
    # Nothing else of the file ran again.
    assert _runs(tmp_path, "before") == "x"
    assert _cases(tmp_path / "results" / "unit-retry-1.xml") == ["tests.test_m1::test_race"]
    assert _cases(tmp_path / "results" / "unit-retry-2.xml") == ["tests.test_m3::test_timed[50%]"]
    # A retry starts when every other process is done, the retry before it included.
    order = [line.partition(": ")[0] + (" ends" if ": exit code " in line else " starts") for line in lines if ": exit code " in line or ("HARTMESH_TEST_WORKER=" in line and " -m pytest " in line)]
    assert order[-6:] == ["files that run alone starts", "files that run alone ends", "retry 1 of 2 starts", "retry 1 of 2 ends", "retry 2 of 2 starts", "retry 2 of 2 ends"]
    # The first failure stays readable.
    assert "===== worker 1 of 2: file shard 1/2, exit code 1" in lines and "assert runs" in printed
    assert "===== passed on retry: tests/test_m1.py::test_race" in lines
    assert not any(line.startswith("===== failed") for line in lines)
    # The Actions log reads %25 as a per cent sign.
    assert [line for line in lines if line.startswith("::warning")] == [f"::warning title=Unit test passed on retry::{test}" for test in ("tests/test_m1.py::test_race", "tests/test_m3.py::test_timed[50%25]")]
    summary = (tmp_path / "summary.md").read_text(encoding="utf-8")
    assert summary.startswith("earlier\n")
    assert "| `tests/test_m1.py::test_race` | worker 1 of 2 | passed |" in summary
    assert "| `tests/test_m3.py::test_timed[50%]` | files that run alone | passed |" in summary


def test_a_test_name_stays_one_short_literal_line() -> None:
    assert shard_workers.shown("tests/test_a.py::test_b[x|y`z\n::error::\x1b\u00e9]") == "tests/test_a.py::test_b[x?y?z?::error::??]"
    assert shard_workers.shown("x" * 201) == "x" * 200 + "..."


def test_a_test_that_fails_again_fails_the_shard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = _project(tmp_path, monkeypatch, files=4, failing=0)
    (project / "tests" / "test_m1.py").write_text(IMPORTS + "def test_race():\n" + FAILS_ONCE.format(marker="race"), encoding="utf-8")
    (project / "tests" / "test_m2.py").write_text(IMPORTS + "def test_late():\n" + FAILS_ONCE.format(marker="late"), encoding="utf-8")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary.md"))

    result, lines = _run_shard(tmp_path)

    # One test of the same process passing on retry does not excuse the other.
    assert result == 1, "\n".join(lines)
    assert _runs(tmp_path, "race") == "15"
    # The other worker's only failure passed, so it is not named.
    assert _runs(tmp_path, "late") == "26"
    assert lines[-1] == "===== failed: worker 1 of 2"
    assert "===== failed on retry: tests/test_m0.py::test_second" in lines and "===== passed on retry: tests/test_m1.py::test_race" in lines
    assert "| `tests/test_m0.py::test_second` | worker 1 of 2 | failed |" in (tmp_path / "summary.md").read_text(encoding="utf-8")


def test_a_retry_finds_the_exact_test_by_its_id(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = _project(tmp_path, monkeypatch, files=2)
    (project / "tests" / "deep").mkdir()
    cases = [
        ("parameter", '@pytest.mark.parametrize("value", ["a::b/c.py[x]", "plain", "\\u00e9 \\n|`", "long" * 60000])\ndef test_value(value):\n    if value.startswith("plain"):\n        return\n'),
        ("method", "class TestGroup:\n    def test_value(self):\n"),
    ]
    body = IMPORTS + cases[0][1] + FAILS_ONCE.replace("{marker!r}", "str(len(value))") + "\n\n" + cases[1][1] + "".join("    " + line + "\n" for line in FAILS_ONCE.format(marker="method").splitlines())
    (project / "tests" / "deep" / "test_ids.py").write_text(body, encoding="utf-8")

    result, lines = _run_shard(tmp_path)

    assert result == 0, "\n".join(line[:400] for line in lines)
    retried = [one_test.read_record(tmp_path / "results" / f"unit-retry-{number}.json") for number in (1, 2, 3, 4)]
    assert all(record is not None and record.complete and len(record.passed) == 1 for record in retried)
    assert len({record.passed for record in retried}) == 4
    assert all(len(line) < 400 for line in lines if line.startswith("===== passed on retry: "))


@pytest.mark.parametrize("count", [shard_workers.MOST_RETRIES, shard_workers.MOST_RETRIES + 1])
def test_only_a_few_failures_are_retried(count: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = _project(tmp_path, monkeypatch, files=2)
    (project / "tests" / "test_m1.py").write_text(IMPORTS + f'@pytest.mark.parametrize("value", range({count}))\ndef test_race(value):\n' + FAILS_ONCE.replace("{marker!r}", 'f"race{value}"'), encoding="utf-8")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary.md"))

    result, lines = _run_shard(tmp_path)

    few = count <= shard_workers.MOST_RETRIES
    assert result == (0 if few else 1), "\n".join(lines)
    assert len(_runs(tmp_path, "race0")) == (2 if few else 1)
    if not few:
        assert f"===== not retried: {count} tests failed and at most {shard_workers.MOST_RETRIES} are retried" in lines
        assert f"{count} tests failed" in (tmp_path / "summary.md").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("body", "arguments"),
    [
        # A file that cannot be imported has no test to repeat.
        ("raise RuntimeError\n", ()),
        # A process that ended early says nothing about the tests after the end.
        ("def test_race():\n" + FAILS_ONCE.format(marker="race") + "\n\ndef test_after():\n    assert False\n", ("-x",)),
        ("def test_race():\n" + FAILS_ONCE.format(marker="race") + "\n\ndef test_after():\n    os._exit(1)\n", ()),
        ("def test_race():\n" + FAILS_ONCE.format(marker="race") + "\n\ndef test_after():\n    pytest.exit('early', returncode=1)\n", ()),
        ("import atexit\n\natexit.register(os._exit, 3)\n\n\ndef test_race():\n" + FAILS_ONCE.format(marker="race"), ()),
        # The error of a shared fixture is reported for the last test, which is not at fault.
        ("@pytest.fixture(scope='module')\ndef shared():\n    yield\n" + FAILS_ONCE.format(marker="race") + "\n\ndef test_last(shared):\n    pass\n", ()),
    ],
    ids=["collection", "first-failure", "died", "exit", "died-after", "teardown"],
)
def test_a_process_whose_failures_are_not_all_tests_to_repeat_is_not_retried(body: str, arguments: tuple[str, ...], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = _project(tmp_path, monkeypatch, files=2)
    (project / "tests" / "test_m1.py").write_text(IMPORTS + body, encoding="utf-8")

    result, lines = _run_shard(tmp_path, 2, *arguments)

    assert result == 1, "\n".join(lines)
    assert any(line.startswith("===== not retried: worker 2 of 2 ") for line in lines)
    assert not list((tmp_path / "results").glob("unit-retry-*"))


def test_a_file_that_cannot_be_collected_is_not_excused_by_a_test_that_passes_on_retry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = _project(tmp_path, monkeypatch, files=2)
    (project / "tests" / "test_m0.py").write_text("raise RuntimeError\n", encoding="utf-8")
    (project / "tests" / "test_m1.py").write_text(IMPORTS + "def test_race():\n" + FAILS_ONCE.format(marker="race"), encoding="utf-8")

    # With this option pytest runs the other files and ends as after any failed test.
    result, lines = _run_shard(tmp_path, 1, "--continue-on-collection-errors")

    assert result == 1, "\n".join(lines)
    assert any(line.startswith("===== not retried: worker 1 of 1 ended with exit code 1,") for line in lines)


@pytest.mark.parametrize("second", ["pytest.skip('no service')", "os._exit(0)", "pytest.xfail('known')", "return __import__('atexit').register(os._exit, 3) and None"])
def test_a_retry_counts_only_when_the_test_ran_and_passed(second: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = _project(tmp_path, monkeypatch, files=2)
    (project / "tests" / "test_m1.py").write_text(IMPORTS + f"def test_race():\n    if Path(os.environ['SEEN'], 'race').exists():\n        {second}\n" + FAILS_ONCE.format(marker="race"), encoding="utf-8")

    result, lines = _run_shard(tmp_path)

    assert result == 1, "\n".join(lines)
    assert "===== failed on retry: tests/test_m1.py::test_race" in lines


@pytest.mark.parametrize("phase", ["setup", "subtest"])
def test_a_failure_in_a_setup_or_a_subtest_is_retried_and_must_pass(phase: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = _project(tmp_path, monkeypatch, files=2)
    race = FAILS_ONCE.format(marker="race")
    body = {
        "setup": "@pytest.fixture\ndef resource():\n" + race + "\n\ndef test_race(resource):\n    pass\n",
        "subtest": "def test_race(subtests):\n    with subtests.test('one'):\n" + "".join("    " + line + "\n" for line in race.splitlines()),
    }[phase]
    (project / "tests" / "test_m1.py").write_text(IMPORTS + body, encoding="utf-8")

    result, lines = _run_shard(tmp_path)

    assert result == 0, "\n".join(lines)
    assert _runs(tmp_path, "race") == "24"


def test_a_launcher_stopped_during_a_retry_fails_the_shard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = _project(tmp_path, monkeypatch, files=2)
    (project / "tests" / "test_m1.py").write_text(IMPORTS + "def test_race():\n" + FAILS_ONCE.format(marker="race"), encoding="utf-8")
    lines: list[str] = []

    def write(line: str) -> None:
        lines.append(line)
        if line.startswith("retry 1 of 1: "):
            raise shard_workers.Stopped

    assert shard_workers.run("1/1", 2, tmp_path / "results", "unit", ["-p", "no:cacheprovider", "tests/"], heartbeat=0.05, write=write) == 1

    assert "===== stopped before every process had finished" in lines
    assert not any(line.startswith("===== passed on retry") for line in lines)


def test_an_old_record_is_not_taken_for_this_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = _project(tmp_path, monkeypatch, files=2)
    (project / "tests" / "test_m1.py").write_text(IMPORTS + "def test_race():\n    os._exit(1)\n", encoding="utf-8")
    (tmp_path / "results").mkdir()
    (tmp_path / "results" / "unit-2.json").write_text(json.dumps({"failed": ["tests/test_m0.py::test_first"], "passed": [], "complete": True}), encoding="utf-8")

    result, lines = _run_shard(tmp_path)

    assert result == 1, "\n".join(lines)
    assert any(line.startswith("===== not retried: worker 2 of 2 ") for line in lines)
