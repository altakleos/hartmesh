"""Close what earlier releases left open for passing a question to another person.

A question now has one possible recipient, the synth's owner. An unfinished
action that passed one on would otherwise hold its question, and an unsent notice
that nobody can answer one would wait for good. Nothing is sent for either.
"""

from sqlalchemy import select, update

from deerflow.persistence.telegram_bots.model import TelegramActRow, TelegramOutboxRow

_NOTICES = ("request.unrouted", "request.rerouted")


async def close_passed_on(sessions, now):
    async with sessions() as session, session.begin():
        await session.execute(update(TelegramActRow).where(TelegramActRow.kind == "route", TelegramActRow.state.in_(("pending", "waiting", "uncertain"))).values(state="refused", reason="superseded", updated_at=now))
        waiting = await session.scalars(select(TelegramOutboxRow).where(TelegramOutboxRow.state == "pending", TelegramOutboxRow.payload["work_event_intent"]["key"].as_string().in_(_NOTICES)).with_for_update(skip_locked=True))
        for row in waiting:
            if not any(part.get("state") == "sent" for part in row.parts):
                row.state, row.skip_reason, row.closed_at = "skipped", "superseded", now
