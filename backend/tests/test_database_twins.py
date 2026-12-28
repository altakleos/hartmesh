"""The merge queue runs a test on PostgreSQL only; its SQLite run happens after the merge.

A SQLite test is left out of the queue only when the same test is collected for PostgreSQL,
and the queue fails if that PostgreSQL test then skips.
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from support import database_twins
from support.database_twins import left_out, postgres_twins, weighed
from support.refresh_durations import refresh

BACKEND = Path(__file__).resolve().parents[1]
WORKFLOWS = BACKEND.parent / ".github/workflows"


def test_a_twin_is_the_same_test_with_only_the_database_changed():
    assert postgres_twins("tests/a.py::test_x[sqlite]") == ["tests/a.py::test_x[postgres]", "tests/a.py::test_x[postgresql]"]
    assert postgres_twins("tests/a.py::C::test_x[one-sqlite-True]")[0] == "tests/a.py::C::test_x[one-postgres-True]"
    for node in ("tests/a.py::test_x", "tests/a.py::test_x[memory]", "tests/a.py::test_x[postgres]", "tests/a.py::test_x[sqlite_file]", "tests/a.py::test_x[sqlite-sqlite]", "tests/a.py::test_sqlite"):
        assert postgres_twins(node) == [], node


def test_only_a_sqlite_test_with_a_twin_is_left_out_and_a_listed_one_stays():
    nodes = ["t.py::test_a[sqlite]", "t.py::test_a[postgres]", "t.py::test_b[sqlite]", "t.py::test_b[memory]", "t.py::test_c[sqlite]", "t.py::test_c[postgresql]"]
    assert left_out(nodes, frozenset()) == {"t.py::test_a[sqlite]", "t.py::test_c[sqlite]"}
    assert left_out(nodes, frozenset({"t.py::test_a"})) == {"t.py::test_c[sqlite]"}


def test_the_shard_plan_weighs_only_what_a_run_will_execute():
    durations = {"t.py::test_a[sqlite]": 5.0, "t.py::test_a[postgres]": 7.0, "t.py::test_b": 1.0}
    assert weighed(durations, None, frozenset()) == durations
    # A time of nothing, not a missing record: a file without one weighs the mean.
    assert weighed(durations, "skip", frozenset()) == {"t.py::test_a[sqlite]": 0.0, "t.py::test_a[postgres]": 7.0, "t.py::test_b": 1.0}
    assert weighed(durations, "only", frozenset()) == {"t.py::test_a[sqlite]": 5.0, "t.py::test_a[postgres]": 0.0, "t.py::test_b": 0.0}


def test_a_refresh_from_queue_runs_keeps_the_times_of_the_sqlite_tests_they_left_out(tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests/test_a.py").write_text("", encoding="utf-8")
    (tmp_path / ".test_durations").write_text(json.dumps({"tests/test_a.py::test_a[sqlite]": 5.0, "tests/test_a.py::test_gone": 9.0}), encoding="utf-8")
    run = tmp_path / "run"
    run.mkdir()
    (run / "backend-unit-shard-1-1.json").write_text(json.dumps({"complete": True, "passed": ["tests/test_a.py::test_a[postgres]"], "failed": []}), encoding="utf-8")
    (run / "backend-unit-shard-1-1.xml").write_text('<testsuites><testsuite><testcase classname="tests.test_a" name="test_a[postgres]" time="7"/></testsuite></testsuites>', encoding="utf-8")
    assert refresh(tmp_path, [run]) == {"tests/test_a.py::test_a[sqlite]": 5.0, "tests/test_a.py::test_a[postgres]": 7.0}


def test_every_listed_test_is_a_test_of_the_repository():
    listed = database_twins.stays(BACKEND)
    assert listed
    for node in listed:
        path, _, name = node.partition("::")
        assert f"def {name.rpartition('::')[2]}(" in (BACKEND / path).read_text(encoding="utf-8"), node


SUITE = """
import pytest

@pytest.fixture(params=["sqlite", "postgres"])
def database(request):
    return request.param

def test_both(database):
    pass

def test_listed(database):
    if database == "postgres":
        pytest.skip("PostgreSQL has nothing to show")

@pytest.mark.parametrize("database", ["sqlite", "memory"])
def test_no_postgres(database):
    pass
"""

UNLISTED_SKIP = """
import pytest

@pytest.mark.parametrize("database", ["sqlite", "postgres"])
def test_skips_on_postgres(database):
    if database == "postgres":
        pytest.skip("nothing here depends on the database")
