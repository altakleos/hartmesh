"""Give each pytest-xdist worker its own PostgreSQL database and Redis database.

Workers are separate processes on one machine. Left alone they share the one test
database and Redis database 15, where tests that use the public schema or flush Redis
would see each other's rows. A single-process run keeps the services it was given.
"""

from __future__ import annotations

import os
import re
import time
from collections.abc import Callable, MutableMapping
from urllib.parse import urlsplit, urlunsplit

POSTGRES_VARIABLES = ("TEST_POSTGRES_URI", "DEERFLOW_TEST_POSTGRES_URL", "DEERFLOW_TEST_WORKFLOW_POSTGRES", "DEDUPE_TEST_POSTGRES_URL")
REDIS_VARIABLE = "DEER_FLOW_TEST_REDIS_URL"
REDIS_DEFAULT = "redis://localhost:6379/15"
REDIS_DATABASES = 16
# A process started by a test inherits its worker's services and must not derive them again.
ISOLATED = "HARTMESH_TEST_WORKER_SERVICES"


def worker_index(worker: str | None) -> int | None:
    match = re.fullmatch(r"gw([0-9]+)", worker or "")
    return int(match.group(1)) if match else None


def worker_postgres_uri(uri: str, index: int) -> tuple[str, str]:
    """Return the worker's own URI and database name beside the given database."""
    parts = urlsplit(uri)
    database = parts.path.removeprefix("/")
    if not re.fullmatch(r"postgres(?:ql)?(?:\+[a-z0-9_]+)?", parts.scheme) or not re.fullmatch(r"[A-Za-z0-9_]+", database):
        raise ValueError("expected a PostgreSQL URI that names one database")
    name = f"{database}_gw{index}"
    return urlunsplit(parts._replace(path=f"/{name}")), name


def worker_redis_url(url: str, index: int) -> str:
    """Count down from the given database, which the first worker keeps."""
    parts = urlsplit(url)
    database = parts.path.removeprefix("/") or "0"
    if not re.fullmatch(r"[0-9]+", database):
        raise ValueError("expected a Redis URL that names a numbered database")
    return urlunsplit(parts._replace(path=f"/{(int(database) - index) % REDIS_DATABASES}"))


def create_database(uri: str, name: str) -> None:
    """Create the database through a connection to the given one. An existing one is kept."""
    import psycopg
    from psycopg import sql

    admin = urlunsplit(urlsplit(uri)._replace(scheme="postgresql"))
    for attempt in range(5):
        try:
            with psycopg.connect(admin, autocommit=True) as connection:
                connection.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
            return
        except psycopg.errors.DuplicateDatabase:
            return
        except psycopg.errors.ObjectInUse:
            # Another worker is copying the template database at this moment.
            if attempt == 4:
                raise
            time.sleep(0.5 * (attempt + 1))


def isolate_worker_services(environ: MutableMapping[str, str] = os.environ, *, create: Callable[[str, str], None] = create_database) -> None:
    index = worker_index(environ.get("PYTEST_XDIST_WORKER"))
    if index is None or environ.get(ISOLATED):
        return
    for variable in POSTGRES_VARIABLES:
        uri = environ.get(variable)
        if not uri:
            continue
        try:
            own, name = worker_postgres_uri(uri, index)
        except ValueError as error:
            raise ValueError(f"{variable}: {error}") from error
        try:
            create(uri, name)
        except ImportError:
            # Without the PostgreSQL driver no test can reach the database either.
            continue
        environ[variable] = own
    environ[REDIS_VARIABLE] = worker_redis_url(environ.get(REDIS_VARIABLE) or REDIS_DEFAULT, index)
    environ[ISOLATED] = f"gw{index}"
