"""The search for the question that untied words may answer reads only rows that can change its answer.

"Every row" below is the same search with its condition taken away, which is how it read before.
"""

import random
from copy import deepcopy
from datetime import timedelta
from uuid import uuid4

import pytest
from _telegram_message_path import counted
from _telegram_repository_test_support import db as db
from sqlalchemy import delete, event, insert
from test_telegram_work_card_inputs import card
from test_telegram_work_interaction_delivery import guard_for
from test_telegram_work_source_delivery import work_delivery as work_delivery
from test_telegram_work_untied_source import untied
from test_work_attention_pages import work_pages as work_pages

from app.telegram_bots import work_untied_source
from app.telegram_bots.callbacks import CallbackRefused
from app.telegram_bots.producer import PermanentDeliveryError
from deerflow.persistence.telegram_bots.model import TelegramInboundMarkRow, TelegramOutboxRow

pytestmark = pytest.mark.asyncio

PREVIOUS, ORIGIN = 850, 900


async def chat_of(e):
    """A synth's question, an earlier message of the person, and the words that have no target."""
    await card(e, "information")
    await untied(e, message=PREVIOUS)
    origin = await untied(e, message=ORIGIN)
    async with e.db.sessions() as reader:
        question = await reader.get(TelegramOutboxRow, e.identity)
        fields = {column.key: deepcopy(getattr(question, column.key)) for column in TelegramOutboxRow.__mapper__.column_attrs}
        fields["class_"] = question.class_
        accepted = (await reader.get(TelegramInboundMarkRow, (e.link.id, ORIGIN, e.link.chat_id))).accepted_at
    accepted = work_untied_source._aware(accepted)
    return origin, fields, accepted


def copy_of(fields, *, parts, identity=None, **changes):
    identity = identity or uuid4().hex
    return {**deepcopy(fields), "id": identity, "dedupe_key": f"copy:{identity}", "parts": parts, **changes}


def part(fields, ids, stamp, **changes):
    return {**deepcopy(fields["parts"][-1]), "message_ids": ids, "sent_at": stamp if isinstance(stamp, str) else stamp.isoformat(), "state": "sent", **changes}


async def replace(e, fields, rows):
    async with e.db.sessions.begin() as writer:
        await writer.execute(delete(TelegramOutboxRow).where(TelegramOutboxRow.id != fields["id"]))
        if rows:
            columns = TelegramOutboxRow.__mapper__.column_attrs
            await writer.execute(insert(TelegramOutboxRow.__table__), [{column.columns[0].name: row[column.key] for column in columns} for row in rows])


async def set_question(e, parts, **changes):
    async with e.db.sessions.begin() as writer:
        row = await writer.get(TelegramOutboxRow, e.identity)
        row.parts = parts
        for name, value in changes.items():
            setattr(row, name, value)


async def answer(e, origin):
    try:
        found = await work_untied_source.WorkUntiedSource(e.plans).find(e.link, origin, guard=await guard_for(e))
    except CallbackRefused:
        return "refused"
    except PermanentDeliveryError:  # The winning row does not fit its own saved basis.
        return "invalid"
    return None if found is None else (found.outbox_id, found.presentation_version, found.group_id)


