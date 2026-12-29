"""Each Gateway process ends what only it holds for somebody whose account is off, and nothing of anybody else."""

import asyncio
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy.exc import OperationalError
from starlette.websockets import WebSocketDisconnect
from support.account_installation import ISSUER
from support.account_installation import account_databases as account_databases
from support.account_installation import database_options as database_options
from support.account_installation import installation as installation
from test_aio_sandbox_provider import _make_provider
from test_browser_router import _browser_ws_app
from test_sse_observer_disconnect import _running_record

from app.gateway import account_ends, open_streams, stream_auth
from app.gateway.account_ends import HereEnds
from app.gateway.auth.account_acts import OPERATOR
from app.gateway.auth.models import User
from app.gateway.routers import browser as browser_router
from app.gateway.services import sse_consumer
from deerflow.community.aio_sandbox.backend import DestroyOutcome
from deerflow.community.aio_sandbox.local_backend import LocalContainerBackend
from deerflow.community.aio_sandbox.sandbox_info import SandboxInfo
from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER
from deerflow.config.paths import Paths
from deerflow.mcp.session_pool import MCPSessionPool
from deerflow.mcp_scope import mcp_session_scope_key
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.persistence.user.access import DisabledIdentityRow
from deerflow.persistence.user.model import UserRow
from deerflow.sandbox.lease import discard_sandbox_lease_manager, get_sandbox_lease_manager
from deerflow.sandbox.local.local_sandbox_provider import LocalSandboxProvider


async def _pool(*owners):
    pool = MCPSessionPool()
    connection = MagicMock()
    connection.__aenter__, connection.__aexit__ = AsyncMock(return_value=AsyncMock()), AsyncMock(return_value=False)
    with patch("deerflow.mcp.session_pool.open_local_session", return_value=connection):
        for owner in owners:
            for scope in (mcp_session_scope_key(user_id=owner, thread_id="t", thread_incarnation="0" * 32), f"{owner}:t"):
                await pool.get_session("files", scope, {"transport": "stdio", "command": "x", "args": []})
    return pool


@pytest.mark.asyncio
async def test_what_a_process_holds_ends_for_the_person_who_is_off_and_for_nobody_else(installation):
    users = installation.users
    pat, ben = [str((await users.create_user(User(email=f"{name}@example.com", oauth_provider="sso", oauth_id=name, oauth_issuer=ISSUER))).id) for name in ("pat", "ben")]
    async with installation.sf() as session, session.begin():
        for owner in (pat, ben):
            session.add(ThreadMetaRow(thread_id=f"chat-{owner[:8]}", user_id=owner))
    pool = await _pool(pat, ben)
    exports = SimpleNamespace(owners=lambda: {pat, ben}, end_for_owners=Mock())
    browsers = SimpleNamespace(threads=lambda: [f"chat-{pat[:8]}", f"chat-{ben[:8]}", "gone"], close_session=AsyncMock())
    provider = Mock()
    streams = [open_streams.OpenStream(owner) for owner in (pat, ben)]
    here = HereEnds(SimpleNamespace(sf=installation.sf, sandboxes=lambda _start: provider), exports=lambda: exports, browsers=lambda: browsers, tool_sessions=lambda: pool)
    try:
        await here.look(set())
        exports.end_for_owners.assert_not_called()
        assert [stream.ended for stream in streams] == [False, False]

        await users.disable_identity(ISSUER, "pat", actor=OPERATOR)
        await here.look(set())
        assert [stream.ended for stream in streams] == [True, False]
        exports.end_for_owners.assert_called_once_with(frozenset({pat}))
        await here.settled()
        browsers.close_session.assert_awaited_once_with(f"chat-{pat[:8]}")
        assert pool.owners() == {ben}
        provider.stop_for_user.assert_called_once_with(pat)

        # The process that works on the account stops its own sandboxes there.
        await here.look({pat})
        await here.settled()
        assert provider.stop_for_user.call_count == 1
    finally:
        for stream in streams:
            stream.over()
        await pool.close_all()


