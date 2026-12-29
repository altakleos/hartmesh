"""One lock for the whole installation decides what happens to accounts, on both databases."""

import ast
import asyncio
import json
import os
import re
import subprocess
import sys
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import event, func, select
from support.account_installation import ISSUER, PASSWORD, sign_in
from support.account_installation import account_databases as account_databases
from support.account_installation import database_options as database_options
from support.account_installation import installation as installation
from support.account_installation import patient_doors as patient_doors

from app.connections.authority import lock_company_administrator
from app.gateway.account_data.let_in import let_in_again
from app.gateway.auth import account_acts, account_rules, account_work, administrators, local_accounts, password_links
from app.gateway.auth.accounts import AccountsCommand, CommandError
from app.gateway.auth.models import User
from app.gateway.auth.repositories.sqlite import SIGN_IN_WAIT_MS
from deerflow.persistence.channel_connections import ChannelConnectionRepository, ChannelCredentialCipher
from deerflow.persistence.channel_connections.model import ChannelConnectionRow
from deerflow.persistence.mcp_tasks import McpTaskRepository
from deerflow.persistence.run import RunRepository
from deerflow.persistence.scheduled_tasks import ScheduledTaskRepository
from deerflow.persistence.subagent_batches import SubagentBatchRepository
from deerflow.persistence.user.access import AccountIsOff, DisabledIdentityRow
from deerflow.persistence.user.model import UserRow

BACKEND = Path(__file__).parents[1]
NOW = datetime(2026, 12, 1, tzinfo=UTC)


async def _two(installation):
    return [await installation.users.create_user(User(email=f"{name}@example.com", system_role="admin", oauth_provider="sso", oauth_id=f"sub-{name}", oauth_issuer=ISSUER)) for name in ("ana", "bo")]


def _command(installation, name):
    return lambda subject: AccountsCommand(installation.users, tokens=None, schedules=None, wait_seconds=0).run(name, issuer=ISSUER, subject=subject)


def _claim(installation, people):
    ids = {person.oauth_id: str(person.id) for person in people}
    return lambda subject: installation.users.record_sign_in(ids[subject], system_role="user", oauth_issuer=ISSUER, last_sign_in_at=NOW)


async def _both_again(installation, people):
    for person in people:
        await installation.users.enable_identity(ISSUER, person.oauth_id, actor=account_acts.OPERATOR)
        await installation.users.lift_role_limit(ISSUER, person.oauth_id)
    await installation.write("UPDATE users SET system_role = 'admin'")


async def _able(installation):
    async with installation.sf() as session:
        return [person.id for person in await account_rules.able_administrators(session)]


ACTS = [("disable", "disable", 50), ("limit-role", "limit-role", 15), ("disable", "limit-role", 15), ("disable", "claim", 15), ("claim", "claim", 15), ("limit-role", "claim", 15)]


@pytest.mark.asyncio
@pytest.mark.usefixtures("patient_doors")
@pytest.mark.parametrize(("one", "other", "times"), ACTS, ids=[f"{one} and {other}" for one, other, _ in ACTS])
async def test_two_administrators_at_the_same_moment_leave_exactly_one(installation, one, other, times):
    people = await _two(installation)
    ways = {name: _claim(installation, people) if name == "claim" else _command(installation, name) for name in (one, other)}
    for round_ in range(times):
        targets = ("sub-ana", "sub-bo") if round_ % 2 else ("sub-bo", "sub-ana")
        outcomes = await asyncio.gather(ways[one](targets[0]), ways[other](targets[1]), return_exceptions=True)
        assert all(not isinstance(outcome, Exception) or (isinstance(outcome, CommandError) and str(outcome) == "last_administrator") for outcome in outcomes), outcomes
        assert len(await _able(installation)) == 1, (round_, outcomes)
        await _both_again(installation, people)


