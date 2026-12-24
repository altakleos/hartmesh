"""Run inside each signed Gateway: which stored JSON holds a NUL, and whether a query can still open it.

It runs on releases older than this file and reads tables, never that release's own classes. A NUL is told from a
typed backslash followed by ``u0000`` here by reading the text escape by escape, not with the migration's pattern.
"""

import asyncio
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import sqlalchemy as sa

MIGRATION = "0088_stored_nul.py"
#: What a person sends: a NUL, which shows nowhere, and the same escape typed as text, which must stay.
SENT = "acceptance:timing with a hidden \x00 character and a typed \\u0000"
SHOWN = SENT.replace("\x00", "")
TELEGRAM = "7" * 32
TELEGRAM_COLUMN = "telegram_outbox.payload"
WEB_COLUMN = "runs.run_inputs_json"


def without_nul(text):
    """The JSON text with each escaped NUL taken out and every other character kept."""
    kept, at = [], 0
    while at < len(text):
        step = 1 if text[at] != "\\" else 6 if text[at + 1] == "u" else 2
        if text[at : at + step] != "\\u0000":
            kept.append(text[at : at + step])
        at += step
    return "".join(kept)


def telegram_document():
    return {"delivery_kind": "primary_reply", "reply_basis": {"version": 2, "outcome": {"kind": "model_text", "text": SENT}}}


def repairs():
    """Whether the installed release has the migration; from then on it stores no NUL either."""
    from deerflow.persistence.bootstrap import _MIGRATIONS_DIR

    return (Path(_MIGRATIONS_DIR) / "versions" / MIGRATION).is_file()


def seed(connection, owner):
    """One delivered Telegram reply with a NUL. Its bot's token cannot be opened, so no bot is ever asked."""
    if repairs():
        return
    now = datetime.now(UTC)
    link = {
        "id": TELEGRAM, "owner_user_id": owner, "agent_kind": "lead_agent", "agent_ref": "lead_agent", "bot_id": 9000000001, "bot_username": "rehearsal_bot", "encrypted_token": "not-a-token", "token_revision": 1,
        "connect_conflict_epoch": 0, "origin": "pasted", "can_manage_bots": False, "bind_mode": "code", "binding_generation": 0, "state": "held", "health": "ok", "topics_enabled": False, "profile_pending": False,
        "profile_version": 0, "notices": {}, "created_at": now, "updated_at": now,
    }  # fmt: skip
    reply = {
        "id": TELEGRAM, "link_id": TELEGRAM, "owner_user_id": owner, "dedupe_key": "rehearsal", "class": "reply", "binding_generation": 0, "payload": telegram_document(), "parts": [], "state": "sent",
        "not_before": now, "attempts": 1, "sent_at": now, "closed_at": now, "created_at": now,
    }  # fmt: skip
    for name, values in (("telegram_bot_links", link), ("telegram_outbox", reply)):
        table = sa.Table(name, sa.MetaData(), autoload_with=connection, resolve_fks=False)
        connection.execute(table.insert().values({key: value for key, value in values.items() if key in table.c}))


def opens(connection, table, column):
    """Whether a query can open every document of the column, as the product's own queries do."""
    quote = connection.dialect.identifier_preparer.quote
    opened = f"{quote(column)} ->> 'rehearsal'" if connection.dialect.name == "postgresql" else f"json_extract({quote(column)}, '$.rehearsal')"
    try:
        with connection.begin_nested():
            connection.execute(sa.text(f"SELECT count({opened}) FROM {quote(table)}"))
    except sa.exc.DBAPIError as error:
        assert "unsupported Unicode escape sequence" in str(error), error
        return False
    return True


def read(connection):
    """Every JSON document that holds a NUL or the typed escape, as its stored text, and the columns no query can open."""
    inspector, quote = sa.inspect(connection), connection.dialect.identifier_preparer.quote
    documents, blocked = {}, []
    for table in inspector.get_table_names():
        key = inspector.get_pk_constraint(table)["constrained_columns"]
        for column in inspector.get_columns(table):
            # PostgreSQL's jsonb takes no NUL.
            if type(column["type"]).__name__ != "JSON":
                continue
            name = column["name"]
            identity = " || ':' || ".join(f"CAST({quote(part)} AS TEXT)" for part in key)
            rows = connection.execute(sa.text(f"SELECT {identity}, CAST({quote(name)} AS TEXT) FROM {quote(table)} WHERE CAST({quote(name)} AS TEXT) LIKE :escape"), {"escape": "%u0000%"}).all()
            if rows:
                documents[f"{table}.{name}"] = {row: text for row, text in rows}
                if not opens(connection, table, name):
                    blocked.append(f"{table}.{name}")
    return {"database": connection.dialect.name, "repairs": repairs(), "documents": documents, "blocked": sorted(blocked)}


def held(state):
    """The columns with a document that holds a NUL, not only the typed escape."""
    return sorted(name for name, rows in state["documents"].items() if any(without_nul(text) != text for text in rows.values()))


def check_saved(saved):
    """What the older release left: on PostgreSQL both a web chat and a Telegram reply that no query can open."""
    assert WEB_COLUMN in saved["documents"], "the message with a typed escape was not stored; nothing would be checked"
    expected = [] if saved["repairs"] else [TELEGRAM_COLUMN, WEB_COLUMN]
    assert set(expected) <= set(saved["blocked"]) and bool(expected) == bool(saved["blocked"]), saved
    assert held(saved) == saved["blocked"], saved
    return saved["blocked"]


def compare_upgrade(saved, candidate):
    """On PostgreSQL the NUL is gone from every document and nothing else is; SQLite, which opens them, keeps every byte."""
    kept = saved["documents"]
    if candidate["database"] == "postgresql" and candidate["repairs"]:
        kept = {name: {row: clean for row, text in rows.items() if "u0000" in (clean := without_nul(text))} for name, rows in kept.items()}
        kept = {name: rows for name, rows in kept.items() if rows}
        assert held(candidate) == [] and candidate["blocked"] == [], candidate
    assert candidate["documents"] == kept, f"expected {kept}, the candidate holds {candidate['documents']}"
    return {"freed": saved["blocked"], "documents": {name: len(rows) for name, rows in kept.items()}}


def compare_return(saved, returned):
    """After the way back the documents are the saved ones, with the NUL where it was."""
    assert returned["documents"] == saved["documents"] and returned["blocked"] == saved["blocked"], f"saved {saved}, the older release now holds {returned}"
    return {"blocked": returned["blocked"]}


async def main(action, owner=""):
    from sqlalchemy.ext.asyncio import create_async_engine

    from deerflow.config.app_config import AppConfig

    engine = create_async_engine(AppConfig.from_file().database.app_sqlalchemy_url)
    try:
        async with engine.begin() as connection:
            if action == "seed":
                await connection.run_sync(seed, owner)
            return await connection.run_sync(read)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    print(json.dumps(asyncio.run(main(*sys.argv[1:])), sort_keys=True))
