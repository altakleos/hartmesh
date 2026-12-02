"""Each person explicitly grants their own connections to individual synths."""

import sqlalchemy as sa
from alembic import op

revision = "0061_synth_connection_grants"
down_revision = "0060_connection_sign_in"
branch_labels = None
depends_on = None

_metadata = sa.MetaData()
sa.Table("agent_instances", _metadata, sa.Column("id", sa.String(32), primary_key=True))
sa.Table("service_connections", _metadata, sa.Column("id", sa.String(32), primary_key=True))
_grants = sa.Table(
    "synth_connection_grants",
    _metadata,
    sa.Column("agent_instance_id", sa.String(32), sa.ForeignKey("agent_instances.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("connection_id", sa.String(32), sa.ForeignKey("service_connections.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("user_id", sa.String(64), nullable=False),
    sa.Column("granted_at", sa.DateTime(timezone=True), nullable=False),
    sa.Index("ix_synth_connection_grants_user", "user_id"),
)


def _writer():
    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        bind.exec_driver_sql("UPDATE alembic_version SET version_num = version_num WHERE 0")
    return bind


def upgrade():
    _grants.create(_writer(), checkfirst=True)


def downgrade():
    _grants.drop(_writer(), checkfirst=True)
