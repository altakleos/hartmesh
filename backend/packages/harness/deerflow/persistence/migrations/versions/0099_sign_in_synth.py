"""Keep the synth a sign-in was begun for, and whether it was switched on there.

`0099_sign_in_synth` adds `synth_id` and `switched_on` to `service_sign_ins`,
both empty for every sign-in under way. Nothing else changes and no table is
rebuilt. Downgrade drops them: a sign-in that still comes back then connects
the account and switches nothing on.
"""

import sqlalchemy as sa
from alembic import op

from deerflow.persistence.migrations._helpers import safe_add_column

revision = "0099_sign_in_synth"
down_revision = "0097_results_count_from_now"
branch_labels = None
depends_on = None

TABLE = "service_sign_ins"


def upgrade() -> None:
    safe_add_column(TABLE, sa.Column("synth_id", sa.String(32), nullable=True))
    safe_add_column(TABLE, sa.Column("switched_on", sa.Boolean(), nullable=True))


def downgrade() -> None:
    present = {column["name"] for column in sa.inspect(op.get_bind()).get_columns(TABLE)}
    for name in ("switched_on", "synth_id"):
        if name in present:
            op.drop_column(TABLE, name)
