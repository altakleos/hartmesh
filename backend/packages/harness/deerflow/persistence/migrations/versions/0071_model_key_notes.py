"""Add the notes of model keys: one row for each key that refused a probe with no sign to say why.

The table starts empty; the Gateway writes it. A downgrade drops it.
"""

import sqlalchemy as sa
from alembic import op

revision = "0071_model_key_notes"
down_revision = "0070_model_key_states"
branch_labels = None
depends_on = None


def _tables():
    conn = op.get_bind()
    if conn.dialect.name == "sqlite":
        conn.exec_driver_sql("UPDATE alembic_version SET version_num=version_num WHERE 0")
    return set(sa.inspect(conn).get_table_names())


def upgrade() -> None:
    if "model_key_notes" in _tables():
        return
    op.create_table(
        "model_key_notes",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("key_kind", sa.String(16), nullable=False),
        sa.Column("key_ref", sa.String(128), nullable=False),
        sa.Column("key_digest", sa.String(64), nullable=True),
        sa.Column("model", sa.String(255), nullable=False),
        sa.Column("provider", sa.String(64), nullable=True),
        sa.Column("began_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.Integer, nullable=True),
        sa.Column("code", sa.String(64), nullable=True),
        sa.UniqueConstraint("key_kind", "key_ref", name="uq_model_key_notes_key"),
    )


def downgrade() -> None:
    if "model_key_notes" in _tables():
        op.drop_table("model_key_notes")
