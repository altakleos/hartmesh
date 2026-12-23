"""Nobody reads anything new about Slack while the provider's app is not offered.

``fixtures/slack_app_as_before.json`` holds what the release before this work
answered, and stored, when the company's Slack is read and then changed: with it
never set up, running, switched off, refused, set up but withdrawn because it is
untested, and with only one key stored. A pack without the provider's app must
give exactly this, and so must one with it where the test day, the ID or the
secret is missing. Only the operator reads more.

The whole answers are compared, so one added field fails. If another change
alters an answer on purpose, record again with ``RECORD_AS_BEFORE=1``, on code
without what these tests guard, and read the difference: it must hold that
change alone.
"""

import asyncio
import json
import os
import re
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
import pytest_asyncio
from _router_auth_helpers import make_authed_test_app
from httpx import ASGITransport, AsyncClient
from slack_sdk.errors import SlackApiError
from sqlalchemy import create_engine, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import DropSchema
from support.postgres import asyncpg_test_url
from support.provider_app import ADDRESS, SERVICE_ID, SERVICE_SECRET, SETTINGS, WRAPPING, _log_lines
from support.slack_app import DAY, ready_to_sign_in, write_slack_pack
from test_channel_connections_router import _non_admin_user, _user
from test_channel_key_reasons import Slack
from test_channel_runtime_config_db_store import _cipher, _store

from app.channels.runtime_config_store import merge_runtime_channel_configs
from app.channels.service import ChannelService
from app.connections import cli
from app.connections.service import build_service
from app.gateway.routers import channel_connections, channels
from deerflow.config.app_config import AppConfig, reset_app_config
from deerflow.mcp.service_catalog import load_service_pack
from deerflow.mcp.service_connections import set_connection_store
from deerflow.persistence.channel_connections import ChannelConnectionRepository
from deerflow.persistence.channel_connections.model import ChannelConnectionRow, ChannelOAuthStateRow
from deerflow.persistence.channel_runtime_configs.switches import ChannelSwitchRow
from deerflow.persistence.engine import close_engine, get_engine, get_session_factory, init_engine
from deerflow.persistence.postgres_schema import dsn_with_search_path
from deerflow.persistence.user.model import UserRow

pytestmark = pytest.mark.asyncio

RECORDED = Path(__file__).parent / "fixtures" / "slack_app_as_before.json"
STATES = ("never set up", "running", "off", "refused", "withdrawn", "one key")
KEYS = {"enabled": True, "bot_token": "xoxb-made-up", "app_token": "xapp-made-up"}
NEW_KEYS = {"values": {"bot_token": "xoxb-made-up-new", "app_token": "xapp-made-up-new"}}
CONFIRMED = {"X-HartMesh-Channel-Action": "disable-for-everyone"}
SLACK = "/api/channels/slack"
NOW = datetime(2026, 12, 3, 9, 30, tzinfo=UTC)
CIPHER = _cipher()


