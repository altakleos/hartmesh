"""What a person's new chat offers, what counts it as used, and that none of it shows while the gate is closed."""

import json
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from test_gateway_services import _RUN_MODEL, _make_start_run_request

from app.gateway import first_page
from app.gateway.auth_disabled import AUTH_SOURCE_INTERNAL, AUTH_SOURCE_SESSION
from app.gateway.routers import first_page as routes
from deerflow.config.app_config import AppConfig, reset_app_config, set_app_config
from deerflow.persistence.base import Base
from deerflow.persistence.channel_connections.model import ChannelConnectionRow
from deerflow.persistence.first_page import BEFORE, FirstPageRepository, FirstPageRow
from deerflow.persistence.telegram_bots.model import TelegramBotLinkRow
from deerflow.persistence.user.access import DisabledIdentityRow
from deerflow.persistence.user.model import UserRow

TODAY = datetime.now(UTC).date()


def words(value):
    return {"en": value, "zh": value + "中"}


ROWS = [
    {"id": "garden", "does": "ask", "days": 2, "title": words("Garden"), "question": words("What grows?")},
    {"id": "photo", "does": "attach", "title": words("Photo")},
    {"id": "voice", "does": "speak", "title": words("Voice")},
    {"id": "letter", "does": "write", "title": words("Letter"), "message": words("Write a letter for {product}")},
    {"id": "scan", "does": "attach", "title": words("Scan")},
    {"id": "phone", "does": "chat_app"},
]


@pytest.fixture
def anyio_backend():
    return "asyncio"


def write_list(folder, rows=ROWS):
    (folder / "starters.json").write_text(json.dumps({"format": 1, "starters": rows}) if rows is not None else "{broken", encoding="utf-8")


@pytest.fixture
def app_config(tmp_path):
    write_list(tmp_path)
    config = AppConfig.model_validate({"sandbox": {"use": "deerflow.sandbox.local:LocalSandboxProvider"}, "models": [_RUN_MODEL], "tenant_bundle": {"path": str(tmp_path)}})
    set_app_config(config)
    yield config
    reset_app_config()


@pytest.fixture
async def kept(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/kept.db")
    tables = [row.__table__ for row in (UserRow, DisabledIdentityRow, FirstPageRow, ChannelConnectionRow, TelegramBotLinkRow)]
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all, tables=tables)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with sessions() as session, session.begin():
        session.add_all([UserRow(id="ana", email="ana@example.test"), UserRow(id="toni", email="toni@example.test")])
    monkeypatch.setattr(first_page, "_sessions", lambda: sessions)
    monkeypatch.setattr(first_page, "FIRST_PAGE_READY", True)
    yield FirstPageRepository(sessions)
    await engine.dispose()


@pytest.fixture
async def api(kept, app_config):
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[routes.get_config] = lambda: app_config
    identity = SimpleNamespace(id="ana", source=AUTH_SOURCE_SESSION)

    @app.middleware("http")
    async def signed_in(request, call_next):
        request.state.user = SimpleNamespace(id=identity.id)
        request.state.auth_source = identity.source
        return await call_next(request)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        client.headers["X-Expected-User-Id"] = "ana"
        yield client, identity


async def offered(client, day=TODAY):
    response = await client.get("/api/first-page", params={"day": day.isoformat()})
    assert response.status_code == 200, response.text
    return [row["id"] for row in response.json()["rows"]]


async def seen(client, keys, day=TODAY):
    return (await client.post("/api/first-page/seen", json={"day": day.isoformat(), "keys": keys})).status_code


ALL = [row["id"] for row in ROWS]


@pytest.mark.anyio
async def test_the_page_holds_every_open_row_with_its_words(api):
    client, _identity = api

    rows = (await client.get("/api/first-page", params={"day": TODAY.isoformat()})).json()["rows"]

    assert [row["id"] for row in rows] == ALL
    assert rows[0] == {"key": "pack:garden", "id": "garden", "does": "ask", "title": words("Garden"), "question": words("What grows?")}
    assert rows[3]["message"]["en"] == "Write a letter for HartMesh"


