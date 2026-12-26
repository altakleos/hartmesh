"""Search and provider-key routes: an administrator's session writes, nothing ever reads a key back.

The Gateway here is built on the compose profile's own rendered config, so
``/api/models`` and every other route that returns configuration answer
from what the profile renders.
"""

from __future__ import annotations

import asyncio
import importlib.util
import os
import sys
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

os.environ.setdefault("AUTH_JWT_SECRET", "test-secret-key-provider-keys-min-32")

from _config_singleton_guard import restore_config_singletons  # noqa: F401 -- autouse fixture

from app.gateway.auth.config import AuthConfig, set_auth_config
from app.gateway.provider_keys.cipher import WRAPPING_KEY_ENV
from app.gateway.provider_keys.profile import PROFILE_DIR_ENV

_TEST_SECRET = "test-secret-key-provider-keys-min-32"
REPO_ROOT = Path(__file__).resolve().parents[2]
PROFILE = REPO_ROOT / "deploy" / "compose"
SENTINEL = "FAKE-CREDENTIAL-SENTINEL-NOT-A-KEY-PRODUCT"
SEED = "FAKE-CREDENTIAL-SENTINEL-NOT-A-KEY-SEED"
_ADMIN = {"email": "owner@example.com", "password": "Str0ng!Pass99"}
_PERSON = {"email": "person@example.com", "password": "Tr0ub4dor3a!x"}


def _catalog_variables() -> list[str]:
    return sorted({yaml.safe_load(path.read_text(encoding="utf-8"))["env"] for path in (PROFILE / "providers").rglob("*.yaml")})