@pytest_asyncio.fixture(params=["sqlite", "postgres"])
async def company(request, tmp_path, monkeypatch, capsys):
    """``company(state, pack options, settings)`` starts afresh and gives the answers."""
    monkeypatch.delenv("HARTMESH_PRODUCT_NAME", raising=False)
    monkeypatch.setenv("DEER_FLOW_AUTH_DISABLED", "0")
    slack = Slack()
    monkeypatch.setattr("slack_sdk.web.async_client.AsyncWebClient", slack.web)
    monkeypatch.setattr("slack_sdk.socket_mode.SocketModeClient", slack.socket)
    uri = os.getenv("TEST_POSTGRES_URI")
    if request.param == "postgres" and not uri:
        pytest.skip("requires TEST_POSTGRES_URI")
    opened = []

    async def database():
        name = "slack_before_" + uuid4().hex
        if request.param == "sqlite":
            path = tmp_path / f"{name}.db"
            await init_engine("sqlite", url=f"sqlite+aiosqlite:///{path}", sqlite_dir=str(tmp_path))
            engine = create_engine(f"sqlite:///{path}")
        else:
            await init_engine("postgres", url=asyncpg_test_url(uri), postgres_schema=name)
            engine = create_engine(make_url(dsn_with_search_path(uri, name)).set(drivername="postgresql+psycopg"))
            opened.append(name)
        return engine

    async def close(engine):
        set_connection_store(None)
        engine.dispose()
        if opened:
            async with get_engine().begin() as db:
                await db.execute(DropSchema(opened.pop(), cascade=True))
        await close_engine()
        reset_app_config()

    async def answers(state, *, settings=None, verification=False, **pack_options):
        # The company's own app stays set up when the pack no longer says that it is tested.
        if state == "withdrawn":
            pack_options["verified"] = None
        slack.auth = None
        pack = write_slack_pack(tmp_path / uuid4().hex, **pack_options)
        engine = await database()
        try:
            return await _answers(state, pack, engine, settings or {}, verification, request.param, monkeypatch, capsys, slack)
        finally:
            await close(engine)

    yield answers


async def _answers(state, pack, engine, settings, verification, backend, monkeypatch, capsys, slack):
    sessions = get_session_factory()
    repo = ChannelConnectionRepository(sessions)
    store = _store(sessionmaker(engine), cipher=CIPHER)
    config = AppConfig.model_validate({"sandbox": {"use": "test"}, "product_pack": {"path": str(pack), "channel_verification": verification}, **ready_to_sign_in(monkeypatch, settings)})
    async with sessions.begin() as session:
        for user in (_user(), _non_admin_user()):
            session.add(UserRow(id=str(user.id), email=user.email, system_role=user.system_role, token_version=user.token_version))
    if state != "never set up":
        store.set_provider_config("slack", {name: value for name, value in KEYS.items() if not (state == "one key" and name == "app_token")})
        async with sessions.begin() as session:
            session.add(ChannelSwitchRow(provider="slack", switched_on=state != "off", actor=str(_user().id), changed_at=NOW))
            member = str(_non_admin_user().id)
            # The member's is disconnected first; the administrator's stays until the keys are removed.
            for name, owner, account in (("ana", member, "U1"), ("ben", str(_user().id), "U2")):
                session.add(ChannelConnectionRow(id=name, owner_user_id=owner, provider="slack", status="connected", external_account_id=account, workspace_id="T1", created_at=NOW, updated_at=NOW))
    slack.auth = SlackApiError("refused", {"ok": False, "error": "invalid_auth"}) if state == "refused" else None

    shared = {}
    merge_runtime_channel_configs(shared, config.channel_connections, store=store)
    live = ChannelService(shared, app_config=config, connection_repo=repo)
    live.manager.start = live.manager.stop = AsyncMock()
    monkeypatch.setattr("app.channels.service.get_channel_service", lambda: live)
    monkeypatch.setattr(channel_connections, "_get_app_config", lambda: config)

    operator = build_service(
        SimpleNamespace(database=SimpleNamespace(backend=backend), connection_sign_in=SimpleNamespace(public_base_url="https://app.example.test", verification=False), product_pack=SimpleNamespace(channel_verification=verification)),
        environ={**WRAPPING, **settings},
        sessions=sessionmaker(engine, expire_on_commit=False),
        read_extensions=lambda: {"mcpServers": {}},
        catalog=load_service_pack(pack),
    )
    set_connection_store(operator.store)
    with _log_lines() as lines:
        operator.startup()
    answers = {"start lines": lines}
    await live.start()
    try:
        async with asyncio.timeout(20):
            # In verification mode the untested app is offered, and runs.
            runs = state == "running" or (state == "withdrawn" and verification)
            while runs and not live._transport_running("slack"):
                await asyncio.sleep(0.01)
            while state == "refused" and "slack" not in live._refused_apps:
                await asyncio.sleep(0.01)
        clients = {}
        for who, user in (("administrator", _user), ("member", _non_admin_user)):
            app = make_authed_test_app(user_factory=user)
            app.state.channel_connections_config = config.channel_connections
            app.state.channel_connection_repo = repo
            app.state.channel_runtime_config_store = store
            app.include_router(channel_connections.router)
            app.include_router(channels.router)
            clients[who] = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
        for who, client in clients.items():
            answers[who] = await _read(client)

        monkeypatch.setattr(cli, "_load_service", lambda: operator)
        for command in ("status", "pack"):
            capsys.readouterr()
            cli.main([command])
            answers[f"cn {command}"] = json.loads(capsys.readouterr().out)
        # The models and searches a release knows are left out, so that a new one does not ask for a new recording.
        for name in ("model_providers", "searches"):
            answers["cn pack"]["pack"].pop(name)

        answers["changes"] = await _changes(state, clients["administrator"], clients["member"], live, slack, store, sessions)
    finally:
        await live.stop()

    text = json.dumps(answers).replace(str(pack), "<pack>").replace(operator.catalog.report.digest, "<digest>")
    # When something was done in this run; the rows written beforehand keep their fixed time.
    text = re.sub(r"(?!2026-12-03T09:30)\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|\+00:00)?", "<time>", text)
    return json.loads(text)


