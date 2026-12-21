"""Add the states of model keys: one row for each key, or model through a key, in a state, and the record of their changes.

Both tables start empty; the Gateway writes them. A downgrade drops both.
"""

import sqlalchemy as sa
from alembic import op

revision = "0070_model_key_states"
down_revision = "0069_company_key_marks"
branch_labels = None
depends_on = None


def _tables():
    conn = op.get_bind()
    if conn.dialect.name == "sqlite":
        conn.exec_driver_sql("UPDATE alembic_version SET version_num=version_num WHERE 0")
    return set(sa.inspect(conn).get_table_names())


def upgrade() -> None:
    tables = _tables()
    if "model_key_states" not in tables:
        op.create_table(
            "model_key_states",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("key_kind", sa.String(16), nullable=False),
            sa.Column("key_ref", sa.String(128), nullable=False),
            sa.Column("key_digest", sa.String(64), nullable=True),
            sa.Column("model", sa.String(255), nullable=False),
            sa.Column("provider", sa.String(64), nullable=True),
            sa.Column("kind", sa.String(16), nullable=False),
            sa.Column("began_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("wait_minutes", sa.Integer, nullable=False),
            sa.Column("checked_at", sa.DateTime(timezone=True), nullable=True),
            sa.UniqueConstraint("key_kind", "key_ref", "model", name="uq_model_key_states_subject"),
        )
    if "model_key_state_events" not in tables:
        op.create_table(
            "model_key_state_events",
            sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
            sa.Column("key_kind", sa.String(16), nullable=False),
            sa.Column("key_ref", sa.String(128), nullable=False),
            sa.Column("model", sa.String(255), nullable=False),
            sa.Column("kind", sa.String(16), nullable=False),
            sa.Column("action", sa.String(16), nullable=False),
            sa.Column("by", sa.String(16), nullable=False),
            sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        )


def downgrade() -> None:
    tables = _tables()
    for name in ("model_key_state_events", "model_key_states"):
        if name in tables:
            op.drop_table(name)
