"""Keep the optional display name asserted by a sign-on provider."""

import sqlalchemy as sa
from alembic import op

from deerflow.persistence.migrations._helpers import safe_add_column

revision = "0062_user_display_name"
down_revision = "0061_synth_connection_grants"
branch_labels = None
depends_on = None


def upgrade() -> None:
    safe_add_column("users", sa.Column("display_name", sa.String(200), nullable=True))


def downgrade() -> None:
    # A native drop preserves the users table and its referencing preferences.
    if any(column["name"] == "display_name" for column in sa.inspect(op.get_bind()).get_columns("users")):
        op.drop_column("users", "display_name")