@pytest.mark.asyncio
async def test_two_administrators_on_the_page_at_the_same_moment(installation):
    """What a route does: under the lock it asks who is acting, then acts."""
    people = [await installation.provider.create_user(f"{name}@example.com", PASSWORD, system_role="admin") for name in ("ana", "bo")]
    for _ in range(20):
        requests = []
        for person in people:
            async with installation.browser() as browser:
                assert (await sign_in(browser, person.email)).status_code == 200
                requests.append(SimpleNamespace(cookies=dict(browser.cookies), state=SimpleNamespace(auth_source="session"), scope={"path": "/api/v1/auth/people"}, url=SimpleNamespace(path="/")))

        def turn_off(who, whom):
            return installation.users.disable_identity(
                *account_acts.local_identity(people[whom].id),
                actor=account_acts.administrator(people[who].id),
                admit=lambda session: account_rules.require_acting_administrator(requests[who], session),
            )

        outcomes = await asyncio.gather(turn_off(0, 1), turn_off(1, 0), return_exceptions=True)
        assert sorted(getattr(outcome, "status_code", 0) for outcome in outcomes) == [0, 401], outcomes
        assert len(await _able(installation)) == 1
        for person in people:
            await installation.users.enable_identity(*account_acts.local_identity(person.id), actor=account_acts.OPERATOR)


WORKER = """
import asyncio, json, sys
from app.gateway.auth.accounts import AccountsCommand, CommandError
from app.gateway.auth.repositories.sqlite import SQLiteUserRepository
from deerflow.persistence.engine import close_engine, get_session_factory, init_engine

async def main():
    options = json.loads(sys.argv[1])
    await init_engine(options.pop("backend"), **options)
    command = AccountsCommand(SQLiteUserRepository(get_session_factory()), tokens=None, schedules=None, wait_seconds=0)
    loop = asyncio.get_running_loop()
    print("ready", flush=True)
    while line := (await loop.run_in_executor(None, sys.stdin.readline)).strip():
        try:
            print((await command.run("disable", issuer=sys.argv[2], subject=line))["verdict"], flush=True)
        except CommandError as refused:
            print(refused, flush=True)
    await close_engine()

asyncio.run(main())
"""


@pytest.mark.asyncio
async def test_two_processes_fifty_times(installation, database_options):
    people = await _two(installation)
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(str(BACKEND / part) for part in (".", "packages/harness", "packages/extension-api"))}
    processes = [subprocess.Popen([sys.executable, "-c", WORKER, json.dumps(database_options), ISSUER], cwd=BACKEND, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) for _ in range(2)]
    try:
        for process in processes:
            assert await asyncio.to_thread(process.stdout.readline) == "ready\n"
        for round_ in range(50):
            for process, person in zip(processes, people, strict=True):
                process.stdin.write(person.oauth_id + "\n")
            for process in processes:
                process.stdin.flush()
            answers = [(await asyncio.to_thread(process.stdout.readline)).strip() for process in processes]
            assert sorted(answers) == ["disabled", "last_administrator"], (round_, answers)
            assert len(await _able(installation)) == 1
            await _both_again(installation, people)
    finally:
        for process in processes:
            process.kill()
            process.communicate()


# -- One order for all ------------------------------------------------------

#: What a statement locks, by what stands in it.
LOCKS = (
    ("allocation", r"advisory.*space-allocation|advisory.*storage-allocation"),
    ("installation", r"advisory.*account-seats"),
    ("first administrator", r"pg_advisory_xact_lock\(\$1::BIGINT\)"),
    ("space roles", r"advisory.*hartmesh-space-assignment"),
    ("identity", r"advisory.*hashtextextended"),
    ("codes", r"^(DELETE FROM|UPDATE) channel_oauth_states|FROM channel_oauth_states.* FOR "),
    ("person", r"advisory.*hashtext\(\$1"),
    ("spaces", r"FROM storage_spaces.* FOR "),
    ("conversations", r"^UPDATE threads_meta|FROM threads_meta.* FOR "),
    ("users", r"^(UPDATE|INSERT INTO) users|FROM users.* FOR "),
    ("synths", r"^UPDATE agent_instances |FROM agent_instances.* FOR "),
    # A person's own connections and where they are used: one thing, under that person's key.
    ("own connections", r"FROM service_connections.* FOR |^(DELETE FROM|INSERT INTO) synth_connection_grants|FROM synth_connection_grants.* FOR "),
    ("schedules", r"^UPDATE scheduled_tasks |FROM scheduled_tasks.* FOR "),
    # What a synth's task has beside its row, its times and what these were for.
    ("beside schedules", r"^(UPDATE|DELETE FROM) scheduled_task_\w+|FROM scheduled_task_\w+.* FOR "),
    ("chat apps", r"^UPDATE channel_connections|FROM channel_connections.* FOR "),
    ("what is held", r"^(DELETE FROM|INSERT INTO) (identity_holds|account_returned_work)"),
    ("access tokens", r"^UPDATE personal_access_tokens"),
    ("password links", r"^(UPDATE|INSERT INTO) password_links|FROM password_links.* FOR "),
    ("administrator sources", r"^(INSERT INTO|DELETE FROM) administrator_sources"),
    ("work", r"^UPDATE (subagent_batch|runs|telegram_bot_links)|FROM (subagent_batch\w*|runs|telegram_bot_links).* FOR "),
    ("what is left to do", r"^(DELETE FROM|INSERT INTO|UPDATE) account_work|FROM account_work.* FOR "),
)
ORDER = [name for name, _ in LOCKS]