@pytest.mark.anyio
@pytest.mark.parametrize("prefix", ["pack:", "synth:"])
async def test_a_key_that_cannot_be_stored_is_refused_on_any_database(api, kept, prefix):
    client, _identity = api
    assert await seen(client, ["pack:garden", f"{prefix}a\x00"]) == 422
    assert await kept.rows("ana") == {}


@pytest.mark.anyio
async def test_a_row_waits_after_its_days_but_not_during_the_last_one(api, kept):
    client, _identity = api
    yesterday = TODAY - timedelta(1)
    assert await seen(client, ["pack:garden"], yesterday) == 204
    assert await seen(client, ["pack:garden"]) == 204

    assert await offered(client) == ALL
    assert await offered(client, TODAY + timedelta(1)) == ALL[1:]


@pytest.mark.anyio
async def test_a_rows_days_are_the_days_it_was_seen_however_far_apart(api, kept, tmp_path, monkeypatch):
    client, _identity = api
    monkeypatch.setattr(first_page, "near_today", lambda day: True)
    write_list(tmp_path, [{**ROWS[1], "id": "once", "days": 1}, {**ROWS[0], "days": 3}, {**ROWS[2], "id": "month", "days": 30}])
    friday = date(2027, 1, 1)
    monday, weeks_later = friday + timedelta(3), friday + timedelta(17)

    async def visit(day):
        rows = await offered(client, day)
        assert await seen(client, [f"pack:{row}" for row in rows], day) == 204
        return rows

    assert await visit(friday) == ["once", "garden", "month"]
    assert await visit(friday) == ["once", "garden", "month"], "the same day again counts nothing"
    assert await visit(monday) == ["garden", "month"]
    assert await visit(weeks_later) == ["garden", "month"], "the weekend and the weeks between are not days of the row"
    assert await visit(weeks_later + timedelta(1)) == ["month"]
    # Four days so far. It stands through its thirtieth and waits from the next.
    for further in range(2, 28):
        assert await visit(weeks_later + timedelta(further)) == ["month"]
    last = weeks_later + timedelta(27)
    assert await offered(client, last) == ["month"]
    assert await offered(client, last + timedelta(1)) == []


@pytest.mark.anyio
async def test_only_rows_of_the_list_and_dates_near_today_are_counted(api, kept):
    client, _identity = api

    assert await seen(client, ["pack:nothing", "before", "company:away", "pack:photo"]) == 204
    assert await seen(client, ["pack:photo"], TODAY + timedelta(2)) == 422
    assert await seen(client, ["pack:photo"], TODAY - timedelta(2)) == 422
    assert (await client.get("/api/first-page", params={"day": "2001-01-01"})).status_code == 422

    assert {key: row.days for key, row in (await kept.rows("ana")).items()} == {"pack:photo": (TODAY.isoformat(),)}


@pytest.mark.anyio
async def test_the_company_row_is_used_put_away_and_brought_back(api, kept):
    client, _identity = api

    assert (await client.post("/api/first-page/used", json={"key": "company"})).status_code == 204
    assert (await client.post("/api/first-page/used", json={"key": "pack:garden"})).status_code == 422
    assert (await client.put("/api/first-page/company/away")).status_code == 204
    assert set(await kept.rows("ana")) == {"company", "company:away"}
    assert (await client.delete("/api/first-page/company/away")).status_code == 204
    assert set(await kept.rows("ana")) == {"company"}


