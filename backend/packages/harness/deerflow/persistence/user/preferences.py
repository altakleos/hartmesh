"""Durable per-user preferences; updates touch only explicitly supplied keys."""

from sqlalchemy import JSON, func, literal, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from deerflow.persistence.run.model import RunRow
from deerflow.persistence.user.model import UserPreferenceRow, UserRow

FIRST_SYNTH_OFFER_ANSWERED = "first_synth_offer_answered"


class UserPreferencesRepository:
    def __init__(self, sessions):
        self.sessions = sessions

    async def get(self, user_id: str) -> dict:
        async with self.sessions() as session:
            rows = (await session.execute(select(UserPreferenceRow).where(UserPreferenceRow.user_id == user_id))).scalars()
            return {row.key: row.value for row in rows}

    async def has_finished_reply(self, user_id: str) -> bool:
        """Recognize completed replies that predate the browser preference."""
        statement = (
            select(RunRow.run_id)
            .where(
                RunRow.user_id == user_id,
                RunRow.operation_kind == "run",
                RunRow.status == "success",
                RunRow.stop_reason.is_(None),
                func.length(func.trim(RunRow.first_human_message)) > 0,
                func.length(func.trim(RunRow.last_ai_message)) > 0,
            )
            .limit(1)
        )
        async with self.sessions() as session:
            return await session.scalar(statement) is not None

    async def patch(self, user_id: str, values: dict) -> None:
        async with self.sessions() as session, session.begin():
            insert = pg_insert if session.bind.dialect.name == "postgresql" else sqlite_insert
            # Consistent key order also avoids opposite-order row-lock cycles.
            for key, value in sorted(values.items()):
                if key == FIRST_SYNTH_OFFER_ANSWERED:
                    # A session authorized before seat release must not recreate this choice.
                    seated_owner = select(UserRow.id, literal(key), literal(value, type_=JSON)).where(UserRow.id == user_id, UserRow.released_at.is_(None)).with_for_update()
                    statement = insert(UserPreferenceRow).from_select(["user_id", "key", "value"], seated_owner)
                else:
                    statement = insert(UserPreferenceRow).values(user_id=user_id, key=key, value=value)
                await session.execute(statement.on_conflict_do_update(index_elements=["user_id", "key"], set_={"value": statement.excluded.value}))