async def _read(client):
    answers = {}
    for path in ("/api/channels/providers", "/api/channels/connections", "/api/channels/"):
        response = await client.get(path)
        assert response.status_code == 200, response.text
        answers[path] = response.json()
    return answers


async def _changes(state, administrator, member, live, slack, store, sessions):
    """Every way to change or use the company's Slack, in order, with what is stored after it."""
    said = []

    async def call(who, client, method, path, **options):
        response = await client.request(method, path, **options)
        body = response.json() if response.content else None
        said.append([who, method, re.sub("[^/]{20,}$", "<attempt>", path), response.status_code, body])
        return body if response.status_code < 300 else None

    async def stored():
        async with sessions() as session:
            accounts = [[row.id, row.owner_user_id, row.status, row.workspace_id, row.external_account_id] for row in await session.scalars(select(ChannelConnectionRow).order_by(ChannelConnectionRow.id))]
            switch = [[row.provider, row.switched_on, row.actor] for row in await session.scalars(select(ChannelSwitchRow))]
            codes = sorted([row.owner_user_id, row.consumed_at is not None] for row in await session.scalars(select(ChannelOAuthStateRow)))
        rows = await asyncio.to_thread(store.load_all)
        said.append(["stored", {"slack": rows, "versions": await asyncio.to_thread(store.versions), "switch": switch, "accounts": accounts, "codes": codes}])

    async def connect(who, client):
        body = await call(who, client, "POST", SLACK + "/connect")
        if body:
            await call(who, client, "GET", f"{SLACK}/connect/{body['attempt_id']}")
            # The code is new every time.
            code, attempt = body["code"], body["attempt_id"]
            said[:] = json.loads(json.dumps(said).replace(code, "<code>").replace(attempt, "<attempt>"))

    await call("member", member, "POST", SLACK + "/runtime-config", json=NEW_KEYS)
    await call("member", member, "PUT", SLACK + "/switch", json={"switched_on": False})
    await call("member", member, "DELETE", SLACK + "/runtime-config", headers=CONFIRMED)
    await connect("member", member)
    await connect("administrator", administrator)
    await call("member", member, "DELETE", "/api/channels/connections/ana")
    await stored()

    await call("administrator", administrator, "PUT", SLACK + "/switch", json={"switched_on": False})
    await connect("administrator", administrator)
    await stored()
    await call("administrator", administrator, "PUT", SLACK + "/switch", json={"switched_on": True})
    await call("administrator", administrator, "POST", SLACK + "/runtime-config", json=NEW_KEYS)
    if state == "refused":
        # Then with keys that Slack takes.
        slack.auth = None
        await call("administrator", administrator, "POST", SLACK + "/runtime-config", json=NEW_KEYS)
    await connect("member", member)
    await stored()
    answers = await _read(administrator)
    said.append(["after saving", answers])

    await call("administrator", administrator, "DELETE", SLACK + "/runtime-config")
    await call("administrator", administrator, "DELETE", SLACK + "/runtime-config", headers=CONFIRMED)
    await connect("member", member)
    await stored()
    said.append(["after removing", await _read(administrator), await _read(member)])
    return said


