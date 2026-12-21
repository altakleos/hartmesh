"""Keep search retry windows across Gateway restarts."""

import sqlalchemy as sa
from alembic import op

revision = "0077_search_health"
down_revision = "0076_search_keys"
branch_labels = None
depends_on = None


def upgrade():
    if not sa.inspect(op.get_bind()).has_table("web_search_health"):
        op.create_table(
            "web_search_health",
            sa.Column("source", sa.String(128), primary_key=True),
            sa.Column("generation", sa.String(128), nullable=False),
            sa.Column("kind", sa.String(24), nullable=False),
            sa.Column("since", sa.DateTime(timezone=True), nullable=False),
            sa.Column("checked", sa.DateTime(timezone=True), nullable=False),
            sa.Column("wait", sa.Integer, nullable=False),
        )


def downgrade():
    if sa.inspect(op.get_bind()).has_table("web_search_health"):
        if op.get_bind().execute(sa.text("SELECT 1 FROM web_search_health LIMIT 1")).first():
            raise RuntimeError("Cannot discard search retry windows")
        op.drop_table("web_search_health")
