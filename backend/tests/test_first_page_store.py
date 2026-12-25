"""What is kept of a person's new chat rows: the days each stood there, and that it was used."""

import asyncio
import os
import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from support.postgres import asyncpg_test_url

from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER
from deerflow.persistence.base import Base
from deerflow.persistence.first_page import BEFORE, COMPANY_AWAY, FirstPageRepository, FirstPageRow
from deerflow.persistence.user.access import DisabledIdentityRow
from deerflow.persistence.user.model import UserPreferenceRow, UserRow

DAY = date(2026, 3, 1)
NOW = datetime(2026, 3, 1, 9, tzinfo=UTC)


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(params=["sqlite", "postgresql"])
async def store(request, tmp_path):
    name = None
    if request.param == "sqlite":
        url = f"sqlite+aiosqlite:///{tmp_path}/first-page.db"
    else:
        uri = os.environ.get("TEST_POSTGRES_URI")
        if not uri:
            pytest.skip("requires TEST_POSTGRES_URI (row locks as PostgreSQL takes them)")
        server = sa.engine.make_url(asyncpg_test_url(uri))
        admin = create_async_engine(server, poolclass=NullPool, isolation_level="AUTOCOMMIT")
        name = "first_page_" + uuid.uuid4().hex
        async with admin.connect() as connection:
            await connection.execute(sa.text(f'CREATE DATABASE "{name}"'))
        url = server.set(database=name)
    engine = create_async_engine(url, poolclass=NullPool)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all, tables=[UserRow.__table__, DisabledIdentityRow.__table__, FirstPageRow.__table__])
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with sessions() as session, session.begin():
        session.add_all([UserRow(id="ana", email="ana@example.test"), UserRow(id="toni", email="toni@example.test")])
    yield FirstPageRepository(sessions)
    await engine.dispose()
    if name:
        async with admin.connect() as connection:
            await connection.execute(sa.text(f'DROP DATABASE "{name}" WITH (FORCE)'))


@pytest.mark.anyio
async def test_a_day_is_counted_once_however_often_it_is_reported(store):
    assert await store.seen("ana", DAY, ["pack:garden", "company"])
    assert await store.seen("ana", DAY, ["pack:garden"])
    assert await store.seen("ana", DAY + timedelta(1), ["pack:garden"])

    rows = await store.rows("ana")
    assert rows["pack:garden"].days == ("2026-03-01", "2026-03-02")
    assert rows["company"].days == ("2026-03-01",)
    assert await store.rows("toni") == {}


@pytest.mark.anyio
async def test_no_row_counts_more_than_thirty_days(store):
    for offset in range(32):
        await store.seen("ana", DAY + timedelta(offset), ["pack:garden"])

    days = (await store.rows("ana"))["pack:garden"].days
    assert len(days) == 30 and days[-1] == (DAY + timedelta(29)).isoformat()


@pytest.mark.anyio
async def test_two_tabs_at_once_lose_nothing(store):
    await asyncio.gather(*(store.seen("ana", DAY + timedelta(offset), ["pack:garden", f"pack:row-{offset}"]) for offset in range(8)))

    rows = await store.rows("ana")
    assert len(rows["pack:garden"].days) == 8 and len(rows) == 9


@pytest.mark.anyio
async def test_a_later_write_keeps_the_time_of_first_use(store):
    assert await store.use("ana", ["pack:garden"])
    first = (await store.rows("ana"))["pack:garden"].used_at

    await store.use("ana", ["pack:garden"])
    await store.seen("ana", DAY, ["pack:garden"])

    row = (await store.rows("ana"))["pack:garden"]
    assert row.used_at == first and first is not None and row.days == ("2026-03-01",)


@pytest.mark.anyio
async def test_hiding_and_restoring_the_company_row(store):
    assert await store.put_away("ana") and await store.put_away("ana")
    assert COMPANY_AWAY in await store.rows("ana")
    assert await store.bring_back("ana")
    assert await store.rows("ana") == {}


async def _mark(store, user_id):
    async with store.sessions() as session, session.begin():
        session.add(FirstPageRow(user_id=user_id, key=BEFORE, days=[], used_at=NOW))


@pytest.mark.anyio
async def test_somebody_from_before_the_upgrade_has_the_rows_of_then_as_used_once(store):
    await _mark(store, "ana")

    assert await store.settle("ana", ["pack:garden"])
    assert await store.settle("ana", ["pack:garden", "pack:newer"])

    rows = await store.rows("ana")
    assert set(rows) == {BEFORE, "pack:garden"}
    assert rows["pack:garden"].used_at == rows[BEFORE].used_at
    # A time under its own name, not a word put among the days.
    assert rows[BEFORE].settled_at is not None and rows[BEFORE].days == ()
    # Somebody who came later has no mark, and settling leaves their rows open.
    assert await store.settle("toni", ["pack:garden"])
    assert await store.rows("toni") == {}


async def _release(session):
    (await session.get(UserRow, "ana", with_for_update=True)).released_at = NOW


async def _turn_off(session):
    await session.get(UserRow, "ana", with_for_update=True)
    session.add(DisabledIdentityRow(issuer=LOCAL_ACCOUNT_ISSUER, subject="ana", disabled_at=NOW))


WRITES = {
    "seen": lambda store: store.seen("ana", DAY, ["pack:garden"]),
    "used": lambda store: store.use("ana", ["pack:garden"]),
    "away": lambda store: store.put_away("ana"),
    "back": lambda store: store.bring_back("ana"),
    "settle": lambda store: store.settle("ana", ["pack:garden"]),
}


@pytest.mark.anyio
@pytest.mark.parametrize("write", WRITES)
@pytest.mark.parametrize("ending", [_release, _turn_off])
async def test_a_write_that_meets_the_end_of_the_account_waits_and_stores_nothing(store, ending, write):
    """A late report arrives while the account is being released or turned off."""
    async with store.sessions() as session, session.begin():
        if session.get_bind().dialect.name == "sqlite":
            await session.execute(sa.text("BEGIN IMMEDIATE"))
        await ending(session)
        await session.flush()
        late = asyncio.create_task(WRITES[write](store))
        done, _ = await asyncio.wait({late}, timeout=0.3)
        assert not done, "stored past the account's lock"

    assert await late is False
    assert await store.rows("ana") == {}


@pytest.mark.anyio
async def test_nothing_is_stored_for_somebody_without_an_account(store):
    assert await store.seen("default", DAY, ["pack:garden"]) is False


@pytest.mark.anyio
async def test_the_export_of_the_preferences_holds_the_rows(store, monkeypatch):
    from app.gateway.account_export import preferences_export_document
    from deerflow.persistence import engine

    async with store.sessions() as session:
        connection = await session.connection()
        await connection.run_sync(Base.metadata.create_all, tables=[UserPreferenceRow.__table__])
        await session.commit()
    monkeypatch.setattr(engine, "get_session_factory", lambda: store.sessions)
    assert "first_page" not in await preferences_export_document("ana")

    await store.seen("ana", DAY, ["pack:garden"])
    await store.use("ana", ["company"])

    garden, company = sorted((await preferences_export_document("ana"))["first_page"], key=lambda row: row["row"], reverse=True)
    assert garden == {"row": "pack:garden", "days": ["2026-03-01"], "used_at": None}
    assert company["row"] == "company" and datetime.fromisoformat(company["used_at"])
