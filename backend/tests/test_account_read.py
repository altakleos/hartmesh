"""An account and whether it is turned off come in one query, which says what two said."""

from contextlib import contextmanager
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import event
from support.account_installation import PASSWORD, sign_in
from support.account_installation import account_databases as account_databases
from support.account_installation import database_options as database_options
from support.account_installation import installation as installation

from app.gateway.auth import account_acts
from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER
from deerflow.persistence.user.access import DisabledIdentityRow, RoleLimitRow, disabled_at
from deerflow.persistence.user.model import UserRow

pytestmark = pytest.mark.asyncio
NOW, THEN = datetime(2026, 12, 1, tzinfo=UTC), datetime(2026, 11, 1, tzinfo=UTC)
ONE, OTHER = "https://id.example/realms/one", "https://id.example/realms/two"
OFF = {"on", "local, off", "local, off beside others", "provider, off", "provider with a slash, off", "provider with spaces, off", "no issuer recorded, off", "half linked, off", "deleted and off"}
LIMITED = {"provider, limited", "provider, off"}


@contextmanager
def statements(installation):
    asked = []

    def executed(_connection, _cursor, statement, *_rest):
        if "users" in statement or "disabled_identities" in statement or "role_limits" in statement:
            asked.append(statement)

    event.listen(installation.engine.sync_engine, "before_cursor_execute", executed)
    try:
        yield asked
    finally:
        event.remove(installation.engine.sync_engine, "before_cursor_execute", executed)


async def accounts(installation):
    """An account for each way in which a row can or cannot turn it off."""
    ids = {}
    async with installation.sf() as session, session.begin():

        def add(name, facts=(), **values):
            ids[name] = str(uuid4())
            session.add(UserRow(id=ids[name], email=f"{len(ids)}@example.com", system_role="admin", **values))
            session.add_all([DisabledIdentityRow(issuer=issuer, subject=subject or ids[name], disabled_at=at) for issuer, subject, at in facts])

        def provider(subject, issuer=ONE):
            return {"oauth_provider": "sso", "oauth_id": subject, "oauth_issuer": issuer}

        add("local, on")
        add("local, off", [(LOCAL_ACCOUNT_ISSUER, None, NOW)])
        add("local, its id is off at a provider", [(ONE, None, NOW)])
        add("local, off beside others", [(ONE, None, THEN), (LOCAL_ACCOUNT_ISSUER, None, NOW), (OTHER, None, THEN)])
        add("provider, on", **provider("a"))
        add("provider, off", [(ONE, "b", NOW)], **provider("b"))
        add("provider with a slash, off", [(ONE, "c", NOW)], **provider("c", ONE + "/"))
        add("provider with spaces, off", [(ONE, "d", NOW)], **provider("d", f"\t{ONE}/\n"))
        add("provider, off at another", [(OTHER, "e", NOW)], **provider("e"))
        add("provider, a local account has its subject", [(LOCAL_ACCOUNT_ISSUER, "f", NOW)], **provider("f"))
        add("provider, its id is off as a local account", [(LOCAL_ACCOUNT_ISSUER, None, NOW)], **provider("g"))
        add("no issuer recorded, off", [(OTHER, "h", NOW)], **provider("h", None))
        add("no issuer recorded, on", [(LOCAL_ACCOUNT_ISSUER, "i", NOW)], **provider("i", None))
        add("half linked, off", [(LOCAL_ACCOUNT_ISSUER, None, NOW)], oauth_provider="sso")
        add("half linked, on", [(ONE, "j", NOW)], oauth_id="j")
        add("deleted", released_at=THEN)
        add("deleted and off", [(LOCAL_ACCOUNT_ISSUER, None, NOW)], released_at=THEN)
        add("provider, limited", **provider("k"))
        session.add_all([RoleLimitRow(issuer=ONE, subject=subject, role="user", limited_at=NOW) for subject in ("k", "b")])
    return ids