@pytest.mark.anyio
async def test_somebody_from_before_is_offered_only_what_came_after(api, kept, tmp_path):
    client, _identity = api
    async with kept.sessions() as session, session.begin():
        session.add(FirstPageRow(user_id="ana", key=BEFORE, days=[], used_at=datetime.now(UTC)))
    write_list(tmp_path, None)
    assert await offered(client) == [], "a broken list is not what they are settled against"

    # One entry that stays broken must not keep later rows from them for good.
    broken = {**ROWS[4], "does": "nothing of the kind"}
    new = {"id": "new", "does": "speak", "title": words("New")}
    write_list(tmp_path, [*ROWS[:4], broken])
    assert await offered(client) == []
    write_list(tmp_path, [*ROWS[:4], broken, new])
    assert await offered(client) == ["new"]

    # Repaired, the entry is one of those they met then.
    write_list(tmp_path, [*ROWS[:5], new])
    assert await offered(client) == ["new"]


async def _connect(kept, row):
    async with kept.sessions() as session, session.begin():
        session.add(row)


def _account(**values):
    return ChannelConnectionRow(**({"id": "c", "owner_user_id": "ana", "provider": "slack", "status": "connected"} | values))


def _bot(**values):
    values = {
        "id": "b",
        "owner_user_id": "ana",
        "agent_kind": "lead_agent",
        "agent_ref": "lead_agent",
        "bot_id": 7,
        "bot_username": "garden_bot",
        "encrypted_token": "synthetic",
        "state": "connected",
        "created_at": datetime.now(UTC),
        "updated_at": datetime.now(UTC),
    } | values
    return TelegramBotLinkRow(**values)


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("row", "has_one"),
    [
        (_account(), True),
        (_account(status="revoked"), False),
        (_account(owner_user_id="toni"), False),
        (_account(provider="telegram", bot_user_id="7"), False),
        (_bot(), True),
        (_bot(state="held"), False),
        (_bot(agent_kind="instance", agent_ref="s"), False),
    ],
    ids=["account", "revoked", "another's", "a bot's account", "bot", "held bot", "a synth's bot"],
)
async def test_a_chat_app_connected_long_ago_counts_as_used(api, kept, row, has_one):
    client, _identity = api
    await _connect(kept, row)

    assert ("phone" not in await offered(client)) is has_one


@pytest.mark.anyio
async def test_another_account_or_another_kind_of_caller_is_refused(api):
    client, identity = api
    client.headers["X-Expected-User-Id"] = "toni"
    assert await seen(client, ["pack:photo"]) == 409
    client.headers["X-Expected-User-Id"] = "ana"
    identity.source = "pat"
    assert await seen(client, ["pack:photo"]) == 403


async def send(kept, message=None, *, auth_source=AUTH_SOURCE_SESSION, admitted=True, user_id="ana", thread_exists=False, **body):
    from app.gateway.routers.thread_runs import RunCreateRequest
    from app.gateway.services import start_run
    from deerflow.runtime import RunManager
    from deerflow.runtime.runs.store.memory import MemoryRunStore

    user = SimpleNamespace(id=user_id, system_role="user")
    request = _make_start_run_request(RunManager(store=MemoryRunStore()), auth_source=auth_source, state_user=user, stream_bridge=SimpleNamespace())
    if thread_exists:
        await request.app.state.thread_store.create("thread-1", user_id=user_id)
    message = {"role": "user", "content": "hi", "additional_kwargs": message or {}}
    body = RunCreateRequest(input={"messages": [message]}, **body)
    with patch("app.gateway.services.resolve_agent_factory", return_value=object()), patch("app.gateway.services.run_agent", new=AsyncMock()):
        if not admitted:
            with patch.object(RunManager, "create_or_reject", new=AsyncMock(side_effect=RuntimeError("no room"))), pytest.raises(RuntimeError):
                await start_run(body, "thread-1", request)
        else:
            record = await start_run(body, "thread-1", request)
            await record.task
    return {key for key, row in (await kept.rows("ana")).items() if row.used_at}


FILE = {"filename": "a.txt", "size": 1, "path": "/mnt/user-data/uploads/a.txt", "status": "uploaded"}


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("message", "used"),
    [
        ({"starter": "garden"}, {"pack:garden"}),
        ({"starter": "letter"}, {"pack:letter"}),
        ({"starter": "photo"}, set()),
        ({"starter": "nothing"}, set()),
        ({"files": [FILE]}, {"pack:photo", "pack:scan"}),
        ({"files": []}, set()),
        ({"dictated": True}, {"pack:voice"}),
        ({"dictated": "yes"}, set()),
        ({}, set()),
    ],
)
async def test_admission_marks_the_rows(kept, app_config, message, used):
    assert await send(kept, message) == used