@pytest.mark.asyncio
async def test_an_answer_being_sent_ends_at_the_next_part(monkeypatch):
    sent = asyncio.Event()

    class Bridge:
        def subscribe(self, run_id, last_event_id=None):
            async def entries():
                yield SimpleNamespace(event="message", data={"part": 1}, id="1")
                await sent.wait()
                yield SimpleNamespace(event="message", data={"part": 2}, id="2")

            return entries()

    request = SimpleNamespace(headers={}, is_disconnected=AsyncMock(return_value=False), state=SimpleNamespace(user=SimpleNamespace(id="pat")))
    stream = sse_consumer(Bridge(), _running_record(), request, SimpleNamespace(cancel=AsyncMock()), apply_on_disconnect=False)
    first = await anext(stream)
    assert '"part": 1' in first
    assert open_streams.owners() == {"pat"}
    assert open_streams.end_for_owners({"pat"}) == 1
    sent.set()
    assert [part async for part in stream if "part" in part] == []
    assert open_streams.owners() == set()


def test_a_browser_shown_to_the_person_closes_as_signed_out():
    store = MagicMock(check_access=AsyncMock(return_value=True), get=AsyncMock(return_value={"thread_id": "thread-1", "user_id": "pat"}))
    session = MagicMock()
    for name in ("current_url", "tabs", "start_screencast", "stop_screencast", "attach", "detach"):
        setattr(session, name, AsyncMock(return_value=None))
    manager = MagicMock()
    manager.acquire_session.return_value.__enter__.return_value = session
    with (
        patch.object(stream_auth, "_authenticate_ws", AsyncMock(return_value=SimpleNamespace(id="pat"))),
        patch.object(browser_router, "_browser_tools_enabled", return_value=True),
        patch("deerflow.community.browser_automation.get_browser_session_manager", return_value=manager),
        patch("deerflow.config.get_app_config", return_value=SimpleNamespace(get_tool_config=lambda _name: None)),
        TestClient(_browser_ws_app(store)) as client,
        client.websocket_connect("/api/threads/thread-1/browser/stream") as websocket,
    ):

        async def end():
            for _ in range(200):
                if open_streams.end_for_owners({"pat"}):
                    return True
                await asyncio.sleep(0.01)
            return False

        assert client.portal.call(end)
        with pytest.raises(WebSocketDisconnect) as closed:
            while True:
                websocket.receive_json()
    assert closed.value.code == 4401
    assert open_streams.owners() == set()


def test_the_commands_of_one_person_end_where_sandboxes_are_folders_of_the_host(tmp_path, monkeypatch):
    paths = Paths(base_dir=tmp_path)
    monkeypatch.setattr("deerflow.config.paths.get_paths", lambda: paths)
    monkeypatch.setattr("deerflow.config.get_app_config", lambda: SimpleNamespace(skills=SimpleNamespace(container_path="/mnt/skills", get_skills_path=lambda: tmp_path / "skills", use="x"), sandbox=SimpleNamespace(mounts=[])))
    provider = LocalSandboxProvider()
    theirs = {(owner, chat): provider.get(provider.acquire(chat, user_id=owner)) for owner, chat in (("pat", "one"), ("pat", "two"), ("ben", "three"))}
    started = tmp_path / "started"
    started.mkdir()
    with ThreadPoolExecutor(3) as pool:
        commands = {key: pool.submit(sandbox.execute_command, f"touch {started / key[1]}; sleep 20") for key, sandbox in theirs.items()}
        try:
            until = time.monotonic() + 10
            while len(list(started.iterdir())) < 3 and time.monotonic() < until:
                time.sleep(0.02)
            assert provider.stop_for_user("pat") == 0
            for chat in ("one", "two"):
                commands["pat", chat].result(timeout=10)
            assert not commands["ben", "three"].done()
        finally:
            provider.stop_for_user("ben")


