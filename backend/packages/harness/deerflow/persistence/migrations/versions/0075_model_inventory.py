"""Remember the last successful model listing per company key."""

import sqlalchemy as sa

from deerflow.persistence.migrations._helpers import safe_add_column, safe_drop_column

revision = "0075_model_inventory"
down_revision = "0074_answer_history"
branch_labels = None
depends_on = None


def upgrade() -> None:
    safe_add_column("company_model_keys", sa.Column("reached", sa.JSON(none_as_null=True), nullable=True))
    safe_add_column("company_model_keys", sa.Column("reached_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    safe_drop_column("company_model_keys", "reached_at")
    safe_drop_column("company_model_keys", "reached")
