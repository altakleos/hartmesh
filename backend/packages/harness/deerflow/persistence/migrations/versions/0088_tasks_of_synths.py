"""Keep what a synth's scheduled tasks and their times need beside the clock.

Adds three empty tables, and to every assignment who may read it. Everybody who
can use a shared synth has read its assignments so far, so those stay open to
them. An assignment the synth made itself gets the person it goes back to.

Downgrade refuses once a synth has a task or one of the tables has a row: the
release before would run such a task as the assistant's own. It refuses as well
while an assignment is closed, which that release would show to all of them.
"""

from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

from deerflow.persistence.migrations._helpers import safe_add_column

revision = "0088_tasks_of_synths"
down_revision = "0087_administrator_sources"
branch_labels = None
depends_on = None

DETAILS, PIECES, ACTS = "scheduled_task_details", "scheduled_task_pieces", "scheduled_task_acts"
WORK = "agent_work"
ADDED = {
    "open_to_everyone": sa.Boolean(),
    "giver_id": sa.String(128),
    "news_from": sa.DateTime(timezone=True),
    "opened_key": sa.String(64),
    "opened_by": sa.String(128),
}

work = sa.table(WORK, *(sa.column(name) for name in ("id", "instance_id", "creator_id", "giver_id")), sa.column("open_to_everyone", sa.Boolean), sa.column("news_from", sa.DateTime(timezone=True)))
events = sa.table("agent_work_events", sa.column("work_id"), sa.column("action"), sa.column("request", sa.JSON))
synths = sa.table("agent_instances", sa.column("id"), sa.column("sharing"))
of_shared = work.c.instance_id.in_(sa.select(synths.c.id).where(synths.c.sharing == "shared"))


