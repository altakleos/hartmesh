"""Record what is done to accounts, and that an administrator has existed.

`0082_account_acts` follows `0081_slack_shared_app`. `account_acts` starts empty.
`installation_facts` gets `administrator_existed` when any account was stored as
an administrator, also one that is off or deleted. A role limit lowered the
stored role and nothing says from what, so an account that is older than its own
limit counts too; one that came under its limit never had the role. `users` gets
`sign_ins_recorded` (false for every account that is already here) and
`released_name`. Downgrade refuses once an act or a kept name is stored, or when
the fact can no longer be read from the accounts.
"""

from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

from deerflow.persistence.migrations._helpers import safe_add_column

revision = "0082_account_acts"
down_revision = "0081_slack_shared_app"
branch_labels = None
depends_on = None

FACT = "administrator_existed"
STORED = "SELECT 1 FROM users WHERE system_role = 'admin' LIMIT 1"
USERS = sa.table("users", sa.column("oauth_provider"), sa.column("oauth_id"), sa.column("oauth_issuer"), sa.column("created_at", sa.DateTime(timezone=True)))
LIMITS = sa.table("role_limits", sa.column("issuer"), sa.column("subject"), sa.column("limited_at", sa.DateTime(timezone=True)))


def _writer():
    connection = op.get_bind()
    if connection.dialect.name == "sqlite":
        # A write that changes nothing keeps the reads and the DDL in one transaction.
        connection.exec_driver_sql("UPDATE alembic_version SET version_num = version_num WHERE 0")
    return connection


def _issuer(value: str) -> str:
    """As limits are stored: without a slash at the end."""
    return value.strip().rstrip("/")


def _perhaps_lowered(connection) -> bool:
    """Whether a limit may have taken the role from an account of that very person.

    An account from before issuers were kept is known by its subject alone.
    """
    pairs = sa.select(USERS.c.oauth_issuer, LIMITS.c.issuer).select_from(USERS.join(LIMITS, LIMITS.c.subject == USERS.c.oauth_id))
    older = sa.or_(USERS.c.created_at.is_(None), USERS.c.created_at <= LIMITS.c.limited_at)
    rows = connection.execute(pairs.where(USERS.c.oauth_provider.is_not(None), older))
    return any(not account or _issuer(account) == _issuer(limit) for account, limit in rows.all())


def _administrator_known(connection) -> bool:
    tables = set(sa.inspect(connection).get_table_names())
    if "users" not in tables:
        return False
    return bool(connection.scalar(sa.text(STORED))) or ("role_limits" in tables and _perhaps_lowered(connection))


def upgrade() -> None:
    connection = _writer()
    if not sa.inspect(connection).has_table("account_acts"):
        op.create_table(
            "account_acts",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("act", sa.String(32), nullable=False),
            sa.Column("actor_kind", sa.String(16), nullable=False),
            sa.Column("actor_id", sa.String(36), nullable=True),
            sa.Column("account_id", sa.String(36), nullable=True),
            sa.Column("issuer", sa.String(512), nullable=True),
            sa.Column("subject", sa.String(255), nullable=True),
            sa.Column("at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("detail", sa.JSON(), nullable=True),
        )
        op.create_index("ix_account_acts_account_at", "account_acts", ["account_id", "at"])
    if not sa.inspect(connection).has_table("installation_facts"):
        op.create_table(
            "installation_facts",
            sa.Column("name", sa.String(64), primary_key=True),
            sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        )
    safe_add_column("users", sa.Column("sign_ins_recorded", sa.Boolean(), nullable=False, server_default=sa.false()))
    safe_add_column("users", sa.Column("released_name", sa.String(200), nullable=True))
    facts = sa.table("installation_facts", sa.column("name", sa.String), sa.column("at", sa.DateTime(timezone=True)))
    if _administrator_known(connection) and not connection.scalar(sa.select(sa.literal(1)).where(facts.c.name == FACT)):
        connection.execute(facts.insert().values(name=FACT, at=datetime.now(UTC)))


def downgrade() -> None:
    connection = _writer()
    inspector = sa.inspect(connection)
    tables = set(inspector.get_table_names())
    columns = {column["name"] for column in inspector.get_columns("users")} if "users" in tables else set()
    present = [name for name in ("account_acts", "installation_facts") if name in tables]
    if connection.dialect.name == "postgresql" and present:
        connection.exec_driver_sql(f"LOCK TABLE {', '.join(present)} IN ACCESS EXCLUSIVE MODE")
    acts = "account_acts" in tables and connection.scalar(sa.text("SELECT 1 FROM account_acts LIMIT 1"))
    names = "released_name" in columns and connection.scalar(sa.text("SELECT 1 FROM users WHERE released_name IS NOT NULL LIMIT 1"))
    fact = "installation_facts" in tables and connection.scalar(sa.text("SELECT 1 FROM installation_facts LIMIT 1"))
    if acts or names or (fact and not _administrator_known(connection)):
        raise RuntimeError("Cannot downgrade: what was done to accounts is recorded here and would be forgotten. Restore the copy made before the upgrade.")
    for name in present:
        op.drop_table(name)
    # A native drop keeps the rows that refer to accounts.
    for name in ("released_name", "sign_ins_recorded"):
        if name in columns:
            op.drop_column("users", name)
