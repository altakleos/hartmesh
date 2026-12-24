"""tests/support/refresh_durations.py rebuilds .test_durations from the results CI uploads."""

from __future__ import annotations

import json
from pathlib import Path
from xml.sax.saxutils import quoteattr

import pytest
from support import refresh_durations

ALPHA = "tests/test_alpha.py"


def backend(tmp_path: Path, files: list[str], durations: dict[str, float]) -> Path:
    root = tmp_path / "backend"
    for name in files:
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text("", encoding="utf-8")
    (root / ".test_durations").write_text(json.dumps(durations), encoding="utf-8")
    return root


def process(run: Path, stem: str, cases: list[tuple[str, str, str, float]], *, complete: bool = True) -> None:
    """One process's record and JUnit report: (node id, classname, name, seconds) for each passed test."""
    directory = run / stem.rsplit("-", 1)[0]
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"{stem}.json").write_text(json.dumps({"failed": [], "passed": [node for node, *_ in cases], "complete": complete}), encoding="utf-8")
    body = "".join(f'<testcase classname={quoteattr(classname)} name={quoteattr(name)} time="{seconds}" />' for _, classname, name, seconds in cases)
    (directory / f"{stem}.xml").write_text(f"<testsuites><testsuite>{body}</testsuite></testsuites>", encoding="utf-8")


# What pytest's JUnit report calls each node id, written out so a wrong mapping shows.
REPORTED = {
    f"{ALPHA}::test_plain": ("tests.test_alpha", "test_plain"),
    f"{ALPHA}::TestKind::test_case[a::b.c]": ("tests.test_alpha.TestKind", "test_case[a::b.c]"),
    f"{ALPHA}::test_new_name": ("tests.test_alpha", "test_new_name"),
}


def case(node: str, seconds: float) -> tuple[str, str, str, float]:
    return node, *REPORTED[node], seconds


def test_each_test_gets_the_mean_of_the_runs_that_ran_it(tmp_path: Path) -> None:
    plain, nested = f"{ALPHA}::test_plain", f"{ALPHA}::TestKind::test_case[a::b.c]"
    root = backend(tmp_path, [ALPHA], {plain: 100.0})
    process(tmp_path / "one", "unit-shard-1-1", [case(plain, 2.0), case(nested, 6.0)])
    process(tmp_path / "two", "unit-shard-3-alone", [case(plain, 4.0)])

    refresh_durations.refresh(root, [tmp_path / "one", tmp_path / "two"])

    assert json.loads((root / ".test_durations").read_text(encoding="utf-8")) == {plain: 3.0, nested: 6.0}


def test_only_files_that_ran_are_rewritten_and_deleted_files_are_dropped(tmp_path: Path) -> None:
    live, strict, gone = "tests/test_live.py::test_a", "tests/blocking_io/test_b.py::test_b", "tests/test_gone.py::test_c"
    renamed, current = f"{ALPHA}::test_old_name", f"{ALPHA}::test_new_name"
    root = backend(tmp_path, [ALPHA, "tests/test_live.py", "tests/blocking_io/test_b.py"], {live: 1.0, strict: 2.0, gone: 3.0, renamed: 4.0})
    process(tmp_path / "run", "unit-shard-1-1", [case(current, 5.0)])

    refresh_durations.refresh(root, [tmp_path / "run"])

    assert json.loads((root / ".test_durations").read_text(encoding="utf-8")) == {strict: 2.0, current: 5.0, live: 1.0}


def test_a_retry_and_a_process_that_did_not_finish_are_not_counted(tmp_path: Path) -> None:
    node = f"{ALPHA}::test_plain"
    root = backend(tmp_path, [ALPHA], {})
    process(tmp_path / "run", "unit-shard-1-1", [case(node, 2.0)])
    process(tmp_path / "run", "unit-shard-1-retry-1", [case(node, 90.0)])
    process(tmp_path / "run", "unit-shard-1-2", [case(node, 70.0)], complete=False)

    refresh_durations.refresh(root, [tmp_path / "run"])

    assert json.loads((root / ".test_durations").read_text(encoding="utf-8")) == {node: 2.0}


def test_a_directory_with_no_results_is_refused(tmp_path: Path) -> None:
    root = backend(tmp_path, [ALPHA], {f"{ALPHA}::test_plain": 1.0})
    (tmp_path / "empty").mkdir()

    with pytest.raises(ValueError, match="empty"):
        refresh_durations.refresh(root, [tmp_path / "empty"])

    assert json.loads((root / ".test_durations").read_text(encoding="utf-8")) == {f"{ALPHA}::test_plain": 1.0}
