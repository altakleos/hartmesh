"""Each numbered pytest process gets its own PostgreSQL database and Redis database."""

from __future__ import annotations

import os
from urllib.parse import urlsplit, urlunsplit

import pytest
from support import worker_services

POSTGRES = "postgresql://deerflow:secret@localhost:5432/deerflow_test?sslmode=disable"


def test_a_run_that_names_no_worker_keeps_the_given_services() -> None:
    environ = {"TEST_POSTGRES_URI": POSTGRES, "DEER_FLOW_TEST_REDIS_URL": "redis://localhost:6379/15"}
    created: list[tuple[str, str]] = []

    worker_services.isolate_worker_services(environ, create=lambda uri, name: created.append((uri, name)))

    assert environ == {"TEST_POSTGRES_URI": POSTGRES, "DEER_FLOW_TEST_REDIS_URL": "redis://localhost:6379/15"}
    assert created == []


def test_a_worker_gets_its_own_database_for_every_postgres_setting_and_its_own_redis_database() -> None:
    environ = {
        "HARTMESH_TEST_WORKER": "3",
        "TEST_POSTGRES_URI": POSTGRES,
        "DEERFLOW_TEST_WORKFLOW_POSTGRES": POSTGRES,
        "DEDUPE_TEST_POSTGRES_URL": "postgresql://deerflow:secret@localhost:5432/dedupe",
        "UNRELATED": "postgresql://deerflow:secret@localhost:5432/production",
    }
    created: list[tuple[str, str]] = []

    worker_services.isolate_worker_services(environ, create=lambda uri, name: created.append((uri, name)))

    own = "postgresql://deerflow:secret@localhost:5432/deerflow_test_w3?sslmode=disable"
    assert environ["TEST_POSTGRES_URI"] == own
    assert environ["DEERFLOW_TEST_WORKFLOW_POSTGRES"] == own
    assert environ["DEDUPE_TEST_POSTGRES_URL"] == "postgresql://deerflow:secret@localhost:5432/dedupe_w3"
    assert environ["UNRELATED"] == "postgresql://deerflow:secret@localhost:5432/production"
    assert "DEERFLOW_TEST_POSTGRES_URL" not in environ
    # The database is created through the given one, before any test connects to its own.
    assert created == [(POSTGRES, "deerflow_test_w3"), (POSTGRES, "deerflow_test_w3"), ("postgresql://deerflow:secret@localhost:5432/dedupe", "dedupe_w3")]
    assert environ["DEER_FLOW_TEST_REDIS_URL"] == "redis://localhost:6379/13"


def test_workers_do_not_share_a_database() -> None:
    names = set()
    redis = set()
    for worker in range(1, 5):
        environ = {"HARTMESH_TEST_WORKER": str(worker), "TEST_POSTGRES_URI": POSTGRES}
        worker_services.isolate_worker_services(environ, create=lambda uri, name: None)
        names.add(environ["TEST_POSTGRES_URI"])
        redis.add(environ["DEER_FLOW_TEST_REDIS_URL"])

    assert len(names) == 4 and POSTGRES not in names
    assert redis == {f"redis://localhost:6379/{database}" for database in (15, 14, 13, 12)}


def test_a_given_redis_database_is_the_first_workers_and_the_rest_count_down() -> None:
    environ = {"HARTMESH_TEST_WORKER": "2", "DEER_FLOW_TEST_REDIS_URL": "redis://:secret@cache:6380/9"}

    worker_services.isolate_worker_services(environ, create=lambda uri, name: None)

    assert environ["DEER_FLOW_TEST_REDIS_URL"] == "redis://:secret@cache:6380/8"


def test_a_process_started_by_an_isolated_worker_keeps_that_workers_services() -> None:
    environ = {"HARTMESH_TEST_WORKER": "2", "TEST_POSTGRES_URI": POSTGRES}
    worker_services.isolate_worker_services(environ, create=lambda uri, name: None)
    first = dict(environ)
    # A test that starts pytest again inherits this environment, whatever worker it then names.
    environ["HARTMESH_TEST_WORKER"] = "1"
    created: list[tuple[str, str]] = []

    worker_services.isolate_worker_services(environ, create=lambda uri, name: created.append((uri, name)))

    assert created == []
    assert {**environ, "HARTMESH_TEST_WORKER": "2"} == first


