"""Locate the latest acknowledged Work question before an untied human input."""

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select, text

from app.telegram_bots.callbacks import CallbackRefused, _aware, _validate_rows
from app.telegram_bots.inbox import InboxRow
from app.telegram_bots.work_interaction_delivery import acknowledged_source
from app.telegram_bots.work_requests import WorkRequestRead
from deerflow.persistence.telegram_bots.model import TelegramCallbackRow, TelegramInboundMarkRow, TelegramOutboxRow
from deerflow.utils.file_io import await_drained

# The rows that the search has to read, as the database tells them apart: those with a message id that is not a number
# from 1 to the previous message's. A row that stays behind could not have changed the answer, which needs a newer id.
# What is no such number comes back and is judged below. Telegram's ids alone decide, no clock. Two other columns only
# bring rows back unopened, which spares the parsing, and never leave one behind: a newer message_id, and an empty one
# unless the row was skipped. Muted and digested rows are skipped without ever being sent and pile up, so their parts
# are looked at. PostgreSQL opens no JSON document that holds a NUL (see 0088_stored_nul), and some stored parts may:
# any with a \u escape come back unopened. There the document is turned into text once (OFFSET 0) for both looks.
_NEWER = {
    "postgresql": r"""CASE WHEN telegram_outbox.message_id > :previous OR (telegram_outbox.message_id IS NULL AND telegram_outbox.state <> 'skipped') THEN true ELSE (
        SELECT CASE WHEN strpos(doc.parts, '\u') > 0 THEN true ELSE jsonb_path_exists(CAST(doc.parts AS jsonb),
            '$[*].message_ids[*] ? (!(@.type() == "number" && @ > 0 && @ <= $previous))', jsonb_build_object('previous', CAST(:previous AS bigint))) END
        FROM (SELECT CAST(telegram_outbox.parts AS text) AS parts OFFSET 0) AS doc) END""",
    "sqlite": """CASE WHEN telegram_outbox.message_id > :previous OR (telegram_outbox.message_id IS NULL AND telegram_outbox.state <> 'skipped') THEN 1 ELSE EXISTS (
        SELECT 1 FROM json_each(telegram_outbox.parts) AS part, json_each(telegram_outbox.parts, part.fullkey || '.message_ids') AS sent
        WHERE NOT (sent.type IN ('integer', 'real') AND sent.value > 0 AND sent.value <= :previous)) END""",
}


def _newer(dialect, previous):
    """None reads every row: the chat holds no earlier message to compare with."""
    return None if previous is None else text(_NEWER[dialect]).bindparams(previous=previous)


@dataclass(frozen=True)
class UntiedQuestion:
    outbox_id: str
    presentation_version: int
    group_id: str
    source: WorkRequestRead
    origin: InboxRow


class WorkUntiedSource:
    def __init__(self, plans):
        self.plans, self.inbox, self.callbacks = plans, plans.outbox.inbox, plans.callbacks

    async def find(self, link, origin, *, guard, session=None, voice=False):
        """Return a locator, never route text or infer consent to save it."""

        async def perform():
            async with self.callbacks.writer(link, guard, session=session) as writer:
                mark = (await self.inbox._rows(writer, [origin]))[0]
                self.inbox._current(link, mark)
                raw = mark.sanitized_input
                valid = type(raw) is dict and (
                    set(raw) == {"type", "voice"} and raw["type"] == "voice" if voice else not set(raw) - {"type", "text"} and raw.get("type", "text") == "text" and type(raw.get("text")) is str and bool(raw["text"].strip())
                )
                if link.agent_kind != "instance" or mark.route_kind is not None or not valid:
                    return None
                previous = await writer.scalar(
                    select(func.max(TelegramInboundMarkRow.message_id)).where(
                        TelegramInboundMarkRow.link_id == link.id,
                        TelegramInboundMarkRow.chat_id == mark.chat_id,
                        TelegramInboundMarkRow.message_thread_id == mark.message_thread_id,
                        TelegramInboundMarkRow.binding_generation == link.binding_generation,
                        TelegramInboundMarkRow.message_id < mark.message_id,
                    )
                )
                newer = _newer(writer.get_bind().dialect.name, previous)
                latest, parent, latest_part = None, None, None
                query = select(TelegramOutboxRow).where(
                    TelegramOutboxRow.link_id == link.id,
                    TelegramOutboxRow.owner_user_id == link.owner_user_id,
                    TelegramOutboxRow.binding_generation == link.binding_generation,
                    TelegramOutboxRow.chat_id == mark.chat_id,
                    TelegramOutboxRow.message_thread_id == mark.message_thread_id,
                )
                if newer is not None:
                    query = query.where(newer)
                # One statement, so the database judges each row once; the rows arrive 100 at a time.
                rows = await writer.stream_scalars(query.order_by(TelegramOutboxRow.id).execution_options(yield_per=100))
                try:
                    async for page in rows.partitions():
                        for row in page:
                            if row.payload.get("kind") == "keyboard_cleanup":
                                continue
                            for part in row.parts:
                                # Removing only markup does not replace the question.
                                if part.get("kind") == "keyboard" or part.get("state") != "sent":
                                    continue
                                for message_id in part.get("message_ids", []):
                                    if type(message_id) is not int or message_id <= 0:
                                        raise CallbackRefused()
                                    if message_id >= mark.message_id:
                                        continue
                                    stamp = datetime.fromisoformat(part["sent_at"])
                                    if stamp.utcoffset() is None:
                                        raise CallbackRefused()
                                    if stamp > _aware(mark.accepted_at):
                                        continue
                                    position = (message_id, stamp)
                                    if latest is None or position > latest:
                                        latest, parent, latest_part = position, row, part
                                    elif position == latest and parent.id != row.id:
                                        raise CallbackRefused()
                finally:
                    await rows.close()
                if parent is None or previous is not None and previous >= latest[0]:
                    return None
                basis = parent.payload.get("work_request_basis", {})
                comment = parent.payload.get("work_outcome_basis", {}).get("version") == 5
                if (not comment and basis.get("version") not in {1, 2, 3, 4}) or basis.get("interaction", {}).get("view") == "prompt" or parent.instance_id != link.agent_ref:
                    return None
                if latest_part["presentation_version"] != parent.payload["presentation_version"] or parent.state != "sent":
                    return None
                if basis.get("concealed") is True:
                    return None
                source = acknowledged_source(link, parent)
                parts = [part for part in parent.parts if part["presentation_version"] == parent.payload["presentation_version"]]
                if any(_aware(datetime.fromisoformat(part["sent_at"])) > _aware(mark.accepted_at) for part in parts):
                    return None
                groups = {part.get("callback_group_id") for part in parts} - {None}
                if len(groups) != 1:
                    return None
                controls = list(await writer.scalars(select(TelegramCallbackRow).where(TelegramCallbackRow.group_id.in_(groups))))
                _validate_rows(parent, controls)
                if any(row.consumed_at is not None or "work_action_id" in row.payload for row in controls):
                    return None
                try:
                    for control in controls:
                        self.callbacks._usable(control)
                except CallbackRefused:
                    return None
                return UntiedQuestion(parent.id, parent.payload["presentation_version"], next(iter(groups)), source, InboxRow.from_row(mark))

        return await await_drained(perform())
