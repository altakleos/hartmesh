"""Add the marks a company key moved from a previous release's tables carries.

``unreadable``: a saved key whose value could not be decrypted; it is
kept, marked, and answers nothing. ``setting``: the environment setting a key
saved under "Provider keys" stood for, on the key and on each record of its
changes. ``own_first``: a key's own ``first`` while a setting that joined it
holds it. ``company_moved_models``: each saved model the move wrote, by name
and revision. The move itself runs at Gateway start, where the secret is
known; a downgrade drops these marks.
"""

import sqlalchemy as sa
from alembic import op

from deerflow.persistence.migrations._helpers import safe_add_column, safe_drop_column

revision = "0069_company_key_marks"
down_revision = "0068_company_model_keys"
branch_labels = None
depends_on = None


def _tables():
    conn = op.get_bind()
    if conn.dialect.name == "sqlite":
        conn.exec_driver_sql("UPDATE alembic_version SET version_num=version_num WHERE 0")
    return set(sa.inspect(conn).get_table_names())


def upgrade() -> None:
    safe_add_column("company_model_keys", sa.Column("unreadable", sa.Boolean, nullable=False, server_default=sa.false()))
    safe_add_column("company_model_keys", sa.Column("setting", sa.String(64), nullable=True))
    safe_add_column("company_model_keys", sa.Column("own_first", sa.Boolean, nullable=True))
    safe_add_column("company_model_events", sa.Column("setting", sa.String(64), nullable=True))
    if "company_moved_models" not in _tables():
        op.create_table(
            "company_moved_models",
            sa.Column("sequence", sa.Integer, primary_key=True),
            sa.Column("name", sa.String(100), nullable=False),
            sa.Column("revision", sa.String(64), nullable=True),
        )


def downgrade() -> None:
    if "company_moved_models" in _tables():
        op.drop_table("company_moved_models")
    safe_drop_column("company_model_events", "setting")
    safe_drop_column("company_model_keys", "own_first")
    safe_drop_column("company_model_keys", "setting")
    safe_drop_column("company_model_keys", "unreadable")
