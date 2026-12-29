"""Run one shard of the test files as several pytest processes at once.

    python tests/support/shard_workers.py --shard 3/16 --workers 4 --output test-results --name unit-shard-3 -- tests/ -v

Each worker is an ordinary pytest process that is dealt a part of shard 3 of 16 by
the recorded times (tests/support/file_shards.py), so the same files and record give
it the same files in the same order. A worker is numbered in HARTMESH_TEST_WORKER, which gives it its own
databases (tests/support/worker_services.py), and writes NAME-WORKER.log and
NAME-WORKER.xml. When the workers are done, one more process runs the shard's files
that are listed to run alone, as NAME-alone. Every process's command is printed as
it starts, and the logs are printed one after another at the end, so a failure
report is never mixed with another process's lines.

A test that failed then runs once more, in a process of its own with nothing beside
it, as NAME-retry-N. The shard passes when every failed test passed that way. The
retries are listed in the summary of the CI job. More than MOST_RETRIES failures, a
process that did not run all its tests, or an error in a teardown fails the shard
without a retry.
"""

from __future__ import annotations

import argparse
import os
import re
import shlex
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

if not __package__:
    # Run as a script, only this file's own directory is on the path.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from support import one_test  # noqa: E402

# pytest's exit code when it ran the tests and some failed, and for a process that
# selected no test.
TESTS_FAILED = 1
NOTHING_SELECTED = 5
# A busy machine fails a test or two. More failures than this are a broken change,
# which should fail its job at once.
MOST_RETRIES = 5
# How long a process may take to end after it was asked to stop, before it is
# killed. A cancelled CI job does not get this far: the runner signals only the
# step's shell and then ends every process, and the uploaded logs are what is left.
STOP_GRACE = 5.0
# Workers are numbered from 1. The process that follows them takes the next number,
# and each retry one more, so a retry never meets rows another process left behind.
# tests/support/worker_services.py has sixteen numbers to give.
MOST_WORKERS = 16 - 1 - MOST_RETRIES


class Stopped(BaseException):
    """The launcher was told to stop."""


@dataclass(frozen=True)
class Worker:
    title: str
    shard: str
    number: int
    stem: str
    phase: str
    # The processes the shard runs as, and which one this is. The process for the
    # files that run alone is none of them: it takes every listed file of the shard.
    workers: int
    process: int | None = None

    @property
    def runs(self) -> str:
        part = "" if self.process is None else f", process {self.process} of {self.workers}"
        return f"file shard {self.shard}{part}"

    def command(self, output: Path, pytest_args: Sequence[str]) -> list[str]:
        dealt = [] if self.process is None else ["--file-worker", str(self.process)]
        return _command(output, self.stem, ["--file-shard", self.shard, "--file-workers", str(self.workers), *dealt, "--alone-files", self.phase], pytest_args)


@dataclass(frozen=True)
class Retry:
    title: str
    test: str
    # The process the test failed in.
    first: Worker
    number: int
    stem: str

    @property
    def runs(self) -> str:
        return shown(self.test)

    def command(self, output: Path, pytest_args: Sequence[str]) -> list[str]:
        return _command(output, self.stem, [f"--one-test={output / f'{self.stem}.test'}"], pytest_args)


Process = Worker | Retry


def _command(output: Path, stem: str, selection: Sequence[str], pytest_args: Sequence[str]) -> list[str]:
    return [sys.executable, "-m", "pytest", *selection, f"--test-record={output / f'{stem}.json'}", f"--junitxml={output / f'{stem}.xml'}", *pytest_args]


def shown(node: str) -> str:
    """The id as one short line that Markdown and the Actions log take literally."""
    plain = re.sub(r"[^ -~]|[`|]", "?", node)
    return plain if len(plain) <= 200 else f"{plain[:200]}..."


def last_line(log: Path) -> str:
    """The test the process last named, or its last line when it has named none.

    pytest dumps every thread's stack into the log of a test that hangs, and the
    tail of that dump says nothing about where the process is.
    """
    try:
        with log.open("rb") as stream:
            stream.seek(max(0, log.stat().st_size - 65536))
            lines = [line.strip() for line in stream.read().decode("utf-8", "replace").splitlines() if line.strip()]
    except OSError:
        return ""
    named = next((line for line in reversed(lines) if "::" in line and not line.startswith(("File ", "Thread ", "Current thread "))), None)
    return named or (lines[-1] if lines else "")