class _Order:
    """The locks each transaction took, in its order."""

    def __init__(self, engine):
        self.engine, self.open, self.taken, self.statements = engine.sync_engine, defaultdict(list), [], []

    def _statement(self, connection, _cursor, statement, *_rest):
        said = " ".join(statement.split())
        self.statements.append(said)
        for name, pattern in LOCKS:
            if re.search(pattern, said) and name not in self.open[connection]:
                self.open[connection].append(name)

    def _end(self, connection):
        if self.open[connection]:
            self.taken.append(self.open.pop(connection))

    def __enter__(self):
        event.listen(self.engine, "before_cursor_execute", self._statement)
        for end in ("commit", "rollback"):
            event.listen(self.engine, end, self._end)
        return self

    def __exit__(self, *_error):
        event.remove(self.engine, "before_cursor_execute", self._statement)
        for end in ("commit", "rollback"):
            event.remove(self.engine, end, self._end)


async def _world(installation):
    ana, bo = await _two(installation)
    chat = ChannelConnectionRepository(installation.sf, cipher=ChannelCredentialCipher.from_key("test"))
    users, sub = installation.users, bo.oauth_id
    counter = iter(range(10_000))

    async def confirm():
        state = f"code-{next(counter)}"
        await chat.create_oauth_state(owner_user_id=str(bo.id), provider="slack", state=state, expires_at=datetime.now(UTC) + timedelta(minutes=10))
        await chat.confirm_binding(provider="slack", state=state, external_account_id=f"U{next(counter)}", workspace_id="T1")

    schedules = ScheduledTaskRepository(installation.sf)
    weekly = dict(user_id=str(bo.id), thread_id="chat", context_mode="reuse_thread", assistant_id=None, title="Weekly", prompt="Go", schedule_type="cron", schedule_spec={"cron": "0 8 * * 1"}, timezone="UTC")
    for number in range(3):
        await schedules.create(task_id=f"weekly-{number}", next_run_at=datetime.now(UTC) + timedelta(days=7), **weekly)

    async def change_schedules():
        for number in (2, 0, 1):
            await schedules.update(f"weekly-{number}", user_id=str(bo.id), updates={"status": "enabled", "title": f"Weekly {next(counter)}"})

    async def bring_back():
        await users.enable_identity(ISSUER, sub, actor=account_acts.OPERATOR, restore_held=True)
        for kind, target, owner in await users.list_holds(ISSUER, sub):
            ((_, outcome),) = await account_work.restore(users, schedules, chat, (ISSUER, sub), [(kind, target, owner)])
            assert outcome != "restore_failed"

    async def first_sign_in():
        name = f"new-{next(counter)}"
        await users.create_user(User(email=f"{name}@example.com", oauth_provider="sso", oauth_id=sub + name, oauth_issuer=ISSUER))

    async def connect_service():
        async with installation.sf() as session, session.begin():
            await session.run_sync(lock_company_administrator, str(bo.id))

    sf = installation.sf
    # Deleted people, one for each time somebody is let in again.
    async with sf.begin() as session:
        for number in range(40):
            gone = {"oauth_provider": "sso", "oauth_id": f"gone-{number}", "oauth_issuer": ISSUER, "released_at": NOW, "email_released_from": f"gone-{number}@example.com"}
            session.add(UserRow(id=f"gone-{number}", email=f"released-gone-{number}@example.com", **gone))
            session.add(DisabledIdentityRow(issuer=ISSUER, subject=f"gone-{number}", disabled_at=NOW))
    gone_people = iter(range(40))

    server = account_work.AccountWork(account_work.Reach(sf=sf, users=users, runs=RunRepository(sf), schedules=schedules, batches=SubagentBatchRepository(sf), tasks=McpTaskRepository(sf), connections=chat))
    cy = await users.create_user(User(email="cy@example.com", password_hash="x"))

    async def make_link():
        async with installation.sf() as session, session.begin():
            return (await password_links.make(session, str(cy.id), kind=password_links.NEW, actor=account_acts.OPERATOR, today=datetime.now(UTC).date())).key

    async def use_link():
        assert await password_links.choose(users, await make_link(), PASSWORD)

    async def end_link():
        async with installation.sf() as session, session.begin():
            await password_links.end(session, str(cy.id), actor=account_acts.OPERATOR)

    dee = await users.create_user(User(email="dee@example.com", oauth_provider="sso", oauth_id=sub + "dee", oauth_issuer=ISSUER, last_sign_in_at=NOW))

    async def change_role(make):
        async with installation.sf() as session, session.begin():
            await administrators.change(session, str(dee.id), make=make, actor=account_acts.OPERATOR)

    async def make_and_take_back():
        await change_role(True)
        await change_role(False)

    async def add_with_link():
        await local_accounts.add_with_link(users, f"added-{next(counter)}@example.com", name=None, today=datetime.now(UTC).date(), added_by=account_acts.OPERATOR, admit=AsyncMock())

    return SimpleNamespace(
        ana=ana,
        bo=bo,
        chat=chat,
        paths={
            "look for what is left": server.look,
            "turn off": lambda: users.disable_identity(ISSUER, sub, actor=account_acts.OPERATOR),
            "look again": lambda: users.hold_again(ISSUER, sub),
            "bring back": bring_back,
            "change schedules": change_schedules,
            "turn on": lambda: users.enable_identity(ISSUER, sub, actor=account_acts.OPERATOR),
            "limit": lambda: users.limit_role(ISSUER, sub, "user"),
            "lift": lambda: users.lift_role_limit(ISSUER, sub),
            "sign in": lambda: users.record_sign_in(str(bo.id), system_role="admin", oauth_issuer=ISSUER, last_sign_in_at=NOW),
            "first sign-in": first_sign_in,
            "let in again": lambda: let_in_again(users, f"gone-{next(gone_people)}", actor=account_acts.OPERATOR),
            "first set-up": lambda: users.create_first_admin(User(email="late@example.com", system_role="admin")),
            "change the account": lambda: users.update_user(bo),
            "change the password": lambda: users.replace_password(str(bo.id), "x"),
            "release the address": lambda: users.release_email(str(bo.id), replacement=f"released-{next(counter)}@example.com"),
            "confirm a code": confirm,
            "disconnect the chat app": lambda: chat.disconnect_provider_connections(provider="slack"),
            "connect a service": connect_service,
            "choose with a link": use_link,
            "make a link": make_link,
            "end a link": end_link,
            "add with a link": add_with_link,
            "make an administrator": make_and_take_back,
            "correct a name": lambda: users.rename(str(cy.id), "Cy", actor=account_acts.OPERATOR, asked=account_acts.Asked(str(uuid4()), str(cy.id)), admit=AsyncMock()),
        },
    )