"""


def _project(tmp_path, suite):
    tests = tmp_path / "tests"
    tests.mkdir()
    (tmp_path / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    shutil.copytree(BACKEND / "tests/support", tests / "support", ignore=shutil.ignore_patterns("__pycache__"))
    hooks = "from support.database_twins import pytest_collection_modifyitems, pytest_runtest_makereport  # noqa\n"
    hooks += "from support.one_test import add_options as pytest_addoption, register as pytest_configure  # noqa\n"
    (tests / "conftest.py").write_text(hooks, encoding="utf-8")
    (tests / "sqlite_stays.txt").write_text("# It skips on PostgreSQL.\ntests/test_x.py::test_listed\n", encoding="utf-8")
    (tests / "test_x.py").write_text(suite, encoding="utf-8")


def _pytest(tmp_path, mode, *args):
    env = {key: value for key, value in os.environ.items() if key not in ("HARTMESH_SQLITE_TWINS", "PYTEST_ADDOPTS")}
    env["PYTHONPATH"] = str(tmp_path / "tests")
    if mode is not None:
        env["HARTMESH_SQLITE_TWINS"] = mode
    return subprocess.run([sys.executable, "-m", "pytest", "-v", "-p", "no:cacheprovider", "tests", *args], cwd=tmp_path, env=env, capture_output=True, text=True, check=False, timeout=60)


def _ran(result):
    return sorted(line.split()[0].partition("::")[2] for line in result.stdout.splitlines() if " PASSED" in line or " SKIPPED" in line)


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        (None, ["test_both[postgres]", "test_both[sqlite]", "test_listed[postgres]", "test_listed[sqlite]", "test_no_postgres[memory]", "test_no_postgres[sqlite]"]),
        ("", ["test_both[postgres]", "test_both[sqlite]", "test_listed[postgres]", "test_listed[sqlite]", "test_no_postgres[memory]", "test_no_postgres[sqlite]"]),
        ("skip", ["test_both[postgres]", "test_listed[postgres]", "test_listed[sqlite]", "test_no_postgres[memory]", "test_no_postgres[sqlite]"]),
        ("only", ["test_both[sqlite]"]),
    ],
)
def test_the_queue_and_the_run_after_it_together_run_every_test(tmp_path, mode, expected):
    _project(tmp_path, SUITE)
    result = _pytest(tmp_path, mode)
    assert result.returncode == 0, result.stdout + result.stderr
    assert _ran(result) == expected


def test_a_postgres_test_that_skips_after_its_sqlite_run_was_left_out_fails(tmp_path):
    _project(tmp_path, UNLISTED_SKIP)
    result = _pytest(tmp_path, "skip")
    assert result.returncode == 1, result.stdout + result.stderr
    assert "tests/sqlite_stays.txt" in result.stdout and "nothing here depends on the database" in result.stdout
    # Run by itself, or with every database, it skips as it always did.
    assert _pytest(tmp_path, None).returncode == 0


XFAIL_ON_POSTGRES = """
import pytest

@pytest.mark.parametrize("database", ["sqlite", "postgres"])
def test_expected_to_fail_on_postgres(database):
    if database == "postgres":
        pytest.xfail("known")
"""


def test_an_expected_failure_on_postgres_does_not_stand_in_for_sqlite(tmp_path):
    _project(tmp_path, XFAIL_ON_POSTGRES)
    result = _pytest(tmp_path, "skip")
    assert result.returncode == 1 and "tests/sqlite_stays.txt" in result.stdout, result.stdout + result.stderr


def test_a_retry_of_one_test_is_not_filtered(tmp_path):
    _project(tmp_path, SUITE)
    (tmp_path / "one").write_text(json.dumps("tests/test_x.py::test_both[sqlite]"), encoding="utf-8")
    result = _pytest(tmp_path, "only", f"--one-test={tmp_path / 'one'}")
    assert result.returncode == 0 and _ran(result) == ["test_both[sqlite]"], result.stdout + result.stderr


def test_another_value_stops_the_run(tmp_path):
    _project(tmp_path, SUITE)
    result = _pytest(tmp_path, "none")
    assert result.returncode != 0 and "HARTMESH_SQLITE_TWINS" in result.stdout + result.stderr


def _workflow(name):
    return yaml.load((WORKFLOWS / name).read_text(encoding="utf-8"), Loader=yaml.BaseLoader)


def test_the_queue_leaves_the_sqlite_runs_out_and_they_run_after_the_merge():
    assert _workflow("pr-gate.yml")["jobs"]["backend-unit-tests"]["with"]["sqlite_twins"] == "skip"
    after = _workflow("sqlite-tests.yml")
    assert after["on"] == {"push": {"branches": ["main"]}, "workflow_dispatch": ""}
    assert after["jobs"]["sqlite"] == {"uses": "./.github/workflows/backend-unit-tests.yml", "with": {"sqlite_twins": "only"}}
    # A release, the nightly run and a fallback on main run everything.
    assert "with" not in _workflow("container.yaml")["jobs"]["release-tests"]
    assert "with" not in _workflow("main-backend.yml")["jobs"]["regression"]


def test_the_run_after_the_merge_is_smaller_and_is_not_cut_off_by_the_next_merge():
    unit = _workflow("backend-unit-tests.yml")
    jobs = unit["jobs"]
    assert "[1, 2, 3, 4, 5, 6, 7, 8]" in jobs["backend-unit-tests"]["strategy"]["matrix"]["shard"]
    assert "inputs.sqlite_twins != 'only'" in jobs["default-install-collection"]["if"]
    assert "-sqlite" in unit["concurrency"]["group"]
    # One run works and one waits; a newer merge replaces the waiting one.
    assert unit["concurrency"]["cancel-in-progress"] == "${{ inputs.sqlite_twins != 'only' }}"
    (step,) = [step for step in jobs["backend-unit-tests"]["steps"] if "make test-shard" in str(step.get("run", ""))]
    assert step["env"]["HARTMESH_SQLITE_TWINS"] == "${{ inputs.sqlite_twins }}"
