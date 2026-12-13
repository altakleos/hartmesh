"""Owner isolation and disjoint concurrent preference updates."""

import asyncio
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from deerflow.persistence.base import Base
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.user.model import UserPreferenceRow, UserRow
from deerflow.persistence.user.preferences import UserPreferencesRepository


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def preference_repo(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/preferences.db")
    async with engine.begin() as connection:
        await connection.run_sync(
            Base.metadata.create_all,
            tables=[UserRow.__table__, UserPreferenceRow.__table__, RunRow.__table__],
        )
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with sessions() as session:
        session.add_all([UserRow(id="alice", email="alice@example.com"), UserRow(id="bob", email="bob@example.com")])
        await session.commit()
    yield UserPreferencesRepository(sessions)
    await engine.dispose()


@pytest.mark.anyio
async def test_preferences_survive_repository_recreation_and_remain_owner_scoped(preference_repo):
    repo = preference_repo
    assert await repo.get("alice") == {}
    await repo.patch("alice", {"model_name": "model-a", "notification_enabled": False})
    assert await UserPreferencesRepository(repo.sessions).get("alice") == {"model_name": "model-a", "notification_enabled": False}
    assert await repo.get("bob") == {}
    await repo.patch("alice", {"model_name": None})
    assert await repo.get("alice") == {"model_name": None, "notification_enabled": False}


@pytest.mark.anyio
async def test_first_synth_offer_survives_a_reopened_store_and_cascades_with_the_account(preference_repo):
    await preference_repo.patch("alice", {"first_synth_offer_answered": True})
    reopened_engine = create_async_engine(str(preference_repo.sessions.kw["bind"].url))
    try:
        reopened = UserPreferencesRepository(async_sessionmaker(reopened_engine))
        assert await reopened.get("alice") == {"first_synth_offer_answered": True}
        assert await reopened.get("bob") == {}
    finally:
        await reopened_engine.dispose()
    async with preference_repo.sessions() as session:
        await session.execute(text("PRAGMA foreign_keys = ON"))
        await session.delete(await session.get(UserRow, "alice"))
        await session.commit()
    assert await preference_repo.get("alice") == {}


@pytest.mark.anyio
async def test_disjoint_updates_do_not_erase_each_other(preference_repo):
    await asyncio.gather(
        preference_repo.patch("alice", {"model_name": "new-model"}),
        preference_repo.patch("alice", {"notification_enabled": False}),
    )
    assert await preference_repo.get("alice") == {"model_name": "new-model", "notification_enabled": False}


@pytest.fixture
async def api(preference_repo, monkeypatch):
    from app.gateway.routers import user_preferences

    app = FastAPI()
    app.include_router(user_preferences.router)
    identity = SimpleNamespace(id="alice", source="session")

    @app.middleware("http")
    async def authenticated_session(request, call_next):
        if identity.id:
            request.state.user = SimpleNamespace(id=identity.id)
            request.state.auth_source = identity.source
        return await call_next(request)

    monkeypatch.setattr(user_preferences, "_repository", lambda: preference_repo)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        client.headers["X-Expected-User-Id"] = "alice"
        yield client, identity


@pytest.mark.anyio
async def test_preferences_api_partial_patch_reset_and_owner_isolation(api):
    client, identity = api
    path = "/api/v1/auth/preferences"
    assert (await client.patch(path, json={"notification_enabled": False, "mode": "pro"})).status_code == 204
    assert (await client.patch(path, json={"model_name": "model-a"})).status_code == 204
    assert (await client.get(path)).json() == {
        "notification_enabled": False,
        "model_name": "model-a",
        "mode": "pro",
        "reasoning_effort": None,
        "locale": None,
        "first_reply_completed": None,
        "theme_id": None,
        "first_synth_offer_answered": None,
    }
    assert (await client.patch(path, json={"mode": None})).status_code == 204
    identity.id = "bob"
    # A stale tab with Alice's expected identity must not write using Bob's cookie.
    assert (await client.patch(path, json={"mode": "ultra"})).status_code == 409
    assert (await client.get(path)).status_code == 409
    client.headers["X-Expected-User-Id"] = "bob"
    assert (await client.get(path)).json() == {"notification_enabled": None, "model_name": None, "mode": None, "reasoning_effort": None, "locale": None, "first_reply_completed": None, "theme_id": None, "first_synth_offer_answered": None}
    identity.id = "alice"
    client.headers["X-Expected-User-Id"] = "alice"
    assert (await client.get(path)).json()["notification_enabled"] is False
    assert (await client.get(path)).json()["mode"] is None


@pytest.mark.anyio
@pytest.mark.parametrize(
    "body",
    [
        {"notification_enabled": "false"},
        {"mode": "invalid"},
        {"locale": "fr-FR"},
        {"locale": "zh"},
        {"locale": 1},
        {"reasoning_effort": "Not Valid!"},
        {"model_name": "a" * 201},
        {"theme_id": "x" * 65},
        {"theme_id": "with spaces"},
        {"theme_id": ""},
        {"theme_id": 123},
        {"context": {"github_token": "not-a-real-token"}},
        {"user_id": "bob"},
    ],
)
async def test_preferences_api_rejects_invalid_and_unrelated_fields(api, body):
    client, _ = api
    assert (await client.patch("/api/v1/auth/preferences", json=body)).status_code == 422


@pytest.mark.anyio
@pytest.mark.parametrize("source", ["pat", "internal", "auth_disabled"])
async def test_preferences_requires_browser_session(api, source):
    client, identity = api
    identity.source = source
    assert (await client.get("/api/v1/auth/preferences")).status_code == 403
    assert (await client.patch("/api/v1/auth/preferences", json={})).status_code == 403


@pytest.mark.anyio
async def test_preferences_requires_authentication_and_expected_identity(api):
    client, identity = api
    del client.headers["X-Expected-User-Id"]
    assert (await client.get("/api/v1/auth/preferences")).status_code == 422
    client.headers["X-Expected-User-Id"] = "alice"
    identity.id = None
    assert (await client.get("/api/v1/auth/preferences")).status_code == 401


@pytest.mark.anyio
@pytest.mark.parametrize("locale", ["en-US", "zh-CN"])
async def test_preferences_api_stores_the_ui_locale(api, preference_repo, locale):
    # The web app syncs its UI language here; scheduled-task IM notices use it.
    client, _ = api
    path = "/api/v1/auth/preferences"
    assert (await client.patch(path, json={"locale": locale})).status_code == 204
    assert (await client.get(path)).json()["locale"] == locale
    assert (await preference_repo.get("alice"))["locale"] == locale
    assert (await client.patch(path, json={"locale": None, "first_reply_completed": None})).status_code == 204
    assert (await client.get(path)).json()["locale"] is None


@pytest.mark.anyio
async def test_preferences_read_discards_only_malformed_fields(api, preference_repo):
    client, _ = api
    await preference_repo.patch("alice", {"notification_enabled": False, "mode": "invalid", "locale": "fr-FR", "unknown": "ignored"})
    assert (await client.get("/api/v1/auth/preferences")).json() == {
        "notification_enabled": False,
        "model_name": None,
        "mode": None,
        "reasoning_effort": None,
        "locale": None,
        "first_reply_completed": None,
        "theme_id": None,
        "first_synth_offer_answered": None,
    }


def test_preferences_migration_preserves_existing_users_and_downgrades(tmp_path):
    import importlib

    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import create_engine, inspect, text

    revision = importlib.import_module("deerflow.persistence.migrations.versions.0023_user_preferences")
    engine = create_engine(f"sqlite:///{tmp_path}/migration.db")
    with engine.begin() as connection:
        UserRow.__table__.create(connection)
        connection.execute(UserRow.__table__.insert().values(id="alice", email="alice@example.com"))
        with Operations.context(MigrationContext.configure(connection)):
            revision.upgrade()
            assert "user_preferences" in inspect(connection).get_table_names()
            connection.execute(text("INSERT INTO user_preferences (user_id, key, value) VALUES ('alice', 'mode', '\"pro\"')"))
            revision.upgrade()
            assert connection.execute(text("SELECT value FROM user_preferences WHERE user_id = 'alice'")).scalar() == '"pro"'
            revision.downgrade()
            revision.downgrade()
        assert "user_preferences" not in inspect(connection).get_table_names()
        assert connection.execute(text("SELECT email FROM users WHERE id = 'alice'")).scalar() == "alice@example.com"
    engine.dispose()


@pytest.mark.anyio
async def test_first_reply_preference_is_saved_for_only_the_current_account(api):
    client, identity = api
    path = "/api/v1/auth/preferences"
    assert (await client.patch(path, json={"first_reply_completed": "true"})).status_code == 422
    assert (await client.patch(path, json={"first_reply_completed": True})).status_code == 204
    assert (await client.get(path)).json()["first_reply_completed"] is True

    identity.id = "bob"
    client.headers["X-Expected-User-Id"] = "bob"
    assert (await client.get(path)).json()["first_reply_completed"] is None


@pytest.mark.anyio
async def test_first_reply_preference_recognizes_existing_completed_replies(api, preference_repo):
    client, _ = api
    path = "/api/v1/auth/preferences"
    async with preference_repo.sessions() as session:
        session.add_all(
            [
                RunRow(run_id="other-account", thread_id="other-thread", user_id="bob", status="success", first_human_message="Hello", last_ai_message="Finished"),
                RunRow(run_id="partial", thread_id="this-thread", user_id="alice", status="interrupted", first_human_message="Hello", last_ai_message="Partial"),
                RunRow(run_id="no-reply", thread_id="this-thread", user_id="alice", status="success", first_human_message="Hello", last_ai_message=None),
            ]
        )
        await session.commit()
    assert (await client.get(path)).json()["first_reply_completed"] is None
    async with preference_repo.sessions() as session:
        session.add(RunRow(run_id="completed", thread_id="this-thread", user_id="alice", status="success", first_human_message="Hello", last_ai_message="Finished"))
        await session.commit()
    assert (await client.get(path)).json()["first_reply_completed"] is True
    assert (await preference_repo.get("alice"))["first_reply_completed"] is True


@pytest.mark.anyio
async def test_theme_preference_survives_reload_and_can_be_cleared(api):
    client, _ = api
    path = "/api/v1/auth/preferences"
    assert (await client.get(path)).json()["theme_id"] is None
    assert (await client.patch(path, json={"theme_id": "one-of.Many_2"})).status_code == 204
    assert (await client.get(path)).json()["theme_id"] == "one-of.Many_2"
    assert (await client.patch(path, json={"theme_id": None})).status_code == 204
    assert (await client.get(path)).json()["theme_id"] is None


@pytest.mark.anyio
async def test_first_synth_offer_is_a_separate_browser_session_preference(api):
    client, identity = api
    path = "/api/v1/auth/preferences"
    assert (await client.get(path)).json()["first_synth_offer_answered"] is None
    assert (await client.patch(path, json={"first_reply_completed": True})).status_code == 204
    assert (await client.get(path)).json()["first_synth_offer_answered"] is None
    for invalid in (None, "true", 1):
        assert (await client.patch(path, json={"first_synth_offer_answered": invalid})).status_code == 422
    assert (await client.patch(path, json={"first_synth_offer_answered": False})).status_code == 204
    assert (await client.get(path)).json()["first_synth_offer_answered"] is False
    assert (await client.patch(path, json={"first_synth_offer_answered": True})).status_code == 204
    stored = (await client.get(path)).json()
    assert stored["first_synth_offer_answered"] is True
    assert stored["first_reply_completed"] is True

    identity.id = "bob"
    assert (await client.patch(path, json={"first_synth_offer_answered": True})).status_code == 409
    client.headers["X-Expected-User-Id"] = "bob"
    assert (await client.get(path)).json()["first_synth_offer_answered"] is None
    identity.source = "pat"
    assert (await client.patch(path, json={"first_synth_offer_answered": True})).status_code == 403
