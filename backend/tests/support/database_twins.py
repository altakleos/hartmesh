"""Leave the SQLite twin of a PostgreSQL test out of a run, or run nothing else.

HARTMESH_SQLITE_TWINS=skip is the pull request and merge queue run: a SQLite test is left out
when the same test is collected for PostgreSQL. HARTMESH_SQLITE_TWINS=only is the run after the
merge: exactly the tests "skip" leaves out. Unset or empty, every test runs.

tests/sqlite_stays.txt lists tests whose PostgreSQL case skips, so their SQLite case always
runs. A PostgreSQL case that skips without being listed fails a "skip" run, since neither
database would have run it.
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Mapping
from pathlib import Path

import pytest

ENV = "HARTMESH_SQLITE_TWINS"
STAYS = "tests/sqlite_stays.txt"

_GUARDED = pytest.StashKey[frozenset]()


def mode() -> str | None:
    value = os.environ.get(ENV) or None
    if value not in (None, "skip", "only"):
        raise pytest.UsageError(f"{ENV} is 'skip', 'only' or unset, not {value!r}")
    return value


def postgres_twins(node: str) -> list[str]:
    """The ids the PostgreSQL case of a SQLite test may have; none for any other test."""
    address, bracket, params = node.partition("[")
    parts = params.removesuffix("]").split("-")
    if not bracket or parts.count("sqlite") != 1:
        return []
    at = parts.index("sqlite")
    return [f"{address}[{'-'.join([*parts[:at], name, *parts[at + 1 :]])}]" for name in ("postgres", "postgresql")]


def stays(root: Path) -> frozenset[str]:
    """The listed tests, one a line as path::name. A line that starts with # says why."""
    try:
        lines = (root / STAYS).read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return frozenset()
    return frozenset(line.strip() for line in lines if line.strip() and not line.lstrip().startswith("#"))


def left_out(nodes: Iterable[str], listed: frozenset[str]) -> set[str]:
    """The SQLite tests whose PostgreSQL case is among the nodes."""
    nodes = set(nodes)
    return {node for node in nodes if node.partition("[")[0] not in listed and any(twin in nodes for twin in postgres_twins(node))}


def weighed(durations: Mapping[str, float], selection: str | None, listed: frozenset[str]) -> dict[str, float]:
    """The recorded times with nothing for the tests this run will not execute."""
    if selection is None:
        return dict(durations)
    moved = left_out(durations, listed)
    return {node: seconds if (node in moved) is (selection == "only") else 0.0 for node, seconds in durations.items()}


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    selection = mode()
    # A retry names one test, which would have no twin beside it.
    if selection is None or config.getoption("one_test", None) is not None:
        return
    moved = left_out((item.nodeid for item in items), stays(config.rootpath))
    keep = [item for item in items if (item.nodeid in moved) is (selection == "only")]
    others = [item for item in items if (item.nodeid in moved) is not (selection == "only")]
    if selection == "skip":
        config.stash[_GUARDED] = frozenset(twin for node in moved for twin in postgres_twins(node))
    if others:
        config.hook.pytest_deselected(items=others)
        items[:] = keep


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo):
    outcome = yield
    report = outcome.get_result()
    # An expected failure is reported as skipped too, and proves no more on PostgreSQL.
    if report.skipped and item.nodeid in item.config.stash.get(_GUARDED, frozenset()):
        reason = report.longrepr[-1] if isinstance(report.longrepr, tuple) else str(report.longrepr)
        report.outcome = "failed"
        # With the mark left on, pytest would not count the failure.
        if hasattr(report, "wasxfail"):
            del report.wasxfail
        report.longrepr = f"{reason}\nThis run left out the SQLite case of this test, so neither database ran it. Add the test to {STAYS} with the reason."
