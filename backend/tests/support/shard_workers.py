"""Run one shard of the test files as several pytest processes at once.

    python tests/support/shard_workers.py --shard 3/16 --workers 4 --output test-results --name unit-shard-3 -- tests/ -v

Shard 3 of 16 is exactly shards 9 to 12 of 64 (tests/support/file_shards.py), so each
worker is an ordinary pytest process that always holds the same files in the same
order. A worker is numbered in HARTMESH_TEST_WORKER, which gives it its own
databases (tests/support/worker_services.py), and writes NAME-WORKER.log and
NAME-WORKER.xml. The logs are printed one after another when every worker is done,
so a failure report is never mixed with another worker's lines.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from pathlib import Path

# pytest's exit code for a process that selected no test.
NOTHING_SELECTED = 5


def worker_shard(shard: str, workers: int, worker: int) -> str:
    group, _, splits = shard.partition("/")
    return f"{(int(group) - 1) * workers + worker}/{int(splits) * workers}"


def last_line(log: Path) -> str:
    try:
        with log.open("rb") as stream:
            stream.seek(max(0, log.stat().st_size - 4096))
            lines = stream.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return ""
    return next((line.strip() for line in reversed(lines) if line.strip()), "")


def verdict(codes: Sequence[int]) -> int:
    """A worker whose files hold no selected test has nothing to fail, but the shard must run something."""
    if any(code not in (0, NOTHING_SELECTED) for code in codes):
        return 1
    return 0 if 0 in codes else NOTHING_SELECTED


def _print(line: str) -> None:
    print(line, flush=True)


def run(shard: str, workers: int, output: Path, name: str, pytest_args: Sequence[str], *, heartbeat: float = 60.0, write: Callable[[str], None] = _print) -> int:
    output.mkdir(parents=True, exist_ok=True)
    running: dict[int, tuple[subprocess.Popen[bytes], Path, str]] = {}
    for worker in range(1, workers + 1):
        own = worker_shard(shard, workers, worker)
        log = output / f"{name}-{worker}.log"
        command = [sys.executable, "-m", "pytest", "--file-shard", own, f"--junitxml={output / f'{name}-{worker}.xml'}", *pytest_args]
        with log.open("wb") as stream:
            running[worker] = (subprocess.Popen(command, stdout=stream, stderr=subprocess.STDOUT, env={**os.environ, "HARTMESH_TEST_WORKER": str(worker)}), log, own)
        write(f"worker {worker} of {workers}: file shard {own}, output in {log}")
    started = time.monotonic()
    codes: dict[int, int] = {}
    try:
        while len(codes) < workers:
            deadline = time.monotonic() + heartbeat
            while time.monotonic() < deadline and len(codes) < workers:
                for worker, (process, _log, _own) in running.items():
                    if worker not in codes and process.poll() is not None:
                        codes[worker] = process.returncode
                        write(f"worker {worker} of {workers}: exit code {process.returncode} after {time.monotonic() - started:.0f} s")
                time.sleep(min(0.2, heartbeat))
            for worker, (_process, log, _own) in running.items():
                if worker not in codes:
                    write(f"worker {worker} of {workers}: running after {time.monotonic() - started:.0f} s: {last_line(log)}")
    finally:
        for process, _log, _own in running.values():
            if process.poll() is None:
                process.terminate()
    grouped = os.environ.get("GITHUB_ACTIONS") == "true"
    for worker, (_process, log, own) in running.items():
        passed = codes[worker] in (0, NOTHING_SELECTED)
        title = f"worker {worker} of {workers}: file shard {own}, exit code {codes[worker]}"
        # A passed worker's log folds away in the Actions log. A failed one stays open.
        write(f"::group::{title}" if grouped and passed else f"===== {title}")
        write(log.read_text(encoding="utf-8", errors="replace").rstrip("\n"))
        if grouped and passed:
            write("::endgroup::")
    failed = [worker for worker in running if codes[worker] not in (0, NOTHING_SELECTED)]
    result = verdict([codes[worker] for worker in running])
    if failed:
        write(f"===== failed: worker {', '.join(map(str, failed))} of {workers}")
    elif result:
        write("===== failed: no worker selected a test")
    return result


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.partition("\n")[0])
    parser.add_argument("--shard", required=True, metavar="GROUP/SPLITS")
    parser.add_argument("--workers", required=True, type=int)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--name", required=True)
    parser.add_argument("pytest_args", nargs="*")
    options = parser.parse_args(argv)
    group, _, splits = options.shard.partition("/")
    if not (group.isdecimal() and splits.isdecimal() and 1 <= int(group) <= int(splits)) or options.workers < 1:
        parser.error("expected --shard GROUP/SPLITS with 1 <= GROUP <= SPLITS and --workers of at least 1")
    return run(options.shard, options.workers, options.output, options.name, options.pytest_args)


if __name__ == "__main__":
    sys.exit(main())
