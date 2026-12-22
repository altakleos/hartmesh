"""Preserve delayed batch item retries across worker restarts.

`0079_batch_item_backoff` follows `0078_channel_switches`.
Drain workers before changing versions. Existing items begin without a delay
and with zero provider retries. Downgrade refuses pending delays, active
retry budgets and provider outage pauses. Drop columns natively so existing
dependency edges survive. Downgrade loses historical provider retry counts.
"""

import sqlalchemy as sa
from alembic import op

from deerflow.persistence.migrations._helpers import safe_add_column

revision = "0079_batch_item_backoff"
down_revision = "0078_channel_switches"
branch_labels = None
depends_on = None


def _writer():
    connection = op.get_bind()
    if connection.dialect.name == "sqlite":
        # Direct Alembic commands can use SQLite's legacy transaction mode.
        # Begin the write before the guard and DDL so a failed stamp rolls both back.
        connection.exec_driver_sql("UPDATE alembic_version SET version_num = version_num WHERE 0")
    return connection


def upgrade() -> None:
    _writer()
    safe_add_column("subagent_batch_items", sa.Column("not_before", sa.DateTime(timezone=True), nullable=True))
    safe_add_column("subagent_batch_items", sa.Column("provider_retries", sa.Integer(), nullable=False, server_default="0"))


def downgrade() -> None:
    connection = _writer()
    inspector = sa.inspect(connection)
    if not inspector.has_table("subagent_batch_items"):
        return
    columns = {column["name"] for column in inspector.get_columns("subagent_batch_items")}
    delayed = "not_before" in columns and connection.scalar(sa.text("SELECT 1 FROM subagent_batch_items WHERE not_before IS NOT NULL LIMIT 1"))
    batches = sa.table("subagent_batches", sa.column("status"), sa.column("execution_spec", sa.JSON))
    paused = sa.select(sa.literal(1)).where(batches.c.status == "paused", batches.c.execution_spec["_provider_unavailable_pause_reason"].as_string().is_not(None)).limit(1)
    # Claiming a due retry clears the timestamp, but the budget must survive.
    active = "provider_retries" in columns and connection.scalar(sa.text("SELECT 1 FROM subagent_batch_items WHERE provider_retries > 0 AND status IN ('pending', 'queued', 'leased', 'running') LIMIT 1"))
    if delayed or active or connection.scalar(paused):
        raise RuntimeError("Cannot downgrade during provider backoff. Resolve delayed items and outage pauses, then drain workers before retrying.")

    # Rebuilding the SQLite table would cascade through dependency edges.
    for name in ("provider_retries", "not_before"):
        if name in columns:
            op.drop_column("subagent_batch_items", name)
