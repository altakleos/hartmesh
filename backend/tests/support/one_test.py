"""Record by node id how the tests of one pytest process ended, and run one test by its node id.

`--test-record PATH` writes the ids that failed and the ids that passed when the
session ends. tests/support/shard_workers.py decides from it whether a failed
process can be repeated test by test. A JUnit report does not hold the exact id, and
says nothing about a test that never ran.

`--one-test PATH` runs only the test whose id the file holds. An id can be longer
than a command line may be, so it is never an argument.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import pytest


@dataclass(frozen=True)
class Record:
    failed: tuple[str, ...]
    passed: tuple[str, ...]
    # Every file was collected, every selected test ran and no teardown failed, so
    # repeating the failed tests repeats all that failed.
    complete: bool


def write_test(path: Path, node: str) -> None:
    path.write_text(json.dumps(node), encoding="utf-8")


def read_record(path: Path) -> Record | None:
    """None when the process wrote no record or one that cannot be read."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return Record(tuple(data["failed"]), tuple(data["passed"]), data["complete"] is True)
    except (OSError, ValueError, KeyError, TypeError):
        return None


class Recorder:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.collected = True
        self.torn_down = True
        self.finished = 0
        # Reports of one test can disagree, for example a subtest's and its
        # test's. A test passes when none failed or was skipped.
        self.outcomes: dict[str, dict[str, None]] = {"failed": {}, "skipped": {}, "passed": {}}

    def pytest_collectreport(self, report: pytest.CollectReport) -> None:
        if report.failed:
            self.collected = False

    # Last, because the terminal reporter turns a test with a failed subtest into a failure.
    @pytest.hookimpl(trylast=True)
    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        if report.when == "call" or not report.passed:
            self.outcomes[report.outcome][report.nodeid] = None
        if report.when == "teardown" and report.failed:
            # A fixture that several tests share fails in the teardown of the last
            # one, which would pass alone.
            self.torn_down = False

    def pytest_runtest_logfinish(self) -> None:
        self.finished += 1

    @pytest.hookimpl(trylast=True)
    def pytest_sessionfinish(self, session: pytest.Session) -> None:
        failed, skipped, passed = (self.outcomes[outcome] for outcome in ("failed", "skipped", "passed"))
        record = {
            "failed": list(failed),
            "passed": [node for node in passed if node not in failed and node not in skipped],
            # -x or an early exit leaves tests unrun.
            "complete": self.collected and self.torn_down and self.finished == len(session.items),
        }
        self.path.write_text(json.dumps(record), encoding="utf-8")


class OneTest:
    def __init__(self, node: str, root: Path) -> None:
        self.node = node
        self.file = (root / node.partition("::")[0]).resolve()

    def pytest_ignore_collect(self, collection_path: Path) -> bool | None:
        if collection_path.suffix != ".py" or not collection_path.is_file():
            return None
        # Only an ignore decision is final. The file stays subject to --ignore.
        return None if collection_path.resolve() == self.file else True

    @pytest.hookimpl(trylast=True)
    def pytest_collection_modifyitems(self, config: pytest.Config, items: list[pytest.Item]) -> None:
        others = [item for item in items if item.nodeid != self.node]
        if others:
            config.hook.pytest_deselected(items=others)
            items[:] = [item for item in items if item.nodeid == self.node]


def add_options(parser: pytest.Parser) -> None:
    parser.addoption("--test-record", metavar="PATH", default=None, help="Write the node ids of the tests that failed and that passed to this file.")
    parser.addoption("--one-test", metavar="PATH", default=None, help="Run only the test whose node id this file holds.")


def register(config: pytest.Config) -> None:
    record, one = config.getoption("test_record", None), config.getoption("one_test", None)
    if record is not None:
        config.pluginmanager.register(Recorder(config.invocation_params.dir / record), "hartmesh-test-record")
    if one is not None:
        try:
            node = json.loads((config.invocation_params.dir / one).read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise pytest.UsageError(f"--one-test: {error}") from error
        if not isinstance(node, str):
            raise pytest.UsageError("--one-test: the file must hold one node id")
        config.pluginmanager.register(OneTest(node, config.rootpath), "hartmesh-one-test")
