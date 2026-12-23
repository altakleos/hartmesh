"""Remember which app a connection was made with, and what holds for the provider's apps.

`0080_provider_apps` follows `0079_batch_item_backoff`. Every connection and
pending sign-in in place belongs to the company's own app. Downgrade refuses
once one belongs to the provider's app or an administrator chose something:
the release before would renew such a connection at the wrong address.
"""

import sqlalchemy as sa
from alembic import op

from deerflow.persistence.migrations._helpers import safe_add_column

revision = "0080_provider_apps"
down_revision = "0079_batch_item_backoff"
branch_labels = None
depends_on = None

# Sign-ins first: a finishing sign-in of an older Gateway locks its own row before the connection.
_ADDED = {"service_sign_ins": ("client_origin", "outcome_account"), "service_connections": ("client_origin", "private_account")}


def _writer():
    connection = op.get_bind()
    if connection.dialect.name == "sqlite":
        # A write that changes nothing keeps the guard, the DDL and Alembic's stamp in one transaction.
        connection.exec_driver_sql("UPDATE alembic_version SET version_num = version_num WHERE 0")
    return connection


def upgrade() -> None:
    connection = _writer()
    # Synths' switches cascade from service_connections, so neither table may be rebuilt.
    for table in _ADDED:
        safe_add_column(table, sa.Column("client_origin", sa.String(16), nullable=False, server_default="own"))
    safe_add_column("service_sign_ins", sa.Column("outcome_account", sa.String(200), nullable=True))
    safe_add_column("service_connections", sa.Column("private_account", sa.Boolean(), nullable=True))
    if not sa.inspect(connection).has_table("provider_apps"):
        op.create_table(
            "provider_apps",
            sa.Column("app", sa.String(64), primary_key=True),
            sa.Column("in_use", sa.String(16), nullable=True),
            sa.Column("in_use_by", sa.String(128), nullable=True),
            sa.Column("in_use_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("private_allowed", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("private_by", sa.String(128), nullable=True),
            sa.Column("private_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("state", sa.String(16), nullable=False, server_default="open"),
            sa.Column("state_at", sa.DateTime(timezone=True), nullable=True),
        )


def downgrade() -> None:
    connection = _writer()
    inspector = sa.inspect(connection)
    present = {table: {column["name"] for column in inspector.get_columns(table)} for table in _ADDED if inspector.has_table(table)}
    apps = inspector.has_table("provider_apps")
    used = any("client_origin" in columns and connection.scalar(sa.text(f"SELECT 1 FROM {table} WHERE client_origin <> 'own' LIMIT 1")) for table, columns in present.items())
    if used or apps and connection.scalar(sa.text("SELECT 1 FROM provider_apps WHERE in_use IS NOT NULL OR private_by IS NOT NULL LIMIT 1")):
        raise RuntimeError("Cannot downgrade: the provider's sign-in app was used or an administrator decided about it. Restore the copy made before the upgrade.")
    if apps:
        op.drop_table("provider_apps")
    for table, columns in present.items():
        for name in _ADDED[table]:
            if name in columns:
                op.drop_column(table, name)
