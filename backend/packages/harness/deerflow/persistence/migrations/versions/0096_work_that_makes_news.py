"""Find the assignments whose end is news without reading the others.

A repeating task makes an assignment each time, and those have no
``agent_work.news_from``. The index leaves them out, however many there are. It
holds no data of its own, so downgrade drops it.
"""

import sqlalchemy as sa
from alembic import op

revision = "0096_work_that_makes_news"
down_revision = "0095_thread_model_choices"
branch_labels = None
depends_on = None

INDEX, WORK = "ix_agent_work_news", "agent_work"


def _present() -> bool | None:
    """Whether the index is there; None without its table."""
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table(WORK):
        return None
    return INDEX in {index["name"] for index in inspector.get_indexes(WORK)}


def upgrade() -> None:
    if _present() is False:
        makes_news = sa.text("news_from IS NOT NULL")
        op.create_index(INDEX, WORK, ["instance_id"], sqlite_where=makes_news, postgresql_where=makes_news)


def downgrade() -> None:
    if _present():
        op.drop_index(INDEX, table_name=WORK)