async def every_row(e, origin, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(work_untied_source, "_newer", lambda *_: None)
        return await answer(e, origin)


def history(fields, accepted, choose):
    """Rows as a chat keeps them: sent, edited, split, removed, sent again, and sent out of order."""
    rows = []
    newest = choose.choice([PREVIOUS - 1, PREVIOUS, PREVIOUS + 30])  # Half the chats have nothing newer.
    for index in range(choose.randrange(1, 9)):
        parts = []
        for piece in range(choose.choice([1, 1, 2, 4])):
            state = choose.choice(["sent"] * 6 + ["pending", "failed", "sending", "retired"])
            count = choose.choice([1, 1, 1, 3, 0])
            ids = [choose.randrange(PREVIOUS - 20, newest + 1) for _ in range(count)]
            if choose.random() < 0.05:
                ids.append(ORIGIN + choose.randrange(1, 5))
            if choose.random() < 0.04:  # Damaged.
                ids.append(choose.choice(["12", None, 0, -3]))
            # Telegram's order and the database's clock need not agree. No two stamps are equal by chance.
            stamp = accepted + timedelta(seconds=choose.choice([-86400, -600, -5, 5]), microseconds=index * 100 + piece)
            parts.append(part(fields, ids if state != "pending" else [], stamp, state=state, kind=choose.choice(["text"] * 5 + ["keyboard", "edit", "document"])))
        payload = deepcopy(fields["payload"])
        if choose.random() < 0.15:
            payload["kind"] = "keyboard_cleanup"
        rows.append(copy_of(fields, parts=parts, payload=payload, state=choose.choice(["sent", "sent", "pending", "failed"])))
    if rows and choose.random() < 0.2:  # Two rows that claim the same message at the same moment.
        rows.append(copy_of(fields, parts=deepcopy(choose.choice(rows)["parts"])))
    return rows


def ties_below(rows, accepted):
    """Two rows at one old position: reading all of them refused or not by the order of their random ids."""
    seen = {}
    for row in rows:
        for piece in row["parts"]:
            for message_id in piece["message_ids"]:
                if type(message_id) is int and message_id <= PREVIOUS:
                    seen.setdefault((message_id, piece["sent_at"]), set()).add(row["id"])
    return any(len(owners) > 1 for owners in seen.values())


async def test_generated_chats_answer_as_reading_every_row_does(work_delivery, monkeypatch):
    e = work_delivery
    origin, fields, accepted = await chat_of(e)
    choose, outcomes = random.Random(20261227), []
    original = fields["parts"]
    for _ in range(40):
        rows = history(fields, accepted, choose)
        while ties_below(rows, accepted):
            rows = history(fields, accepted, choose)
        stamp = accepted - timedelta(seconds=30)
        message_id = choose.choice([PREVIOUS - 40, PREVIOUS, PREVIOUS + 1, PREVIOUS + 25, PREVIOUS + 45])
        await set_question(e, [{**piece, "message_ids": [message_id], "sent_at": stamp.isoformat()} for piece in original])
        await replace(e, fields, rows)
        expected = await every_row(e, origin, monkeypatch)
        assert await answer(e, origin) == expected, (message_id, [row["parts"] for row in rows])
        outcomes.append("found" if isinstance(expected, tuple) else expected)
    counts = {kind: outcomes.count(kind) for kind in set(outcomes)}
    assert min(counts.get(kind, 0) for kind in ("found", None, "refused")) >= 3, counts


# One chat takes every case in turn: the fixtures cost more than the searches.
async def test_damaged_rows_refuse_only_where_they_could_matter(work_delivery, monkeypatch):
    e = work_delivery
    origin, fields, accepted = await chat_of(e)
    before = accepted - timedelta(days=9)
    for ids in (["12"], [None], [0], [-3], [True], [800, "12"]):  # Ids that cannot be compared, however old.
        await replace(e, fields, [copy_of(fields, parts=[part(fields, ids, before)])])
        assert await every_row(e, origin, monkeypatch) == "refused", ids
        assert await answer(e, origin) == "refused", ids
    await set_question(e, [{**piece, "message_ids": [PREVIOUS + 1]} for piece in fields["parts"]])
    for message_id in (PREVIOUS - 5, PREVIOUS + 5):  # A time that cannot be read.
        await replace(e, fields, [copy_of(fields, parts=[part(fields, [message_id], "2026-01-01T00:00:00")])])
        assert await every_row(e, origin, monkeypatch) == "refused"
        found = await answer(e, origin)
        assert found[0] == e.identity if message_id < PREVIOUS else found == "refused", message_id
    # Words that PostgreSQL's JSON operators cannot open, or that only look like them.
    for words in ("a\x00b", "a typed \\u0000 and \\ud800", "\U0001f600"):
        for message_id in (PREVIOUS - 5, PREVIOUS + 5):
            old = part(fields, [message_id], before, source_ref={"key": "answer.text", "values": {"words": words}})
            await replace(e, fields, [copy_of(fields, parts=[old], state="pending")])
            expected = await every_row(e, origin, monkeypatch)
            assert await answer(e, origin) == expected != "refused", (words, message_id)
    # A newer id behind the message_id column: an empty column, and ids of which only an earlier one is newer.
    for column, ids, state in ((None, [PREVIOUS + 3], "failed"), (None, [PREVIOUS + 3], "skipped"), (PREVIOUS - 2, [PREVIOUS - 4, PREVIOUS + 3, PREVIOUS - 2], "failed")):
        await replace(e, fields, [copy_of(fields, parts=[part(fields, ids, before)], message_id=column, state=state)])
        assert await every_row(e, origin, monkeypatch) is None
        assert await answer(e, origin) is None, (column, ids, state)
    # With no earlier message there is nothing to compare with.
    await replace(e, fields, [])
    async with e.db.sessions.begin() as writer:
        await writer.execute(delete(TelegramInboundMarkRow).where(TelegramInboundMarkRow.message_id < ORIGIN))
    assert (await answer(e, origin))[0] == e.identity


async def test_old_rows_are_not_read_and_the_database_judges_each_row_once(work_delivery):
    e = work_delivery
    origin, fields, accepted = await chat_of(e)
    await set_question(e, [{**piece, "message_ids": [PREVIOUS + 1]} for piece in fields["parts"]])
    old = [part(fields, [PREVIOUS - 1, PREVIOUS], accepted - timedelta(days=9)), part(fields, [], accepted, state="pending")]
    newer = [part(fields, [PREVIOUS + 1], accepted - timedelta(days=9), state="failed")]
    loaded = []

    def note(row, _):
        loaded.append(row.id)

    cost = {}
    never_sent = {"message_id": None, "state": "skipped"}  # Muted, or gathered into a digest.
    for name, size, parts, columns in (("few old", 20, old, {}), ("many old", 2000, old, {}), ("never sent", 2000, old[1:], never_sent), ("many newer", 250, newer, {})):
        await replace(e, fields, [copy_of(fields, parts=parts, **columns) for _ in range(size)])
        event.listen(TelegramOutboxRow, "load", note)
        try:
            async with counted(e.db.engine) as statements:
                assert (await answer(e, origin))[0] == e.identity
        finally:
            event.remove(TelegramOutboxRow, "load", note)
        asked = sum("jsonb_path_exists" in statement or "json_each" in statement for statement in statements)
        cost[name] = (len(statements), asked, len(loaded))
        loaded.clear()
    assert cost["many old"] == cost["never sent"] == cost["few old"], cost
    assert cost["many newer"][:2] == cost["few old"][:2] and cost["few old"][1] == 1, cost
    assert cost["many newer"][2] >= 250, cost