@pytest.mark.asyncio
@pytest.mark.parametrize("held", [False, True], ids=["idle", "in use"])
async def test_the_containers_of_one_person_stop_and_one_in_use_is_counted(tmp_path, monkeypatch, held):
    provider = _make_provider(tmp_path)
    monkeypatch.setattr("deerflow.community.aio_sandbox.aio_sandbox_provider.AioSandbox", Mock(return_value=Mock(requires_container_recycle=False)))
    infos = {owner: SandboxInfo(f"sandbox-{owner}", "http://localhost:8080", container_id=letter * 64, owner=(owner, "chat")) for owner, letter in (("pat", "a"), ("ben", "b"))}
    for owner, info in infos.items():
        provider._register_created_sandbox("chat", info.sandbox_id, info, user_id=owner)
    provider._backend = Mock(spec=LocalContainerBackend, runtime="docker", _runtime="docker")
    there = dict(infos)

    def destroy(info, *_args, **_kwargs):
        there.pop(info.owner[0])
        return DestroyOutcome.ABSENT

    provider._backend.destroy.side_effect = destroy
    provider._backend.list_running.side_effect = lambda **_: list(there.values())
    manager = get_sandbox_lease_manager(provider)
    if held:
        await manager.reuse_or_acquire_async("a run", "sandbox-pat", thread_id="chat", user_id="pat", release_on_last=False)
    try:
        assert await asyncio.to_thread(provider.stop_for_user, "pat") == (1 if held else 0)
        assert set(there) == ({"pat", "ben"} if held else {"ben"})
    finally:
        discard_sandbox_lease_manager(provider)
        provider._acquire_serializer.close()
        provider._acquire_worker_executor.shutdown(wait=True)


class _Look:
    """One look at open streams, one for each person named, and the statements it asks the database."""

    def __init__(self, installation):
        self.installation, self.streams, self.values = installation, {}, []
        nothing = SimpleNamespace(owners=set)
        self.here = HereEnds(SimpleNamespace(sf=installation.sf, sandboxes=None), browsers=lambda: None, tool_sessions=lambda: nothing)

    async def person(self, name, *, session_of=0, **account):
        """An account, unless ``gone``, and a stream of it opened with a session of this ``token_version``."""
        user_id = f"{name}-id"
        if not account.pop("gone", False):
            async with self.installation.sf() as session, session.begin():
                session.add(UserRow(id=user_id, email=f"{name}@example.com", system_role="user", **account))
        self.streams[name] = open_streams.OpenStream(user_id, session=("cookie", session_of))

    async def turned_off(self, subject, issuer):
        async with self.installation.sf() as session, session.begin():
            session.add(DisabledIdentityRow(issuer=issuer, subject=subject, disabled_at=datetime.now(UTC)))

    async def __call__(self):
        seen = []

        def note(_connection, _cursor, statement, parameters, *_rest):
            self.values.append(len(parameters))
            seen.append(statement)

        engine = self.installation.engine.sync_engine
        event.listen(engine, "before_cursor_execute", note)
        try:
            await self.here.look(set())
        finally:
            event.remove(engine, "before_cursor_execute", note)
        return seen

    def ended(self):
        return {name for name, stream in self.streams.items() if stream.ended}


@pytest.fixture
def look(installation):
    one = _Look(installation)
    yield one
    for stream in one.streams.values():
        stream.over()


def _company(subject, issuer=ISSUER):
    return {"oauth_provider": "sso", "oauth_id": subject, "oauth_issuer": issuer}


@pytest.mark.asyncio
async def test_one_statement_reads_everybody_and_each_is_judged_by_their_own_facts(look):
    await look.person("local-on")
    await look.turned_off("local-on-id", "https://elsewhere.example")
    await look.person("local-off")
    await look.turned_off("local-off-id", LOCAL_ACCOUNT_ISSUER)
    await look.person("company-on", **_company("on"))
    await look.turned_off("on", "https://elsewhere.example")
    await look.turned_off("company-on-id", ISSUER)
    await look.turned_off("on", LOCAL_ACCOUNT_ISSUER)
    # The one that counts stands between two others that do not.
    await look.person("company-off", **_company("off"))
    for issuer in ("https://a.example", ISSUER, "https://z.example"):
        await look.turned_off("off", issuer)
    await look.person("no-issuer", **_company("old", issuer=None))
    await look.turned_off("old", "https://elsewhere.example")
    await look.person("released", released_at=datetime.now(UTC))
    await look.person("older-session", token_version=1)
    # Read before a change of password that has already moved this stream on.
    await look.person("newer-session", session_of=1)
    await look.person("gone", gone=True)

    seen = await look()
    assert look.ended() == {"local-off", "company-off", "no-issuer", "released", "older-session"}
    # The accounts with what is held against them, and what is being stopped.
    assert len(seen) == 2, seen