def _take_operator_news(answers):
    """Remove what the operator alone reads about the provider's app, and return it."""
    news = [answers["cn status"].pop("sign_in_service"), answers["cn pack"]["pack"].pop("sign_in_service")]
    assert news[0] == news[1]
    found = [line for line in answers["start lines"] if "sign-in service" in line or "the provider's app" in line]
    assert found == [f"INFO: connections: {line}" for line in news[0]["lines"]]
    answers["start lines"] = [line for line in answers["start lines"] if line not in found]
    return news[0]


def _recorded(name):
    return json.loads(RECORDED.read_text(encoding="utf-8"))[name]


def _as_recorded(answers, name):
    if os.getenv("RECORD_AS_BEFORE"):
        recorded = json.loads(RECORDED.read_text(encoding="utf-8")) if RECORDED.exists() else {}
        recorded[name] = answers
        RECORDED.write_text(json.dumps(recorded, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    assert answers == _recorded(name)


@pytest.mark.parametrize("verification", [False, True], ids=["offered", "verification mode"])
@pytest.mark.parametrize("state", STATES)
async def test_a_pack_without_the_providers_app_answers_as_the_release_before(company, state, verification):
    _as_recorded(await company(state, verification=verification), state + (", verification mode" if verification else ""))


NOT_OFFERED = {
    "no test day": ({"verified": None}, SETTINGS, "is not offered until tested"),
    "no settings": ({"verified": DAY}, {}, f"(tested {DAY}) is not offered: ID missing, secret missing"),
}


@pytest.mark.parametrize("missing", NOT_OFFERED)
@pytest.mark.parametrize("state", STATES)
async def test_a_pack_with_the_providers_app_tells_only_the_operator(company, state, missing):
    shared, settings, line = NOT_OFFERED[missing]
    answers = await company(state, shared=shared, address=ADDRESS, settings=settings)
    assert SERVICE_ID not in json.dumps(answers) and SERVICE_SECRET not in json.dumps(answers)
    news = _take_operator_news(answers)
    [app] = news["chat_apps"]
    # Whose app the company uses is told beside it.
    assert (app["app"], app["verified"], app["offered"], app.get("in_use", "own")) == ("slack", shared["verified"], False, "own")
    assert [text for text in news["lines"] if text.startswith(f"chat app slack: the provider's app {line}")]
    assert answers == _recorded(state)


@pytest.mark.parametrize("missing", [{"address": ADDRESS}, {"settings": SETTINGS}], ids=["settings", "address"])
@pytest.mark.parametrize("state", ["never set up", "off", "one key"])
async def test_also_where_the_own_app_is_not_tested_either(company, state, missing):
    """Neither way works then, so nothing may count as offered. "withdrawn" above is the same for a company that has its keys."""
    without = await company(state, verified=None)
    answers = await company(state, verified=None, shared={"verified": DAY}, **missing)
    _take_operator_news(answers)
    assert answers == without


@pytest.mark.parametrize("state", STATES)
async def test_verification_mode_opens_nothing_without_settings(company, state):
    answers = await company(state, verification=True, shared={"verified": None}, address=ADDRESS)
    _take_operator_news(answers)
    assert answers == _recorded(state + ", verification mode")
