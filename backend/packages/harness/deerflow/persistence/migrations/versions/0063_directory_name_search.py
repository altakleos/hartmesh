"""Store and fill the normalized display name used in the session directory."""

from unicodedata import combining, normalize

import sqlalchemy as sa
from alembic import op

from deerflow.persistence.migrations._helpers import safe_add_column

revision = "0063_directory_name_search"
down_revision = "0062_user_display_name"
branch_labels = None
depends_on = None


# Historical copy of the normalizer. Future search changes must not alter
# what this revision writes.
def folded_text(value: str) -> str:
    """Lowercase and remove combining accents, without transliterating letters."""
    return "".join(letter for letter in normalize("NFD", value.lower()) if not combining(letter))


def normalize_display_name(value: str) -> str:
    """Use one space between words, regardless of how they were separated."""
    return " ".join(folded_text(value).replace("-", " ").split())


def upgrade() -> None:
    safe_add_column("users", sa.Column("display_name_search", sa.Text(), nullable=True))
    users = sa.table(
        "users",
        sa.column("id", sa.String()),
        sa.column("display_name", sa.String()),
        sa.column("display_name_search", sa.Text()),
    )
    connection = op.get_bind()
    previous = ""
    while True:
        batch = connection.execute(sa.select(users.c.id, users.c.display_name).where(users.c.id > previous, users.c.display_name.is_not(None)).order_by(users.c.id).limit(250)).all()
        if not batch:
            return
        connection.execute(
            users.update().where(users.c.id == sa.bindparam("user_id")),
            [{"user_id": account.id, "display_name_search": normalize_display_name(account.display_name)} for account in batch],
        )
        previous = batch[-1].id


def downgrade() -> None:
    if any(column["name"] == "display_name_search" for column in sa.inspect(op.get_bind()).get_columns("users")):
        op.drop_column("users", "display_name_search")