@pytest.mark.asyncio
async def test_a_fact_under_an_accounts_own_id_counts_under_the_issuer_it_names(look):
    """The id finds what was turned off here; a company sign-in is found by its subject, also where that is the account's id."""
    await look.person("kept-here", **_company("kept"))
    await look.turned_off("kept-here-id", LOCAL_ACCOUNT_ISSUER)
    await look.person("same", **_company("same-id"))
    await look.turned_off("same-id", ISSUER)
    # A subject without a provider is no sign-in: only what was turned off here counts.
    await look.person("half", oauth_id="half")
    await look.turned_off("half-id", LOCAL_ACCOUNT_ISSUER)
    await look()
    assert look.ended() == {"same", "half"}


@pytest.mark.asyncio
async def test_what_is_held_under_an_accounts_id_is_read_by_the_key(installation, look):
    """SQLite has no way by the subject alone: without the issuer it reads every row held, for each account."""
    if installation.engine.dialect.name != "sqlite":
        return
    await look.person("pat")
    reads = []

    def note(_connection, _cursor, statement, parameters, *_rest):
        if "FROM users" in statement:
            reads.append((statement, parameters))

    event.listen(installation.engine.sync_engine, "before_cursor_execute", note)
    try:
        await look.here.look(set())
    finally:
        event.remove(installation.engine.sync_engine, "before_cursor_execute", note)
    async with installation.engine.connect() as connection:
        steps = [row[-1] for statement, parameters in reads for row in await connection.exec_driver_sql("EXPLAIN QUERY PLAN " + statement, parameters)]
    assert any("disabled_identities_1 " in step and "(issuer=? AND subject=?)" in step for step in steps), steps


@pytest.mark.asyncio
@pytest.mark.parametrize("people", [1, 20, 50])
async def test_more_people_with_open_streams_ask_no_more_statements(look, people):
    for number in range(people):
        await look.person(f"person-{number}", **_company(f"subject-{number}"))
    seen = await look()
    # The accounts with what is held against them, and what is being stopped.
    assert look.ended() == set() and len(seen) == 2, seen


@pytest.mark.asyncio
async def test_many_people_are_read_in_parts(look, monkeypatch):
    monkeypatch.setattr(account_ends, "ACCOUNTS_PER_STATEMENT", 2)
    for number in range(5):
        await look.person(f"person-{number}", token_version=1)
    seen = await look()
    assert look.ended() == {f"person-{number}" for number in range(5)}
    assert len(seen) == 4, seen
    # No statement is given more than two accounts, or the one value of what is being stopped.
    assert max(look.values) == 2, look.values


@pytest.mark.asyncio
async def test_a_look_that_can_not_read_everybody_ends_nothing(installation, look, monkeypatch):
    monkeypatch.setattr(account_ends, "ACCOUNTS_PER_STATEMENT", 2)
    for number in range(4):
        await look.person(f"person-{number}", token_version=1)
    reads = []

    def refuse(_connection, _cursor, statement, parameters, *_rest):
        if "FROM users" in statement:
            reads.append(statement)
            if len(reads) == 2:
                raise OperationalError(statement, parameters, Exception("the disk is full"))

    event.listen(installation.engine.sync_engine, "before_cursor_execute", refuse)
    try:
        with pytest.raises(OperationalError):
            await look.here.look(set())
    finally:
        event.remove(installation.engine.sync_engine, "before_cursor_execute", refuse)
    assert len(reads) == 2 and look.ended() == set()
    await look()
    assert len(look.ended()) == 4
