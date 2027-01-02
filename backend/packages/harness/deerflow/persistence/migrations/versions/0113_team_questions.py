"""Separate durable team messages from revocable account claims."""

import sqlalchemy as sa
from alembic import op

from deerflow.persistence.migrations._helpers import lock_tables

revision = "0113_team_questions"
down_revision = "0112_connection_binding"
branch_labels = None
depends_on = None

PERIOD = "team_question_periods"
MESSAGE = "team_questions"
CLAIM = "team_question_claims"


def _start():
    db = op.get_bind()
    if db.dialect.name == "sqlite":
        db.exec_driver_sql("UPDATE alembic_version SET version_num=version_num WHERE 0")
    lock_tables(db, revision, ["users", "teams", PERIOD, MESSAGE, CLAIM])
    return db, sa.inspect(db)


def upgrade():
    _, inspector = _start()
    if not inspector.has_table(PERIOD):
        op.create_table(
            PERIOD,
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("team_id", sa.String(36), sa.ForeignKey("teams.id"), nullable=False),
            sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("ended_at", sa.DateTime(timezone=True)),
            sa.Column("is_current", sa.Boolean, nullable=False),
            sa.CheckConstraint("ended_at >= started_at AND (is_current OR ended_at IS NOT NULL)", name="period_order"),
        )
        op.create_index("uq_question_current", PERIOD, ["team_id"], unique=True, sqlite_where=sa.text("is_current"), postgresql_where=sa.text("is_current"))
    if not inspector.has_table(MESSAGE):
        op.create_table(
            MESSAGE,
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("period_id", sa.String(36), sa.ForeignKey("team_question_periods.id"), nullable=False),
            sa.Column("words", sa.Text, nullable=False),
            sa.Column("sent_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("deadline", sa.DateTime(timezone=True), nullable=False),
            sa.Column("closed_at", sa.DateTime(timezone=True)),
            sa.CheckConstraint("sent_at < deadline AND (closed_at >= sent_at AND closed_at <= deadline)", name="question_order"),
        )
    if not inspector.has_table(CLAIM):
        op.create_table(
            CLAIM,
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("account_created", sa.DateTime(timezone=True), nullable=False),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("binding", sa.String(64), nullable=False),
            sa.Column("question_id", sa.String(36), sa.ForeignKey("team_questions.id"), unique=True),
            sa.Column("retry_key", sa.String(128)),
            sa.UniqueConstraint("user_id", "retry_key"),
            sa.CheckConstraint("(question_id IS NULL) = (retry_key IS NULL)", name="claim_state"),
        )
        op.create_index("ix_question_cleanup", CLAIM, ["expires_at"], sqlite_where=sa.text("question_id IS NULL"), postgresql_where=sa.text("question_id IS NULL"))


def downgrade():
    db, inspector = _start()
    present = [table for table in (CLAIM, MESSAGE, PERIOD) if inspector.has_table(table)]
    for table in present:
        if db.execute(sa.text(f"SELECT 1 FROM {table} LIMIT 1")).first():
            raise RuntimeError("Cannot discard team question history")
    for table in present:
        op.drop_table(table)
