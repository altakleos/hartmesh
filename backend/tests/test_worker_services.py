"""Each pytest-xdist worker gets its own PostgreSQL database and Redis database."""

from __future__ import annotations

import pytest
from support import worker_services

POSTGRES = "postgresql://deerflow:secret@localhost:5432/deerflow_test?sslmode=disable"


def test_a_single_process_run_keeps_the_given_services() -> None:
    environ = {"TEST_POSTGRES_URI": POSTGRES, "DEER_FLOW_TEST_REDIS_URL": "redis://localhost:6379/15"}
    created: list[tuple[str, str]] = []

    worker_services.isolate_worker_services(environ, create=lambda uri, name: created.append((uri, name)))

    assert environ == {"TEST_POSTGRES_URI": POSTGRES, "DEER_FLOW_TEST_REDIS_URL": "redis://localhost:6379/15"}
    assert created == []


def test_a_worker_gets_its_own_database_for_every_postgres_setting_and_its_own_redis_database() -> None:
    environ = {
        "PYTEST_XDIST_WORKER": "gw2",
        "TEST_POSTGRES_URI": POSTGRES,
        "DEERFLOW_TEST_WORKFLOW_POSTGRES": POSTGRES,
        "DEDUPE_TEST_POSTGRES_URL": "postgresql://deerflow:secret@localhost:5432/dedupe",
        "UNRELATED": "postgresql://deerflow:secret@localhost:5432/production",
    }
    created: list[tuple[str, str]] = []

    worker_services.isolate_worker_services(environ, create=lambda uri, name: created.append((uri, name)))

    own = "postgresql://deerflow:secret@localhost:5432/deerflow_test_gw2?sslmode=disable"
    assert environ["TEST_POSTGRES_URI"] == own
    assert environ["DEERFLOW_TEST_WORKFLOW_POSTGRES"] == own
    assert environ["DEDUPE_TEST_POSTGRES_URL"] == "postgresql://deerflow:secret@localhost:5432/dedupe_gw2"
    assert environ["UNRELATED"] == "postgresql://deerflow:secret@localhost:5432/production"
    assert "DEERFLOW_TEST_POSTGRES_URL" not in environ
    # The database is created through the given one, before any test connects to its own.
    assert created == [(POSTGRES, "deerflow_test_gw2"), (POSTGRES, "deerflow_test_gw2"), ("postgresql://deerflow:secret@localhost:5432/dedupe", "dedupe_gw2")]
    assert environ["DEER_FLOW_TEST_REDIS_URL"] == "redis://localhost:6379/13"


def test_workers_do_not_share_a_database() -> None:
    names = set()
    redis = set()
    for index in range(4):
        environ = {"PYTEST_XDIST_WORKER": f"gw{index}", "TEST_POSTGRES_URI": POSTGRES}
        worker_services.isolate_worker_services(environ, create=lambda uri, name: None)
        names.add(environ["TEST_POSTGRES_URI"])
        redis.add(environ["DEER_FLOW_TEST_REDIS_URL"])

    assert len(names) == 4 and POSTGRES not in names
    assert redis == {f"redis://localhost:6379/{database}" for database in (15, 14, 13, 12)}


def test_a_given_redis_database_is_the_first_workers_and_the_rest_count_down() -> None:
    environ = {"PYTEST_XDIST_WORKER": "gw1", "DEER_FLOW_TEST_REDIS_URL": "redis://:secret@cache:6380/9"}

    worker_services.isolate_worker_services(environ, create=lambda uri, name: None)

    assert environ["DEER_FLOW_TEST_REDIS_URL"] == "redis://:secret@cache:6380/8"


def test_a_process_started_by_an_isolated_worker_keeps_that_workers_services() -> None:
    environ = {"PYTEST_XDIST_WORKER": "gw1", "TEST_POSTGRES_URI": POSTGRES}
    worker_services.isolate_worker_services(environ, create=lambda uri, name: None)
    first = dict(environ)
    # A test that starts pytest again, with or without its own workers, inherits this environment.
    environ["PYTEST_XDIST_WORKER"] = "gw0"
    created: list[tuple[str, str]] = []

    worker_services.isolate_worker_services(environ, create=lambda uri, name: created.append((uri, name)))

    assert created == []
    assert {**environ, "PYTEST_XDIST_WORKER": "gw1"} == first


def test_without_the_postgres_driver_the_given_database_is_kept() -> None:
    environ = {"PYTEST_XDIST_WORKER": "gw0", "TEST_POSTGRES_URI": POSTGRES}

    def create(uri: str, name: str) -> None:
        raise ImportError("psycopg")

    worker_services.isolate_worker_services(environ, create=create)

    assert environ["TEST_POSTGRES_URI"] == POSTGRES


@pytest.mark.parametrize(
    "uri",
    [
        "postgresql://deerflow:secret@localhost:5432/",
        "postgresql://deerflow:secret@localhost:5432/two/parts",
        "postgresql://deerflow:secret@localhost:5432/bad name",
        "mysql://deerflow:secret@localhost:3306/deerflow_test",
    ],
)
def test_a_database_setting_that_cannot_be_given_to_a_worker_stops_the_run(uri: str) -> None:
    environ = {"PYTEST_XDIST_WORKER": "gw0", "TEST_POSTGRES_URI": uri}

    with pytest.raises(ValueError, match="TEST_POSTGRES_URI"):
        worker_services.isolate_worker_services(environ, create=lambda uri, name: None)


def test_sqlalchemy_driver_names_are_kept_in_the_workers_setting() -> None:
    environ = {"PYTEST_XDIST_WORKER": "gw3", "DEERFLOW_TEST_POSTGRES_URL": "postgresql+asyncpg://u:p@db/deerflow"}

    worker_services.isolate_worker_services(environ, create=lambda uri, name: None)

    assert environ["DEERFLOW_TEST_POSTGRES_URL"] == "postgresql+asyncpg://u:p@db/deerflow_gw3"


def test_the_suite_isolates_services_before_any_test_module_is_imported() -> None:
    from pathlib import Path

    conftest = (Path(__file__).resolve().parent / "conftest.py").read_text(encoding="utf-8")

    assert "isolate_worker_services()" in conftest
    assert conftest.index("isolate_worker_services()") < conftest.index("@pytest.fixture")
