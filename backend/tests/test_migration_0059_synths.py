"""Upgrade a populated installation to synths, on SQLite and PostgreSQL.

Every database here is built by Alembic at the preceding revision and filled
through its reflected tables, never through the ORM models, so the starting data
keeps the shape the preceding release left whatever the models become.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import uuid
from collections import Counter
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from importlib import import_module
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool
from support.postgres import asyncpg_test_url

from deerflow.persistence import bootstrap

REVISION = "0059_synths"
PREVIOUS = "0058_agent_proposals"
RESOLVED_BY = "host:0059_synths"
LOCAL_ISSUER = "urn:hartmesh:local-account"
REFUSAL = "Refusing to undo the synth upgrade; restore the data-disk snapshot taken before it"
EARLIER = datetime(2026, 3, 1, 9, 30, 15, 123456, tzinfo=UTC)

# --- databases ---------------------------------------------------------------


class Database:
    """One database, reached synchronously, as Alembic's own commands are."""

    def __init__(self, backend, url):
        self.backend = backend
        self.url = url
        self.engine = create_async_engine(url, poolclass=NullPool)
        self.config = bootstrap._get_alembic_config(self.engine)

    def run(self, work):
        async def body():
            async with self.engine.begin() as connection:
                return await connection.run_sync(work)

        return asyncio.run(body())

    def execute(self, statement, parameters=None):
        return self.run(lambda connection: [tuple(row) for row in connection.execute(sa.text(statement), parameters or {})])

    def write(self, statement, parameters=None):
        self.run(lambda connection: connection.execute(sa.text(statement), parameters or {}) and None)

    def rows(self, table, *, key=None, **where):
        def read(connection):
            reflected = sa.Table(table, sa.MetaData(), autoload_with=connection)
            statement = sa.select(reflected)
            for name, value in where.items():
                statement = statement.where(reflected.c[name] == value)
            return [dict(row._mapping) for row in connection.execute(statement)]

        found = self.run(read)
        return {row[key]: row for row in found} if key else found

    def contents(self, columns=None):
        """Every row of every table, comparable before and after.

        ``columns`` limits it to the columns a release had, so one added later is no change.
        """

        def read(connection):
            inspector = sa.inspect(connection)
            picked = {name: ", ".join(f'"{name}"."{column}"' for column in (columns or {}).get(name, ())) or "*" for name in inspector.get_table_names()}
            return {name: sorted(repr(tuple(row)) for row in connection.execute(sa.text(f'SELECT {picked[name]} FROM "{name}"'))) for name in picked}

        return self.run(read)

    def columns(self):
        """The columns of every table, by table."""

        def read(connection):
            inspector = sa.inspect(connection)
            return {name: [column["name"] for column in inspector.get_columns(name)] for name in inspector.get_table_names()}

        return self.run(read)

    def version(self):
        return self.execute("SELECT version_num FROM alembic_version")

    def upgrade(self, revision=REVISION):
        command.upgrade(self.config, revision)

    def downgrade(self, revision=PREVIOUS):
        command.downgrade(self.config, revision)


@contextmanager
def postgres_admin():
    uri = os.environ.get("TEST_POSTGRES_URI")
    if not uri:
        pytest.skip("requires TEST_POSTGRES_URI (real PostgreSQL migration 0059)")
    url = sa.engine.make_url(asyncpg_test_url(uri))
    engine = create_async_engine(url, poolclass=NullPool, isolation_level="AUTOCOMMIT")

    def execute(statement):
        async def body():
            async with engine.connect() as connection:
                await connection.execute(sa.text(statement))

        asyncio.run(body())

    yield url, execute


