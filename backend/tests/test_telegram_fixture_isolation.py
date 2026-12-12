"""The shared Telegram fixture may reuse schema construction, never test state."""

import asyncio
import sqlite3

import pytest
from _telegram_repository_test_support import TABLES, add_link
from _telegram_repository_test_support import db as db
from sqlalchemy import create_engine

from deerflow.persistence.base import Base


def sqlite_schema(path):
    with sqlite3.connect(path) as connection:
        result = connection.execute("SELECT type,name,sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY type,name").fetchall()
    connection.close()
    return result


def test_sqlite_fixture_reuses_only_an_empty_schema(tmp_path):
    from _telegram_repository_test_support import _empty_sqlite_schema

    control = tmp_path / "control.sqlite"
    engine = create_engine(f"sqlite:///{control}")
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql("BEGIN")
            Base.metadata.create_all(connection, tables=TABLES)
    finally:
        engine.dispose()
    expected = sqlite_schema(control)
    first = tmp_path / "first.sqlite"
    image = _empty_sqlite_schema()
    first.write_bytes(image)
    assert sqlite_schema(first) == expected
    with sqlite3.connect(first) as writer:
        writer.execute("CREATE TABLE private_state(value TEXT)")
        writer.execute("INSERT INTO private_state VALUES ('private')")
    writer.close()
    second = tmp_path / "second.sqlite"
    assert _empty_sqlite_schema() is image
    second.write_bytes(_empty_sqlite_schema())
    assert sqlite_schema(second) == expected
    assert sqlite_schema(first) != expected


@pytest.mark.asyncio
@pytest.mark.parametrize("copy", [1, 2])
async def test_each_telegram_database_owns_its_schema_and_writes(db, copy, tmp_path):
    assert await db.links.list_all() == []
    if db.dialect == "sqlite":
        async with db.engine.connect() as conn:
            for setting, value in (("journal_mode", "wal"), ("synchronous", 1), ("foreign_keys", 1), ("busy_timeout", 30000)):
                assert (await conn.exec_driver_sql(f"PRAGMA {setting}")).scalar_one() == value
        assert await asyncio.to_thread((tmp_path / "telegram.sqlite").is_file)
    link = await add_link(db)
    assert await db.links.get_by_bot(link.bot_id) == link
