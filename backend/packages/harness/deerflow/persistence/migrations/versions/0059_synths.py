"""Turn the two former agent kinds into synths, with one owner and one level of access.

Revision ID: 0059_synths
Revises: 0058_agent_proposals

Every DDL shape and every constant below is frozen here: never import live ORM
models, application code or configuration. Whether an account is turned off or
released is read from the tables alone.

The whole revision is one transaction on both backends. PostgreSQL gives that by
itself. On SQLite the driver opens a transaction at the first data statement, so
the revision takes the writer with a statement that changes nothing before its
first schema statement. From there every rebuild and every row change commits or
rolls back together with the Alembic stamp, which is what makes it safe to
advance a Home's generation exactly once.
"""

from __future__ import annotations

import json
import logging
import time
from collections import Counter
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision = "0059_synths"
down_revision = "0058_agent_proposals"
branch_labels = None
depends_on = None

# Alembic loads this file under a module name of its own, outside the configured
# "deerflow" logger, so the operator's line names its logger explicitly.
logger = logging.getLogger("deerflow.persistence.migrations")

_ACTOR = "host:0059_synths"
_LOCAL_ACCOUNT_ISSUER = "urn:hartmesh:local-account"
# The one identity of an installation that runs with authentication off. It
# owns agents there without an account, and is neither released nor turned off.
_ACCOUNTLESS_USER = "default"
_GENERATION_MAX = 2147483647

_NEW_INSTANCE_COLUMNS = ("sharing", "previous_owner_id", "ownerless_since", "ownerless_reason", "owner_since", "owner_set_by", "owner_set_how", "owner_seen_at")
_NEW_GRANT_COLUMNS = ("shared_by", "shared_at", "seen_at")
_NEW_CONVERSATION_COLUMNS = ("kind", "work_id")

_CUSTODY = "(custody = 'personal' AND owner_id IS NOT NULL) OR (custody = 'company' AND owner_id IS NULL)"
_STATUS_BEFORE = "status IN ('provisioning', 'active', 'suspended', 'archived', 'deleted')"
_STATUS = "status IN ('provisioning', 'active', 'suspended', 'deleted')"
_SHARING = "sharing IN ('private', 'shared')"
_OWNERLESS = (
    "(owner_id IS NOT NULL AND previous_owner_id IS NULL AND ownerless_since IS NULL AND ownerless_reason IS NULL) OR "
    "(owner_id IS NULL AND previous_owner_id IS NOT NULL AND ownerless_since IS NOT NULL AND ownerless_reason IN ('account-off', 'seat-released') "
    "AND (sharing = 'shared' OR status NOT IN ('active', 'suspended')))"
)
_OWNER_SET_HOW = "owner_set_how IN ('created', 'upgrade', 'hand-over', 'assigned', 'changed', 'returned')"
_GRANT_PERMISSIONS = "permissions >= 1 AND permissions <= 7"
_PRIOR_STATUS_BEFORE = "prior_status IN ('active', 'suspended', 'archived', 'deleted')"
_PRIOR_STATUS = "prior_status IN ('active', 'suspended', 'deleted')"
_KIND = "kind IN ('conversation', 'telegram', 'assignment') AND ((kind = 'assignment') = (work_id IS NOT NULL))"
_LIBRARY_SOURCE = "source_kind IN ('conversation', 'assignment', 'upload', 'before-upgrade') AND ((source_kind IN ('conversation', 'assignment')) = (source_id IS NOT NULL))"


def _metadata() -> sa.MetaData:
    metadata = sa.MetaData()
    for name, key, size in (
        ("agent_definition_revisions", "revision", 64),
        ("storage_spaces", "id", 32),
        ("agent_work", "id", 32),
    ):
        sa.Table(name, metadata, sa.Column(key, sa.String(size), primary_key=True))
    return metadata


