"""Record when the worker of a batch item has stopped.

`0084_batch_item_stop` adds `stop_owner`, `stop_started_at`, `stop_due_at`,
`stopped_at` and `stop_others_due_at` to `subagent_batch_items`. Existing items
get none, so those cancelled after they had started count until the longest
lease has passed. Downgrade drops the
columns natively so dependency edges survive; the older release counts every
such item as unconfirmed anyway.
"""

import sqlalchemy as sa
from alembic import op

from deerflow.persistence.migrations._helpers import safe_add_column

revision = "0084_batch_item_stop"
down_revision = "0083_held_while_off"
branch_labels = None
depends_on = None

_COLUMNS = ("stop_owner", "stop_started_at", "stop_due_at", "stopped_at", "stop_others_due_at")


def upgrade() -> None:
    safe_add_column("subagent_batch_items", sa.Column("stop_owner", sa.String(128), nullable=True))
    safe_add_column("subagent_batch_items", sa.Column("stop_started_at", sa.DateTime(timezone=True), nullable=True))
    safe_add_column("subagent_batch_items", sa.Column("stop_due_at", sa.DateTime(timezone=True), nullable=True))
    safe_add_column("subagent_batch_items", sa.Column("stopped_at", sa.DateTime(timezone=True), nullable=True))
    safe_add_column("subagent_batch_items", sa.Column("stop_others_due_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table("subagent_batch_items"):
        return
    present = {column["name"] for column in inspector.get_columns("subagent_batch_items")}
    for name in _COLUMNS:
        if name in present:
            op.drop_column("subagent_batch_items", name)
