"""Retain model choices and restricted per-message routing details."""

import sqlalchemy as sa
from alembic import op

from deerflow.persistence.migrations._helpers import safe_add_column, safe_drop_column

revision = "0074_answer_history"
down_revision = "0073_service_questions"
branch_labels = None
depends_on = None


def _connection():
    conn = op.get_bind()
    if conn.dialect.name == "sqlite":
        conn.exec_driver_sql("UPDATE alembic_version SET version_num=version_num WHERE 0")
    return conn


def upgrade() -> None:
    conn = _connection()
    safe_add_column("runs", sa.Column("model_record", sa.JSON(), nullable=True))
    if not sa.inspect(conn).has_table("run_model_answers"):
        op.create_table(
            "run_model_answers",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("run_id", sa.String(64), nullable=False, index=True),
            sa.Column("user_id", sa.String(64), nullable=True),
            sa.Column("row", sa.Text(), nullable=False),
            sa.Column("display_name", sa.Text(), nullable=False),
            sa.Column("message_id", sa.Text(), nullable=False),
            sa.Column("model_provider", sa.Text(), nullable=True),
            sa.Column("key_kind", sa.String(16), nullable=False),
            sa.Column("subagent", sa.Boolean(), nullable=False),
            sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_run_model_answers_row_at", "run_model_answers", [sa.text('substr("row", 1, 255)'), "at"])


def downgrade() -> None:
    conn = _connection()
    if sa.inspect(conn).has_table("run_model_answers"):
        if conn.dialect.name == "postgresql":
            conn.exec_driver_sql("LOCK TABLE run_model_answers IN ACCESS EXCLUSIVE MODE")
        if conn.scalar(sa.text("SELECT 1 FROM run_model_answers LIMIT 1")):
            raise RuntimeError("Cannot discard saved answer details.")
        op.drop_table("run_model_answers")
    safe_drop_column("runs", "model_record")