def _instances(stage: str) -> sa.Table:
    """``agent_instances`` before the revision, in the middle of it, and after it."""
    before, after = stage == "before", stage == "after"
    columns = [
        sa.Column("id", sa.String(32), primary_key=True, nullable=False),
        sa.Column("principal_id", sa.String(128), nullable=False),
        sa.Column("name", sa.String(128), nullable=False),
    ]
    if not after:
        columns.append(sa.Column("custody", sa.String(16), nullable=False))
    columns += [sa.Column("owner_id", sa.String(128), nullable=True), sa.Column("creator_id", sa.String(128), nullable=False)]
    if not after:
        columns.append(sa.Column("supervisor_id", sa.String(128), nullable=False))
    columns += [
        sa.Column("definition_revision", sa.String(64), sa.ForeignKey("agent_definition_revisions.revision"), nullable=False),
        sa.Column("home_id", sa.String(32), sa.ForeignKey("storage_spaces.id"), nullable=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("generation", sa.Integer(), nullable=False),
        sa.Column("creation_id", sa.String(32), nullable=False),
        sa.Column("creation_request", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    ]
    constraints = [
        sa.CheckConstraint("generation >= 1 AND generation <= 2147483647", name="ck_agent_instances_generation"),
        sa.CheckConstraint("status = 'provisioning' OR home_id IS NOT NULL", name="ck_agent_instances_home"),
        sa.CheckConstraint("principal_id = 'agent:' || id", name="ck_agent_instances_principal"),
        sa.CheckConstraint(_STATUS if after else _STATUS_BEFORE, name="ck_agent_instances_status"),
        sa.UniqueConstraint("creator_id", "creation_id", name="uq_agent_instances_creation"),
        sa.UniqueConstraint("home_id", name="uq_agent_instances_home"),
        sa.UniqueConstraint("principal_id", name="uq_agent_instances_principal"),
    ]
    if before:
        constraints.append(sa.CheckConstraint(_CUSTODY, name="ck_agent_instances_custody"))
    else:
        columns += _instance_columns(nullable=not after)
    if after:
        constraints += [
            sa.CheckConstraint(_OWNERLESS, name="ck_agent_instances_ownerless"),
            sa.CheckConstraint(_SHARING, name="ck_agent_instances_sharing"),
            sa.CheckConstraint(_OWNER_SET_HOW, name="ck_agent_instances_owner_set_how"),
        ]
    table = sa.Table("agent_instances", _metadata(), *columns, *constraints)
    if after:
        sa.Index("ix_agent_instances_owner", table.c.owner_id, table.c.status)
        sa.Index("ix_agent_instances_ownerless", table.c.ownerless_since, table.c.id)
    return table


def _instance_columns(*, nullable: bool) -> list[sa.Column]:
    return [
        sa.Column("sharing", sa.String(16), nullable=nullable),
        sa.Column("previous_owner_id", sa.String(128), nullable=True),
        sa.Column("ownerless_since", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ownerless_reason", sa.String(16), nullable=True),
        sa.Column("owner_since", sa.DateTime(timezone=True), nullable=nullable),
        sa.Column("owner_set_by", sa.String(128), nullable=True),
        sa.Column("owner_set_how", sa.String(16), nullable=nullable),
        sa.Column("owner_seen_at", sa.DateTime(timezone=True), nullable=True),
    ]


def _grants(stage: str) -> sa.Table:
    metadata = _metadata()
    sa.Table("agent_instances", metadata, sa.Column("id", sa.String(32), primary_key=True))
    table = sa.Table(
        "agent_instance_grants",
        metadata,
        sa.Column("instance_id", sa.String(32), sa.ForeignKey("agent_instances.id"), primary_key=True, nullable=False),
        sa.Column("user_id", sa.String(128), primary_key=True, nullable=False),
    )
    if stage == "before":
        table.append_column(sa.Column("permissions", sa.Integer(), nullable=False))
        table.append_constraint(sa.CheckConstraint(_GRANT_PERMISSIONS, name="ck_agent_instance_grants_permissions"))
        return table
    for column in _grant_columns(shared_at_nullable=stage == "middle"):
        table.append_column(column)
    if stage == "after":
        sa.Index("ix_agent_instance_grants_user", table.c.user_id, table.c.instance_id)
    return table


def _grant_columns(*, shared_at_nullable: bool) -> list[sa.Column]:
    return [
        sa.Column("shared_by", sa.String(128), nullable=True),
        sa.Column("shared_at", sa.DateTime(timezone=True), nullable=shared_at_nullable),
        sa.Column("seen_at", sa.DateTime(timezone=True), nullable=True),
    ]


def _conversations(stage: str) -> sa.Table:
    metadata = _metadata()
    sa.Table("agent_instances", metadata, sa.Column("id", sa.String(32), primary_key=True))
    table = sa.Table(
        "agent_conversations",
        metadata,
        sa.Column("thread_id", sa.String(64), primary_key=True, nullable=False),
        sa.Column("instance_id", sa.String(32), sa.ForeignKey("agent_instances.id"), nullable=False),
        sa.Column("requester_id", sa.String(128), nullable=False),
        sa.Column("creation_id", sa.String(32), nullable=False),
        sa.UniqueConstraint("requester_id", "creation_id", name="uq_agent_conversations_creation"),
    )
    sa.Index("ix_agent_conversations_instance_id", table.c.instance_id)
    if stage == "after":
        table.append_column(sa.Column("kind", sa.String(16), nullable=False))
        table.append_column(sa.Column("work_id", sa.String(32), sa.ForeignKey("agent_work.id"), nullable=True))
        table.append_constraint(sa.CheckConstraint(_KIND, name="ck_agent_conversations_kind"))
        table.append_constraint(sa.UniqueConstraint("work_id", name="uq_agent_conversations_work"))
    return table


def _lifecycle(stage: str) -> sa.Table:
    metadata = _metadata()
    sa.Table("agent_instances", metadata, sa.Column("id", sa.String(32), primary_key=True))
    return sa.Table(
        "agent_lifecycle_operations",
        metadata,
        sa.Column("instance_id", sa.String(32), sa.ForeignKey("agent_instances.id"), primary_key=True, nullable=False),
        sa.Column("operation_id", sa.String(32), primary_key=True, nullable=False),
        sa.Column("actor_id", sa.String(128), nullable=False),
        sa.Column("generation", sa.Integer(), nullable=False),
        sa.Column("home_generation", sa.Integer(), nullable=False),
        sa.Column("home_id", sa.String(32), sa.ForeignKey("storage_spaces.id"), nullable=False),
        sa.Column("request", sa.JSON(), nullable=False),
        sa.Column("attachment_ids", sa.JSON(), nullable=False),
        sa.Column("phase", sa.String(16), nullable=False),
        sa.Column("prior_status", sa.String(16), nullable=False),
        sa.Column("resolved_by", sa.String(128), nullable=True),
        sa.CheckConstraint("generation >= 1 AND generation < 2147483647", name="ck_agent_lifecycle_generation"),
        sa.CheckConstraint("phase IN ('pending', 'complete', 'abandoned')", name="ck_agent_lifecycle_phase"),
        sa.CheckConstraint(_PRIOR_STATUS if stage == "after" else _PRIOR_STATUS_BEFORE, name="ck_agent_lifecycle_prior_status"),
    )


def _protected() -> sa.Table:
    metadata = sa.MetaData()
    sa.Table("agent_conversations", metadata, sa.Column("thread_id", sa.String(64), primary_key=True))
    return sa.Table(
        "agent_protected_contexts",
        metadata,
        sa.Column("thread_id", sa.String(64), sa.ForeignKey("agent_conversations.thread_id"), primary_key=True, nullable=False),
    )


def _participants() -> sa.Table:
    metadata = sa.MetaData()
    sa.Table("agent_conversations", metadata, sa.Column("thread_id", sa.String(64), primary_key=True))
    table = sa.Table(
        "agent_conversation_participants",
        metadata,
        sa.Column("thread_id", sa.String(64), sa.ForeignKey("agent_conversations.thread_id"), primary_key=True, nullable=False),
        sa.Column("user_id", sa.String(128), primary_key=True, nullable=False),
        sa.Column("added_by", sa.String(128), nullable=True),
        sa.Column("added_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("left_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("pinned", sa.Boolean(), nullable=False),
        sa.Column("archived", sa.Boolean(), nullable=False),
    )
    sa.Index("ix_agent_conversation_participants_user", table.c.user_id, table.c.left_at, table.c.thread_id)
    return table


def _library() -> sa.Table:
    metadata = sa.MetaData()
    sa.Table("agent_instances", metadata, sa.Column("id", sa.String(32), primary_key=True))
    return sa.Table(
        "synth_library_entries",
        metadata,
        sa.Column("instance_id", sa.String(32), sa.ForeignKey("agent_instances.id"), primary_key=True, nullable=False),
        sa.Column("path", sa.String(1024), primary_key=True, nullable=False),
        sa.Column("saved_by", sa.String(128), nullable=False),
        sa.Column("saved_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source_kind", sa.String(16), nullable=False),
        sa.Column("source_id", sa.String(64), nullable=True),
        sa.CheckConstraint(_LIBRARY_SOURCE, name="ck_synth_library_entries_source"),
    )


# Row access during the revision. Columns that exist only at some point of it are
# listed too: each statement names the ones present when it runs.
_moment = sa.DateTime(timezone=True)
_instance_rows = sa.table(
    "agent_instances",
    *(sa.column(name) for name in ("id", "custody", "owner_id", "supervisor_id", "home_id", "status", "sharing", "previous_owner_id", "ownerless_reason", "owner_set_by", "owner_set_how")),
    *(sa.column(name, _moment) for name in ("ownerless_since", "owner_since", "owner_seen_at")),
)
_grant_rows = sa.table("agent_instance_grants", sa.column("instance_id"), sa.column("user_id"), sa.column("shared_by"), sa.column("shared_at", _moment), sa.column("seen_at", _moment))
_conversation_rows = sa.table("agent_conversations", *(sa.column(name) for name in ("thread_id", "instance_id", "requester_id", "kind", "work_id")))
_lifecycle_rows = sa.table("agent_lifecycle_operations", *(sa.column(name) for name in ("instance_id", "operation_id", "actor_id", "generation", "home_generation", "home_id", "request", "phase", "prior_status", "resolved_by")))
_participant_rows = sa.table(
    "agent_conversation_participants",
    *(sa.column(name) for name in ("thread_id", "user_id", "added_by")),
    sa.column("added_at", _moment),
    sa.column("left_at", _moment),
    *(sa.column(name, sa.Boolean()) for name in ("pinned", "archived")),
)
_user_rows = sa.table("users", *(sa.column(name) for name in ("id", "oauth_provider", "oauth_id", "oauth_issuer", "released_at")))
_disabled_rows = sa.table("disabled_identities", sa.column("issuer"), sa.column("subject"))
_space_rows = sa.table("storage_spaces", *(sa.column(name) for name in ("id", "custody_kind", "custodian_kind", "custodian_id", "generation")))
_space_grant_rows = sa.table("storage_space_grants", sa.column("space_id"), sa.column("principal_kind"))
_space_event_rows = sa.table("storage_space_events", *(sa.column(name) for name in ("space_id", "generation", "action", "actor_kind", "actor_id")), sa.column("details", sa.JSON()), sa.column("created_at", _moment))
_file_operation_rows = sa.table("storage_space_file_operations", sa.column("space_id"), sa.column("generation"), sa.column("phase"))
_thread_rows = sa.table("threads_meta", sa.column("thread_id"), sa.column("metadata_json"), sa.column("created_at", _moment))
_run_rows = sa.table("runs", *(sa.column(name) for name in ("run_id", "thread_id", "user_id", "operation_kind", "origin_kind", "metadata_json")), sa.column("created_at", _moment))
_channel_rows = sa.table("channel_conversations", sa.column("provider"), sa.column("thread_id"))
_question_rows = sa.table("human_input_requests", sa.column("recipient_id"), sa.column("state"))


# --- schema ---------------------------------------------------------------


def _incompatible(name: str, *differences: str) -> RuntimeError:
    return RuntimeError(f"Incompatible agent schema for {name}: {'; '.join(differences)}; preserve data and reconcile its shape before upgrading")


def _require_shape(bind, table: sa.Table) -> None:
    """Refuse, before any change, a table this revision could not carry over whole.

    Columns are compared without their order: PostgreSQL can only append, so a
    database that was migrated back and forth holds them in another order.
    """
    inspector = sa.inspect(bind)
    dialect = bind.dialect

    def column(name, type_, nullable, default=None) -> str:
        return f"{name} {type_.compile(dialect=dialect)}{'' if nullable else ' NOT NULL'}{'' if default is None else f' DEFAULT {default}'}"

    def key(columns, referred, referred_columns, ondelete) -> str:
        return f"({', '.join(columns)}) -> {referred} ({', '.join(referred_columns)}) ON DELETE {ondelete or 'NO ACTION'}"

    compared = [
        ("column", {column(c["name"], c["type"], c["nullable"], c["default"]) for c in inspector.get_columns(table.name)}, {column(c.name, c.type, c.nullable) for c in table.columns}),
        ("check", {str(c["name"]) for c in inspector.get_check_constraints(table.name)}, {c.name for c in table.constraints if isinstance(c, sa.CheckConstraint)}),
        (
            "unique constraint",
            {f"{u['name']} ({', '.join(u['column_names'])})" for u in inspector.get_unique_constraints(table.name)},
            {f"{c.name} ({', '.join(c.columns.keys())})" for c in table.constraints if isinstance(c, sa.UniqueConstraint)},
        ),
        (
            "foreign key",
            {key(f["constrained_columns"], f["referred_table"], f["referred_columns"], f["options"].get("ondelete")) for f in inspector.get_foreign_keys(table.name)},
            {key(f.column_keys, f.elements[0].column.table.name, [e.column.name for e in f.elements], f.ondelete) for f in table.foreign_key_constraints},
        ),
        ("primary key", {", ".join(inspector.get_pk_constraint(table.name)["constrained_columns"])}, {", ".join(table.primary_key.columns.keys())}),
    ]
    if dialect.name == "sqlite":
        # A rebuild carries over only what is listed here.
        attached = bind.scalars(sa.text("SELECT name FROM sqlite_master WHERE tbl_name = :name AND type IN ('index', 'trigger') AND sql IS NOT NULL"), {"name": table.name})
        compared.append(("index or trigger", set(attached), {index.name for index in table.indexes}))
    differences = []
    for what, actual, expected in compared:
        differences += [f"missing {what} {name}" for name in sorted(expected - actual)]
        differences += [f"unexpected {what} {name}" for name in sorted(actual - expected)]
    if differences:
        raise _incompatible(table.name, *differences)


# Every table the revision rebuilds, references anew or writes, and those whose
# rows say who is turned off or released. Plain reads stay possible on the latter.
_LOCKED = (
    ("EXCLUSIVE", ("storage_spaces", "storage_space_grants", "storage_space_events", "storage_space_file_operations")),
    ("ACCESS EXCLUSIVE", ("agent_instances", "agent_instance_grants", "agent_conversations", "agent_lifecycle_operations", "agent_protected_contexts")),
    ("EXCLUSIVE", ("agent_work", "human_input_requests", "users", "disabled_identities")),
)
_LOCK_ATTEMPTS = 150
_LOCK_PAUSE_SECONDS = 0.2


def _lock_tables(bind) -> None:
    """PostgreSQL: take every lock at once or none, so an operator command in flight can finish.

    Waiting for one lock while holding another would deadlock with a command
    that takes them in another order: releasing a seat reads the agents, then
    locks Spaces, agents and the account. Only after a while does the revision
    wait in line; a deadlock then rolls it back whole.
    """
    existing = set(sa.inspect(bind).get_table_names())
    tables = [(mode, name) for mode, names in _LOCKED for name in names if name in existing]
    for attempt in range(_LOCK_ATTEMPTS):
        try:
            with bind.begin_nested():
                for mode, name in tables:
                    bind.exec_driver_sql(f"LOCK TABLE {name} IN {mode} MODE NOWAIT")
            return
        except sa.exc.DBAPIError as error:
            if getattr(error.orig, "sqlstate", None) != "55P03":  # lock_not_available
                raise
        if attempt == 0:
            logger.info("%s: waiting for other database sessions to finish", revision)
        time.sleep(_LOCK_PAUSE_SECONDS)
    for mode, name in tables:
        bind.exec_driver_sql(f"LOCK TABLE {name} IN {mode} MODE")


def _take_writer(bind) -> None:
    """Hold everything this revision decides on or rebuilds until it commits."""
    if bind.dialect.name == "postgresql":
        _lock_tables(bind)
        return
    if bind.dialect.name != "sqlite":
        raise RuntimeError("The synth migration supports only SQLite and PostgreSQL")
    # Rebuilding a referenced table needs foreign keys unenforced, and SQLite
    # ignores that change once a transaction is open.
    if bind.exec_driver_sql("PRAGMA foreign_keys").scalar():
        bind.exec_driver_sql("PRAGMA foreign_keys=OFF")
        if bind.exec_driver_sql("PRAGMA foreign_keys").scalar():
            raise RuntimeError("The synth migration cannot rebuild tables inside a transaction that enforces foreign keys")
    bind.exec_driver_sql("UPDATE agent_instances SET generation = generation WHERE 0")


def _foreign_key_violations(bind) -> Counter:
    """Dangling references by child and parent; nothing on PostgreSQL, which enforces them throughout."""
    if bind.dialect.name != "sqlite":
        return Counter()
    return Counter((child, parent) for child, _row, parent, _key in bind.exec_driver_sql("PRAGMA foreign_key_check").all())


def _require_no_new_violations(bind, before: Counter) -> None:
    # A reference that already dangled, in whatever table, is not this
    # revision's to judge and must not stop the product from starting.
    added = _foreign_key_violations(bind) - before
    if added:
        raise RuntimeError(f"The synth migration left dangling references: {sorted(added)}")


def _rebuild(table: sa.Table) -> None:
    """SQLite: one batch that copies every column of the frozen shape, by name."""
    with op.batch_alter_table(table.name, copy_from=table, recreate="always"):
        pass


def _add_columns(name: str, columns: list[sa.Column]) -> None:
    for column in columns:
        op.add_column(name, column)


def _replace_check(table: str, name: str, predicate: str) -> None:
    op.drop_constraint(name, table, type_="check")
    op.create_check_constraint(name, table, predicate)


def _state(bind) -> str:
    inspector = sa.inspect(bind)
    existing = set(inspector.get_table_names())
    if "agent_instances" not in existing:
        raise _incompatible("agent_instances", "missing table")
    columns = {c["name"] for c in inspector.get_columns("agent_instances")}
    stage = "after" if "custody" not in columns and "sharing" in columns else "before"
    for build in (_instances, _grants, _conversations, _lifecycle):
        _require_shape(bind, build(stage))
    for table in (_participants(), _library()):
        if table.name in existing:
            _require_shape(bind, table)
            if stage == "before" and bind.execute(sa.select(sa.literal(1)).select_from(table).limit(1)).first() is not None:
                raise _incompatible(table.name, "unexpected rows")
        elif stage == "after":
            raise _incompatible(table.name, "missing table")
    if ("agent_protected_contexts" in existing) != (stage == "before"):
        raise _incompatible("agent_protected_contexts", "missing table" if stage == "before" else "unexpected table")
    return stage


# --- people ----------------------------------------------------------------


class _People:
    """Who is released and who is turned off, from the tables alone."""

    def __init__(self, bind):
        self._users = {}
        for row in bind.execute(sa.select(_user_rows.c.id, _user_rows.c.oauth_provider, _user_rows.c.oauth_id, _user_rows.c.oauth_issuer, _user_rows.c.released_at.is_not(None))):
            self._users[row[0]] = row
        self._disabled = {tuple(row) for row in bind.execute(sa.select(_disabled_rows.c.issuer, _disabled_rows.c.subject))}
        self._provider_subjects = {subject for issuer, subject in self._disabled if issuer != _LOCAL_ACCOUNT_ISSUER}

    def released(self, user_id) -> bool:
        if user_id == _ACCOUNTLESS_USER:
            return False
        row = self._users.get(user_id)
        return row is None or bool(row[4])

    def off(self, user_id) -> bool:
        row = self._users.get(user_id)
        if user_id == _ACCOUNTLESS_USER or row is None:
            return False
        _id, provider, subject, issuer, _released = row
        if not (provider and subject):
            return (_LOCAL_ACCOUNT_ISSUER, user_id) in self._disabled
        if issuer:
            # The reserved local issuer never matches a provider subject.
            key = issuer.strip().rstrip("/")
            return key != _LOCAL_ACCOUNT_ISSUER and (key, subject) in self._disabled
        return subject in self._provider_subjects


def _object(raw) -> dict:
    """A stored JSON document as an object; anything else holds no keys."""
    try:
        value = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


# --- the steps, in order ----------------------------------------------------


def _create_tables(bind) -> None:
    existing = set(sa.inspect(bind).get_table_names())
    for table in (_participants(), _library()):
        if table.name not in existing:
            table.create(bind)


def _add_new_columns(bind, now) -> None:
    sqlite = bind.dialect.name == "sqlite"
    _add_columns("agent_instances", _instance_columns(nullable=True))
    _add_columns("agent_instance_grants", _grant_columns(shared_at_nullable=True))
    if sqlite:
        _rebuild(_grants("middle"))
    else:
        op.drop_constraint("ck_agent_instance_grants_permissions", "agent_instance_grants", type_="check")
        op.drop_column("agent_instance_grants", "permissions")
    # SQLite gets the foreign key when the table is rebuilt with its check.
    work = sa.Column("work_id", sa.String(32), nullable=True) if sqlite else sa.Column("work_id", sa.String(32), sa.ForeignKey("agent_work.id"), nullable=True)
    _add_columns("agent_conversations", [sa.Column("kind", sa.String(16), nullable=True), work])
    # What exists now is nobody's news: every owner and every share counts as seen.
    bind.execute(_instance_rows.update().values(owner_since=now, owner_set_by=None, owner_set_how="upgrade", owner_seen_at=now))
    bind.execute(_grant_rows.update().values(shared_by=None, shared_at=now, seen_at=now))


def _drop_custody_check(bind) -> None:
    if bind.dialect.name == "sqlite":
        _rebuild(_instances("middle"))
    else:
        op.drop_constraint("ck_agent_instances_custody", "agent_instances", type_="check")


def _set_owners(bind) -> None:
    bind.execute(_instance_rows.update().where(_instance_rows.c.custody == "company").values(owner_id=_instance_rows.c.supervisor_id))


def _drop_retired_status(bind) -> None:
    bind.execute(_instance_rows.update().where(_instance_rows.c.status == "archived").values(status="suspended"))
    bind.execute(_lifecycle_rows.update().where(_lifecycle_rows.c.prior_status == "archived").values(prior_status="suspended"))


def _pending(bind):
    rows = _lifecycle_rows
    statement = sa.select(rows.c.instance_id, rows.c.operation_id, rows.c.actor_id, rows.c.prior_status, sa.cast(rows.c.request, sa.Text()).label("request")).where(rows.c.phase == "pending")
    return bind.execute(statement.order_by(rows.c.instance_id, rows.c.generation, rows.c.operation_id)).all()


def _resolve(bind, row, phase: str) -> None:
    rows = _lifecycle_rows
    bind.execute(rows.update().where(rows.c.instance_id == row.instance_id, rows.c.operation_id == row.operation_id).values(phase=phase, resolved_by=_ACTOR))


def _complete_grant(bind, row, request, owners, people, now) -> None:
    member = request.get("member_id")
    if not isinstance(member, str) or not member:
        return
    key = sa.and_(_grant_rows.c.instance_id == row.instance_id, _grant_rows.c.user_id == member)
    if request.get("permissions") == 0:
        bind.execute(_grant_rows.delete().where(key))
    elif member != owners.get(row.instance_id) and not people.released(member) and bind.execute(sa.select(_grant_rows.c.user_id).where(key)).first() is None:
        bind.execute(_grant_rows.insert().values(instance_id=row.instance_id, user_id=member, shared_by=None, shared_at=now, seen_at=now))


def _settle_lifecycle(bind, people, now) -> None:
    """Finish, abandon or keep each pending change, so none holds a synth paused for nobody."""
    instances = {row.id: row for row in bind.execute(sa.select(_instance_rows.c.id, _instance_rows.c.owner_id, _instance_rows.c.status))}
    owners = {key: row.owner_id for key, row in instances.items()}
    statuses, kept = {}, set()
    for row in _pending(bind):
        instance = instances.get(row.instance_id)
        if instance is None or instance.status == "deleted":
            # Deletion by the host leaves pending rows behind. Never revive it.
            _resolve(bind, row, "abandoned")
            continue
        request = _object(row.request)
        action = request.get("action")
        if action == "grant":
            _complete_grant(bind, row, request, owners, people, now)
            _resolve(bind, row, "complete")
            statuses[row.instance_id] = row.prior_status
        elif action == "archive":
            _resolve(bind, row, "complete")
            statuses[row.instance_id] = "suspended"
        elif action in ("supervise", "adopt") or people.released(row.actor_id) or people.off(row.actor_id):
            _resolve(bind, row, "abandoned")
            statuses[row.instance_id] = row.prior_status
        else:
            kept.add(row.instance_id)
    for instance_id, status in statuses.items():
        # Resuming a kept operation requires the synth to be paused.
        if instance_id not in kept:
            bind.execute(_instance_rows.update().where(_instance_rows.c.id == instance_id).values(status=status))


def _settle_sharing(bind, people) -> None:
    owners = {row.id: row.owner_id for row in bind.execute(sa.select(_instance_rows.c.id, _instance_rows.c.owner_id))}
    shared = set()
    for instance_id, user_id in bind.execute(sa.select(_grant_rows.c.instance_id, _grant_rows.c.user_id)).all():
        if user_id == owners.get(instance_id) or people.released(user_id):
            bind.execute(_grant_rows.delete().where(_grant_rows.c.instance_id == instance_id, _grant_rows.c.user_id == user_id))
        else:
            shared.add(instance_id)
    if bind.dialect.name == "sqlite":
        _rebuild(_grants("after"))
    else:
        op.alter_column("agent_instance_grants", "shared_at", existing_type=_moment, nullable=False)
        op.create_index("ix_agent_instance_grants_user", "agent_instance_grants", ["user_id", "instance_id"])
    for row in bind.execute(sa.select(_instance_rows.c.id, _instance_rows.c.custody, _instance_rows.c.owner_id)).all():
        # What the company had stays the company's; what one person had stays
        # theirs alone, unless colleagues use it or its owner is gone.
        sharing = "shared" if row.custody == "company" or people.released(row.owner_id) or row.id in shared else "private"
        bind.execute(_instance_rows.update().where(_instance_rows.c.id == row.id).values(sharing=sharing))


def _release_owners(bind, people, now) -> None:
    live = sa.select(_instance_rows.c.id, _instance_rows.c.owner_id, _instance_rows.c.sharing).where(_instance_rows.c.status.in_(("active", "suspended")))
    reasons = {}
    for row in bind.execute(live).all():
        if people.released(row.owner_id):
            reasons[row.id] = "seat-released"
        elif row.sharing == "shared" and people.off(row.owner_id):
            reasons[row.id] = "account-off"
    for instance_id, reason in reasons.items():
        bind.execute(
            _instance_rows.update().where(_instance_rows.c.id == instance_id).values(previous_owner_id=_instance_rows.c.owner_id, owner_id=None, ownerless_since=now, ownerless_reason=reason),
        )
    for row in _pending(bind):
        if row.instance_id in reasons:
            # It must keep working for its people, and nobody could end the pause.
            _resolve(bind, row, "abandoned")
            status = "suspended" if row.prior_status == "deleted" else row.prior_status
            bind.execute(_instance_rows.update().where(_instance_rows.c.id == row.instance_id).values(status=status))


def _replace_columns_and_checks(bind) -> None:
    if bind.dialect.name == "sqlite":
        _rebuild(_instances("after"))
        _rebuild(_lifecycle("after"))
        return
    for name in ("custody", "supervisor_id"):
        op.drop_column("agent_instances", name)
    for name, type_ in (("owner_since", _moment), ("owner_set_how", sa.String(16)), ("sharing", sa.String(16))):
        op.alter_column("agent_instances", name, existing_type=type_, nullable=False)
    _replace_check("agent_instances", "ck_agent_instances_status", _STATUS)
    _replace_check("agent_lifecycle_operations", "ck_agent_lifecycle_prior_status", _PRIOR_STATUS)
    op.create_check_constraint("ck_agent_instances_ownerless", "agent_instances", _OWNERLESS)
    op.create_check_constraint("ck_agent_instances_sharing", "agent_instances", _SHARING)
    op.create_check_constraint("ck_agent_instances_owner_set_how", "agent_instances", _OWNER_SET_HOW)
    op.create_index("ix_agent_instances_owner", "agent_instances", ["owner_id", "status"])
    op.create_index("ix_agent_instances_ownerless", "agent_instances", ["ownerless_since", "id"])


def _settle_homes(bind, now) -> None:
    """Ownership lives on the synth alone: its Home is the company's, and no person holds a right on it."""
    rows = _space_rows
    homes = sa.select(_instance_rows.c.home_id).where(_instance_rows.c.home_id.is_not(None))
    bind.execute(rows.update().where(rows.c.id.in_(homes)).values(custody_kind="company", custodian_kind=None, custodian_id=None))
    bind.execute(_space_grant_rows.delete().where(_space_grant_rows.c.space_id.in_(homes), _space_grant_rows.c.principal_kind == "human"))
    for space_id, generation in bind.execute(sa.select(rows.c.id, rows.c.generation).where(rows.c.id.in_(homes))).all():
        if generation >= _GENERATION_MAX:
            continue  # The counter cannot move, as for every other authority change.
        generation += 1
        bind.execute(rows.update().where(rows.c.id == space_id).values(generation=generation))
        bind.execute(_space_event_rows.insert().values(space_id=space_id, generation=generation, action="synth-upgrade", actor_kind="nonhuman", actor_id=_ACTOR, details={}, created_at=now))
        bind.execute(_lifecycle_rows.update().where(_lifecycle_rows.c.home_id == space_id, _lifecycle_rows.c.phase == "pending").values(home_generation=generation))
        bind.execute(_file_operation_rows.update().where(_file_operation_rows.c.space_id == space_id, _file_operation_rows.c.phase == "pending").values(generation=generation))


def _drop_protected_marks() -> None:
    op.drop_table("agent_protected_contexts")


def _set_kinds(bind) -> None:
    rows = _conversation_rows
    document = sa.cast(_thread_rows.c.metadata_json, sa.Text())
    telegram = set(bind.scalars(sa.select(_channel_rows.c.thread_id).where(_channel_rows.c.provider == "telegram")))
    candidates = sa.select(_thread_rows.c.thread_id, document).join(rows, rows.c.thread_id == _thread_rows.c.thread_id).where(document.like("%channel_source%"))
    for thread_id, raw in bind.execute(candidates):
        source = _object(raw).get("channel_source")
        if isinstance(source, dict) and source.get("provider") == "telegram":
            telegram.add(thread_id)
    bind.execute(rows.update().values(kind="conversation"))
    for thread_id in bind.scalars(sa.select(rows.c.thread_id)).all():
        if thread_id in telegram:
            bind.execute(rows.update().where(rows.c.thread_id == thread_id).values(kind="telegram"))
    if bind.dialect.name == "sqlite":
        _rebuild(_conversations("after"))
        return
    op.alter_column("agent_conversations", "kind", existing_type=sa.String(16), nullable=False)
    op.create_check_constraint("ck_agent_conversations_kind", "agent_conversations", _KIND)
    op.create_unique_constraint("uq_agent_conversations_work", "agent_conversations", ["work_id"])


def _add_participant(bind, *, thread_id, user_id, added_at, pinned=False, archived=False) -> None:
    # The stored time is copied in SQL, so no stored format can stop the upgrade.
    values = sa.select(sa.literal(thread_id, sa.String()), sa.literal(user_id, sa.String()), sa.null(), added_at, sa.null(), sa.literal(pinned, sa.Boolean()), sa.literal(archived, sa.Boolean()))
    bind.execute(_participant_rows.insert().from_select(["thread_id", "user_id", "added_by", "added_at", "left_at", "pinned", "archived"], values))


def _add_participants(bind, people, now) -> None:
    conversations = bind.execute(sa.select(_conversation_rows.c.thread_id, _conversation_rows.c.instance_id, _conversation_rows.c.requester_id, _conversation_rows.c.kind)).all()
    # Only the thread's owner, its requester, could pin or archive it before.
    marks = {row.thread_id: _object(row.metadata_json) for row in bind.execute(sa.select(_thread_rows.c.thread_id, _thread_rows.c.metadata_json).join(_conversation_rows, _conversation_rows.c.thread_id == _thread_rows.c.thread_id))}
    present = set()
    moment = sa.literal(now, _moment)
    for row in conversations:
        if people.released(row.requester_id):
            continue
        started = sa.select(_thread_rows.c.created_at).where(_thread_rows.c.thread_id == row.thread_id).scalar_subquery()
        stored = marks.get(row.thread_id, {})
        _add_participant(
            bind,
            thread_id=row.thread_id,
            user_id=row.requester_id,
            added_at=sa.func.coalesce(started, moment, type_=_moment),
            pinned=stored.get("deerflow_pinned") is True,
            archived=stored.get("deerflow_archived") is True,
        )
        present.add((row.thread_id, row.requester_id))

    access = {tuple(row) for row in bind.execute(sa.select(_grant_rows.c.instance_id, _grant_rows.c.user_id))}
    for row in bind.execute(sa.select(_instance_rows.c.id, _instance_rows.c.owner_id, _instance_rows.c.previous_owner_id, _instance_rows.c.ownerless_reason)):
        if row.owner_id is not None:
            access.add((row.id, row.owner_id))
        elif row.ownerless_reason == "account-off":
            access.add((row.id, row.previous_owner_id))
    instance_of = {row.thread_id: row.instance_id for row in conversations if row.kind == "conversation"}

    runs = _run_rows
    document = sa.cast(runs.c.metadata_json, sa.Text())
    written = (
        # The document travels only where it might name an assignment.
        sa.select(runs.c.run_id, runs.c.thread_id, runs.c.user_id, sa.case((document.like("%agent_work_id%"), document), else_=sa.null()).label("document"))
        .join(_conversation_rows, _conversation_rows.c.thread_id == runs.c.thread_id)
        .where(_conversation_rows.c.kind == "conversation", runs.c.user_id.is_not(None), runs.c.operation_kind == "run", sa.or_(runs.c.origin_kind.is_(None), runs.c.origin_kind != "subagent_batch"))
        .order_by(runs.c.created_at, runs.c.run_id)
    )
    for run in bind.execute(written).all():
        key = (run.thread_id, run.user_id)
        if key in present or (instance_of[run.thread_id], run.user_id) not in access or people.released(run.user_id) or _object(run.document).get("agent_work_id") is not None:
            continue
        first = sa.select(runs.c.created_at).where(runs.c.run_id == run.run_id).scalar_subquery()
        _add_participant(bind, thread_id=run.thread_id, user_id=run.user_id, added_at=sa.func.coalesce(first, moment, type_=_moment))
        present.add(key)


def _clear_recipients(bind) -> None:
    bind.execute(_question_rows.update().where(_question_rows.c.state != "closed").values(recipient_id=None))


# --- the operator's line -----------------------------------------------------


def _counted(number: int, one: str, many: str) -> str:
    return f"{number} {one if number == 1 else many}"


def _report(bind, pending) -> str:
    rows = _instance_rows
    access = Counter(bind.scalars(sa.select(_grant_rows.c.instance_id)).all())
    synths = [row for row in bind.execute(sa.select(rows.c.id, rows.c.owner_id, rows.c.sharing).where(rows.c.status != "deleted"))]
    private = sum(row.sharing == "private" for row in synths)
    owned = sum(row.owner_id is not None for row in synths)
    alone = sum(row.owner_id is None and not access[row.id] for row in synths)
    if alone == 1:
        nobody = "1 synth without an owner is shared with nobody (give it an owner with ai assign-owner, or remove it with ai delete)"
    elif alone:
        nobody = f"{alone} synths without an owner are shared with nobody (give them an owner with ai assign-owner, or remove them with ai delete)"
    else:
        nobody = "0 synths without an owner are shared with nobody"
    kept_access = sum(access[row.id] for row in synths)
    kinds = Counter(
        bind.scalars(sa.select(_conversation_rows.c.kind).where(_conversation_rows.c.thread_id.in_(sa.select(_participant_rows.c.thread_id)))).all(),
    )
    phases = Counter()
    for instance_id, operation_id in pending:
        phases[bind.scalar(sa.select(_lifecycle_rows.c.phase).where(_lifecycle_rows.c.instance_id == instance_id, _lifecycle_rows.c.operation_id == operation_id))] += 1
    return (
        f"agents: upgrade to synths applied ({revision}): {_counted(len(synths), 'synth', 'synths')}, {private} private and {len(synths) - private} shared; "
        f"{owned} with an owner, {len(synths) - owned} without; {nobody}; "
        f"{_counted(kept_access, 'person', 'people')} kept access; "
        f"{_counted(sum(kinds.values()), 'conversation', 'conversations')} given participants, {kinds['telegram']} of them Telegram; "
        f"pending changes: {phases['complete']} completed, {phases['abandoned']} abandoned, {phases['pending']} kept"
    )


def _log_at_commit(bind, line: str) -> None:
    """Say it once, when the transaction commits: a failing version stamp must not announce an upgrade."""
    lines = [line]

    def commit(_connection):
        while lines:
            logger.info("%s", lines.pop())

    def rollback(_connection):
        lines.clear()

    sa.event.listen(bind, "commit", commit)
    sa.event.listen(bind, "rollback", rollback)


def upgrade() -> None:
    bind = op.get_bind()
    _take_writer(bind)
    if _state(bind) == "after":
        # Another process finished the revision while this one waited.
        return
    violations = _foreign_key_violations(bind)
    now = datetime.now(UTC)
    people = _People(bind)
    pending = [(row.instance_id, row.operation_id) for row in _pending(bind)]
    _create_tables(bind)
    _add_new_columns(bind, now)
    _drop_custody_check(bind)
    _set_owners(bind)
    _drop_retired_status(bind)
    _settle_lifecycle(bind, people, now)
    _settle_sharing(bind, people)
    _release_owners(bind, people, now)
    _replace_columns_and_checks(bind)
    _settle_homes(bind, now)
    if bind.dialect.name == "sqlite":
        # It references the table the next step rebuilds.
        _drop_protected_marks()
    _set_kinds(bind)
    _add_participants(bind, people, now)
    if bind.dialect.name != "sqlite":
        _drop_protected_marks()
    _clear_recipients(bind)
    _require_no_new_violations(bind, violations)
    _log_at_commit(bind, _report(bind, pending))


def downgrade() -> None:
    bind = op.get_bind()
    _take_writer(bind)
    if _state(bind) == "before":
        return
    if bind.execute(sa.select(sa.literal(1)).select_from(_instance_rows).limit(1)).first() is not None:
        raise RuntimeError("Refusing to undo the synth upgrade; restore the data-disk snapshot taken before it")
    violations = _foreign_key_violations(bind)
    sqlite = bind.dialect.name == "sqlite"
    _participants().drop(bind)
    _library().drop(bind)
    if sqlite:
        _add_columns("agent_instances", [sa.Column("custody", sa.String(16), nullable=True), sa.Column("supervisor_id", sa.String(128), nullable=True)])
        _add_columns("agent_instance_grants", [sa.Column("permissions", sa.Integer(), nullable=True)])
        for build in (_instances, _grants, _conversations, _lifecycle):
            _rebuild(build("before"))
    else:
        for name in ("ix_agent_instances_owner", "ix_agent_instances_ownerless"):
            op.drop_index(name, table_name="agent_instances")
        for name in ("ck_agent_instances_ownerless", "ck_agent_instances_sharing", "ck_agent_instances_owner_set_how"):
            op.drop_constraint(name, "agent_instances", type_="check")
        for name in _NEW_INSTANCE_COLUMNS:
            op.drop_column("agent_instances", name)
        _add_columns("agent_instances", [sa.Column("custody", sa.String(16), nullable=False), sa.Column("supervisor_id", sa.String(128), nullable=False)])
        _replace_check("agent_instances", "ck_agent_instances_status", _STATUS_BEFORE)
        op.create_check_constraint("ck_agent_instances_custody", "agent_instances", _CUSTODY)
        op.drop_index("ix_agent_instance_grants_user", table_name="agent_instance_grants")
        for name in _NEW_GRANT_COLUMNS:
            op.drop_column("agent_instance_grants", name)
        _add_columns("agent_instance_grants", [sa.Column("permissions", sa.Integer(), nullable=False)])
        op.create_check_constraint("ck_agent_instance_grants_permissions", "agent_instance_grants", _GRANT_PERMISSIONS)
        op.drop_constraint("ck_agent_conversations_kind", "agent_conversations", type_="check")
        op.drop_constraint("uq_agent_conversations_work", "agent_conversations", type_="unique")
        for name in reversed(_NEW_CONVERSATION_COLUMNS):
            op.drop_column("agent_conversations", name)
        _replace_check("agent_lifecycle_operations", "ck_agent_lifecycle_prior_status", _PRIOR_STATUS_BEFORE)
    _protected().create(bind)
    _require_no_new_violations(bind, violations)