def test_without_the_postgres_driver_a_numbered_worker_stops_instead_of_sharing_the_database() -> None:
    environ = {"HARTMESH_TEST_WORKER": "1", "TEST_POSTGRES_URI": POSTGRES}

    def create(uri: str, name: str) -> None:
        raise ImportError("psycopg")

    # A test that reaches the database through another driver would share it with the other workers.
    with pytest.raises(RuntimeError, match="TEST_POSTGRES_URI.*psycopg"):
        worker_services.isolate_worker_services(environ, create=create)

    assert environ == {"HARTMESH_TEST_WORKER": "1", "TEST_POSTGRES_URI": POSTGRES}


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
    environ = {"HARTMESH_TEST_WORKER": "1", "TEST_POSTGRES_URI": uri}

    with pytest.raises(ValueError, match="TEST_POSTGRES_URI"):
        worker_services.isolate_worker_services(environ, create=lambda uri, name: None)


@pytest.mark.parametrize("worker", ["0", "-1", "gw0", "1.5", " 2", "17"])
def test_a_worker_number_that_cannot_be_read_stops_the_run_instead_of_sharing_the_services(worker: str) -> None:
    environ = {"HARTMESH_TEST_WORKER": worker, "TEST_POSTGRES_URI": POSTGRES}

    with pytest.raises(ValueError, match="HARTMESH_TEST_WORKER"):
        worker_services.isolate_worker_services(environ, create=lambda uri, name: None)

    assert environ["TEST_POSTGRES_URI"] == POSTGRES


def test_sqlalchemy_driver_names_are_kept_in_the_workers_setting() -> None:
    environ = {"HARTMESH_TEST_WORKER": "4", "DEERFLOW_TEST_POSTGRES_URL": "postgresql+asyncpg://u:p@db/deerflow"}

    worker_services.isolate_worker_services(environ, create=lambda uri, name: None)

    assert environ["DEERFLOW_TEST_POSTGRES_URL"] == "postgresql+asyncpg://u:p@db/deerflow_w4"


def test_the_suite_isolates_services_before_any_test_module_is_imported() -> None:
    import ast
    from pathlib import Path

    module = ast.parse((Path(__file__).resolve().parent / "conftest.py").read_text(encoding="utf-8"))

    # A statement of the module itself, not a comment and not inside a function or a condition.
    calls = [index for index, node in enumerate(module.body) if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call) and ast.unparse(node.value) == "isolate_worker_services()"]
    assert len(calls) == 1
    # Before the first import of product code and before any fixture is defined.
    later = [index for index, node in enumerate(module.body) if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) or (isinstance(node, ast.Import | ast.ImportFrom) and ast.unparse(node).split()[1].startswith(("app", "deerflow")))]
    assert later and calls[0] < min(later)


def test_a_workers_database_is_created_once_on_the_given_server() -> None:
    psycopg = pytest.importorskip("psycopg")
    from psycopg import sql

    uri = os.environ.get("TEST_POSTGRES_URI")
    if not uri:
        pytest.skip("needs TEST_POSTGRES_URI")
    name = f"worker_services_probe_{os.getpid()}"
    admin = urlunsplit(urlsplit(uri)._replace(scheme="postgresql"))

    try:
        worker_services.create_database(uri, name)
        # A second process of the same number, or a rerun, finds it there and keeps it.
        worker_services.create_database(uri, name)
        with psycopg.connect(admin, autocommit=True) as connection:
            assert connection.execute("SELECT count(*) FROM pg_database WHERE datname = %s", (name,)).fetchone() == (1,)
    finally:
        with psycopg.connect(admin, autocommit=True) as connection:
            connection.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(name)))
