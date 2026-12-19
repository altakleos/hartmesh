"""Add an empty company model store, audit trail and installation check window."""

import sqlalchemy as sa
from alembic import op

revision = "0068_company_model_keys"
down_revision = "0067_batch_item_retry_generation"
branch_labels = None
depends_on = None


def _tables():
    conn = op.get_bind()
    if conn.dialect.name == "sqlite":
        conn.exec_driver_sql("UPDATE alembic_version SET version_num=version_num WHERE 0")
    return set(sa.inspect(conn).get_table_names())


def upgrade():
    tables = _tables()
    if "company_model_keys" not in tables:
        op.create_table(
            "company_model_keys",
            sa.Column("sequence", sa.Integer, primary_key=True),
            sa.Column("id", sa.String(36), unique=True, nullable=False),
            sa.Column("provider", sa.String(100)),
            sa.Column("address", sa.Text, nullable=False),
            sa.Column("ciphertext", sa.Text, nullable=False),
            sa.Column("last_four", sa.String(4)),
            sa.Column("added_by_id", sa.String(64), nullable=False),
            sa.Column("added_by", sa.String(320), nullable=False),
            sa.Column("added_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("models", sa.JSON, nullable=False),
            sa.Column("first", sa.Boolean, nullable=False),
            sa.Column("version", sa.Integer, nullable=False),
        )
    if "company_model_events" not in tables:
        op.create_table(
            "company_model_events",
            sa.Column("sequence", sa.Integer, primary_key=True),
            sa.Column("key_id", sa.String(36), nullable=False),
            sa.Column("action", sa.String(24), nullable=False),
            sa.Column("actor_id", sa.String(64), nullable=False),
            sa.Column("actor", sa.String(320), nullable=False),
            sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        )
    if "company_model_checks" not in tables:
        op.create_table("company_model_checks", sa.Column("sequence", sa.Integer, primary_key=True), sa.Column("started", sa.Float, nullable=False))


def downgrade():
    tables = _tables()
    for name in ("company_model_keys", "company_model_events"):
        if name in tables and op.get_bind().execute(sa.text(f"SELECT 1 FROM {name} LIMIT 1")).first():
            raise RuntimeError("Cannot discard company model keys or their history")
    for name in ("company_model_checks", "company_model_events", "company_model_keys"):
        if name in tables:
            op.drop_table(name)