class Template:
    """A database at the preceding revision, copied for each test that changes one."""

    def __init__(self, backend, directory):
        self.backend = backend
        self.directory = directory
        self.names = []
        self.count = 0
        if backend == "sqlite":
            self.source = directory / "template.db"
            Database(backend, f"sqlite+aiosqlite:///{self.source}").upgrade(PREVIOUS)
        else:
            with postgres_admin() as (url, execute):
                self.url, self.admin = url, execute
            self.source = self._name()
            self.admin(f'CREATE DATABASE "{self.source}"')
            Database(backend, self._at(self.source)).upgrade(PREVIOUS)

    def _name(self):
        name = "synths_" + uuid.uuid4().hex
        self.names.append(name)
        return name

    def _at(self, name):
        return self.url.set(database=name).render_as_string(hide_password=False)

    def copy(self, source=None):
        self.count += 1
        if self.backend == "sqlite":
            path = self.directory / f"copy{self.count}.db"
            shutil.copyfile(source.path if source else self.source, path)
            database = Database(self.backend, f"sqlite+aiosqlite:///{path}")
            database.path = path
        else:
            name = self._name()
            self.admin(f'CREATE DATABASE "{name}" TEMPLATE "{source.name if source else self.source}"')
            database = Database(self.backend, self._at(name))
            database.name = name
        return database

    def blank(self):
        if self.backend == "sqlite":
            return Database(self.backend, f"sqlite+aiosqlite:///{self.directory / 'blank.db'}")
        name = self._name()
        self.admin(f'CREATE DATABASE "{name}"')
        return Database(self.backend, self._at(name))

    def close(self):
        for name in self.names if self.backend == "postgres" else ():
            self.admin(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@pytest.fixture(scope="module", params=["sqlite", "postgres"])
def template(request, tmp_path_factory):
    if request.param == "postgres" and not os.environ.get("TEST_POSTGRES_URI"):
        pytest.skip("requires TEST_POSTGRES_URI (real PostgreSQL migration 0059)")
    made = Template(request.param, tmp_path_factory.mktemp("synths"))
    try:
        yield made
    finally:
        made.close()


@contextmanager
def operator_lines():
    """What the operator reads: INFO and above, on the product's own logger."""
    lines = []
    handler = logging.Handler(level=logging.INFO)
    handler.emit = lambda record: lines.append(record.getMessage())
    logger = logging.getLogger("deerflow")
    level = logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    try:
        yield lines
    finally:
        logger.removeHandler(handler)
        logger.setLevel(level)


# --- data in the shape of the preceding release -------------------------------


class Seed:
    def __init__(self, database):
        self.database = database
        self.queue = []

    def add(self, table, **values):
        self.queue.append((table, values))

    def flush(self):
        def write(connection):
            metadata = sa.MetaData()
            metadata.reflect(connection, only={table for table, _values in self.queue})
            for table, values in self.queue:
                reflected = metadata.tables[table]
                connection.execute(reflected.insert().values(**{**self._required(reflected), **values}))

        self.database.run(write)
        self.queue = []

    @staticmethod
    def _required(table):
        """Plain values for the columns a test does not care about."""
        values = {}
        for column in table.columns:
            if column.nullable or column.server_default is not None:
                continue
            if isinstance(column.type, sa.JSON):
                values[column.name] = {}
            elif isinstance(column.type, sa.DateTime):
                values[column.name] = EARLIER
            elif isinstance(column.type, sa.Boolean):
                values[column.name] = False
            elif isinstance(column.type, sa.Integer):
                values[column.name] = 1
            else:
                values[column.name] = column.name[:8]
        return values

    def person(self, name, *, provider=None, subject=None, issuer=None, released=False, off=None):
        self.add("users", id=name, email=f"{name}@example.test", system_role="user", oauth_provider=provider, oauth_id=subject, oauth_issuer=issuer, released_at=EARLIER if released else None)
        if off is not None:
            self.add("disabled_identities", issuer=off[0], subject=off[1], disabled_at=EARLIER)

    def space(self, name, *, custodian=None, generation=4, people=(), status="active"):
        custody = ("company", None, None) if custodian is None else ("personal", "human", custodian)
        self.add("storage_spaces", id=name, backing_handle=name, name=name, mode="native", status=status, generation=generation, custody_kind=custody[0], custodian_kind=custody[1], custodian_id=custody[2])
        for person in people:
            self.add("storage_space_grants", space_id=name, principal_kind="human", subject_id=person, permissions=31)
        self.add("storage_space_events", space_id=name, generation=generation, action="create", actor_kind="human", actor_id="ann", details={"before": True})

    def synth(self, name, *, custody="company", owner="ann", status="active", people=(), generation=4, home=True):
        home_id = "home-" + name if home else None
        if home:
            self.space(home_id, custodian=owner if custody == "personal" else None, people=people or (owner,), generation=generation, status="deleted" if status == "deleted" else "active")
            self.add("storage_space_grants", space_id=home_id, principal_kind="nonhuman", subject_id="agent:" + name, permissions=7)
        self.add(
            "agent_instances",
            id=name,
            principal_id="agent:" + name,
            name=name,
            custody=custody,
            owner_id=owner if custody == "personal" else None,
            creator_id=owner,
            supervisor_id=owner,
            definition_revision="brief",
            home_id=home_id,
            status=status,
            generation=2,
            creation_id="create-" + name,
            creation_request={"name": name},
        )
        for person in people:
            self.add("agent_instance_grants", instance_id=name, user_id=person, permissions=LEVELS.get(person, 7) if name.endswith("-levels") else 7)

    def operation(self, synth, request, *, actor="ann", prior="active", phase="pending", key="operation", generation=4, number=1):
        self.add(
            "agent_lifecycle_operations",
            instance_id=synth,
            operation_id=key,
            actor_id=actor,
            generation=number,
            home_generation=generation,
            home_id="home-" + synth,
            request=request,
            attachment_ids=[],
            phase=phase,
            prior_status=prior,
            resolved_by=None if phase == "pending" else actor,
        )

    def conversation(self, thread, synth, requester, *, metadata=None, meta=True, created=EARLIER):
        self.add("agent_conversations", thread_id=thread, instance_id=synth, requester_id=requester, creation_id="create-" + thread)
        if meta:
            self.add("threads_meta", thread_id=thread, user_id=requester, status="idle", metadata_json=metadata if metadata is not None else {}, created_at=created)

    def run(self, thread, person, *, minutes=0, kind="run", metadata=None, origin=None):
        created = EARLIER + timedelta(minutes=minutes)
        self.add("runs", run_id=f"run-{len(self.queue)}-{thread}", thread_id=thread, user_id=person, status="success", operation_kind=kind, metadata_json=metadata or {}, origin_kind=origin, created_at=created)


def people(seed):
    seed.person("ann")
    seed.person("ben")
    # Local accounts are named by the reserved issuer and their own id.
    seed.person("cat", off=(LOCAL_ISSUER, "cat"))
    # A trailing slash is the same issuer.
    seed.person("dan", provider="oidc", subject="sub-dan", issuer="https://id.example/", off=("https://id.example", "sub-dan"))
    # An account linked before its issuer was recorded matches on its subject.
    seed.person("fay", provider="oidc", subject="sub-fay", off=("https://other.example", "sub-fay"))
    seed.person("gus", provider="oidc", subject="sub-gus", issuer="", off=("https://other.example", "sub-gus"))
    # So are the spaces around it.
    seed.person("lee", provider="oidc", subject="sub-lee", issuer="  https://id.example/ ", off=("https://id.example", "sub-lee"))
    # On: the reserved issuer names local accounts only, whatever a provider account records.
    seed.person("mia", provider="oidc", subject="sub-mia", issuer=LOCAL_ISSUER, off=(LOCAL_ISSUER, "sub-mia"))
    # On: another issuer's row, the reserved issuer's row, and a provider row for a local account.
    seed.person("ivy", provider="oidc", subject="sub-ivy", issuer="https://id.example", off=("https://other.example", "sub-ivy"))
    seed.person("jon", provider="oidc", subject="sub-jon", off=(LOCAL_ISSUER, "sub-jon"))
    seed.person("kim", off=("https://id.example", "kim"))
    # Nobody at the identity provider yet: an account that cannot sign in, but is on.
    seed.person("ina")
    seed.person("eve", released=True, off=(LOCAL_ISSUER, "eve"))
    # "ghost" has no account at all. Nor has "default", the one identity of an
    # installation that runs with authentication off: it is neither released nor off.


# Every level an agent could be granted at: each of them now means access.
LEVELS = {"ben": 1, "cat": 2, "ivy": 3, "jon": 4, "kim": 5, "ina": 6}

# id, custody, owner or supervisor, status, people it was granted to -> sharing, owner, previous owner, reason, status
SYNTHS = [
    ("co-on", "company", "ann", "active", ("ann", "ben"), "shared", "ann", None, None, "active"),
    ("co-alone", "company", "ann", "active", ("ann",), "shared", "ann", None, None, "active"),
    ("co-norow", "company", "ann", "active", (), "shared", "ann", None, None, "active"),
    ("co-released-rows", "company", "ann", "active", ("ann", "eve", "ghost"), "shared", "ann", None, None, "active"),
    ("co-off", "company", "cat", "active", ("cat",), "shared", None, "cat", "account-off", "active"),
    ("co-off-shared", "company", "cat", "suspended", ("cat", "ben"), "shared", None, "cat", "account-off", "suspended"),
    ("co-off-slash", "company", "dan", "active", ("dan",), "shared", None, "dan", "account-off", "active"),
    ("co-off-noissuer", "company", "fay", "active", ("fay",), "shared", None, "fay", "account-off", "active"),
    ("co-off-emptyissuer", "company", "gus", "active", ("gus",), "shared", None, "gus", "account-off", "active"),
    ("co-off-spaces", "company", "lee", "active", ("lee",), "shared", None, "lee", "account-off", "active"),
    ("co-reserved-issuer", "company", "mia", "active", ("mia",), "shared", "mia", None, None, "active"),
    ("co-levels", "company", "ann", "active", ("ann", *LEVELS), "shared", "ann", None, None, "active"),
    ("my-levels", "personal", "ann", "active", ("ann", *LEVELS), "shared", "ann", None, None, "active"),
    ("co-default", "company", "default", "active", ("default", "ben"), "shared", "default", None, None, "active"),
    ("co-with-default", "company", "ann", "active", ("ann", "default"), "shared", "ann", None, None, "active"),
    ("my-default", "personal", "default", "active", ("default",), "private", "default", None, None, "active"),
    ("my-default-shared", "personal", "default", "suspended", ("default", "ben"), "shared", "default", None, None, "suspended"),
    ("co-other-issuer", "company", "ivy", "active", ("ivy",), "shared", "ivy", None, None, "active"),
    ("co-local-issuer", "company", "jon", "active", ("jon",), "shared", "jon", None, None, "active"),
    ("co-local-account", "company", "kim", "active", ("kim",), "shared", "kim", None, None, "active"),
    ("co-inert", "company", "ina", "active", ("ina",), "shared", "ina", None, None, "active"),
    ("co-released", "company", "eve", "active", ("eve", "ben"), "shared", None, "eve", "seat-released", "active"),
    ("co-missing", "company", "ghost", "suspended", ("ghost",), "shared", None, "ghost", "seat-released", "suspended"),
    ("co-archived", "company", "ann", "archived", ("ann",), "shared", "ann", None, None, "suspended"),
    ("co-archived-off", "company", "cat", "archived", ("cat",), "shared", None, "cat", "account-off", "suspended"),
    ("co-deleted-off", "company", "cat", "deleted", ("cat", "ben"), "shared", "cat", None, None, "deleted"),
    ("co-deleted-released", "company", "eve", "deleted", ("eve",), "shared", "eve", None, None, "deleted"),
    ("co-unfinished-off", "company", "cat", "provisioning", ("cat",), "shared", "cat", None, None, "provisioning"),
    ("co-unfinished-gone", "company", "eve", "provisioning", ("eve",), "shared", "eve", None, None, "provisioning"),
    ("my-alone", "personal", "ann", "active", ("ann",), "private", "ann", None, None, "active"),
    ("my-norow", "personal", "ann", "active", (), "private", "ann", None, None, "active"),
    ("my-released-rows", "personal", "ann", "active", ("ann", "eve", "ghost"), "private", "ann", None, None, "active"),
    ("my-shared", "personal", "ann", "active", ("ann", "ben"), "shared", "ann", None, None, "active"),
    ("my-shared-with-off", "personal", "ann", "active", ("ann", "cat"), "shared", "ann", None, None, "active"),
    ("my-off", "personal", "cat", "active", ("cat",), "private", "cat", None, None, "active"),
    ("my-off-slash", "personal", "dan", "suspended", ("dan",), "private", "dan", None, None, "suspended"),
    ("my-off-shared", "personal", "cat", "active", ("cat", "ben"), "shared", None, "cat", "account-off", "active"),
    ("my-released", "personal", "eve", "active", ("eve",), "shared", None, "eve", "seat-released", "active"),
    ("my-missing", "personal", "ghost", "suspended", (), "shared", None, "ghost", "seat-released", "suspended"),
    ("my-archived", "personal", "ann", "archived", ("ann",), "private", "ann", None, None, "suspended"),
    ("my-deleted", "personal", "ann", "deleted", ("ann",), "private", "ann", None, None, "deleted"),
    ("my-deleted-shared", "personal", "ann", "deleted", ("ann", "ben"), "shared", "ann", None, None, "deleted"),
    ("my-deleted-released", "personal", "eve", "deleted", ("eve",), "shared", "eve", None, None, "deleted"),
    ("my-unfinished", "personal", "ann", "provisioning", ("ann",), "private", "ann", None, None, "provisioning"),
    ("my-unfinished-gone", "personal", "eve", "provisioning", ("eve",), "shared", "eve", None, None, "provisioning"),
]

ADD = {"action": "grant", "member_id": "ben", "permissions": 3}
REMOVE = {"action": "grant", "member_id": "ben", "permissions": 0}
WRITE = {"action": "suspend"}

# id, custody, owner, people, request, actor, prior status -> phase, status, people left
OPERATIONS = [
    ("op-grant-add", "company", "ann", ("ann",), ADD, "ann", "active", "complete", "active", {"ben"}),
    ("op-grant-add-paused", "company", "ann", ("ann",), ADD, "ann", "suspended", "complete", "suspended", {"ben"}),
    ("op-grant-held", "company", "ann", ("ann", "ben"), ADD, "ann", "active", "complete", "active", {"ben"}),
    ("op-grant-owner", "company", "ann", (), {**ADD, "member_id": "ann"}, "ann", "active", "complete", "active", set()),
    ("op-grant-released", "company", "ann", ("ann",), {**ADD, "member_id": "eve"}, "ann", "active", "complete", "active", set()),
    ("op-grant-missing", "company", "ann", ("ann",), {**ADD, "member_id": "ghost"}, "ann", "active", "complete", "active", set()),
    ("op-grant-member-off", "company", "ann", ("ann",), {**ADD, "member_id": "cat"}, "ann", "active", "complete", "active", {"cat"}),
    ("op-grant-default", "company", "ann", ("ann",), {**ADD, "member_id": "default"}, "ann", "active", "complete", "active", {"default"}),
    ("op-grant-nobody", "company", "ann", ("ann",), {"action": "grant", "permissions": 3}, "ann", "active", "complete", "active", set()),
    ("op-grant-odd", "company", "ann", ("ann",), {**ADD, "member_id": ["ben"]}, "ann", "active", "complete", "active", set()),
    ("op-grant-no-level", "company", "ann", ("ann",), {"action": "grant", "member_id": "ben"}, "ann", "active", "complete", "active", {"ben"}),
    ("op-default", "company", "ann", ("ann",), WRITE, "default", "active", "pending", "suspended", set()),
    ("op-default-own", "personal", "default", ("default",), WRITE, "default", "active", "pending", "suspended", set()),
    ("op-grant-remove", "company", "ann", ("ann", "ben", "ivy"), REMOVE, "ann", "active", "complete", "active", {"ivy"}),
    ("op-grant-remove-none", "company", "ann", ("ann",), REMOVE, "ann", "active", "complete", "active", set()),
    ("op-grant-actor-off", "company", "ann", ("ann",), ADD, "cat", "active", "complete", "active", {"ben"}),
    ("op-grant-actor-gone", "company", "ann", ("ann",), ADD, "eve", "active", "complete", "active", {"ben"}),
    ("op-grant-my", "personal", "ann", ("ann",), ADD, "ann", "active", "complete", "active", {"ben"}),
    ("op-grant-my-last", "personal", "ann", ("ann", "ben"), REMOVE, "ann", "active", "complete", "active", set()),
    ("op-archive", "company", "ann", ("ann",), {"action": "archive"}, "ann", "active", "complete", "suspended", set()),
    ("op-archive-off", "company", "ann", ("ann",), {"action": "archive"}, "cat", "active", "complete", "suspended", set()),
    ("op-archive-gone", "company", "ann", ("ann",), {"action": "archive"}, "eve", "active", "complete", "suspended", set()),
    ("op-supervise", "company", "ann", ("ann",), {"action": "supervise", "supervisor_id": "ben"}, "ann", "active", "abandoned", "active", set()),
    ("op-supervise-off", "company", "ann", ("ann",), {"action": "supervise", "supervisor_id": "ben"}, "cat", "suspended", "abandoned", "suspended", set()),
    ("op-adopt", "company", "ann", ("ann",), {"action": "adopt", "definition_revision": "next"}, "ann", "active", "abandoned", "active", set()),
    ("op-adopt-gone", "company", "ann", ("ann",), {"action": "adopt", "definition_revision": "next"}, "eve", "active", "abandoned", "active", set()),
    ("op-archived-before", "company", "ann", ("ann",), {"action": "restore"}, "cat", "archived", "abandoned", "suspended", set()),
    ("op-unknown", "company", "ann", ("ann",), {}, "ann", "active", "pending", "suspended", set()),
    *((f"op-{action}-on", "company", "ann", ("ann",), {"action": action}, "ben", "active", "pending", "suspended", set()) for action in ("suspend", "restore", "delete")),
    *(
        (f"op-{action}-{label}", "company", "ann", ("ann",), {"action": action}, actor, "active", "abandoned", "active", set())
        for action in ("suspend", "restore", "delete")
        for label, actor in (("off", "cat"), ("provider", "dan"), ("gone", "eve"), ("missing", "ghost"))
    ),
    # Ownerless afterwards: nobody could end what a current person began.
    ("op-ownerless", "company", "cat", ("cat", "ben"), WRITE, "ben", "active", "abandoned", "active", {"ben"}),
    ("op-ownerless-paused", "company", "eve", ("eve", "ben"), {"action": "delete"}, "ben", "suspended", "abandoned", "suspended", {"ben"}),
    ("op-ownerless-deleted", "company", "cat", ("cat", "ben"), {"action": "restore"}, "ben", "deleted", "abandoned", "suspended", {"ben"}),
    ("op-private-off", "personal", "cat", ("cat",), WRITE, "cat", "active", "abandoned", "active", set()),
]
EVERY_REQUEST = [ADD, REMOVE, {"action": "supervise", "supervisor_id": "ben"}, {"action": "adopt", "definition_revision": "next"}, *({"action": action} for action in ("archive", "suspend", "restore", "delete"))]
DELETED = [(f"dead-{index}-{label}", request, actor) for index, request in enumerate(EVERY_REQUEST) for label, actor in (("on", "ann"), ("off", "cat"), ("gone", "eve"))]

TELEGRAM = {"channel_source": {"type": "im_channel", "provider": "telegram", "connection_id": "connection"}}


def conversations(seed):
    everyone = ("ann", "ben", "cat", "gus", "ivy", "jon", "kim", "ina", "fay")
    seed.synth("talk", people=everyone)
    seed.synth("talk-off", owner="cat", people=("cat", "ben"))
    seed.synth("talk-gone", owner="eve", people=("eve", "ben"))
    seed.synth("talk-private", custody="personal", owner="ann", people=("ann",))
    seed.synth("talk-deleted", owner="eve", status="deleted", people=("eve", "ben"))

    seed.conversation("plain", "talk", "ben", created=EARLIER - timedelta(days=1), metadata={"deerflow_pinned": True, "deerflow_archived": "true"})
    seed.run("plain", "ann", minutes=30)
    seed.run("plain", "ann", minutes=10)
    seed.run("plain", "ann", minutes=20)
    seed.run("plain", "cat", minutes=40)  # off, and shares it
    seed.run("plain", "gus", minutes=41, metadata={"agent_work_id": None})
    seed.run("plain", "ivy", minutes=42, origin="schedule")
    seed.run("plain", "eve", minutes=43)  # released
    seed.run("plain", "ghost", minutes=44)  # no account
    seed.run("plain", "dan", minutes=45)  # no access
    seed.run("plain", "jon", minutes=46, kind="branch")  # a reservation left by a branch
    seed.run("plain", "jon", minutes=47, kind="delete")
    seed.run("plain", "kim", minutes=48, metadata={"agent_work_id": "work"})  # only activated an attempt
    seed.run("plain", "ina", minutes=49, origin="subagent_batch")  # only a large job's follow-up
    seed.run("plain", None, minutes=50)
    seed.run("plain", "ben", minutes=51)
    seed.run("plain", "fay", minutes=60, metadata={"agent_work_id": "work"})
    seed.run("plain", "fay", minutes=61, metadata={"note": "about agent_work_id"})
    seed.add("agent_protected_contexts", thread_id="plain")

    seed.conversation("owner-off", "talk-off", "ben")
    seed.run("owner-off", "cat", minutes=5)
    seed.conversation("owner-gone", "talk-gone", "ben")
    seed.run("owner-gone", "eve", minutes=5)
    seed.conversation("all-gone", "talk-gone", "eve")
    seed.run("all-gone", "ghost", minutes=5)
    seed.conversation("starter-gone", "talk", "eve")
    seed.run("starter-gone", "ben", minutes=5)
    seed.conversation("former-colleague", "talk-private", "ben", metadata={"deerflow_archived": True, "deerflow_pinned": 1})
    seed.run("former-colleague", "ann", minutes=5)
    seed.conversation("deleted-synth", "talk-deleted", "ben")
    seed.run("deleted-synth", "eve", minutes=5)
    seed.synth("talk-default", owner="default", people=("default", "ben"))
    seed.conversation("default-started", "talk-default", "default")
    seed.conversation("default-wrote", "talk-default", "ben")
    seed.run("default-wrote", "default", minutes=5)
    seed.conversation("tombstone", "talk", "ann", meta=False)
    seed.conversation("branch", "talk", "ben", metadata={"branch_parent_thread_id": "plain"})
    seed.conversation("work", "talk", "ann", metadata={"work_id": "work"})
    seed.run("work", "ben", minutes=5, metadata={"agent_work_id": "work", "agent_work_attempt_id": "attempt"})

    seed.conversation("telegram-linked", "talk", "ann")
    seed.run("telegram-linked", "ben", minutes=5)
    seed.conversation("telegram-earlier", "talk", "ann", metadata=TELEGRAM)
    seed.run("telegram-earlier", "ben", minutes=5)
    seed.conversation("telegram-work", "talk", "ann", metadata={**TELEGRAM, "work_id": "work"})
    seed.conversation("telegram-gone", "talk", "eve", metadata=TELEGRAM)
    seed.conversation("slack-linked", "talk", "ann", metadata={"channel_source": {"provider": "slack"}})
    seed.conversation("odd-source", "talk", "ann", metadata={"channel_source": "telegram"})
    seed.conversation("odd-text", "talk", "ann", metadata={"note": "channel_source telegram"})
    seed.conversation("odd-list", "talk", "ann", metadata=["channel_source", "telegram"])
    seed.conversation("odd-null", "talk", "ann", metadata=sa.JSON.NULL)
    seed.add("channel_connections", id="connection", owner_user_id="ann", provider="telegram", status="connected")
    for number, (provider, thread) in enumerate([("telegram", "telegram-linked"), ("slack", "slack-linked"), ("telegram", "not-a-synth")]):
        seed.add("channel_conversations", id=f"channel-{number}", connection_id="connection", owner_user_id="ann", provider=provider, external_conversation_id=f"chat-{number}", external_topic_id="", thread_id=thread)


KINDS = {
    "plain": "conversation",
    "owner-off": "conversation",
    "owner-gone": "conversation",
    "all-gone": "conversation",
    "starter-gone": "conversation",
    "former-colleague": "conversation",
    "deleted-synth": "conversation",
    "default-started": "conversation",
    "default-wrote": "conversation",
    "tombstone": "conversation",
    "branch": "conversation",
    "work": "conversation",
    "telegram-linked": "telegram",
    "telegram-earlier": "telegram",
    "telegram-work": "telegram",
    "telegram-gone": "telegram",
    "slack-linked": "conversation",
    "odd-source": "conversation",
    "odd-text": "conversation",
    "odd-list": "conversation",
    "odd-null": "conversation",
}
PARTICIPANTS = {
    "plain": {"ben", "ann", "cat", "gus", "ivy", "fay"},
    "owner-off": {"ben", "cat"},
    "owner-gone": {"ben"},
    "starter-gone": {"ben"},
    "former-colleague": {"ben", "ann"},
    "deleted-synth": {"ben"},
    "default-started": {"default"},
    "default-wrote": {"ben", "default"},
    "tombstone": {"ann"},
    "branch": {"ben"},
    "work": {"ann"},
    "telegram-linked": {"ann"},
    "telegram-earlier": {"ann"},
    "telegram-work": {"ann"},
    "slack-linked": {"ann"},
    "odd-source": {"ann"},
    "odd-text": {"ann"},
    "odd-list": {"ann"},
    "odd-null": {"ann"},
}


def records(seed):
    """What the upgrade must leave exactly as it is, and the questions it passes to the owner."""
    for number, state in enumerate(["pending", "answered", "closed"]):
        seed.add("agent_work", id=f"work-{state}", instance_id="co-on", creator_id="ann", objective="o", success_criteria="s", definition_revision="brief", priority="normal", status="open", review_required=False, review_state="none")
        seed.add(
            "human_input_requests",
            id=f"question-{state}",
            source_kind="work",
            instance_id="co-on",
            work_id=f"work-{state}",
            creator_id="ann",
            recipient_id="ben",
            purpose="information",
            question="q",
            reason="r",
            expected_response="e",
            choices=[],
            sources=[],
            state=state,
            closed_reason="resolved" if state == "closed" else None,
        )
        seed.add("agent_work_attempts", id=f"attempt-{state}", work_id=f"work-{state}", activation_id=f"a{number}", requester_id="ben", definition_revision="brief", status="succeeded", thread_id="work", request={})
        seed.add("agent_work_events", id=f"event-{state}", instance_id="co-on", work_id=f"work-{state}", actor_id="ann", actor_kind="human", operation_id=f"o{number}", action="create", request={}, result={})
    seed.add("agent_instance_memory", instance_id="co-on", epoch=1, document={"facts": ["kept"]})
    seed.add(
        "agent_configuration_proposals",
        id="proposal",
        instance_id="co-on",
        author_id="agent:co-on",
        requester_id="ann",
        thread_id="plain",
        thread_incarnation="i",
        run_id="r",
        issuer_id="i",
        call_id="c",
        base_generation=1,
        base_revision="brief",
        field="work_policy.enabled",
        proposed_value=True,
        candidate_digest="d",
    )
    seed.add(
        "telegram_bot_links",
        id="link",
        owner_user_id="ann",
        agent_kind="instance",
        agent_ref="co-on",
        bot_id=7,
        bot_username="bot",
        encrypted_token="t",
        origin="pasted",
        bind_mode="code",
        state="connected",
        health="ok",
        notices={"work": True},
        connection_id="connection",
    )


def storage(seed):
    seed.synth("files", custody="personal", owner="ann", people=("ann", "ben"), generation=9)
    for phase in ("pending", "complete", "failed"):
        seed.add("storage_space_file_operations", space_id="home-files", operation_id=phase, actor_kind="human", actor_id="ben", generation=8, phase=phase, request={"action": "put"}, result=None if phase == "pending" else {"ok": True})
    seed.operation("files", {"action": "suspend"}, phase="complete", key="before", generation=3)
    seed.synth("full", status="suspended", generation=2147483647)
    seed.operation("full", {"action": "suspend"}, generation=2147483646)
    seed.add("storage_space_file_operations", space_id="home-full", operation_id="pending", actor_kind="human", actor_id="ann", generation=2147483645, phase="pending", request={"action": "put"})
    # A person's own Space, and the company's, are no synth's Home.
    seed.space("space-of-ann", custodian="ann", people=("ann",), generation=6)
    seed.space("space-of-company", people=("ann", "ben"), generation=6)
    seed.add("storage_space_file_operations", space_id="space-of-ann", operation_id="pending", actor_kind="human", actor_id="ann", generation=6, phase="pending", request={"action": "put"})


def everything(seed):
    for revision in ("brief", "next"):
        seed.add("agent_definition_revisions", revision=revision, owner_id="ann", config={"name": revision}, soul="Text\n")
    people(seed)
    for name, custody, owner, status, granted, *_ in SYNTHS:
        seed.synth(name, custody=custody, owner=owner, status=status, people=granted, home=not (status == "provisioning" and name.startswith("my")))
    for name, custody, owner, granted, request, actor, prior, *_ in OPERATIONS:
        seed.synth(name, custody=custody, owner=owner, status="suspended", people=granted)
        seed.operation(name, request, actor=actor, prior=prior)
        seed.operation(name, {"action": "archive"}, actor="ann", prior="archived", phase="complete", key="earlier")
    for name, request, actor in DELETED:
        seed.synth(name, status="deleted", people=("ann",))
        seed.operation(name, request, actor=actor)
    storage(seed)
    conversations(seed)
    records(seed)
    seed.flush()


@pytest.fixture(scope="module")
def world(template):
    """One installation holding every case, migrated once by the bootstrap's own command."""
    database = template.copy()
    everything(Seed(database))
    if database.backend == "sqlite":
        assert database.execute("PRAGMA foreign_key_check") == [], "the starting data must be consistent"
    before = SimpleNamespace(contents=database.contents(), spaces=database.rows("storage_spaces", key="id"), instances=database.rows("agent_instances", key="id"), operations=database.rows("agent_lifecycle_operations"))
    started = datetime.now(UTC)
    with operator_lines() as lines:
        database.upgrade()
    finished = datetime.now(UTC)
    return SimpleNamespace(
        database=database,
        before=before,
        lines=lines,
        started=started,
        finished=finished,
        contents=database.contents(),
        instances=database.rows("agent_instances", key="id"),
        grants=database.rows("agent_instance_grants"),
        operations=database.rows("agent_lifecycle_operations"),
        participants=database.rows("agent_conversation_participants"),
        conversations=database.rows("agent_conversations", key="thread_id"),
        spaces=database.rows("storage_spaces", key="id"),
    )


def aware(value):
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def at_the_migration(world, value):
    return world.started <= aware(value) <= world.finished


def shared_with(world, synth):
    return {row["user_id"] for row in world.grants if row["instance_id"] == synth}


# --- owners, private or shared -------------------------------------------------


@pytest.mark.parametrize("case", SYNTHS, ids=lambda case: case[0])
def test_each_agent_becomes_private_or_shared_with_its_owner_or_none(world, case):
    """The owner stays unless released, or off on a shared synth; every row says private or shared, whatever its status."""
    name, _custody, _owner, _status, _granted, sharing, owner, previous, reason, status = case
    row = world.instances[name]
    assert (row["sharing"], row["owner_id"], row["previous_owner_id"], row["ownerless_reason"], row["status"]) == (sharing, owner, previous, reason, status)
    if reason is None:
        assert row["ownerless_since"] is None
    else:
        assert at_the_migration(world, row["ownerless_since"])


def test_every_agent_is_kept_under_its_own_identity_and_brief(world):
    """The rebuild loses no row, and nothing but the columns the upgrade names changes: no brief either."""
    changed = {"custody", "supervisor_id", "owner_id", "status", "sharing", "previous_owner_id", "ownerless_since", "ownerless_reason", "owner_since", "owner_set_by", "owner_set_how", "owner_seen_at"}
    assert set(world.instances) == set(world.before.instances)
    for name, old in world.before.instances.items():
        assert {k: v for k, v in old.items() if k not in changed} == {k: v for k, v in world.instances[name].items() if k not in changed}
    assert world.contents["agent_definition_revisions"] == world.before.contents["agent_definition_revisions"]


def test_every_owner_is_recorded_as_set_by_the_upgrade_and_already_told(world):
    """No owner is told about a synth they already had; an ownerless synth keeps the same four values."""
    for row in world.instances.values():
        assert (row["owner_set_by"], row["owner_set_how"]) == (None, "upgrade")
        assert row["owner_since"] == row["owner_seen_at"]
        assert at_the_migration(world, row["owner_since"])


def test_the_owner_and_released_people_hold_no_sharing_row_and_everybody_else_keeps_theirs(world):
    """One row means shared with this person: never the owner, never somebody whose seat is released."""
    for name, _custody, owner, _status, granted, *_ in SYNTHS:
        assert shared_with(world, name) == set(granted) - {owner, "eve", "ghost"}


def test_no_sharing_row_shows_as_new(world):
    """Every row that exists at the upgrade names nobody as sharer and counts as seen at that moment."""
    assert world.grants
    for row in world.grants:
        assert row["shared_by"] is None
        assert row["shared_at"] == row["seen_at"]
        assert at_the_migration(world, row["shared_at"])


def test_an_assistant_shared_by_a_change_the_upgrade_completes_is_shared(world):
    """The row the upgrade writes itself counts like any other, and the one it removes no longer does."""
    assert world.instances["op-grant-my"]["sharing"] == "shared"
    assert world.instances["op-grant-my-last"]["sharing"] == "private"


# --- pending changes -------------------------------------------------------------


def operation(world, name, key="operation"):
    return next(row for row in world.operations if (row["instance_id"], row["operation_id"]) == (name, key))


@pytest.mark.parametrize("case", OPERATIONS, ids=lambda case: case[0])
def test_each_pending_change_is_finished_abandoned_or_kept(world, case):
    """By its action and by whether the person who began it can still sign in."""
    name, _custody, _owner, _granted, request, actor, prior, phase, status, left = case
    row = operation(world, name)
    assert (row["phase"], row["resolved_by"]) == (phase, None if phase == "pending" else RESOLVED_BY)
    assert world.instances[name]["status"] == status
    assert shared_with(world, name) == left
    assert (row["request"], row["actor_id"]) == (request, actor)
    assert row["prior_status"] == ("suspended" if prior == "archived" else prior)


@pytest.mark.parametrize("case", DELETED, ids=lambda case: f"{case[1]['action']}-{case[1].get('permissions', '')}-{case[0]}")
def test_a_pending_change_of_a_deleted_agent_is_abandoned_and_it_stays_deleted(world, case):
    """Deletion by the operator, or with a seat, leaves pending changes behind; none may bring the agent back."""
    name, _request, _actor = case
    row = operation(world, name)
    assert (row["phase"], row["resolved_by"]) == ("abandoned", RESOLVED_BY)
    assert world.instances[name]["status"] == "deleted"
    assert world.instances[name]["owner_id"] == "ann"
    assert shared_with(world, name) == set()


def test_no_ownerless_synth_keeps_a_pending_change(world):
    """Nobody could end it, and it would hold the synth paused for the people it is shared with."""
    ownerless = {name for name, row in world.instances.items() if row["owner_id"] is None}
    assert ownerless >= {"op-ownerless", "op-ownerless-paused", "op-ownerless-deleted"}
    assert not [row for row in world.operations if row["phase"] == "pending" and row["instance_id"] in ownerless]


def test_a_kept_change_carries_the_new_generation_of_the_files_and_settled_ones_keep_theirs(world):
    """The owner can then resume or abandon it: its synth is paused, at the generation the change expects."""
    kept = [row for row in world.operations if row["phase"] == "pending" and row["instance_id"] != "full"]
    assert {row["instance_id"] for row in kept} == {"op-unknown", "op-suspend-on", "op-restore-on", "op-delete-on", "op-default", "op-default-own"}
    for row in kept:
        assert row["home_generation"] == world.spaces[row["home_id"]]["generation"] == 5
        instance = world.instances[row["instance_id"]]
        assert (instance["status"], instance["generation"]) == ("suspended", row["generation"] + 1)
    assert {row["home_generation"] for row in world.operations if row["phase"] != "pending"} == {3, 4}


def test_changes_settled_before_the_upgrade_keep_their_outcome(world):
    """Only the retired status disappears from them."""
    for name, *_ in OPERATIONS:
        row = operation(world, name, "earlier")
        assert (row["phase"], row["resolved_by"], row["prior_status"], row["home_generation"]) == ("complete", "ann", "suspended", 4)


# --- Homes ------------------------------------------------------------------------


def test_every_home_belongs_to_the_company_and_no_person_holds_a_right_on_it(world):
    """The synth's own principal keeps its grant, unchanged."""
    homes = {row["home_id"] for row in world.instances.values() if row["home_id"]}
    assert {world.before.spaces[home]["custody_kind"] for home in homes} == {"personal", "company"}
    grants = world.database.rows("storage_space_grants")
    for home in homes:
        row = world.spaces[home]
        assert (row["custody_kind"], row["custodian_kind"], row["custodian_id"]) == ("company", None, None)
        assert [(g["principal_kind"], g["subject_id"], g["permissions"]) for g in grants if g["space_id"] == home] == [("nonhuman", "agent:" + home.removeprefix("home-"), 7)]


def test_every_home_advances_once_with_one_record_of_it_deleted_ones_included(world):
    """A run or a file change admitted before the upgrade no longer matches."""
    events = [row for row in world.database.rows("storage_space_events") if row["action"] == "synth-upgrade"]
    homes = {row["home_id"] for row in world.instances.values() if row["home_id"]} - {"home-full"}
    assert Counter(row["space_id"] for row in events) == Counter(homes)
    assert {name for name, row in world.instances.items() if row["status"] == "deleted"} <= {home.removeprefix("home-") for home in homes}
    for row in events:
        assert row["generation"] == world.spaces[row["space_id"]]["generation"] == world.before.spaces[row["space_id"]]["generation"] + 1
        assert (row["actor_kind"], row["actor_id"], row["details"]) == ("nonhuman", RESOLVED_BY, {})
        assert at_the_migration(world, row["created_at"])


def test_a_home_whose_counter_is_exhausted_does_not_stop_the_upgrade(world):
    """Its people still lose their rights on it; its counter, its events and what is pending on it stay."""
    assert world.spaces["home-full"]["generation"] == 2147483647
    assert world.spaces["home-full"]["custody_kind"] == "company"
    assert [row["principal_kind"] for row in world.database.rows("storage_space_grants", space_id="home-full")] == ["nonhuman"]
    assert [row["action"] for row in world.database.rows("storage_space_events", space_id="home-full")] == ["create"]
    assert [row["generation"] for row in world.database.rows("storage_space_file_operations", space_id="home-full")] == [2147483645]
    row = operation(world, "full")
    assert (row["phase"], row["home_generation"]) == ("pending", 2147483646)


def test_a_file_change_left_pending_carries_the_new_generation(world):
    """So that it can be accepted afterwards; a settled one keeps what it was settled at."""
    rows = {row["operation_id"]: row["generation"] for row in world.database.rows("storage_space_file_operations", space_id="home-files")}
    assert rows == {"pending": world.spaces["home-files"]["generation"], "complete": 8, "failed": 8}
    assert world.spaces["home-files"]["generation"] == 10


def test_spaces_that_are_no_home_are_left_alone(world):
    """A person's own Space keeps its custodian, grants, generation and pending file change."""
    for name in ("space-of-ann", "space-of-company"):
        assert world.spaces[name] == world.before.spaces[name]
        assert len(world.database.rows("storage_space_grants", space_id=name)) == (1 if name == "space-of-ann" else 2)
    assert [row["generation"] for row in world.database.rows("storage_space_file_operations", space_id="space-of-ann")] == [6]


# --- conversations -------------------------------------------------------------------


@pytest.mark.parametrize(("thread", "kind"), KINDS.items())
def test_telegram_conversations_are_told_from_every_other_one(world, thread, kind):
    """By the link's own conversation, or by the marker Telegram's threads carry, Start work's included."""
    row = world.conversations[thread]
    assert (row["kind"], row["work_id"]) == (kind, None)


@pytest.mark.parametrize("thread", KINDS)
def test_participants_are_the_starter_and_the_writers_who_still_have_access(world, thread):
    """Reservations, assignment attempts, automatic follow-ups and released people make nobody a participant."""
    assert {row["user_id"] for row in world.participants if row["thread_id"] == thread} == PARTICIPANTS.get(thread, set())


def test_a_conversation_of_released_people_has_no_participant_row(world):
    """Which is what keeps it from being removed as a conversation everybody left."""
    for thread in ("all-gone", "telegram-gone"):
        assert thread in world.conversations
        assert not [row for row in world.participants if row["thread_id"] == thread]


def test_participants_were_added_when_they_started_or_first_wrote(world):
    """Nobody added them and nobody has left; a thread without its record counts from the upgrade."""
    added = {(row["thread_id"], row["user_id"]): aware(row["added_at"]) for row in world.participants}
    assert {(row["added_by"], row["left_at"]) for row in world.participants} == {(None, None)}
    assert added["plain", "ben"] == EARLIER - timedelta(days=1)
    assert added["plain", "ann"] == EARLIER + timedelta(minutes=10)
    assert added["plain", "fay"] == EARLIER + timedelta(minutes=61)
    assert added["owner-off", "cat"] == EARLIER + timedelta(minutes=5)
    assert at_the_migration(world, added["tombstone", "ann"])


def test_the_starter_keeps_the_pin_and_archive_the_thread_held_and_everybody_else_starts_with_neither(world):
    """Only a stored true counts; the thread keeps its stored keys, which are not read again."""
    marks = {(row["thread_id"], row["user_id"]): (bool(row["pinned"]), bool(row["archived"])) for row in world.participants}
    assert {key for key, value in marks.items() if any(value)} == {("plain", "ben"), ("former-colleague", "ben")}
    assert marks["plain", "ben"] == (True, False) and marks["former-colleague", "ben"] == (False, True)
    assert marks["plain", "ann"] == marks["former-colleague", "ann"] == (False, False)
    stored = {row["thread_id"]: row["metadata_json"] for row in world.database.rows("threads_meta")}["plain"]
    assert (json.loads(stored) if isinstance(stored, str) else stored) == {"deerflow_pinned": True, "deerflow_archived": "true"}


def test_stored_times_have_the_form_the_product_writes(world):
    """SQLite stores text, and orders by it: the upgrade's own times must sort with the product's."""
    if world.database.backend != "sqlite":
        pytest.skip("PostgreSQL stores a typed time")
    form = re.compile(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{6}")
    for table, column in (("agent_instances", "owner_since"), ("agent_instance_grants", "shared_at"), ("agent_conversation_participants", "added_at"), ("storage_space_events", "created_at")):
        for (value,) in world.database.execute(f"SELECT {column} FROM {table}"):
            assert form.fullmatch(value), (table, value)


# --- what else changes, and what does not ------------------------------------------------


def test_every_open_question_goes_to_the_owner(world):
    """A closed one keeps the person it was put to."""
    assert {row["id"]: row["recipient_id"] for row in world.database.rows("human_input_requests")} == {"question-pending": None, "question-answered": None, "question-closed": "ben"}


def test_nothing_else_changes(world):
    """Accounts, memory, proposals, assignments, Telegram, conversations' own records and runs keep every byte."""
    changed = {
        "alembic_version",
        "agent_instances",
        "agent_instance_grants",
        "agent_conversations",
        "agent_conversation_participants",
        "agent_lifecycle_operations",
        "agent_protected_contexts",
        "synth_library_entries",
        "human_input_requests",
        "storage_spaces",
        "storage_space_grants",
        "storage_space_events",
        "storage_space_file_operations",
    }
    assert set(world.before.contents) - set(world.contents) == {"agent_protected_contexts"}
    assert set(world.contents) - set(world.before.contents) == {"agent_conversation_participants", "synth_library_entries"}
    for table in set(world.contents) - changed:
        assert world.contents[table] == world.before.contents[table], table
    for table in ("agent_instance_memory", "agent_configuration_proposals", "agent_work", "agent_work_attempts", "agent_work_events", "telegram_bot_links", "users", "disabled_identities", "runs", "threads_meta"):
        assert world.contents[table], f"{table} must hold data for this to mean anything"
    for table in ("agent_instances", "agent_conversations", "agent_lifecycle_operations", "human_input_requests", "storage_spaces", "storage_space_file_operations"):
        assert len(world.contents[table]) == len(world.before.contents[table]), table
    assert world.contents["synth_library_entries"] == []
    assert world.contents["alembic_version"] == [repr((REVISION,))]


def test_the_operators_line_counts_what_the_upgrade_made(world):
    """One line, on the product's logger, whose numbers the finished database bears out."""
    (line,) = [line for line in world.lines if line.startswith("agents: ")]
    synths = [row for row in world.instances.values() if row["status"] != "deleted"]
    ownerless = [row for row in synths if row["owner_id"] is None]
    living = {row["id"] for row in synths}
    alone = [row for row in ownerless if not shared_with(world, row["id"])]
    given = {row["thread_id"] for row in world.participants}
    telegram = [thread for thread in given if world.conversations[thread]["kind"] == "telegram"]
    were_pending = {(row["instance_id"], row["operation_id"]) for row in world.before.operations if row["phase"] == "pending"}
    phases = Counter(row["phase"] for row in world.operations if (row["instance_id"], row["operation_id"]) in were_pending)
    assert len(alone) > 1 and telegram and all(phases.values())
    assert line == (
        f"agents: upgrade to synths applied (0059_synths): {len(synths)} synths, "
        f"{sum(row['sharing'] == 'private' for row in synths)} private and {sum(row['sharing'] == 'shared' for row in synths)} shared; "
        f"{len(synths) - len(ownerless)} with an owner, {len(ownerless)} without; "
        f"{len(alone)} synths without an owner are shared with nobody (give them an owner with ai assign-owner, or remove them with ai delete); "
        f"{sum(row['instance_id'] in living for row in world.grants)} people kept access; "
        f"{len(given)} conversations given participants, {len(telegram)} of them Telegram; "
        f"pending changes: {phases['complete']} completed, {phases['abandoned']} abandoned, {phases['pending']} kept"
    )


# --- schema --------------------------------------------------------------------------------

COLUMNS = {
    "agent_instances": "id principal_id name owner_id creator_id definition_revision home_id status generation creation_id creation_request created_at updated_at "
    "sharing previous_owner_id ownerless_since ownerless_reason owner_since owner_set_by owner_set_how owner_seen_at",
    "agent_instance_grants": "instance_id user_id shared_by shared_at seen_at",
    "agent_conversations": "thread_id instance_id requester_id creation_id kind work_id",
    "agent_conversation_participants": "thread_id user_id added_by added_at left_at pinned archived",
    "synth_library_entries": "instance_id path saved_by saved_at source_kind source_id",
    "agent_lifecycle_operations": "instance_id operation_id actor_id generation home_generation home_id request attachment_ids phase prior_status resolved_by",
}
NULLABLE = {
    "agent_instances": "owner_id home_id previous_owner_id ownerless_since ownerless_reason owner_set_by owner_seen_at",
    "agent_instance_grants": "shared_by seen_at",
    "agent_conversations": "work_id",
    "agent_conversation_participants": "added_by left_at",
    "synth_library_entries": "source_id",
    "agent_lifecycle_operations": "resolved_by",
}
CHECKS = {
    "agent_instances": "ck_agent_instances_generation ck_agent_instances_home ck_agent_instances_owner_set_how ck_agent_instances_ownerless ck_agent_instances_principal ck_agent_instances_sharing ck_agent_instances_status",
    "agent_instance_grants": "",
    "agent_conversations": "ck_agent_conversations_kind",
    "agent_conversation_participants": "",
    "synth_library_entries": "ck_synth_library_entries_source",
    "agent_lifecycle_operations": "ck_agent_lifecycle_generation ck_agent_lifecycle_phase ck_agent_lifecycle_prior_status",
}
UNIQUES = {
    "agent_instances": {"uq_agent_instances_creation": ["creator_id", "creation_id"], "uq_agent_instances_home": ["home_id"], "uq_agent_instances_principal": ["principal_id"]},
    "agent_conversations": {"uq_agent_conversations_creation": ["requester_id", "creation_id"], "uq_agent_conversations_work": ["work_id"]},
}
INDEXES = {
    "agent_instances": {"ix_agent_instances_owner": ["owner_id", "status"], "ix_agent_instances_ownerless": ["ownerless_since", "id"]},
    "agent_instance_grants": {"ix_agent_instance_grants_user": ["user_id", "instance_id"]},
    "agent_conversations": {"ix_agent_conversations_instance_id": ["instance_id"]},
    "agent_conversation_participants": {"ix_agent_conversation_participants_user": ["user_id", "left_at", "thread_id"]},
}
KEYS = {
    "agent_instances": (["id"], {"definition_revision": "agent_definition_revisions", "home_id": "storage_spaces"}),
    "agent_instance_grants": (["instance_id", "user_id"], {"instance_id": "agent_instances"}),
    "agent_conversations": (["thread_id"], {"instance_id": "agent_instances", "work_id": "agent_work"}),
    "agent_conversation_participants": (["thread_id", "user_id"], {"thread_id": "agent_conversations"}),
    "synth_library_entries": (["instance_id", "path"], {"instance_id": "agent_instances"}),
    "agent_lifecycle_operations": (["instance_id", "operation_id"], {"instance_id": "agent_instances", "home_id": "storage_spaces"}),
}


@pytest.mark.parametrize("table", COLUMNS)
def test_the_schema_has_exactly_the_stated_columns_constraints_and_indexes(world, table):
    """Names, order and nullability; PostgreSQL's own key names are the ones a fresh table gets."""

    def read(connection):
        inspector = sa.inspect(connection)
        return SimpleNamespace(
            columns=inspector.get_columns(table),
            checks=inspector.get_check_constraints(table),
            uniques=inspector.get_unique_constraints(table),
            indexes=[i for i in inspector.get_indexes(table) if not i.get("duplicates_constraint")],
            primary=inspector.get_pk_constraint(table),
            foreign=inspector.get_foreign_keys(table),
        )

    shape = world.database.run(read)
    assert [c["name"] for c in shape.columns] == COLUMNS[table].split()
    assert sorted(c["name"] for c in shape.columns if c["nullable"]) == sorted(NULLABLE[table].split())
    assert {c["default"] for c in shape.columns} == {None}
    assert sorted(c["name"] for c in shape.checks) == CHECKS[table].split()
    assert {u["name"]: u["column_names"] for u in shape.uniques} == UNIQUES.get(table, {})
    assert {i["name"]: i["column_names"] for i in shape.indexes} == INDEXES.get(table, {})
    assert not any(i["unique"] for i in shape.indexes)
    primary, foreign = KEYS[table]
    assert shape.primary["constrained_columns"] == primary
    assert {f["constrained_columns"][0]: f["referred_table"] for f in shape.foreign} == foreign
    if world.database.backend == "postgres":
        assert shape.primary["name"] == f"{table}_pkey"
        assert {f["name"] for f in shape.foreign} == {f"{table}_{column}_fkey" for column in foreign}


def test_every_reference_to_a_rebuilt_table_still_holds(world):
    """Tables that reference the agents and conversations name them still, and nothing dangles."""

    def read(connection):
        inspector = sa.inspect(connection)
        return {(name, f["referred_table"]) for name in inspector.get_table_names() for f in inspector.get_foreign_keys(name)}

    references = world.database.run(read)
    assert not [pair for pair in references if pair[1].startswith("_alembic")]
    for table in "agent_instance_grants agent_conversations agent_instance_memory agent_lifecycle_operations agent_work agent_work_events human_input_requests human_input_events agent_configuration_proposals synth_library_entries".split():
        assert (table, "agent_instances") in references
    assert ("agent_conversation_participants", "agent_conversations") in references
    if world.database.backend == "sqlite":
        assert world.database.execute("PRAGMA foreign_key_check") == []
        assert world.database.execute("PRAGMA integrity_check") == [("ok",)]
        assert not [name for name in world.contents if name.startswith("_alembic_tmp")]


INSTANCE = "UPDATE agent_instances SET {} WHERE id = 'co-on'"
REFUSED = [
    ("an owner beside an ownerless reason", INSTANCE.format("ownerless_reason = 'account-off'"), "ck_agent_instances_ownerless"),
    ("an owner beside a previous owner", INSTANCE.format("previous_owner_id = 'ben'"), "ck_agent_instances_ownerless"),
    ("no owner and nothing that says why", INSTANCE.format("owner_id = NULL"), "ck_agent_instances_ownerless"),
    ("an unknown reason", "UPDATE agent_instances SET ownerless_reason = 'gone' WHERE id = 'co-off'", "ck_agent_instances_ownerless"),
    ("a private synth in use without an owner", "UPDATE agent_instances SET sharing = 'private' WHERE id = 'co-off'", "ck_agent_instances_ownerless"),
    ("a private paused synth without an owner", "UPDATE agent_instances SET sharing = 'private' WHERE id = 'co-off-shared'", "ck_agent_instances_ownerless"),
    ("neither private nor shared", INSTANCE.format("sharing = 'company'"), "ck_agent_instances_sharing"),
    ("an unknown way an owner was set", INSTANCE.format("owner_set_how = 'found'"), "ck_agent_instances_owner_set_how"),
    ("the retired status", INSTANCE.format("status = 'archived'"), "ck_agent_instances_status"),
    ("the retired status to go back to", "UPDATE agent_lifecycle_operations SET prior_status = 'archived' WHERE instance_id = 'op-archive'", "ck_agent_lifecycle_prior_status"),
    ("an unknown kind of conversation", "UPDATE agent_conversations SET kind = 'slack' WHERE thread_id = 'plain'", "ck_agent_conversations_kind"),
    ("an assignment's conversation without its assignment", "UPDATE agent_conversations SET kind = 'assignment' WHERE thread_id = 'plain'", "ck_agent_conversations_kind"),
    ("an assignment on an ordinary conversation", "UPDATE agent_conversations SET work_id = 'work-pending' WHERE thread_id = 'plain'", "ck_agent_conversations_kind"),
    ("two conversations of one assignment", "UPDATE agent_conversations SET kind = 'assignment', work_id = 'work-pending' WHERE thread_id IN ('plain', 'work')", "uq_agent_conversations_work|agent_conversations.work_id"),
    (
        "an unknown origin of a library file",
        "INSERT INTO synth_library_entries (instance_id, path, saved_by, saved_at, source_kind) VALUES ('co-on', 'a', 'ann', CURRENT_TIMESTAMP, 'mail')",
        "ck_synth_library_entries_source",
    ),
    (
        "a conversation's library file without its conversation",
        "INSERT INTO synth_library_entries (instance_id, path, saved_by, saved_at, source_kind) VALUES ('co-on', 'a', 'ann', CURRENT_TIMESTAMP, 'conversation')",
        "ck_synth_library_entries_source",
    ),
]


@pytest.mark.parametrize(("what", "statement", "constraint"), REFUSED, ids=[case[0] for case in REFUSED])
def test_the_new_checks_refuse(world, what, statement, constraint):
    """Each of these states has no meaning, so the database itself does not hold it."""
    with pytest.raises(sa.exc.IntegrityError, match=constraint):
        world.database.write(statement)


def test_the_new_checks_allow_what_the_product_will_write(world, template):
    """Each stated value is accepted, an ownerless deleted private synth included."""
    if template.backend == "postgres":
        asyncio.run(world.database.engine.dispose())
    database = template.copy(world.database)
    for how in ("created", "upgrade", "hand-over", "assigned", "changed", "returned"):
        database.write("UPDATE agent_instances SET owner_set_how = :how WHERE id = 'co-on'", {"how": how})
    database.write("UPDATE agent_instances SET status = 'deleted' WHERE id = 'co-off'")
    database.write("UPDATE agent_instances SET sharing = 'private' WHERE id = 'co-off'")
    database.write("UPDATE agent_conversations SET kind = 'assignment', work_id = 'work-pending' WHERE thread_id = 'work'")
    for number, (kind, source) in enumerate([("conversation", "plain"), ("assignment", "work-pending"), ("upload", None), ("before-upgrade", None)]):
        database.write(
            "INSERT INTO synth_library_entries (instance_id, path, saved_by, saved_at, source_kind, source_id) VALUES ('co-on', :path, 'ann', CURRENT_TIMESTAMP, :kind, :source)",
            {"path": f"file-{number}", "kind": kind, "source": source},
        )


# --- all or nothing, once ---------------------------------------------------------------------


def small(seed, *, alone=True):
    """One of each, so that every statement of the revision runs."""
    seed.add("agent_definition_revisions", revision="brief", owner_id="ann", config={}, soul="")
    people(seed)
    seed.synth("one", owner="cat", people=("cat",) if alone else ("cat", "ben"))
    seed.synth("two", custody="personal", owner="ann", people=("ann", "ben"))
    seed.operation("two", {"action": "grant", "member_id": "ivy", "permissions": 1}, prior="archived")
    seed.synth("three", owner="ann", people=("ann", "ben"), status="suspended")
    seed.operation("three", {"action": "suspend"})
    seed.conversation("thread", "two", "ann", metadata=TELEGRAM)
    seed.conversation("other", "two", "ann")
    seed.run("other", "ben")
    seed.add("agent_protected_contexts", thread_id="other")
    seed.add("storage_space_file_operations", space_id="home-two", operation_id="pending", actor_kind="human", actor_id="ann", generation=4, phase="pending", request={})
    seed.add("agent_work", id="work", instance_id="two", creator_id="ann", objective="o", success_criteria="s", definition_revision="brief", priority="normal", status="open", review_required=False, review_state="none")
    seed.add(
        "human_input_requests",
        id="question",
        source_kind="work",
        instance_id="two",
        work_id="work",
        creator_id="ann",
        recipient_id="ben",
        purpose="information",
        question="q",
        reason="r",
        expected_response="e",
        choices=[],
        sources=[],
        state="pending",
    )
    seed.flush()


@pytest.fixture(scope="module")
def ready(template):
    """A small installation at the preceding revision, to be copied."""
    database = template.copy()
    small(Seed(database))
    return database


def migrated_once(database, expected_revision=REVISION):
    assert database.version() == [(expected_revision,)]
    assert {row["generation"] for row in database.rows("storage_spaces")} == {5}
    assert Counter(row["space_id"] for row in database.rows("storage_space_events") if row["action"] == "synth-upgrade") == Counter(["home-one", "home-two", "home-three"])
    assert {row["id"]: (row["sharing"], row["owner_id"], row["ownerless_reason"], row["status"]) for row in database.rows("agent_instances")} == {
        "one": ("shared", None, "account-off", "active"),
        "two": ("shared", "ann", None, "suspended"),
        "three": ("shared", "ann", None, "suspended"),
    }
    assert {(row["thread_id"], row["user_id"]) for row in database.rows("agent_conversation_participants")} == {("thread", "ann"), ("other", "ann"), ("other", "ben")}
    if database.backend == "sqlite":
        assert database.execute("PRAGMA foreign_key_check") == []


def schema(database):
    if database.backend == "sqlite":
        return sorted(database.execute("SELECT type, name, sql FROM sqlite_master WHERE sql IS NOT NULL"))

    def read(connection):
        inspector = sa.inspect(connection)
        return {
            name: (
                sorted((c["name"], str(c["type"]), c["nullable"]) for c in inspector.get_columns(name)),
                sorted((c["name"], c["sqltext"]) for c in inspector.get_check_constraints(name)),
                sorted((u["name"], u["column_names"]) for u in inspector.get_unique_constraints(name)),
                sorted((i["name"], i["column_names"]) for i in inspector.get_indexes(name)),
                sorted((f["name"], f["referred_table"]) for f in inspector.get_foreign_keys(name)),
            )
            for name in inspector.get_table_names()
        }

    return database.run(read)


class Injected(Exception):
    pass


@contextmanager
def statements(act):
    """Call ``act(number, sql)`` before each statement of the revision itself."""
    seen = []
    active = [False]

    def listen(_connection, _cursor, statement, _parameters, _context, _many):
        if "UPDATE agent_instances SET generation = generation" in statement or statement.startswith("LOCK TABLE"):
            active[0] = True
        if active[0] and not statement.lstrip().startswith(("SELECT", "PRAGMA")):
            seen.append(statement)
            act(len(seen), statement)

    sa.event.listen(Engine, "before_cursor_execute", listen)
    try:
        yield seen
    finally:
        sa.event.remove(Engine, "before_cursor_execute", listen)


def test_a_failure_at_any_statement_leaves_the_old_schema_and_the_next_start_migrates_once(template, ready):
    """Every change of the revision, the version stamp included, is one transaction, announced only when it commits."""
    asyncio.run(ready.engine.dispose())
    with statements(lambda _number, _sql: None) as seen:
        template.copy(ready).upgrade()
    total = len(seen)
    assert total > 60 and seen[-1].lstrip().startswith("UPDATE alembic_version")

    before, shape = ready.contents(), schema(ready)
    database = template.copy(ready)
    # PostgreSQL's transaction is the server's own; sample it. SQLite's is made here.
    points = range(1, total + 1) if template.backend == "sqlite" else [*range(1, total, 12), total]
    with operator_lines() as lines:
        for point in points:

            def fail(number, _sql, point=point):
                if number == point:
                    raise Injected

            with statements(fail), pytest.raises(Injected):
                database.upgrade()
            assert database.version() == [(PREVIOUS,)], seen[point - 1]
            assert schema(database) == shape, seen[point - 1]
            assert database.contents() == before, seen[point - 1]
        assert lines == []
        database.upgrade()
        assert len(lines) == 1
    migrated_once(database)


def test_a_failure_inside_the_database_in_the_last_step_leaves_the_old_schema(template, ready):
    """Not only a failure of the caller: one the database itself raises."""
    asyncio.run(ready.engine.dispose())
    database = template.copy(ready)
    if database.backend == "sqlite":
        database.write("CREATE TRIGGER stop BEFORE UPDATE ON human_input_requests BEGIN SELECT RAISE(ABORT, 'stopped'); END")
        drop = "DROP TRIGGER stop"
    else:
        database.write("CREATE FUNCTION stop() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'stopped'; END $$")
        database.write("CREATE TRIGGER stop BEFORE UPDATE ON human_input_requests FOR EACH ROW EXECUTE FUNCTION stop()")
        drop = "DROP TRIGGER stop ON human_input_requests"
    before, shape = database.contents(), schema(database)
    with pytest.raises(sa.exc.DBAPIError, match="stopped"):
        database.upgrade()
    assert (database.version(), database.contents(), schema(database)) == ([(PREVIOUS,)], before, shape)
    database.write(drop)
    database.upgrade()
    migrated_once(database)


CRASH = """
import os, sys
import sqlalchemy as sa
from alembic import command
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import create_async_engine
from deerflow.persistence import bootstrap

@sa.event.listens_for(Engine, "after_cursor_execute")
def crash(connection, cursor, statement, parameters, context, many):
    if statement.startswith(sys.argv[2]):
        os._exit(9)

command.upgrade(bootstrap._get_alembic_config(create_async_engine(sys.argv[1])), "0059_synths")
"""


@pytest.mark.parametrize("statement", ["ALTER TABLE _alembic_tmp_agent_conversations", "UPDATE alembic_version"])
def test_a_process_that_dies_midway_leaves_the_old_schema_and_the_next_start_migrates_once(template, ready, statement):
    """Nothing rolls back on purpose here: the database file alone recovers."""
    if template.backend != "sqlite":
        pytest.skip("PostgreSQL ends the transaction of a connection that dies")
    database = template.copy(ready)
    before, shape = ready.contents(), schema(ready)
    died = subprocess.run([sys.executable, "-c", CRASH, database.url, statement], env={**os.environ, "PYTHONPATH": os.pathsep.join(path for path in sys.path if path)}, capture_output=True, text=True, check=False)
    assert died.returncode == 9, died.stderr
    assert (database.version(), database.contents(), schema(database)) == ([(PREVIOUS,)], before, shape)
    database.upgrade()
    migrated_once(database)


#: The order in which releasing a seat reads and locks, in the release before this one.
RELEASE_SEAT = [
    "SELECT id FROM agent_instances WHERE custody = 'personal' AND owner_id = 'ann'",
    "SELECT id FROM storage_spaces WHERE id = 'home-two' FOR UPDATE",
    "SELECT id FROM agent_instances WHERE id = 'two' FOR UPDATE",
    "SELECT id FROM users WHERE id = 'ann' FOR UPDATE",
    "SELECT subject FROM disabled_identities WHERE subject = 'ann' FOR UPDATE",
    "UPDATE users SET needs_setup = true WHERE id = 'ann'",
    "SELECT user_id FROM agent_instance_grants WHERE instance_id = 'two'",
    "UPDATE agent_instances SET name = 'renamed' WHERE id = 'two'",
    "UPDATE storage_spaces SET name = 'renamed' WHERE id = 'home-two'",
]


@pytest.mark.parametrize("started", range(1, len(RELEASE_SEAT) + 1))
def test_a_seat_release_in_flight_and_the_upgrade_both_finish(template, ready, started):
    """Wherever the command stands when the upgrade starts, it ends first and neither deadlocks."""
    if template.backend != "postgres":
        pytest.skip("SQLite has one writer")
    asyncio.run(ready.engine.dispose())
    database = template.copy(ready)

    async def release_during_the_upgrade(lines):
        async with database.engine.connect() as command_:
            await command_.execute(sa.text("SET LOCAL lock_timeout = '10s'"))
            for statement in RELEASE_SEAT[:started]:
                await command_.execute(sa.text(statement))
            upgrade = asyncio.create_task(asyncio.to_thread(database.upgrade))
            for _ in range(600):
                if any("waiting" in line for line in lines) or upgrade.done():
                    break
                await asyncio.sleep(0.05)
            assert not upgrade.done()
            for statement in RELEASE_SEAT[started:]:
                await command_.execute(sa.text(statement))
            await command_.commit()
            await upgrade

    with operator_lines() as lines:
        asyncio.run(release_during_the_upgrade(lines))
    migrated_once(database)
    assert database.rows("agent_instances", key="id")["two"]["name"] == "renamed"


@pytest.mark.parametrize(
    "command_",
    [
        "INSERT INTO disabled_identities (issuer, subject, disabled_at) VALUES ('urn:hartmesh:local-account', 'ben', CURRENT_TIMESTAMP)",
        "UPDATE users SET released_at = CURRENT_TIMESTAMP WHERE id = 'ben'",
        "UPDATE storage_spaces SET generation = generation + 1 WHERE id = 'home-two'",
        "INSERT INTO agent_instance_grants (instance_id, user_id) VALUES ('two', 'kim')",
    ],
)
def test_nothing_the_upgrade_decides_on_changes_before_it_commits(template, ready, command_):
    """An account turned off after the people were read would leave its synths with an owner who is off."""
    asyncio.run(ready.engine.dispose())
    database = template.copy(ready)
    refused = []

    async def attempt():
        other = create_async_engine(database.url, poolclass=NullPool, **({"connect_args": {"timeout": 0.1}} if database.backend == "sqlite" else {}))
        async with other.connect() as connection:
            if database.backend == "postgres":
                await connection.execute(sa.text("SET LOCAL lock_timeout = '200ms'"))
            try:
                await connection.execute(sa.text(command_))
                await connection.commit()
            except sa.exc.DBAPIError as error:
                refused.append(str(error.orig))

    def try_meanwhile(_number, statement):
        if statement.startswith("UPDATE human_input_requests"):
            thread = threading.Thread(target=lambda: asyncio.run(attempt()))
            thread.start()
            thread.join()

    with statements(try_meanwhile):
        database.upgrade()
    assert len(refused) == 1 and re.search("lock timeout|database is locked", refused[0]), refused
    migrated_once(database)


def apply(database, direction):
    """Run the revision on a connection of its own, as a second process would enter it."""
    module = import_module(f"deerflow.persistence.migrations.versions.{REVISION}")

    def work(connection):
        with Operations.context(MigrationContext.configure(connection)):
            getattr(module, direction)()

    database.run(work)


def test_entering_the_revision_again_changes_nothing(template, ready):
    """A second process chose the revision before the first one finished it."""
    asyncio.run(ready.engine.dispose())
    database = template.copy(ready)
    database.upgrade()
    after, shape = database.contents(), schema(database)
    with operator_lines() as lines:
        apply(database, "upgrade")
    assert (database.contents(), schema(database), lines) == (after, shape, [])
    database.upgrade("head")
    migrated_once(database, bootstrap._get_head_revision())


def test_an_upgrade_that_was_rolled_back_is_never_announced(template, ready):
    """Not by a later commit of the same connection either."""
    module = import_module(f"deerflow.persistence.migrations.versions.{REVISION}")
    asyncio.run(ready.engine.dispose())
    database = template.copy(ready)

    def work(connection):
        with Operations.context(MigrationContext.configure(connection)):
            module.upgrade()
        connection.rollback()
        connection.execute(sa.text("UPDATE users SET needs_setup = true WHERE id = 'ann'"))
        connection.commit()

    async def body():
        async with database.engine.connect() as connection:
            await connection.run_sync(work)

    with operator_lines() as lines:
        asyncio.run(body())
    assert lines == []
    assert database.version() == [(PREVIOUS,)]
    assert "custody" in database.rows("agent_instances")[0]


@pytest.mark.parametrize(
    ("drift", "said"),
    [
        ("ALTER TABLE agent_instances ADD COLUMN note TEXT", "agent_instances: unexpected column note TEXT"),
        ("ALTER TABLE agent_instances ADD COLUMN sharing VARCHAR(16)", "agent_instances: unexpected column sharing VARCHAR(16)"),
        ("ALTER TABLE agent_conversations ADD COLUMN kind VARCHAR(16)", "agent_conversations: unexpected column kind VARCHAR(16)"),
        ("ALTER TABLE agent_instance_grants ADD COLUMN seen_at VARCHAR(16)", "agent_instance_grants: unexpected column seen_at VARCHAR(16)"),
        ("ALTER TABLE agent_lifecycle_operations ADD COLUMN note TEXT", "agent_lifecycle_operations: unexpected column note TEXT"),
        ("DROP TABLE agent_protected_contexts", "agent_protected_contexts: missing table"),
        ("CREATE TABLE synth_library_entries (instance_id VARCHAR(32))", "synth_library_entries: missing column"),
    ],
)
def test_an_unexpected_schema_is_refused_before_anything_changes(template, ready, drift, said):
    """Rebuilding a table copies only what the revision knows; the refusal names what it found."""
    asyncio.run(ready.engine.dispose())
    database = template.copy(ready)
    database.write(drift)
    refused_whole(database, said)


def refused_whole(database, *said):
    before, shape = database.contents(), schema(database)
    with pytest.raises(RuntimeError, match="Incompatible agent schema") as refusal:
        database.upgrade()
    for text in said:
        assert text in str(refusal.value)
    assert (database.version(), database.contents(), schema(database)) == ([(PREVIOUS,)], before, shape)


def redefine(database, table, old, new):
    """SQLite: the same rows under a definition that differs in one place."""

    def work(connection):
        definitions = [row[0] for row in connection.execute(sa.text("SELECT sql FROM sqlite_master WHERE tbl_name = :table AND sql IS NOT NULL ORDER BY type = 'index'"), {"table": table})]
        assert old in definitions[0], definitions[0]
        connection.exec_driver_sql(f"ALTER TABLE {table} RENAME TO replaced")
        connection.exec_driver_sql(definitions[0].replace(old, new))
        connection.exec_driver_sql(f"INSERT INTO {table} SELECT * FROM replaced")
        connection.exec_driver_sql("DROP TABLE replaced")
        for definition in definitions[1:]:
            connection.exec_driver_sql(definition)

    database.run(work)


DRIFTS = {
    "check": (
        ("agent_instances", "ck_agent_instances_home", "ck_agent_instances_house"),
        ["ALTER TABLE agent_instances RENAME CONSTRAINT ck_agent_instances_home TO ck_agent_instances_house"],
        ["missing check ck_agent_instances_home", "unexpected check ck_agent_instances_house"],
    ),
    "unique": (
        ("agent_conversations", "UNIQUE (requester_id, creation_id)", "UNIQUE (creation_id, requester_id)"),
        [
            "ALTER TABLE agent_conversations DROP CONSTRAINT uq_agent_conversations_creation",
            "ALTER TABLE agent_conversations ADD CONSTRAINT uq_agent_conversations_creation UNIQUE (creation_id, requester_id)",
        ],
        ["missing unique constraint uq_agent_conversations_creation (requester_id, creation_id)", "unexpected unique constraint uq_agent_conversations_creation (creation_id, requester_id)"],
    ),
    "foreign": (
        ("agent_lifecycle_operations", "FOREIGN KEY(instance_id) REFERENCES agent_instances (id)", "FOREIGN KEY(instance_id) REFERENCES agent_instances (id) ON DELETE CASCADE"),
        [
            "ALTER TABLE agent_lifecycle_operations DROP CONSTRAINT agent_lifecycle_operations_instance_id_fkey",
            "ALTER TABLE agent_lifecycle_operations ADD FOREIGN KEY (instance_id) REFERENCES agent_instances (id) ON DELETE CASCADE",
        ],
        ["missing foreign key (instance_id) -> agent_instances (id) ON DELETE NO ACTION", "unexpected foreign key (instance_id) -> agent_instances (id) ON DELETE CASCADE"],
    ),
    "primary": (
        ("agent_instance_grants", "PRIMARY KEY (instance_id, user_id)", "PRIMARY KEY (user_id, instance_id)"),
        ["ALTER TABLE agent_instance_grants DROP CONSTRAINT agent_instance_grants_pkey", "ALTER TABLE agent_instance_grants ADD PRIMARY KEY (user_id, instance_id)"],
        ["missing primary key instance_id, user_id", "unexpected primary key user_id, instance_id"],
    ),
    "column": (
        ("agent_instances", "name VARCHAR(128) NOT NULL", "name VARCHAR(128)"),
        ["ALTER TABLE agent_instances ALTER COLUMN name DROP NOT NULL"],
        ["missing column name VARCHAR(128) NOT NULL", "unexpected column name VARCHAR(128)"],
    ),
}


@pytest.mark.parametrize("what", DRIFTS)
def test_each_part_of_an_unexpected_table_is_refused_by_name(template, ready, what):
    """A check, unique constraint, foreign key, primary key or column that is not the one the release left."""
    asyncio.run(ready.engine.dispose())
    database = template.copy(ready)
    definition, statements_, said = DRIFTS[what]
    if database.backend == "sqlite":
        redefine(database, *definition)
    else:
        for statement in statements_:
            database.write(statement)
    refused_whole(database, *said)


@pytest.mark.parametrize("rows", [0, 1])
def test_a_new_table_that_exists_already_is_taken_over_only_empty(template, ready, rows):
    """Its rows would be somebody's: the revision starts them empty."""
    module = import_module(f"deerflow.persistence.migrations.versions.{REVISION}")
    asyncio.run(ready.engine.dispose())
    database = template.copy(ready)
    database.run(lambda connection: module._library().create(connection))
    if rows:
        database.write("INSERT INTO synth_library_entries (instance_id, path, saved_by, saved_at, source_kind) VALUES ('one', 'a', 'ann', CURRENT_TIMESTAMP, 'upload')")
        refused_whole(database, "synth_library_entries: unexpected rows")
    else:
        database.upgrade()
        migrated_once(database)


def test_a_rebuild_keeps_or_refuses_what_is_attached_to_a_table(template, ready):
    """An index somebody added to a table SQLite rebuilds would vanish without a word."""
    if template.backend != "sqlite":
        pytest.skip("PostgreSQL rebuilds nothing")
    database = template.copy(ready)
    database.write("CREATE INDEX added ON agent_conversations (requester_id)")
    with pytest.raises(RuntimeError, match="agent_conversations"):
        database.upgrade()
    assert database.version() == [(PREVIOUS,)]


def test_enforced_foreign_keys_are_switched_off_first_or_refused(template, ready):
    """A rebuild under enforcement would delete or reject what references the table."""
    if template.backend != "sqlite":
        pytest.skip("PostgreSQL rebuilds nothing")
    module = import_module(f"deerflow.persistence.migrations.versions.{REVISION}")
    database = template.copy(ready)

    @sa.event.listens_for(database.engine.sync_engine, "connect")
    def enforce(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")

    def inside_a_transaction(connection):
        connection.execute(sa.text("UPDATE users SET needs_setup = needs_setup WHERE 0"))
        with Operations.context(MigrationContext.configure(connection)):
            module.upgrade()

    before = database.contents()
    with pytest.raises(RuntimeError, match="enforces foreign keys"):
        database.run(inside_a_transaction)
    assert database.contents() == before
    apply(database, "upgrade")
    assert {row["generation"] for row in database.rows("storage_spaces")} == {5}
    assert database.execute("PRAGMA foreign_key_check") == []


def test_a_reference_that_already_dangled_does_not_stop_the_upgrade(template, ready):
    """Another table's old damage is not this revision's to judge."""
    if template.backend != "sqlite":
        pytest.skip("PostgreSQL has no dangling reference")
    database = template.copy(ready)
    database.write("INSERT INTO user_preferences (user_id, key, value) VALUES ('nobody', 'k', 'null')")
    database.upgrade()
    assert database.version() == [(REVISION,)]
    assert [row[0] for row in database.execute("PRAGMA foreign_key_check")] == ["user_preferences"]


def test_a_rebuild_that_left_something_dangling_is_undone(template, ready, monkeypatch):
    """The check after the rebuilds is part of the same transaction."""
    if template.backend != "sqlite":
        pytest.skip("PostgreSQL enforces references throughout")
    module = import_module(f"deerflow.persistence.migrations.versions.{REVISION}")
    database = template.copy(ready)
    before, shape = database.contents(), schema(database)

    def lose(bind):
        bind.exec_driver_sql("DELETE FROM agent_instances WHERE id = 'two'")

    monkeypatch.setattr(module, "_clear_recipients", lose)
    with pytest.raises(RuntimeError, match="dangling references"):
        apply(database, "upgrade")
    assert (database.contents(), schema(database)) == (before, shape)


def test_documents_the_database_cannot_read_do_not_stop_the_upgrade(template, ready):
    """Text that is no JSON, and values that are no objects, hold no keys."""
    if template.backend != "sqlite":
        pytest.skip("PostgreSQL holds no malformed document")
    database = template.copy(ready)
    database.write("UPDATE runs SET metadata_json = '{agent_work_id'")
    database.write("UPDATE threads_meta SET metadata_json = '{channel_source', created_at = 'yesterday' WHERE thread_id = 'thread'")
    database.upgrade()
    assert database.version() == [(REVISION,)]
    assert database.rows("agent_conversations", key="thread_id")["thread"]["kind"] == "conversation"


def test_several_pending_changes_of_one_agent_do_not_stop_the_upgrade(template, ready):
    """The product allows one; with more, a kept one still finds its synth paused."""
    asyncio.run(ready.engine.dispose())
    database = template.copy(ready)
    seed = Seed(database)
    seed.operation("three", {"action": "adopt"}, key="second")
    seed.flush()
    database.upgrade()
    assert {row["operation_id"]: row["phase"] for row in database.rows("agent_lifecycle_operations", instance_id="three")} == {"operation": "pending", "second": "abandoned"}
    assert database.rows("agent_instances", key="id")["three"]["status"] == "suspended"


@pytest.mark.parametrize(("first", "last"), [("active", "suspended"), ("suspended", "active")])
def test_several_settled_changes_apply_in_the_order_they_were_begun(template, ready, first, last):
    """Not in the order of their rows or ids: the last one begun decides."""
    asyncio.run(ready.engine.dispose())
    database = template.copy(ready)
    seed = Seed(database)
    seed.operation("one", {"action": "adopt"}, key="a-later", number=2, prior=last)
    seed.operation("one", {"action": "supervise"}, key="z-earlier", number=1, prior=first)
    seed.flush()
    database.upgrade()
    assert {row["phase"] for row in database.rows("agent_lifecycle_operations", instance_id="one")} == {"abandoned"}
    assert database.rows("agent_instances", key="id")["one"]["status"] == last


def test_an_installation_without_accounts_keeps_its_owner_its_private_agents_and_its_conversations(template):
    """With authentication off there is one person and no account: nobody is released or turned off."""
    database = template.copy()
    seed = Seed(database)
    seed.add("agent_definition_revisions", revision="brief", owner_id="default", config={}, soul="")
    seed.synth("mine", custody="personal", owner="default", people=("default",))
    seed.synth("ours", owner="default", people=("default",))
    seed.synth("held", owner="default", people=("default",), status="suspended")
    seed.operation("held", {"action": "suspend"}, actor="default")
    seed.conversation("thread", "mine", "default")
    seed.flush()
    database.upgrade()
    assert {row["id"]: (row["sharing"], row["owner_id"], row["ownerless_reason"]) for row in database.rows("agent_instances")} == {
        "mine": ("private", "default", None),
        "ours": ("shared", "default", None),
        "held": ("shared", "default", None),
    }
    assert [row["phase"] for row in database.rows("agent_lifecycle_operations")] == ["pending"]
    assert [(row["thread_id"], row["user_id"]) for row in database.rows("agent_conversation_participants")] == [("thread", "default")]


# --- a fresh installation ------------------------------------------------------------------------


def test_a_fresh_installation_has_the_migrated_shape(template):
    """What the models create at once is what the revisions arrive at, constraint by constraint."""
    import deerflow.persistence.models  # noqa: F401 -- register every model
    from deerflow.persistence.base import Base

    migrated = template.copy()
    migrated.upgrade("head")
    fresh = template.blank()
    fresh.run(Base.metadata.create_all)

    def shape(connection):
        inspector = sa.inspect(connection)
        existing = set(inspector.get_table_names())
        return {
            name: {
                "columns": sorted((c["name"], str(c["type"]), c["nullable"], c["default"]) for c in inspector.get_columns(name)),
                "checks": sorted((c["name"], " ".join(c["sqltext"].split())) for c in inspector.get_check_constraints(name)),
                "uniques": sorted((u["name"], u["column_names"]) for u in inspector.get_unique_constraints(name)),
                "indexes": sorted((i["name"], i["column_names"], bool(i["unique"])) for i in inspector.get_indexes(name)),
                "foreign": sorted((f["name"] or "", f["constrained_columns"], f["referred_table"], sorted(f["options"].items())) for f in inspector.get_foreign_keys(name)),
                "primary": inspector.get_pk_constraint(name)["constrained_columns"],
            }
            for name in (*COLUMNS, "agent_protected_contexts")
            if name in existing
        }

    assert fresh.run(shape) == migrated.run(shape)


# --- the operator's line, exactly ----------------------------------------------------------------

LINE = (
    "agents: upgrade to synths applied (0059_synths): 3 synths, 0 private and 3 shared; 2 with an owner, 1 without; {}; {} people kept access; "
    "2 conversations given participants, 1 of them Telegram; pending changes: 1 completed, 0 abandoned, 1 kept"
)


@pytest.mark.parametrize("alone", [True, False])
def test_the_line_names_the_commands_only_for_a_synth_nobody_can_use(template, alone):
    """One such synth, or none."""
    database = template.copy()
    small(Seed(database), alone=alone)
    with operator_lines() as lines:
        database.upgrade()
    nobody = "1 synth without an owner is shared with nobody (give it an owner with ai assign-owner, or remove it with ai delete)" if alone else "0 synths without an owner are shared with nobody"
    assert [line for line in lines if line.startswith("agents: ")] == [LINE.format(nobody, 3 if alone else 4)]


def test_an_installation_without_agents_upgrades(template):
    """Every count is zero, and nothing is invented."""
    database = template.copy()
    with operator_lines() as lines:
        database.upgrade()
    assert [line for line in lines if line.startswith("agents: ")] == [
        "agents: upgrade to synths applied (0059_synths): 0 synths, 0 private and 0 shared; 0 with an owner, 0 without; 0 synths without an owner are shared with nobody; "
        "0 people kept access; 0 conversations given participants, 0 of them Telegram; pending changes: 0 completed, 0 abandoned, 0 kept"
    ]
    assert database.version() == [(REVISION,)]


# --- the way back -------------------------------------------------------------------------------------


def test_the_upgrade_cannot_be_undone_where_there_are_synths(template, ready):
    """Not even deleted ones: nothing is lost by undoing it, and the refusal says what to do instead."""
    asyncio.run(ready.engine.dispose())
    database = template.copy(ready)
    database.upgrade()
    database.write("UPDATE agent_instances SET status = 'deleted'")
    after, shape = database.contents(), schema(database)
    with pytest.raises(RuntimeError, match=re.escape(REFUSAL)):
        database.downgrade()
    assert (database.version(), database.contents(), schema(database)) == ([(REVISION,)], after, shape)


def old_shape(database):
    """The schema, with the spelling of an index or a rebuilt table's name normalised away."""
    if database.backend != "sqlite":
        return schema(database)

    def read(connection):
        inspector = sa.inspect(connection)
        return {
            name: (
                [(c["name"], str(c["type"]), c["nullable"], c["default"]) for c in inspector.get_columns(name)],
                sorted((c["name"], c["sqltext"]) for c in inspector.get_check_constraints(name)),
                sorted((u["name"] or "", u["column_names"]) for u in inspector.get_unique_constraints(name)),
                sorted((i["name"], i["column_names"]) for i in inspector.get_indexes(name)),
                sorted((f["constrained_columns"], f["referred_table"]) for f in inspector.get_foreign_keys(name)),
            )
            for name in inspector.get_table_names()
        }

    return database.run(read)


def test_without_any_synth_the_schema_goes_back_and_forth(template):
    """The old schema returns whole, and the upgrade applies to it again."""
    database = template.copy()
    old = old_shape(database)
    database.upgrade()
    new = old_shape(database)
    database.downgrade()
    assert (database.version(), old_shape(database)) == ([(PREVIOUS,)], old)
    apply(database, "downgrade")
    assert old_shape(database) == old
    database.upgrade()
    assert (database.version(), old_shape(database)) == ([(REVISION,)], new)


def test_a_downgrade_that_fails_leaves_the_new_schema(template):
    """The way back is one transaction too."""
    database = template.copy()
    database.upgrade()
    shape = schema(database)
    with statements(lambda _number, _sql: None) as seen:
        apply_copy = template.copy(_closed(database))
        apply_copy.downgrade()
    for point in range(1, len(seen) + 1, 1 if template.backend == "sqlite" else 10):

        def fail(number, _sql, point=point):
            if number == point:
                raise Injected

        with statements(fail), pytest.raises(Injected):
            database.downgrade()
        assert (database.version(), schema(database)) == ([(REVISION,)], shape), seen[point - 1]


def _closed(database):
    asyncio.run(database.engine.dispose())
    return database
