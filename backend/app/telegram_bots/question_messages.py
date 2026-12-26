"""What became of the messages about a question, once scheduled tasks are ready.

A question can have several: a message that ended without being sent makes room for
another one. Only a message that was sent, or is on its way, shows the question.
"""

from sqlalchemy import String, cast, func, or_, select

from deerflow.agent_instances import timed_tasks
from deerflow.persistence.telegram_bots.model import TelegramOutboxRow

# Why a question was not sent to somebody who wants no messages.
MUTED = "not-wanted"


def never_sent(message=TelegramOutboxRow):
    """Whether this message ended without telling its reader anything. One in a digest was told there."""
    ended = message.state.in_(("skipped", "failed")) & message.sent_at.is_(None)
    return ended & func.coalesce(message.skip_reason, "").not_in(("in-digest", MUTED)) & ~cast(message.parts, String).contains('"state": "sent"', autoescape=True)


def shows_nothing(message=TelegramOutboxRow):
    """Whether no message in the chat came of this one, so that there is none to change either."""
    return or_(never_sent(message), func.coalesce(message.skip_reason, "") == MUTED)


async def showing_nothing(session, messages) -> set[str]:
    """Those of these messages, by their ids."""
    if not timed_tasks.SYNTH_TASKS_READY or not messages:
        return set()
    return set(await session.scalars(select(TelegramOutboxRow.id).where(TelegramOutboxRow.id.in_([message.id for message in messages]), shows_nothing())))


async def failure_was_told(session, row) -> bool:
    """Whether an earlier message about the same question failed, which its reader was told then. A retry they ask for says so again."""
    if not timed_tasks.SYNTH_TASKS_READY or row.request_id is None or row.class_ != "question" or row.payload.get("failure_version", 0) > 1:
        return False
    other = TelegramOutboxRow
    about = (other.link_id == row.link_id, other.binding_generation == row.binding_generation, other.request_id == row.request_id, other.class_ == "question", other.id != row.id)
    return await session.scalar(select(other.id).where(*about, other.state == "failed", ~other.dedupe_key.startswith("edit:")).limit(1)) is not None
