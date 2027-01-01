"""Keep private account evidence on the connection. Earlier credentials have no proof."""

import sqlalchemy as sa
from alembic import op

from deerflow.persistence.migrations._helpers import lock_tables, safe_add_column

revision = "0112_connection_binding"
down_revision = "0111_schedule_sources"
branch_labels = None
depends_on = None

_TABLE = "service_connections"
_COLUMNS = {"credential_sign_in": sa.String(32), "credential_version": sa.BigInteger(), "account_binding": sa.JSON(none_as_null=True)}


def _start():
    db = op.get_bind()
    if db.dialect.name == "sqlite":
        db.exec_driver_sql("UPDATE alembic_version SET version_num=version_num WHERE 0")
    lock_tables(db, revision, [_TABLE])
    return db


def upgrade() -> None:
    _start()
    for name, kind in _COLUMNS.items():
        safe_add_column(_TABLE, sa.Column(name, kind, nullable=True))


def downgrade() -> None:
    # Drop natively to preserve referencing grants. No evidence survives use by an older writer.
    present = {col["name"] for col in sa.inspect(_start()).get_columns(_TABLE)}
    for name in _COLUMNS:
        if name in present:
            op.drop_column(_TABLE, name)
