"""Each Gateway process ends what only it holds for somebody whose account is off, and nothing of anybody else."""

import asyncio
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock, patch

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from support.account_installation import ISSUER
from support.account_installation import account_databases as account_databases
from support.account_installation import database_options as database_options
from support.account_installation import installation as installation
from test_aio_sandbox_provider import _make_provider
from test_browser_router import _browser_ws_app
from test_sse_observer_disconnect import _running_record

from app.gateway import open_streams, stream_auth
from app.gateway.account_ends import HereEnds
from app.gateway.auth.account_acts import OPERATOR
from app.gateway.auth.models import User
from app.gateway.routers import browser as browser_router
from app.gateway.services import sse_consumer
from deerflow.community.aio_sandbox.backend import DestroyOutcome
from deerflow.community.aio_sandbox.local_backend import LocalContainerBackend
from deerflow.community.aio_sandbox.sandbox_info import SandboxInfo
from deerflow.config.paths import Paths
from deerflow.mcp.session_pool import MCPSessionPool
from deerflow.mcp_scope import mcp_session_scope_key
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.sandbox.lease import discard_sandbox_lease_manager, get_sandbox_lease_manager
from deerflow.sandbox.local.local_sandbox_provider import LocalSandboxProvider


async def _pool(*owners):
    pool = MCPSessionPool()
    connection = MagicMock()
    connection.__aenter__, connection.__aexit__ = AsyncMock(return_value=AsyncMock()), AsyncMock(return_value=False)
    with patch("langchain_mcp_adapters.sessions.create_session", return_value=connection):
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
