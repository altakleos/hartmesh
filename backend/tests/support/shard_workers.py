"""Run one shard of the test files as several pytest processes at once.

    python tests/support/shard_workers.py --shard 3/16 --workers 4 --output test-results --name unit-shard-3 -- tests/ -v

Shard 3 of 16 is exactly shards 9 to 12 of 64 (tests/support/file_shards.py), so each
worker is an ordinary pytest process that always holds the same files in the same
order. A worker is numbered in HARTMESH_TEST_WORKER, which gives it its own
databases (tests/support/worker_services.py), and writes NAME-WORKER.log and
NAME-WORKER.xml. When the workers are done, one more process runs the shard's files
that are listed to run alone, as NAME-alone. Every process's command is printed as
it starts, and the logs are printed one after another at the end, so a failure
report is never mixed with another process's lines.
"""

from __future__ import annotations

import argparse
import os
import shlex
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

# pytest's exit code for a process that selected no test.
NOTHING_SELECTED = 5
# How long a process may take to end after it was asked to stop, before it is
# killed. A cancelled CI job does not get this far: the runner signals only the
# step's shell and then ends every process, and the uploaded logs are what is left.
STOP_GRACE = 5.0
# Workers are numbered from 1 and the process that follows them takes the next
# number. tests/support/worker_services.py has sixteen numbers to give.
MOST_WORKERS = 15


class Stopped(BaseException):
    """The launcher was told to stop."""


@dataclass(frozen=True)
class Worker:
    title: str
    shard: str
    number: int
    stem: str
    phase: str

    def command(self, output: Path, pytest_args: Sequence[str]) -> list[str]:
        return [sys.executable, "-m", "pytest", "--file-shard", self.shard, "--alone-files", self.phase, f"--junitxml={output / f'{self.stem}.xml'}", *pytest_args]


def worker_shard(shard: str, workers: int, worker: int) -> str:
    group, _, splits = shard.partition("/")
    return f"{(int(group) - 1) * workers + worker}/{int(splits) * workers}"


def last_line(log: Path) -> str:
    """The test the process last named, or its last line when it has named none.

    After two minutes in one test pytest dumps every thread's stack into the log,
    and the tail of that dump says nothing about where the process is.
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


def _run_together(batch: Sequence[Worker], output: Path, pytest_args: Sequence[str], heartbeat: float, write: Callable[[str], None], codes: dict[Worker, int]) -> None:
    """Start the batch and wait for all of it.

    Every started process has ended, and has its exit code in codes, when this returns or raises.
    """
    running: dict[Worker, subprocess.Popen[bytes]] = {}
    started = time.monotonic()
    try:
        for worker in batch:
            command = worker.command(output, pytest_args)
            with (output / f"{worker.stem}.log").open("wb") as stream:
                running[worker] = subprocess.Popen(command, stdout=stream, stderr=subprocess.STDOUT, env={**os.environ, "HARTMESH_TEST_WORKER": str(worker.number)})
            added = os.environ.get("PYTEST_ADDOPTS")
            # Only the value is quoted: a shell takes a quoted NAME=value word for a program's name.
            settings = " ".join([*([f"PYTEST_ADDOPTS={shlex.quote(added)}"] if added else []), f"HARTMESH_TEST_WORKER={worker.number}"])
            write(f"{worker.title}: file shard {worker.shard}, {settings} {shlex.join(command)}")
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


def run(shard: str, workers: int, output: Path, name: str, pytest_args: Sequence[str], *, heartbeat: float = 60.0, write: Callable[[str], None] = _print) -> int:
    output.mkdir(parents=True, exist_ok=True)
    together = [Worker(f"worker {worker} of {workers}", worker_shard(shard, workers, worker), worker, f"{name}-{worker}", "skip") for worker in range(1, workers + 1)]
    # The listed files of the whole shard, with nothing else running on the machine and databases no worker used.
    alone = Worker("files that run alone", shard, workers + 1, f"{name}-alone", "only")
    codes: dict[Worker, int] = {}
    stopped = False
    try:
        for batch in (together, [alone]):
            _run_together(batch, output, pytest_args, heartbeat, write, codes)
    except Stopped:
        stopped = True
    grouped = os.environ.get("GITHUB_ACTIONS") == "true"
    # In worker order, whichever finished first.
    for worker in (*together, alone):
        if worker not in codes:
            continue
        code = codes[worker]
        passed = code in (0, NOTHING_SELECTED)
        title = f"{worker.title}: file shard {worker.shard}, exit code {code}"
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
