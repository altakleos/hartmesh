"""Add the questions remote services asked people (``service_questions``).

The table starts empty; the run path and the Gateway write it. A downgrade drops it.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0073_service_questions"
down_revision = "0071_model_key_notes"
branch_labels = None
depends_on = None


def _tables():
    conn = op.get_bind()
    if conn.dialect.name == "sqlite":
        conn.exec_driver_sql("UPDATE alembic_version SET version_num=version_num WHERE 0")
    return set(sa.inspect(conn).get_table_names())


def upgrade() -> None:
    if "service_questions" in _tables():
        return
    json = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")
    op.create_table(
        "service_questions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("thread_id", sa.String(64), nullable=False),
        sa.Column("incarnation", sa.String(32), nullable=True),
        sa.Column("run_id", sa.String(64), nullable=False),
        sa.Column("requester_id", sa.String(64), nullable=False),
        sa.Column("origin", sa.String(16), nullable=False),
        sa.Column("server", sa.String(128), nullable=False),
        sa.Column("service_id", sa.String(128), nullable=True),
        sa.Column("scope", sa.String(16), nullable=False),
        sa.Column("connection_binding", sa.String(64), nullable=False),
        sa.Column("vendor", sa.String(200), nullable=False),
        sa.Column("tool", sa.String(256), nullable=False),
        sa.Column("remote_tool", sa.String(256), nullable=False),
        sa.Column("tool_call_id", sa.String(128), nullable=False),
        sa.Column("arguments", json, nullable=False),
        sa.Column("request_state", sa.Text, nullable=True),
        sa.Column("form", json, nullable=True),
        sa.Column("round", sa.Integer, nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("claim_run_id", sa.String(64), nullable=True),
        sa.Column("choice", sa.String(200), nullable=True),
        sa.Column("choice_label", sa.String(200), nullable=True),
        sa.Column("choice_kind", sa.String(16), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_service_questions_thread", "service_questions", ["thread_id", "state"])
    op.create_index("ix_service_questions_claim", "service_questions", ["claim_run_id"])
    op.create_index("ix_service_questions_requester", "service_questions", ["requester_id"])


def downgrade() -> None:
    if "service_questions" in _tables():
        op.drop_table("service_questions")