@pytest.fixture
def gateway(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """A Gateway on the profile's rendered config, a fresh database, and the provider-key service a start would build."""
    from app.gateway import deps
    from app.gateway.provider_keys.service import ProviderKeyService
    from app.gateway.routers.auth import _SETUP_STATUS_CACHE, _SETUP_STATUS_INFLIGHT
    from deerflow.config.app_config import reset_app_config
    from deerflow.persistence.engine import close_engine, get_session_factory, init_engine
    from deerflow.persistence.provider_keys import ProviderKeyRepository

    for name in _catalog_variables():
        monkeypatch.delenv(name, raising=False)
    # The bundle includes provider definitions without verification dates.
    monkeypatch.setenv("HARTMESH_MODEL_VERIFY", "on")
    monkeypatch.delenv("HARTMESH_MODELS_FILE", raising=False)
    # Set by the rotation test; registered here so it never outlives one.
    monkeypatch.delenv("HARTMESH_PROVIDER_KEYS_SECRET_PREVIOUS", raising=False)
    values = {
        "DATABASE_URL": "postgresql://deerflow:x@postgres:5432/deerflow",
        "DEER_FLOW_STREAM_BRIDGE_REDIS_URL": "redis://:x@redis:6379/0",
        "HARTMESH_LOCAL_PASSWORDS": "allowed",
        # Open, so a second, ordinary account can sign itself up.
        "HARTMESH_LOCAL_REGISTRATION": "open",
        PROFILE_DIR_ENV: str(PROFILE),
        WRAPPING_KEY_ENV: "w" * 44,
        "DEER_FLOW_CONFIG_PATH": str(tmp_path / "home" / "config.yaml"),
        "DEER_FLOW_HOME": str(tmp_path / "home"),
        "OPENAI_API_KEY": SEED,
        "DEER_FLOW_AUTH_DISABLED": "",
    }
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    spec = importlib.util.spec_from_file_location("hartmesh_render_config_provider_keys_routes", PROFILE / "gateway" / "render_config.py")
    renderer = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = renderer
    spec.loader.exec_module(renderer)
    rendered, _ = renderer.render_text((PROFILE / "config.yaml").read_text(encoding="utf-8"), renderer.load_catalog(PROFILE / "providers"), os.environ)
    (tmp_path / "home").mkdir()
    (tmp_path / "home" / "config.yaml").write_text(rendered, encoding="utf-8")
    reset_app_config()

    set_auth_config(AuthConfig(jwt_secret=_TEST_SECRET))
    asyncio.run(init_engine("sqlite", url=f"sqlite+aiosqlite:///{tmp_path}/gateway.db", sqlite_dir=str(tmp_path)))
    # The rendered profile names Postgres; the test database is this SQLite file.
    # Synchronous stores (agents, IM runtime config) follow the same database.
    from deerflow.persistence.agents import sql as agents_sql

    real_sync_sessionmaker = agents_sql.get_sync_sessionmaker
    monkeypatch.setattr(agents_sql, "get_sync_sessionmaker", lambda _url: real_sync_sessionmaker(f"sqlite:///{tmp_path}/gateway.db"))
    deps._cached_local_provider = None
    deps._cached_repo = None
    _SETUP_STATUS_CACHE.clear()
    _SETUP_STATUS_INFLIGHT.clear()
    try:
        from app.gateway.app import create_app

        app = create_app()
        app.state.provider_keys = ProviderKeyService.from_environ(ProviderKeyRepository(get_session_factory()))
        yield app
    finally:
        deps._cached_local_provider = None
        deps._cached_repo = None
        _SETUP_STATUS_CACHE.clear()
        _SETUP_STATUS_INFLIGHT.clear()
        asyncio.run(close_engine())
        reset_app_config()


def _csrf(client: TestClient) -> dict[str, str]:
    from app.gateway.csrf_middleware import CSRF_COOKIE_NAME, CSRF_HEADER_NAME, generate_csrf_token

    token = generate_csrf_token()
    client.cookies.set(CSRF_COOKIE_NAME, token, domain="testserver.local")  # In place of the server's, as in a browser.
    return {CSRF_HEADER_NAME: token}


def _admin(app) -> TestClient:
    client = TestClient(app)
    created = client.post("/api/v1/auth/initialize", json=_ADMIN)
    assert created.status_code == 201, created.text
    return client


def _person(app) -> TestClient:
    client = TestClient(app)
    registered = client.post("/api/v1/auth/register", json=_PERSON)
    assert registered.status_code == 201, registered.text
    return client


def _put(client: TestClient, provider: str, body) -> object:
    return client.put(f"/api/provider-keys/{provider}", json=body, headers=_csrf(client))


def _test(client: TestClient, provider: str, body) -> object:
    return client.post(f"/api/provider-keys/{provider}/test", json=body, headers=_csrf(client))


MOVED = {"detail": {"code": "moved", "message": "Manage keys in Settings → AI models."}}


def _leftover(value=SENTINEL):
    from app.gateway.provider_keys.cipher import ProviderKeyCipher
    from deerflow.persistence.engine import get_session_factory
    from deerflow.persistence.provider_keys import ProviderKeyRepository

    store = ProviderKeyRepository(get_session_factory())
    sealed = ProviderKeyCipher.from_environ(os.environ).wrap("TAVILY_API_KEY", value)
    asyncio.run(store.put("TAVILY_API_KEY", sealed, actor_id="author", actor_email=None))
    return store


def test_older_clients_are_told_where_keys_are_managed_now(gateway):
    store = _leftover()
    before, events = asyncio.run(store.stored()), asyncio.run(store.events())
    admin = _admin(gateway)
    answers = [
        admin.get("/api/provider-keys"),
        admin.get("/api/provider-keys/events"),
        _put(admin, "tavily", {"key": SENTINEL + "-2"}),
        _test(admin, "tavily", {"key": SENTINEL + "-2"}),
        _put(admin, "acme", [SENTINEL]),
    ]
    for answer in answers:
        assert (answer.status_code, answer.json()) == (409, MOVED)
        assert answer.headers["cache-control"] == "no-store"
    assert asyncio.run(store.stored()) == before
    assert asyncio.run(store.events()) == events


def test_a_leftover_search_key_can_be_cleared_and_then_stops_hiding_the_environments(gateway, monkeypatch):
    store = _leftover()
    monkeypatch.setenv("TAVILY_API_KEY", SEED)
    _install_search(gateway, monkeypatch, retained={"TAVILY_API_KEY"})
    admin = _admin(gateway)
    assert [row["id"] for row in admin.get(WEB).json()["rows"]] == ["builtin"]
    cleared = admin.delete("/api/provider-keys/tavily", headers=_csrf(admin))
    assert (cleared.status_code, cleared.json()["action"]) == (200, "removed")
    assert cleared.headers["cache-control"] == "no-store"
    assert asyncio.run(store.stored()) == {}
    view = admin.get(WEB).json()
    assert (view["chosen"], [row["id"] for row in view["rows"]]) == ("provider:tavily", ["builtin", "provider:tavily"])
    again = admin.delete("/api/provider-keys/tavily", headers=_csrf(admin))
    assert (again.status_code, again.json()) == (409, MOVED)


WEB = "/api/ai-models/web-search"


def _install_search(app, monkeypatch, retained=()):
    from unittest.mock import AsyncMock

    from app.gateway.provider_keys import search_service
    from deerflow.community.search_runtime import SearchResult
    from deerflow.config.app_config import get_app_config
    from deerflow.config.search_catalog import load_searches
    from deerflow.persistence.engine import get_session_factory

    probe = AsyncMock(return_value=SearchResult("ok"))
    monkeypatch.setattr(search_service, "check_search", probe)

    async def install():
        service = search_service.SearchService(get_session_factory(), get_app_config(), load_searches(None, True), dict(os.environ))
        service.retained = set(retained)
        await service.refresh()
        app.state.search_service = service

    asyncio.run(install())
    return probe


def _change(admin, action, version, key=None):
    body = dict(action=action, version=version, id="tavily" if action == "add" else "company:tavily")
    if key is not None:
        body["key"] = key
    return admin.post(WEB, json=body, headers=_csrf(admin))


def test_an_administrator_sets_replaces_and_removes_a_key_and_reads_back_only_its_source(gateway, monkeypatch) -> None:
    from sqlalchemy import select

    from deerflow.persistence.company_models import SearchChange
    from deerflow.persistence.engine import get_session_factory

    probe = _install_search(gateway, monkeypatch)
    admin = _admin(gateway)
    listed = admin.get(WEB)
    assert listed.status_code == 200, listed.text
    models_before = admin.get("/api/models").json()["models"]
    assert listed.json()["chosen"] == "builtin"
    assert "tavily" in [item["id"] for item in listed.json()["offers"]]

    added = _change(admin, "add", 0, SENTINEL)
    assert added.status_code == 200, added.text
    assert added.headers["cache-control"] == "no-store"
    assert added.json()["chosen"] == "company:tavily"
    assert added.json()["rows"][-1]["source"] == "company"
    assert SENTINEL not in added.text

    replaced = _change(admin, "replace", 1, SENTINEL + "-2")
    assert replaced.json()["rows"][-1]["last_four"] == (SENTINEL + "-2")[-4:]
    assert SENTINEL not in replaced.text

    removed = _change(admin, "remove", 2)
    assert removed.status_code == 200, removed.text
    assert removed.json()["chosen"] == "builtin"
    assert [row["source"] for row in removed.json()["rows"]] == ["builtin"]
    assert probe.await_count == 2
    assert admin.get("/api/models").json()["models"] == models_before

    async def history():
        async with get_session_factory()() as db:
            return [vars(event) for event in await db.scalars(select(SearchChange).order_by(SearchChange.sequence.desc()))]

    events = asyncio.run(history())
    assert [(event["action"], event["actor"]) for event in events] == [(action, _ADMIN["email"]) for action in ("remove", "replace", "add")]
    assert len({event["key_id"] for event in events}) == 1
    assert SENTINEL not in str(events)


def test_search_check_has_no_side_effects(gateway, monkeypatch):
    from deerflow.community.search_runtime import SearchResult

    probe = _install_search(gateway, monkeypatch)
    probe.return_value = SearchResult("refused", 401, "key_refused")
    admin = _admin(gateway)
    before = admin.get(WEB).json()
    models = admin.get("/api/models").json()["models"]
    tested = _change(admin, "add", 0, SENTINEL)
    assert tested.status_code == 422
    assert tested.headers["cache-control"] == "no-store"
    assert SENTINEL not in tested.text
    assert admin.get(WEB).json() == before
    assert admin.get("/api/models").json()["models"] == models
    assert tested.json() == {"detail": {"code": "key_refused"}}
    assert asyncio.run(gateway.state.provider_keys.events()) == []


def test_a_test_refuses_what_a_write_refuses(gateway, monkeypatch) -> None:
    probe = _install_search(gateway, monkeypatch)
    admin = _admin(gateway)
    unknown = admin.post(WEB, json=dict(action="add", id="acme", key=SENTINEL, version=0), headers=_csrf(admin))
    assert (unknown.status_code, unknown.json()["detail"]["code"]) == (409, "stale")
    unreadable = admin.post(WEB, json=dict(action="add", id="tavily", api_key=SENTINEL, version=0), headers=_csrf(admin))
    assert unreadable.status_code == 422
    assert SENTINEL not in unreadable.text
    gateway.state.search_service = None
    absent = _change(admin, "add", 0, SENTINEL)
    assert (absent.status_code, absent.json()["detail"]["code"]) == (503, "unavailable")
    probe.assert_not_called()


def test_no_route_that_returns_configuration_returns_the_key(gateway, monkeypatch, caplog: pytest.LogCaptureFixture) -> None:
    """Every GET the Gateway mounts without a path parameter, and every model by name, after a key is set."""
    _install_search(gateway, monkeypatch)
    admin = _admin(gateway)
    with caplog.at_level("DEBUG"):
        assert _change(admin, "add", 0, SENTINEL).status_code == 200
    assert SENTINEL not in caplog.text

    paths = sorted({route.path for route in gateway.routes if "GET" in getattr(route, "methods", set()) and "{" not in route.path and not route.path.startswith(("/docs", "/redoc", "/openapi"))})
    assert "/api/models" in paths and WEB in paths
    names = [model["name"] for model in admin.get("/api/models").json()["models"]]
    assert "gpt-6.1-terra" in names
    paths += [f"/api/models/{name}" for name in names]
    answered = {}
    for path in paths:
        response = admin.get(path)
        answered[path] = response.status_code
        assert SENTINEL not in response.text, path
        assert SEED not in response.text, path
    # The sweep read real answers, not a wall of refusals.
    assert all(answered[path] == 200 for path in ("/api/models", "/api/models/gpt-6.1-terra", WEB, "/api/features", "/health")), answered


def test_a_person_who_is_not_an_administrator_is_refused_every_route(gateway) -> None:
    _admin(gateway)
    person = _person(gateway)
    assert person.get("/api/provider-keys").status_code == 403
    assert person.get("/api/provider-keys/events").status_code == 403
    assert _put(person, "openai", {"key": SENTINEL}).status_code == 403
    assert person.request("DELETE", "/api/provider-keys/openai", headers=_csrf(person)).status_code == 403
    assert _test(person, "openai", {"key": SENTINEL}).status_code == 403
    assert person.get(WEB).status_code == 403
    assert person.get(WEB + "/pictures/tavily").status_code == 403
    for action, key in (("add", SENTINEL), ("replace", SENTINEL), ("check", None), ("choose", None), ("remove", None)):
        assert _change(person, action, 0, key).status_code == 403


def test_an_administrators_personal_access_token_is_refused_every_route(gateway, monkeypatch) -> None:
    from deerflow.persistence.engine import get_session_factory
    from deerflow.persistence.personal_access_tokens import PersonalAccessTokenRepository

    _install_search(gateway, monkeypatch)
    gateway.state.pat_repo = PersonalAccessTokenRepository(get_session_factory())
    admin = _admin(gateway)
    minted = admin.post("/api/v1/auth/pats", json={"name": "automation", "scopes": ["threads:read", "threads:write"]}, headers=_csrf(admin))
    assert minted.status_code == 201, minted.text
    bearer = TestClient(gateway, headers={"Authorization": f"Bearer {minted.json()['token']}"})
    assert bearer.get("/api/provider-keys").status_code in {401, 403}
    assert bearer.put("/api/provider-keys/openai", json={"key": SENTINEL}).status_code in {401, 403}
    assert bearer.delete("/api/provider-keys/openai").status_code in {401, 403}
    assert bearer.post("/api/provider-keys/openai/test", json={"key": SENTINEL}).status_code in {401, 403}
    assert bearer.get("/api/provider-keys/events").status_code in {401, 403}
    assert bearer.get(WEB).status_code in {401, 403}
    assert _change(bearer, "add", 0, SENTINEL).status_code in {401, 403}
    assert _change(bearer, "check", 0).status_code in {401, 403}
    assert _change(admin, "add", 0, SENTINEL).status_code == 200


def test_every_route_itself_requires_an_interactive_session() -> None:
    """Not only the middleware's default for routes it does not list: the router refuses a token too."""
    from app.gateway.routers import provider_keys
    from app.gateway.routers.auth import require_session_source

    for route in provider_keys.router.routes:
        assert any(dependency.call is require_session_source for dependency in route.dependant.dependencies), route.path


@pytest.mark.parametrize(
    "body",
    [{"api_key": SENTINEL}, {"key": SENTINEL, "base_url": "https://api.acme.invalid"}, [SENTINEL], {"key": [SENTINEL]}, SENTINEL],
    ids=["wrong-name", "extra-field", "list", "not-a-string", "bare-string"],
)
def test_a_body_it_cannot_read_is_refused_without_quoting_it(gateway, body) -> None:
    admin = _admin(gateway)
    refused = admin.post(WEB, json=body, headers=_csrf(admin))
    assert refused.status_code == 422
    assert refused.json()["detail"]["code"] == "invalid"
    assert SENTINEL not in refused.text


@pytest.mark.parametrize(
    "content",
    [b"[" * 100_000, b'{"key": "' + b"k" * 70_000 + b'"}'],
    ids=["nested-past-the-parser", "past-the-size-limit"],
)
def test_a_body_too_deep_or_too_large_to_be_a_key_gets_the_same_fixed_refusal(gateway, content) -> None:
    admin = _admin(gateway)
    refused = admin.post(WEB, content=content, headers={**_csrf(admin), "Content-Type": "application/json"})
    assert (refused.status_code, refused.json()["detail"]["code"]) == (422, "invalid")


def test_a_provider_outside_the_catalog_is_refused(gateway) -> None:
    admin = _admin(gateway)
    refused = admin.delete("/api/provider-keys/acme", headers=_csrf(admin))
    assert refused.status_code == 404
    assert refused.json()["detail"]["code"] == "unknown_provider"


def test_clearing_a_leftover_key_needs_the_original_store(gateway) -> None:
    gateway.state.provider_keys = None
    admin = _admin(gateway)
    removed = admin.request("DELETE", "/api/provider-keys/openai", headers=_csrf(admin))
    assert (removed.status_code, removed.json()["detail"]["code"]) == (409, "not_available")


def test_provider_catalog_and_pictures_require_admin_session(gateway, monkeypatch):
    from types import SimpleNamespace

    from deerflow.config.model_provider_catalog import load_providers
    from deerflow.persistence.engine import get_session_factory
    from deerflow.persistence.personal_access_tokens import PersonalAccessTokenRepository

    providers = load_providers(PROFILE / "examples/product")
    gateway.state.connection_service = SimpleNamespace(model_providers=providers)
    gateway.state.pat_repo = PersonalAccessTokenRepository(get_session_factory())
    admin = _admin(gateway)
    member = _person(gateway)
    minted = admin.post("/api/v1/auth/pats", json={"name": "automation", "scopes": ["threads:read"]}, headers=_csrf(admin))
    bearer = TestClient(gateway, headers={"Authorization": f"Bearer {minted.json()['token']}"})
    url = "/api/provider-keys/catalog"
    assert "orchard" not in [p["id"] for p in admin.get(url).json()["providers"]]
    providers.verification = True
    listing = admin.get(url)
    assert listing.status_code == 200 and "no-store" in listing.headers["cache-control"]
    rows = {p["id"]: p for p in listing.json()["providers"]}
    sample = rows["harbor"]
    assert set(sample) == {"id", "name", "picture", "verified", "passes_on", "key", "untested", "letter"}
    assert not sample["untested"] and rows["orchard"]["untested"] and sample["letter"] == "H"
    assert set(sample["key"]) == {"starts_with", "found", "page"}
    assert sample["verified"] == "2025-05-10" and rows["orchard"]["verified"] is None
    pic = admin.get(sample["picture"])
    assert pic.content == (PROFILE / "examples/product/models/providers/harbor.png").read_bytes()
    (path,) = (PROFILE / "examples/product/models/makers").glob("*.png")
    maker_url = f"{url}/makers/{path.stem}/picture"
    reply = admin.get(maker_url)
    assert reply.status_code == 200 and reply.content == path.read_bytes()
    assert reply.headers["content-type"] == "image/png"
    assert reply.headers["cache-control"] == "private, no-store"
    assert reply.headers["x-content-type-options"] == "nosniff"
    assert path.stem not in rows
    from deerflow.mcp import service_pack

    monkeypatch.setattr(service_pack, "read_pack_picture", lambda *_: pytest.fail("unexpected picture read"))
    for identifier in ("unlisted", "%2E%2E", "%2E%2E%2Fharbor", "harbor"):
        assert admin.get(f"{url}/makers/{identifier}/picture").status_code == 404
    for caller in (member, bearer, TestClient(gateway)):
        for path in (url, sample["picture"], maker_url):
            assert caller.get(path).status_code in {401, 403}
