"""Keep with a synth the job it was made from.

`0090_agent_instance_jobs` follows `0087_administrator_sources`. The table starts
empty: of an earlier synth nobody knows which job it began with. Downgrade
refuses while it holds a row.
"""

import sqlalchemy as sa
from alembic import op

revision = "0090_agent_instance_jobs"
down_revision = "0087_administrator_sources"
branch_labels = None
depends_on = None

TABLE = "agent_instance_jobs"


def _writer():
    connection = op.get_bind()
    if connection.dialect.name == "sqlite":
        # A write that changes nothing keeps the reads and the DDL in one transaction.
        connection.exec_driver_sql("UPDATE alembic_version SET version_num = version_num WHERE 0")
    return connection


def upgrade() -> None:
    if not sa.inspect(_writer()).has_table(TABLE):
        op.create_table(
            TABLE,
            sa.Column("instance_id", sa.String(32), sa.ForeignKey("agent_instances.id"), primary_key=True),
            sa.Column("job_id", sa.String(40), nullable=True),
            sa.Column("title", sa.JSON(), nullable=True),
            sa.Column("text", sa.JSON(), nullable=True),
            sa.Column("needs", sa.JSON(), nullable=False),
            sa.Column("first", sa.JSON(), nullable=True),
            sa.Column("skills", sa.JSON(), nullable=True),
            sa.Column("work_policy", sa.JSON(), nullable=True),
            sa.Column("first_thread_id", sa.String(64), nullable=True),
            sa.Column("given", sa.JSON(), nullable=True),
            sa.Column("hidden_at", sa.DateTime(timezone=True), nullable=True),
        )


def downgrade() -> None:
    connection = _writer()
    if not sa.inspect(connection).has_table(TABLE):
        return
    if connection.dialect.name == "postgresql":
        connection.exec_driver_sql(f"LOCK TABLE {TABLE} IN ACCESS EXCLUSIVE MODE")
    if connection.scalar(sa.text(f"SELECT 1 FROM {TABLE} LIMIT 1")):
        raise RuntimeError("Cannot downgrade: synths here keep the job they were made from, which the earlier release does not know. Restore the copy made before the upgrade.")
    op.drop_table(TABLE)
