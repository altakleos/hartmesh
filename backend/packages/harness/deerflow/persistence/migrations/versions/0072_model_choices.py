"""Add the administrators' choices of models: each row's last switch, the default, and their record.

The tables start empty; the Gateway writes them. A downgrade refuses while a
row is switched off, since the earlier release would offer it again, or while
the record holds an act of a person, kept as the company keys keep theirs.
"""

import sqlalchemy as sa
from alembic import op

revision = "0072_model_choices"
down_revision = "0071_model_key_notes"
branch_labels = None
depends_on = None


def _tables():
    conn = op.get_bind()
    if conn.dialect.name == "sqlite":
        conn.exec_driver_sql("UPDATE alembic_version SET version_num=version_num WHERE 0")
    return set(sa.inspect(conn).get_table_names())


def upgrade() -> None:
    tables = _tables()
    if "model_row_switches" not in tables:
        op.create_table(
            "model_row_switches",
            sa.Column("name", sa.String(255), primary_key=True),
            sa.Column("model_provider", sa.String(255), nullable=True),
            sa.Column("model_id", sa.String(255), nullable=True),
            sa.Column("listed", sa.Boolean, nullable=False, server_default=sa.true()),
            sa.Column("off", sa.Boolean, nullable=False),
            sa.Column("by_id", sa.String(64), nullable=False),
            sa.Column("by", sa.String(320), nullable=False),
            sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        )
    if "model_default_choice" not in tables:
        op.create_table(
            "model_default_choice",
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column("name", sa.String(255), nullable=False),
            sa.Column("model_provider", sa.String(255), nullable=True),
            sa.Column("model_id", sa.String(255), nullable=True),
            sa.Column("listed", sa.Boolean, nullable=False, server_default=sa.true()),
            sa.Column("kept", sa.Boolean, nullable=False),
            sa.Column("by_id", sa.String(64), nullable=False),
            sa.Column("by", sa.String(320), nullable=False),
            sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        )
    if "model_choice_events" not in tables:
        op.create_table(
            "model_choice_events",
            sa.Column("sequence", sa.Integer, primary_key=True, autoincrement=True),
            sa.Column("action", sa.String(16), nullable=False),
            sa.Column("name", sa.String(255), nullable=True),
            sa.Column("actor_id", sa.String(64), nullable=False),
            sa.Column("actor", sa.String(320), nullable=False),
            sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        )


def downgrade() -> None:
    tables = _tables()
    conn = op.get_bind()
    if "model_row_switches" in tables:
        switches = sa.table("model_row_switches", sa.column("off", sa.Boolean))
        if conn.execute(sa.select(sa.literal(1)).select_from(switches).where(switches.c.off.is_(True)).limit(1)).first():
            raise RuntimeError("Cannot discard a model switched off: the earlier release would offer it again")
    if "model_choice_events" in tables:
        events = sa.table("model_choice_events", sa.column("actor_id", sa.String))
        if conn.execute(sa.select(sa.literal(1)).select_from(events).where(sa.not_(events.c.actor_id.startswith("gateway-"))).limit(1)).first():
            raise RuntimeError("Cannot discard the record of administrators' choices of models")
    for name in ("model_choice_events", "model_default_choice", "model_row_switches"):
        if name in tables:
            op.drop_table(name)
