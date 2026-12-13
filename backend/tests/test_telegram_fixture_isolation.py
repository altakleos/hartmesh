"""Shared Telegram preparation must preserve independent SQL execution and data."""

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


@pytest.mark.asyncio
async def test_compilation_reuse_keeps_engines_parameters_and_rows_private(db, tmp_path):
    from _telegram_repository_test_support import _database
    from sqlalchemy import event, select, update

    from deerflow.persistence.telegram_bots.model import TelegramBotLinkRow

    async def query(store, owner):
        async with store.sessions() as reader:
            return await reader.scalar(select(TelegramBotLinkRow.bot_id.label("fixture_cache_probe")).where(TelegramBotLinkRow.owner_user_id == owner))

    async def rename(store, owners, name):
        async with store.engine.begin() as connection:
            statement = update(TelegramBotLinkRow).where(TelegramBotLinkRow.owner_user_id.in_(owners)).values(bot_name=name)
            await connection.execute(statement)

    first = await add_link(db, owner="first")
    await rename(db, ["first"], "First bot")
    assert await query(db, "first") == first.bot_id
    other_path = tmp_path / "second"
    other_path.mkdir()
    async with _database(db.dialect, other_path) as other:
        assert db.engine is not other.engine and db.engine.pool is not other.engine.pool
        assert db.engine.dialect is not other.engine.dialect
        second = await add_link(other, owner="second", bot=9_000_000_002)
        hits = []

        @event.listens_for(other.engine.sync_engine, "before_cursor_execute")
        def compiled(conn, cursor, statement, parameters, context, executemany):
            if "fixture_cache_probe" in statement:
                hits.append(context.cache_hit.name)

        assert await query(other, "second") == second.bot_id
        assert hits == ["CACHE_HIT"]
        await rename(other, ["absent", "second"], "Second bot")
        assert (await other.links.get_by_bot(second.bot_id)).bot_name == "Second bot"
        assert await query(other, "first") is None
        assert await query(db, "second") is None
    assert await query(db, "first") == first.bot_id
    assert (await db.links.get_by_bot(first.bot_id)).bot_name == "First bot"


@pytest.mark.asyncio
@pytest.mark.parametrize("db", ["postgres"], indirect=True)
async def test_postgres_batch_matches_fresh_metadata(db):
    from uuid import uuid4

    from _telegram_repository_test_support import _postgres_ddl
    from sqlalchemy import inspect

    from deerflow.persistence.models.run_event import RunEventRow  # noqa: F401 -- registers the global bootstrap hook

    def describe(sync):
        inspector = inspect(sync)
        return {
            name: (
                [(c["name"], str(c["type"]), c["nullable"], c["default"]) for c in inspector.get_columns(name)],
                inspector.get_pk_constraint(name),
                inspector.get_unique_constraints(name),
                inspector.get_check_constraints(name),
                inspector.get_foreign_keys(name),
                inspector.get_indexes(name),
            )
            for name in inspector.get_table_names()
        }

    assert _postgres_ddl() is _postgres_ddl()
    async with db.engine.connect() as conn:
        actual = await conn.run_sync(describe)
        assert set(actual) == {table.name for table in TABLES}
        # Build the control inside a transaction, then roll it back on close.
        control = "control_" + uuid4().hex
        await conn.exec_driver_sql(f'CREATE SCHEMA "{control}"')
        await conn.exec_driver_sql(f'SET LOCAL search_path TO "{control}"')
        await conn.run_sync(Base.metadata.create_all, tables=TABLES, checkfirst=False)
        assert await conn.run_sync(describe) == actual


@pytest.mark.asyncio
@pytest.mark.parametrize("db", ["postgres"], indirect=True)
async def test_postgres_batch_failure_rolls_back_new_schema(db, tmp_path, monkeypatch):
    from uuid import uuid4

    import _telegram_repository_test_support as support
    from asyncpg import UndefinedTableError
    from sqlalchemy import text

    identity = uuid4()
    monkeypatch.setattr(support, "uuid4", lambda: identity)
    monkeypatch.setattr(support, "_postgres_ddl", lambda: "CREATE TABLE partial(id int); SELECT * FROM missing_table")
    with pytest.raises(UndefinedTableError):
        async with support._database("postgres", tmp_path):
            pytest.fail("The broken schema must not be handed to a test")
    async with db.engine.connect() as conn:
        assert await conn.scalar(text("select to_regnamespace(:schema) is null"), {"schema": f"telegram_links_{identity.hex}"})
