"""Give each of several pytest processes on one machine its own PostgreSQL and Redis databases.

`make test-shard TEST_WORKERS=4` runs four pytest processes at once and numbers them
in HARTMESH_TEST_WORKER. Left alone they share the one test database and Redis
database 15, where tests that use the public schema or flush Redis would see each
other's rows. A run that names no worker keeps the services it was given.
"""

from __future__ import annotations

import os
import re
import time
from collections.abc import Callable, MutableMapping
from urllib.parse import urlsplit, urlunsplit

WORKER_VARIABLE = "HARTMESH_TEST_WORKER"
POSTGRES_VARIABLES = ("TEST_POSTGRES_URI", "DEERFLOW_TEST_POSTGRES_URL", "DEERFLOW_TEST_WORKFLOW_POSTGRES", "DEDUPE_TEST_POSTGRES_URL")
REDIS_VARIABLE = "DEER_FLOW_TEST_REDIS_URL"
REDIS_DEFAULT = "redis://localhost:6379/15"
REDIS_DATABASES = 16
# A process started by a test inherits its worker's services and must not derive them again.
ISOLATED = "HARTMESH_TEST_WORKER_SERVICES"


def worker_number(value: str | None) -> int | None:
    """Return the worker's number from 1, or None when the run names no worker."""
    if not value:
        return None
    if not re.fullmatch(r"[1-9][0-9]*", value) or int(value) > REDIS_DATABASES:
        raise ValueError(f"{WORKER_VARIABLE}: expected a worker number from 1 to {REDIS_DATABASES}, received {value!r}")
    return int(value)


def worker_postgres_uri(uri: str, worker: int) -> tuple[str, str]:
    """Return the worker's own URI and database name beside the given database."""
    parts = urlsplit(uri)
    database = parts.path.removeprefix("/")
    if not re.fullmatch(r"postgres(?:ql)?(?:\+[a-z0-9_]+)?", parts.scheme) or not re.fullmatch(r"[A-Za-z0-9_]+", database):
        raise ValueError("expected a PostgreSQL URI that names one database")
    name = f"{database}_w{worker}"
    return urlunsplit(parts._replace(path=f"/{name}")), name


def worker_redis_url(url: str, worker: int) -> str:
    """Count down from the given database, which the first worker keeps."""
    parts = urlsplit(url)
    database = parts.path.removeprefix("/") or "0"
    if not re.fullmatch(r"[0-9]+", database):
        raise ValueError("expected a Redis URL that names a numbered database")
    return urlunsplit(parts._replace(path=f"/{(int(database) - (worker - 1)) % REDIS_DATABASES}"))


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
            # PostgreSQL refuses while a session is connected to the template database.
            if attempt == 4:
                raise
            time.sleep(0.5 * (attempt + 1))


def isolate_worker_services(environ: MutableMapping[str, str] = os.environ, *, create: Callable[[str, str], None] = create_database) -> None:
    if environ.get(ISOLATED):
        return
    worker = worker_number(environ.get(WORKER_VARIABLE))
    if worker is None:
        return
    for variable in POSTGRES_VARIABLES:
        uri = environ.get(variable)
        if not uri:
            continue
        try:
            own, name = worker_postgres_uri(uri, worker)
        except ValueError as error:
            raise ValueError(f"{variable}: {error}") from error
        try:
            create(uri, name)
        except ImportError as error:
            # A test may still reach the database through another driver, and would share it.
            raise RuntimeError(f"{variable}: worker {worker} needs psycopg to create its own database") from error
        environ[variable] = own
    environ[REDIS_VARIABLE] = worker_redis_url(environ.get(REDIS_VARIABLE) or REDIS_DEFAULT, worker)
    environ[ISOLATED] = str(worker)