@pytest.mark.anyio
@pytest.mark.parametrize(
    "how",
    [{"admitted": False}, {"auth_source": AUTH_SOURCE_INTERNAL}, {"assistant_id": "gardener"}, {"context": {"agent_name": "gardener"}}, {"context": {"is_bootstrap": True, "agent_name": "gardener"}}],
    ids=["refused", "schedule or chat app", "another assistant", "a custom agent", "bootstrap"],
)
async def test_nothing_else_uses_a_row(kept, app_config, how, tmp_path, monkeypatch):
    agent = tmp_path / "home" / "users" / "ana" / "agents" / "gardener"
    agent.mkdir(parents=True)
    (agent / "config.yaml").write_text("name: gardener\n", encoding="utf-8")
    monkeypatch.setenv("DEER_FLOW_HOME", str(tmp_path / "home"))
    monkeypatch.setattr("deerflow.config.paths._paths", None)
    assert await send(kept, {"starter": "garden", "files": [FILE], "dictated": True}, **how) == set()


@pytest.mark.anyio
async def test_a_conversation_with_a_synth_uses_no_row(kept, app_config, monkeypatch):
    from test_agent_execution_runtime import execution

    from app.gateway import agent_conversations
    from deerflow.agent_instances.contract import DefinitionSnapshot
    from deerflow.agent_instances.conversations import AgentConversations

    authority = Mock(spec=AgentConversations)
    authority.instances = SimpleNamespace(residents=None)
    authority.binding = AsyncMock(return_value=("fixture", "fixture"))
    authority.allowed = AsyncMock(return_value=True)
    synth = execution()
    # No captured synth can carry the main assistant's name. One is forged with it, so that
    # its being a synth is the only thing left to tell it apart.
    definition = DefinitionSnapshot("creator", json.dumps(synth.definition.config | {"name": "lead_agent"}), "", synth.definition.revision)
    bound = replace(synth, authority=authority, thread_id="thread-1", definition=definition)
    monkeypatch.setattr(agent_conversations, "execution_for_run", AsyncMock(return_value=bound))
    monkeypatch.setattr(agent_conversations, "refuse_typing", AsyncMock())
    used = AsyncMock()
    monkeypatch.setattr(first_page, "note_sent", used)

    await send(kept, {"starter": "garden", "files": [FILE], "dictated": True}, user_id=bound.requester.subject_id, thread_exists=True)

    used.assert_not_awaited()


@pytest.mark.anyio
async def test_a_failure_to_note_does_not_fail_the_message(kept, app_config, monkeypatch):
    monkeypatch.setattr(FirstPageRepository, "use", AsyncMock(side_effect=OSError("disk")))

    assert await send(kept, {"starter": "garden"}) == set()


@pytest.mark.anyio
async def test_nothing_is_noted_or_answered_while_the_gate_is_closed(api, kept, monkeypatch):
    client, _identity = api
    monkeypatch.setattr(first_page, "FIRST_PAGE_READY", False)

    assert await send(kept, {"starter": "garden", "files": [FILE]}) == set()
    assert (await client.get("/api/first-page", params={"day": TODAY.isoformat()})).status_code == 404
    assert await seen(client, ["pack:photo"]) == 404
    assert (await client.put("/api/first-page/company/away")).status_code == 404
    assert await kept.rows("ana") == {}


def test_the_gate_is_open_and_the_described_api_shows_it():
    from app.gateway.app import create_app
    from app.gateway.routers.features import FeaturesResponse

    assert first_page.FIRST_PAGE_READY is True
    assert "/api/first-page" in create_app().openapi()["paths"]
    assert "first_page" in FeaturesResponse.model_json_schema()["properties"]