ACCOUNT_PATHS = ("turn off", "look again", "turn on", "limit", "lift", "sign in", "first sign-in", "let in again", "first set-up", "change the account", "change the password", "release the address")
ACCOUNT_PATHS += ("choose with a link", "make a link", "end a link", "add with a link", "correct a name", "make an administrator")


@pytest.mark.asyncio
async def test_every_change_of_an_account_takes_the_installation_first_and_the_rest_in_one_order(installation):
    world = await _world(installation)
    await world.paths["confirm a code"]()
    postgres, held = installation.engine.dialect.name == "postgresql", set()
    # The server has something to go on with once the account is off.
    paths = list(world.paths.items())
    turned_off = next(number for number, (name, _) in enumerate(paths) if name == "turn off")
    for name, path in (paths[turned_off], *paths):
        with _Order(installation.engine) as seen:
            await path()
        if not postgres:
            if name in ACCOUNT_PATHS:
                first = next(said for said in seen.statements if not said.startswith("PRAGMA busy_timeout"))
                assert first == "BEGIN IMMEDIATE", (name, seen.statements[:3])
            continue
        assert seen.taken, name
        for locks in seen.taken:
            assert locks == sorted(locks, key=ORDER.index), (name, locks)
            held.update(locks if name in ("turn off", "bring back") else ())
            assert "work" not in locks, "the rows of large jobs, runs and chat bots are never taken with an account"
            if name in ACCOUNT_PATHS:
                assert locks[0] == "installation", (name, locks)
    assert not postgres or {"schedules", "chat apps", "what is held", "what is left to do"} <= held


