"""Keep the tokens of a provider's chat app that are not in use.

`0081_slack_shared_app` follows `0080_provider_apps` and adds one empty table.
Downgrade refuses once a token is stored or an administrator chose between the
two Slack apps: the release before would take a stored provider's app for a
company's own app without keys.
"""

import sqlalchemy as sa
from alembic import op

revision = "0081_slack_shared_app"
down_revision = "0080_provider_apps"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if not sa.inspect(op.get_bind()).has_table("channel_app_tokens"):
        op.create_table(
            "channel_app_tokens",
            sa.Column("id", sa.String(32), primary_key=True),
            sa.Column("provider", sa.String(64), nullable=False),
            sa.Column("purpose", sa.String(16), nullable=False),
            sa.Column("team_id", sa.String(128), nullable=False),
            sa.Column("team_name", sa.String(256), nullable=True),
            sa.Column("bot_user_id", sa.String(128), nullable=True),
            sa.Column("token_enc", sa.Text(), nullable=False),
            sa.Column("user_id", sa.String(64), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("tried_at", sa.DateTime(timezone=True), nullable=True),
            sa.CheckConstraint("purpose IN ('asked', 'leaving')", name="ck_channel_app_tokens_purpose"),
        )


def downgrade() -> None:
    connection = op.get_bind()
    if connection.dialect.name == "sqlite":
        # A write that changes nothing keeps the guard and the DDL in one transaction.
        connection.exec_driver_sql("UPDATE alembic_version SET version_num = version_num WHERE 0")
    present = sa.inspect(connection).has_table("channel_app_tokens")
    if (present and connection.scalar(sa.text("SELECT 1 FROM channel_app_tokens LIMIT 1"))) or connection.scalar(sa.text("SELECT 1 FROM provider_apps WHERE app = 'chat:slack' AND in_use IS NOT NULL")):
        raise RuntimeError("Cannot downgrade: the provider's Slack app was used or an administrator chose between the two apps. Restore the copy made before the upgrade.")
    if present:
        op.drop_table("channel_app_tokens")
