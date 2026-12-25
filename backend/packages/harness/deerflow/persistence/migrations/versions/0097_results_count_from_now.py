"""Count what assignments come to as new only from here on.

``0089_tasks_of_synths`` wrote ``agent_work.news_from`` for the assignments there
were then, and later ones got it when they were made or, in the first releases
after it, not at all. No release before this one shows anybody a result, a
failure or a stop as new, so whatever ended until now would appear all at once.
Work that still goes on is not over: there it counts from the beginning of that
work, so that its end is told, also when this update is what ends it.

Only this column is written, and not for an assignment made at a set time, which
never has it. What such a task came to, a question and a review each wait by a
row of their own and go on waiting. Downgrade changes nothing: no release before
this one shows what the column is for.
"""

from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision = "0097_results_count_from_now"
down_revision = "0096_work_that_makes_news"
branch_labels = None
depends_on = None

work = sa.table("agent_work", sa.column("id"), sa.column("news_from", sa.DateTime(timezone=True)))
pieces = sa.table("scheduled_task_pieces", sa.column("work_id"))


attempts = sa.table("agent_work_attempts", sa.column("work_id"), sa.column("status"), sa.column("created_at", sa.DateTime(timezone=True)))
GOES_ON = ("starting", "running", "stopping", "uncertain")


def count_from_now(connection) -> None:
    at_a_set_time = sa.exists().where(pieces.c.work_id == work.c.id)
    # An assignment has at most one of these, begun after all that ended.
    going_on = sa.select(attempts.c.created_at).where(attempts.c.work_id == work.c.id, attempts.c.status.in_(GOES_ON)).scalar_subquery()
    now = sa.literal(datetime.now(UTC), sa.DateTime(timezone=True))
    connection.execute(work.update().where(~at_a_set_time).values(news_from=sa.func.coalesce(going_on, now)))


def upgrade() -> None:
    connection = op.get_bind()
    if sa.inspect(connection).has_table("agent_work"):
        count_from_now(connection)


def downgrade() -> None:
    """What was written says when results began to count, and stays true."""