def _who_may_read(connection) -> None:
    connection.execute(work.update().values(news_from=datetime.now(UTC)))
    connection.execute(work.update().where(of_shared).values(open_to_everyone=True))
    source = events.c.request["source_work_id"].as_string()
    came_from = dict(connection.execute(sa.select(events.c.work_id, source).where(events.c.action == "derived")).tuples().all())
    creators = dict(connection.execute(sa.select(work.c.id, work.c.creator_id).where(work.c.id.in_(sa.select(source).where(events.c.action == "derived")))).tuples().all())
    for made in came_from:
        first, seen = made, set()
        while first in came_from and first not in seen:
            seen.add(first)
            first = came_from[first]
        # Where this leads to nobody there is no giver, and the synth's owner stands in.
        if first in creators and first not in came_from:
            connection.execute(work.update().where(work.c.id == made).values(giver_id=creators[first]))


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table(DETAILS):
        op.create_table(
            DETAILS,
            sa.Column("task_id", sa.String(64), sa.ForeignKey("scheduled_tasks.id", ondelete="CASCADE"), primary_key=True),
            sa.Column("instance_id", sa.String(32), nullable=True),
            sa.Column("done_when", sa.Text(), nullable=True),
            sa.Column("sources", sa.JSON(), nullable=False),
            sa.Column("responsibility", sa.String(64), nullable=True),
            sa.Column("review", sa.Boolean(), nullable=True),
            sa.Column("own_name", sa.Boolean(), nullable=False),
            sa.Column("open_to_everyone", sa.Boolean(), nullable=True),
            sa.Column("given_by", sa.String(64), nullable=True),
            sa.Column("given_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("revision", sa.Integer(), nullable=False),
            sa.Column("off_reason", sa.String(16), nullable=True),
            sa.Column("off_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("previous_owner", sa.String(64), nullable=True),
            sa.Column("withdrawn_by", sa.String(64), nullable=True),
            sa.Column("withdrawn_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("results_from", sa.DateTime(timezone=True), nullable=False),
            sa.Column("opened_key", sa.String(64), nullable=True),
            sa.Column("opened_by", sa.String(64), nullable=True),
            sa.Column("opened_at", sa.DateTime(timezone=True), nullable=True),
        )
        op.create_index("ix_scheduled_task_details_instance_id", DETAILS, ["instance_id"])
    if not inspector.has_table(PIECES):
        op.create_table(
            PIECES,
            sa.Column("occurrence_id", sa.String(64), sa.ForeignKey("scheduled_task_runs.id", ondelete="CASCADE"), primary_key=True),
            sa.Column("task_id", sa.String(64), sa.ForeignKey("scheduled_tasks.id", ondelete="CASCADE"), nullable=False),
            sa.Column("work_id", sa.String(32), nullable=True, unique=True),
            sa.Column("repeats", sa.Boolean(), nullable=False),
            sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("pressed_by", sa.String(64), nullable=True),
            sa.Column("activation_id", sa.String(64), nullable=True),
            sa.Column("starts", sa.Integer(), nullable=False),
            sa.Column("held_by", sa.String(32), nullable=True),
            sa.Column("held_on", sa.String(32), nullable=True),
            sa.Column("skipped", sa.Integer(), nullable=False),
            sa.Column("first_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("limit_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("limit_seconds", sa.Integer(), nullable=True),
            sa.Column("outcome", sa.String(24), nullable=True),
            sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("detail", sa.JSON(), nullable=True),
        )
        op.create_index("ix_scheduled_task_pieces_task_id_ended_at", PIECES, ["task_id", "ended_at"])
    if not inspector.has_table(ACTS):
        op.create_table(
            ACTS,
            sa.Column("instance_id", sa.String(32), primary_key=True),
            sa.Column("operation_id", sa.String(32), primary_key=True),
            sa.Column("task_id", sa.String(64), sa.ForeignKey("scheduled_tasks.id", ondelete="CASCADE"), nullable=False),
            sa.Column("actor_id", sa.String(128), nullable=False),
            sa.Column("action", sa.String(32), nullable=False),
            sa.Column("request", sa.JSON(), nullable=False),
            sa.Column("result", sa.JSON(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_scheduled_task_acts_task_id", ACTS, ["task_id"])
    if inspector.has_table(WORK) and "open_to_everyone" not in {column["name"] for column in inspector.get_columns(WORK)}:
        for name, kind in ADDED.items():
            safe_add_column(WORK, sa.Column(name, kind, nullable=True))
        _who_may_read(op.get_bind())


def downgrade() -> None:
    connection = op.get_bind()
    if connection.dialect.name == "sqlite":
        # A write that changes nothing keeps the guard and the DDL in one transaction.
        connection.exec_driver_sql("UPDATE alembic_version SET version_num = version_num WHERE 0")
    present = [table for table in (ACTS, PIECES, DETAILS) if sa.inspect(connection).has_table(table)]
    if connection.scalar(sa.text("SELECT 1 FROM scheduled_tasks WHERE context_mode = 'agent_work' LIMIT 1")) or any(connection.scalar(sa.text(f"SELECT 1 FROM {table} LIMIT 1")) for table in present):
        raise RuntimeError("Cannot downgrade: a synth has a scheduled task, or details of one are kept. Restore the copy made before the upgrade.")
    inspector = sa.inspect(connection)
    columns = {column["name"] for column in inspector.get_columns(WORK)} if inspector.has_table(WORK) else set()
    # Without a value a shared synth's assignment is closed, but for one made at a set time; of those there is none here.
    if "open_to_everyone" in columns and connection.scalar(sa.select(work.c.id).where(sa.or_(work.c.open_to_everyone.is_(False), sa.and_(work.c.open_to_everyone.is_(None), of_shared))).limit(1)):
        raise RuntimeError("Cannot downgrade: an assignment is open only to the person who gave it, and the release before would show it to everyone who can use the synth. Restore the copy made before the upgrade.")
    for table in present:
        op.drop_table(table)
    # Rebuilding the table would cascade through what points at it.
    for name in ADDED:
        if name in columns:
            op.drop_column(WORK, name)
