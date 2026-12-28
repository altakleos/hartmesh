"""Rebuild .test_durations from the results CI's unit shards upload.

The shard plan (tests/support/file_shards.py) weighs a file with no record as an
average one, so new slow tests pile into one shard until the record is rebuilt.
Download a few complete runs of pull requests, the merge queue or a release, each into
its own directory (a run after a merge holds the SQLite cases alone, and would drop the
records of the rest), then, from backend/:

    gh run download RUN_ID -p 'backend-unit-shard-*' -D /tmp/run-RUN_ID
    python tests/support/refresh_durations.py /tmp/run-*

Each test that ran gets the mean of its time over those runs. A file none of them
ran (the strict blocking I/O and live tests) keeps its record, as does a SQLite case
the runs left out while its PostgreSQL case ran. The record of a file that is gone
is dropped.
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from pathlib import Path

if not __package__:
    # Run as a script, only this file's own directory is on the path.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from support.database_twins import postgres_twins  # noqa: E402

# NAME-WORKER or NAME-alone. A retry repeats a test by itself and is left out.
PROCESS_REPORT = re.compile(r"-shard-\d+-(\d+|alone)\.xml")


def _junit_key(node: str) -> tuple[str, str]:
    """The classname and name pytest's JUnit report gives a node id."""
    address, bracket, params = node.partition("[")
    path, *names = address.split("::")
    return ".".join([path.removesuffix(".py").replace("/", "."), *names[:-1]]), names[-1] + bracket + params


def run_times(directory: Path) -> dict[str, float]:
    """The seconds each passed test took in one run."""
    times: dict[str, float] = {}
    for report in sorted(directory.rglob("*.xml")):
        if not PROCESS_REPORT.search(report.name):
            continue
        record = json.loads(report.with_suffix(".json").read_text(encoding="utf-8"))
        if record["complete"] is not True:
            continue
        nodes = {_junit_key(node): node for node in record["passed"]}
        for case in ET.parse(report).getroot().iter("testcase"):
            node = nodes.get((case.get("classname"), case.get("name")))
            if node is not None:
                times[node] = float(case.get("time"))
    if not times:
        raise ValueError(f"no unit shard results under {directory}")
    return times


def refresh(backend: Path, runs: Sequence[Path]) -> dict[str, float]:
    record = backend / ".test_durations"
    samples: dict[str, list[float]] = {}
    for directory in runs:
        for node, seconds in run_times(directory).items():
            samples.setdefault(node, []).append(seconds)
    ran = {node.partition("::")[0] for node in samples}
    # A queue run leaves SQLite cases out; their record stays while their PostgreSQL twin runs.
    durations = {
        node: seconds for node, seconds in json.loads(record.read_text(encoding="utf-8")).items() if (backend / (path := node.partition("::")[0])).is_file() and (path not in ran or any(twin in samples for twin in postgres_twins(node)))
    }
    durations.update((node, statistics.fmean(values)) for node, values in samples.items())
    record.write_text(json.dumps(durations, indent=2, sort_keys=True), encoding="utf-8")
    return durations


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.partition("\n")[0])
    parser.add_argument("runs", nargs="+", type=Path, help="one directory of downloaded artifacts for each CI run")
    durations = refresh(Path(__file__).resolve().parents[2], parser.parse_args(argv).runs)
    print(f"recorded {len(durations)} tests")


if __name__ == "__main__":
    main()