def verdict(codes: Sequence[int]) -> int:
    """A process whose files hold no selected test has nothing to fail, but the shard must run something."""
    if any(code not in (0, NOTHING_SELECTED) for code in codes):
        return 1
    return 0 if 0 in codes else NOTHING_SELECTED


def _print(line: str) -> None:
    print(line, flush=True)


def _stop(processes: Sequence[subprocess.Popen[bytes]]) -> None:
    """Ask each running process to stop as pytest stops on Ctrl-C, which still writes its report, then end it."""
    running = [process for process in processes if process.poll() is None]
    for process in running:
        process.send_signal(signal.SIGINT)
    deadline = time.monotonic() + STOP_GRACE
    for process in running:
        try:
            process.wait(max(0.0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def _run_together(batch: Sequence[Process], output: Path, pytest_args: Sequence[str], heartbeat: float, write: Callable[[str], None], codes: dict[Process, int]) -> None:
    """Start the batch and wait for all of it.

    Every started process has ended, and has its exit code in codes, when this returns or raises.
    """
    running: dict[Process, subprocess.Popen[bytes]] = {}
    started = time.monotonic()
    try:
        for worker in batch:
            command = worker.command(output, pytest_args)
            # A record left by an earlier run must not speak for a process that died.
            (output / f"{worker.stem}.json").unlink(missing_ok=True)
            with (output / f"{worker.stem}.log").open("wb") as stream:
                running[worker] = subprocess.Popen(command, stdout=stream, stderr=subprocess.STDOUT, env={**os.environ, "HARTMESH_TEST_WORKER": str(worker.number)})
            # Both change which tests a process runs, and the second which files it holds.
            added = {name: os.environ.get(name) for name in ("PYTEST_ADDOPTS", "HARTMESH_SQLITE_TWINS")}
            # Only the value is quoted: a shell takes a quoted NAME=value word for a program's name.
            settings = " ".join([*(f"{name}={shlex.quote(value)}" for name, value in added.items() if value), f"HARTMESH_TEST_WORKER={worker.number}"])
            write(f"{worker.title}: {worker.runs}, {settings} {shlex.join(command)}")
        while any(worker not in codes for worker in batch):
            deadline = time.monotonic() + heartbeat
            while time.monotonic() < deadline and any(worker not in codes for worker in batch):
                for worker, process in running.items():
                    if worker not in codes and process.poll() is not None:
                        codes[worker] = process.returncode
                        write(f"{worker.title}: exit code {process.returncode} after {time.monotonic() - started:.0f} s")
                time.sleep(min(0.2, heartbeat))
            for worker in running:
                if worker not in codes:
                    write(f"{worker.title}: running after {time.monotonic() - started:.0f} s: {last_line(output / f'{worker.stem}.log')}")
    finally:
        _stop(list(running.values()))
        for worker, process in running.items():
            codes.setdefault(worker, process.returncode)


def _failed_tests(output: Path, codes: dict[Process, int]) -> tuple[list[tuple[Process, str]], str | None]:
    """The tests to retry, each with the process it failed in, or why none is."""
    tests: list[tuple[Process, str]] = []
    for process, code in sorted(codes.items(), key=lambda item: item[0].number):
        if code in (0, NOTHING_SELECTED):
            continue
        record = one_test.read_record(output / f"{process.stem}.json")
        if code != TESTS_FAILED or record is None or not record.complete or not record.failed:
            return [], f"{process.title} ended with exit code {code}, and did not run all its tests or failed in a teardown"
        tests.extend((process, test) for test in record.failed)
    if len(tests) > MOST_RETRIES:
        return [], f"{len(tests)} tests failed and at most {MOST_RETRIES} are retried"
    return tests, None


def _passed_alone(output: Path, retry: Retry, code: int) -> bool:
    """A test that was skipped, or that no process found, has not passed."""
    record = one_test.read_record(output / f"{retry.stem}.json")
    return code == 0 and record is not None and record.complete and record.passed == (retry.test,) and not record.failed


def _summary(retried: dict[Retry, bool], refused: str | None) -> str:
    if refused:
        return f"### Failed unit tests were not retried\n\n{shown(refused)}.\n"
    rows = [f"| `{shown(retry.test)}` | {retry.first.title} | {'passed' if passed else 'failed'} |" for retry, passed in retried.items()]
    note = "The job log shows each failure under the process named here. A test that fails and then passes is a defect to fix too."
    return "\n".join(["### Unit tests that failed and ran again alone", "", "| Test | Failed first in | Second run |", "| --- | --- | --- |", *rows, "", note, ""])


def run(shard: str, workers: int, output: Path, name: str, pytest_args: Sequence[str], *, heartbeat: float = 60.0, write: Callable[[str], None] = _print) -> int:
    output.mkdir(parents=True, exist_ok=True)
    together = [Worker(f"worker {worker} of {workers}", shard, worker, f"{name}-{worker}", "skip", workers, worker) for worker in range(1, workers + 1)]
    # The listed files of the whole shard, with nothing else running on the machine and databases no worker used.
    alone = Worker("files that run alone", shard, workers + 1, f"{name}-alone", "only", workers)
    codes: dict[Process, int] = {}
    retries: list[Retry] = []
    retry_codes: dict[Process, int] = {}
    refused: str | None = None
    stopped = False
    try:
        for batch in (together, [alone]):
            _run_together(batch, output, pytest_args, heartbeat, write, codes)
        tests, refused = _failed_tests(output, codes)
        retries = [Retry(f"retry {index} of {len(tests)}", test, first, alone.number + index, f"{name}-retry-{index}") for index, (first, test) in enumerate(tests, 1)]
        for retry in retries:
            one_test.write_test(output / f"{retry.stem}.test", retry.test)
            _run_together([retry], output, pytest_args, heartbeat, write, retry_codes)
    except Stopped:
        stopped = True
    grouped = os.environ.get("GITHUB_ACTIONS") == "true"
    # In worker order, whichever finished first.
    for worker in (*together, alone, *retries):
        ended = retry_codes if isinstance(worker, Retry) else codes
        if worker not in ended:
            continue
        code = ended[worker]
        passed = code in (0, NOTHING_SELECTED)
        title = f"{worker.title}: {worker.runs}, exit code {code}"
        # A passed process's log folds away in the Actions log. A failed one stays open.
        write(f"::group::{title}" if grouped and passed else f"===== {title}")
        write((output / f"{worker.stem}.log").read_text(encoding="utf-8", errors="replace").rstrip("\n"))
        if grouped and passed:
            write("::endgroup::")
    failed = [worker.title for worker in (*together, alone) if codes.get(worker, 0) not in (0, NOTHING_SELECTED)]
    result = verdict(list(codes.values()))
    if stopped:
        write("===== stopped before every process had finished")
        return 1
    if failed:
        retried = {retry: _passed_alone(output, retry, retry_codes[retry]) for retry in retries}
        if os.environ.get("GITHUB_STEP_SUMMARY"):
            with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as stream:
                stream.write(_summary(retried, refused))
        if refused:
            write(f"===== not retried: {refused}")
        for retry, passed in retried.items():
            write(f"===== {'passed' if passed else 'failed'} on retry: {shown(retry.test)}")
            if passed and grouped:
                write(f"::warning title=Unit test passed on retry::{shown(retry.test).replace('%', '%25')}")
        if retried:
            # A process whose failures all passed on retry is not what failed the shard.
            blamed = {retry.first.title for retry, passed in retried.items() if not passed}
            if not blamed:
                return 0
            failed = [title for title in failed if title in blamed]
        write(f"===== failed: {', '.join(failed)}")
    elif result:
        write("===== failed: no process selected a test")
    return result


def _raise_stopped(_signal: int, _frame: object) -> None:
    # A second request must not interrupt ending the processes and printing their logs.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    raise Stopped


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.partition("\n")[0])
    parser.add_argument("--shard", required=True, metavar="GROUP/SPLITS")
    parser.add_argument("--workers", required=True, type=int)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--name", required=True)
    parser.add_argument("pytest_args", nargs="*")
    options = parser.parse_args(argv)
    group, _, splits = options.shard.partition("/")
    if not (group.isdecimal() and splits.isdecimal() and 1 <= int(group) <= int(splits)) or not 1 <= options.workers <= MOST_WORKERS:
        parser.error(f"expected --shard GROUP/SPLITS with 1 <= GROUP <= SPLITS and --workers from 1 to {MOST_WORKERS}")
    return run(options.shard, options.workers, options.output, options.name, options.pytest_args)


if __name__ == "__main__":
    # Ctrl-C and a polite kill both end the pytest processes and print what they wrote.
    signal.signal(signal.SIGINT, _raise_stopped)
    signal.signal(signal.SIGTERM, _raise_stopped)
    sys.exit(main())
