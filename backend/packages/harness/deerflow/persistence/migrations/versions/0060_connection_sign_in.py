"""Store service switches, clients, connected accounts and pending sign-ins."""

import sqlalchemy as sa
from alembic import op

revision = "0060_connection_sign_in"
down_revision = "0059_synths"
branch_labels = None
depends_on = None

_metadata = sa.MetaData()

connection_services = sa.Table(
    "connection_services",
    _metadata,
    sa.Column("service_id", sa.String(64), primary_key=True),
    sa.Column("enabled", sa.Boolean, nullable=False),
    sa.Column("enabled_by", sa.String(128), nullable=False),
    sa.Column("enabled_at", sa.DateTime(timezone=True), nullable=False),
)

connection_clients = sa.Table(
    "connection_clients",
    _metadata,
    sa.Column("client_key", sa.String(64), primary_key=True),
    sa.Column("client_id", sa.String(255), nullable=False),
    sa.Column("client_secret_enc", sa.Text, nullable=True),
    sa.Column("source", sa.String(16), nullable=False),
    sa.Column("redirect_uri", sa.String(512), nullable=False),
    sa.Column("refused_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("set_by", sa.String(128), nullable=False),
    sa.Column("set_at", sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("source IN ('registered', 'provided')", name="ck_connection_clients_source"),
)

service_connections = sa.Table(
    "service_connections",
    _metadata,
    sa.Column("id", sa.String(32), primary_key=True),
    sa.Column("service_id", sa.String(64), nullable=False),
    sa.Column("scope", sa.String(16), nullable=False),
    sa.Column("owner_user_id", sa.String(64), nullable=True),
    sa.Column("method", sa.String(8), nullable=False),
    sa.Column("client_id", sa.String(255), nullable=True),
    sa.Column("connected_by", sa.String(128), nullable=False),
    sa.Column("connected_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("account_label", sa.String(200), nullable=True),
    sa.Column("scopes_granted", sa.JSON, nullable=False),
    sa.Column("state", sa.String(24), nullable=False),
    sa.Column("state_reason", sa.String(24), nullable=True),
    sa.Column("state_since", sa.DateTime(timezone=True), nullable=False),
    sa.Column("access_token_enc", sa.Text, nullable=False),
    sa.Column("refresh_token_enc", sa.Text, nullable=True),
    sa.Column("access_expires_at", sa.Double, nullable=True),
    sa.Column("last_ok_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("last_error_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("version", sa.BigInteger, nullable=False),
    sa.Column("refresh_lease_owner", sa.String(36), nullable=True),
    sa.Column("refresh_lease_until", sa.Double, nullable=True),
    sa.CheckConstraint("scope IN ('company', 'personal') AND ((scope = 'company') = (owner_user_id IS NULL))", name="ck_service_connections_scope"),
    sa.CheckConstraint("method IN ('sign-in', 'key') AND ((method = 'sign-in') = (client_id IS NOT NULL))", name="ck_service_connections_method"),
    sa.CheckConstraint("state IN ('connected', 'needs-reconnect') AND ((state = 'connected') = (state_reason IS NULL))", name="ck_service_connections_state"),
    sa.CheckConstraint("state_reason IS NULL OR state_reason IN ('token-refused', 'renewal-refused', 'key-refused', 'client-replaced')", name="ck_service_connections_reason"),
    sa.Index("uq_service_connections_company", "service_id", unique=True, sqlite_where=sa.text("scope = 'company'"), postgresql_where=sa.text("scope = 'company'")),
    sa.Index("uq_service_connections_personal", "service_id", "owner_user_id", unique=True, sqlite_where=sa.text("scope = 'personal'"), postgresql_where=sa.text("scope = 'personal'")),
    sa.Index("ix_service_connections_owner", "owner_user_id"),
)

service_sign_ins = sa.Table(
    "service_sign_ins",
    _metadata,
    sa.Column("state_hash", sa.String(64), primary_key=True),
    sa.Column("user_id", sa.String(64), nullable=False),
    sa.Column("service_id", sa.String(64), nullable=False),
    sa.Column("scope", sa.String(16), nullable=False),
    sa.Column("client_id", sa.String(255), nullable=False),
    sa.Column("code_verifier_enc", sa.Text, nullable=False),
    sa.Column("return_to", sa.String(512), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("outcome", sa.String(32), nullable=True),
    sa.Column("outcome_detail", sa.String(200), nullable=True),
    sa.Column("outcome_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("outcome_seen_at", sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("scope IN ('company', 'personal')", name="ck_service_sign_ins_scope"),
    sa.Index("ix_service_sign_ins_user", "user_id", "created_at"),
    sa.Index("ix_service_sign_ins_outcome", "user_id", "outcome_at"),
)

_tables = (
    connection_services,
    connection_clients,
    service_connections,
    service_sign_ins,
)


def _bind_for_ddl():
    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        # SQLite in legacy transaction mode otherwise autocommits schema changes.
        # A write with no matching rows keeps this DDL and Alembic's stamp atomic.
        bind.exec_driver_sql("UPDATE alembic_version SET version_num = version_num WHERE 0")
    return bind


def upgrade() -> None:
    bind = _bind_for_ddl()
    for table in _tables:
        table.create(bind, checkfirst=True)


def downgrade() -> None:
    bind = _bind_for_ddl()
    for table in reversed(_tables):
        table.drop(bind, checkfirst=True)