CROSSINGS = [
    ("turn off", "confirm a code"),
    ("turn off", "first sign-in"),
    ("turn off", "sign in"),
    ("turn off", "limit"),
    ("turn off", "turn on"),
    ("turn off", "connect a service"),
    ("turn off", "disconnect the chat app"),
    ("turn off", "change schedules"),
    ("turn off", "bring back"),
    ("turn off", "look for what is left"),
    ("turn on", "look for what is left"),
    ("bring back", "look for what is left"),
    ("change schedules", "look for what is left"),
    ("look again", "confirm a code"),
    ("bring back", "confirm a code"),
    ("bring back", "change schedules"),
    ("bring back", "disconnect the chat app"),
    ("turn on", "confirm a code"),
    ("disconnect the chat app", "disconnect the chat app"),
    ("disconnect the chat app", "confirm a code"),
    ("first set-up", "first sign-in"),
    ("make an administrator", "limit"),
    ("make an administrator", "sign in"),
    ("let in again", "turn off"),
    ("let in again", "confirm a code"),
    ("let in again", "look for what is left"),
    ("change the password", "limit"),
]


@pytest.mark.asyncio
@pytest.mark.usefixtures("patient_doors")
@pytest.mark.parametrize(("one", "other"), CROSSINGS, ids=[" x ".join(pair) for pair in CROSSINGS])
async def test_two_paths_that_cross_never_wait_for_each_other_in_a_circle(installation, one, other):
    world = await _world(installation)
    for _ in range(8):
        done = await asyncio.wait_for(asyncio.gather(*(world.paths[name]() for name in (one, other, one, other)), return_exceptions=True), 60)
        # A schedule that somebody turns on a moment after they were turned off is refused, not waited for.
        assert [outcome for outcome in done if isinstance(outcome, Exception) and not isinstance(outcome, AccountIsOff)] == []


@pytest.mark.asyncio
@pytest.mark.usefixtures("patient_doors")
async def test_the_first_set_up_and_the_company_s_first_administrator_at_the_same_moment(installation):
    """With passwords and the company's sign-in both on, and seats limited: neither waits for the other in a circle."""

    async def seats(_session):
        await asyncio.sleep(0.05)
        return 3

    installation.users.seats_allowed = seats
    for round_ in range(10):
        visitor = User(email=f"visitor-{round_}@example.com", password_hash="x", system_role="admin")
        company = User(email=f"ana-{round_}@example.com", system_role="admin", oauth_provider="sso", oauth_id=f"sub-{round_}", oauth_issuer=ISSUER)
        won, signed_in = await asyncio.wait_for(asyncio.gather(installation.users.create_first_admin(visitor), installation.users.create_user(company), return_exceptions=True), 30)
        assert not isinstance(won, Exception) and not isinstance(signed_in, Exception), (round_, won, signed_in)
        accounts = await installation.rows("users")
        assert len(accounts) == (1 if won is None else 2) and all(row["system_role"] == "admin" for row in accounts)
        assert [fact["name"] for fact in await installation.rows("installation_facts")] == ["administrator_existed"]
        for table in ("users", "installation_facts"):
            await installation.write(f"DELETE FROM {table}")