async def test_one_query_says_what_two_said(installation):
    ids, off = await accounts(installation), set()
    for name, account_id in ids.items():
        async with installation.sf() as session:
            row = await session.get(UserRow, account_id)
            before = installation.users._row_to_user(row, await disabled_at(session, row), await installation.users._role_limit(session, row))
            held = await installation.users.get_user_for_update(session, account_id)
        async with installation.sf() as session, session.begin():
            borrowed = await installation.users.get_user_by_id(account_id, session=session)
        assert await installation.users.get_user_by_id(account_id) == borrowed == before == held, name
        assert await installation.provider.get_user(account_id) == before == await installation.users.get_user_by_email(before.email), name
        assert before.system_role == ("user" if name in LIMITED else "admin"), name
        if before.disabled_at is not None:
            off.add(name)
            assert before.disabled_at == NOW, name
    assert off == OFF - {"on"}


@pytest.mark.parametrize("unknown", ["0b8f3f0e-6f0f-4f43-9d0f-3f3a1c2b7d11", "", "default"], ids=["an id", "empty", "default"])
async def test_an_unknown_account_is_nobody(installation, unknown):
    await accounts(installation)
    async with installation.sf() as session, session.begin():
        assert await installation.users.get_user_by_id(unknown, session=session) is None
    assert await installation.users.get_user_by_id(unknown) is None


async def test_the_read_is_one_query_and_the_role_limit_of_a_provider_one_more(installation):
    ids = await accounts(installation)
    for name, count in {"local, on": 1, "local, off": 1, "deleted": 1, "provider, on": 2, "provider, off": 2}.items():
        with statements(installation) as asked:
            await installation.users.get_user_by_id(ids[name])
            async with installation.sf() as session, session.begin():
                await installation.users.get_user_by_id(ids[name], session=session)
        assert len(asked) == 2 * count, (name, asked)


@pytest.mark.parametrize("name", ["local, on", "provider, on"])
async def test_the_next_read_of_one_transaction_sees_what_changed(installation, name):
    """In a session that knows the account already, as those of Telegram do."""
    account_id = (await accounts(installation))[name]
    fact = (LOCAL_ACCOUNT_ISSUER, account_id) if name == "local, on" else (ONE, "a")
    elsewhere = installation.engine.dialect.name == "postgresql"

    async def change(session, *, off):
        async def write(writer):
            if off:
                writer.add(DisabledIdentityRow(issuer=fact[0], subject=fact[1], disabled_at=NOW))
            else:
                await writer.delete(await writer.get(DisabledIdentityRow, fact))
            await writer.flush()

        if elsewhere:
            async with installation.sf() as writer, writer.begin():
                await write(writer)
        else:
            # SQLite has one writer, and it is this one.
            await write(session)

    async with installation.sf() as session, session.begin():
        read = installation.users.get_user_by_id
        assert (await read(account_id, session=session)).disabled_at is None
        await change(session, off=True)
        assert (await read(account_id, session=session)).disabled_at == NOW
        await change(session, off=False)
        assert (await read(account_id, session=session)).disabled_at is None


async def test_the_web_asks_once_for_who_is_there_and_refuses_them_at_once_when_turned_off(installation):
    account_id = str((await installation.provider.create_user("ana@example.com", PASSWORD)).id)
    async with installation.browser() as browser:
        assert (await sign_in(browser, "ana@example.com")).status_code == 200
        with statements(installation) as asked:
            answer = await browser.get("/api/v1/auth/me")
        assert answer.status_code == 200 and answer.json()["id"] == account_id
        assert [one for one in asked if "disabled_identities" in one] == asked and len(asked) <= 2, asked
        await installation.users.disable_identity(*account_acts.local_identity(account_id), actor=account_acts.OPERATOR)
        assert (await browser.get("/api/v1/auth/me")).status_code == 401
        assert (await sign_in(browser, "ana@example.com")).status_code != 200
