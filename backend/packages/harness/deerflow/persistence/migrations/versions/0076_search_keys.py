"""Distinguish model and web search keys and retain search selections."""

import sqlalchemy as sa
from alembic import op

from deerflow.persistence.migrations._helpers import safe_add_column, safe_drop_column

revision = "0076_search_keys"
down_revision = "0075_model_inventory"
branch_labels = None
depends_on = None


def upgrade():
    safe_add_column("company_model_keys", sa.Column("purpose", sa.String(10), nullable=False, server_default="model"))
    if not sa.inspect(op.get_bind()).has_table("web_search_changes"):
        op.create_table(
            "web_search_changes",
            sa.Column("sequence", sa.Integer, primary_key=True),
            sa.Column("action", sa.String(24), nullable=False),
            sa.Column("key_id", sa.String(36)),
            sa.Column("actor_id", sa.String(64), nullable=False),
            sa.Column("actor", sa.String(320), nullable=False),
            sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("provider", sa.String(100)),
            sa.Column("source", sa.String(16)),
        )


def downgrade():
    conn = op.get_bind()
    history = sa.inspect(conn).has_table("web_search_changes")
    if history and conn.execute(sa.text("SELECT 1 FROM web_search_changes LIMIT 1")).first():
        raise RuntimeError("Cannot discard web search history")
    if conn.execute(sa.text("SELECT 1 FROM company_model_keys WHERE purpose <> 'model' LIMIT 1")).first():
        raise RuntimeError("Cannot downgrade with search keys")
    if history:
        op.drop_table("web_search_changes")
    safe_drop_column("company_model_keys", "purpose")