@pytest.mark.asyncio
async def test_the_connections_of_a_chat_app_are_taken_by_their_id(installation):
    world = await _world(installation)
    for number in range(5):
        await world.chat.upsert_connection(owner_user_id=str(world.bo.id), provider="slack", external_account_id=f"U{number}", workspace_id="T1")
    with _Order(installation.engine) as seen:
        assert await world.chat.disconnect_provider_connections(provider="slack") == 5
    (taken,) = [said for said in seen.statements if said.startswith("SELECT channel_connections.id") and "status" in said]
    assert "ORDER BY channel_connections.id" in taken
    async with installation.sf() as session:
        assert await session.scalar(select(func.count()).select_from(ChannelConnectionRow).where(ChannelConnectionRow.status == "connected")) == 0


@pytest.mark.asyncio
@pytest.mark.usefixtures("patient_doors")
async def test_a_case_that_crosses_waits_for_its_turn_however_long_that_takes(installation):
    world = await _world(installation)
    asked = asyncio.Event()

    def statement(_connection, _cursor, said, *_rest):
        if said == "BEGIN IMMEDIATE" or "account-seats" in said:
            asked.set()

    async with installation.sf() as session:
        await installation.users.serialize_accounts(session)
        event.listen(installation.engine.sync_engine, "before_cursor_execute", statement)
        try:
            waiting = asyncio.ensure_future(world.paths["sign in"]())
            await asyncio.wait_for(asked.wait(), 30)
            await asyncio.sleep(2 * SIGN_IN_WAIT_MS / 1000)
        finally:
            event.remove(installation.engine.sync_engine, "before_cursor_execute", statement)
    await asyncio.wait_for(waiting, 30)


@pytest.mark.asyncio
async def test_a_password_sign_in_does_not_wait_for_the_installation(installation):
    """On PostgreSQL; SQLite has one writer at a time whatever they write."""
    if installation.engine.dialect.name != "postgresql":
        pytest.skip("SQLite has one writer at a time")
    lou = await installation.provider.create_user("lou@example.com", PASSWORD)
    async with installation.sf() as session:
        await installation.users.serialize_accounts(session)
        assert await asyncio.wait_for(installation.users.record_local_sign_in(str(lou.id), token_version=0), 10)


# -- Nobody writes these facts without the lock -----------------------------

WRITES = re.compile(
    r"DisabledIdentityRow\(issuer|RoleLimitRow\(issuer|delete\((DisabledIdentityRow|RoleLimitRow|UserRow)\)|session\.delete\(existing\)"
    r"|settle_role\(|existing\.role = |released_at = "
)
#: Work in the transaction of whoever calls them; each caller takes the lock.
BORROWED = {"_lower_to", "settle_role"}


def test_every_writer_of_a_role_a_refusal_or_a_limit_takes_the_lock():
    assert {"system_role", "released_at"} <= set(UserRow.__table__.c.keys())
    writers, missing = set(), []
    for path in [*(BACKEND / "app").rglob("*.py"), *(BACKEND / "packages/harness/deerflow").rglob("*.py")]:
        source = path.read_text(encoding="utf-8")
        if "/migrations/" in str(path) or not re.search(r"UserRow|DisabledIdentityRow|RoleLimitRow", source):
            continue
        tree = ast.parse(source)
        for holder in [tree, *(node for node in ast.walk(tree) if isinstance(node, ast.ClassDef))]:
            for function in holder.body:
                if not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
                    continue
                body = ast.get_source_segment(source, function)
                if (WRITES.search(body) or "self._lower_to(" in body) and function.name not in BORROWED:
                    writers.add(function.name)
                    if "serialize_accounts(" not in body:
                        missing.append(f"{path.relative_to(BACKEND)}:{function.name}")
    assert missing == []
    assert {"disable_identity", "enable_identity", "limit_role", "lift_role_limit", "record_sign_in", "_insert_user", "delete_account"} <= writers
