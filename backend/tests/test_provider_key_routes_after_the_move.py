"""Search and model administration after a Gateway upgrade."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest
import yaml
from _config_singleton_guard import restore_config_singletons  # noqa: F401 -- autouse fixture
from test_move_saved_keys import provider as provider
from test_provider_keys_routes import MOVED, PROFILE, WEB, _admin, _change, _csrf, _install_search, _put, _test, gateway  # noqa: F401 - fixture

from app.gateway.provider_keys import company, search_keys
from app.gateway.provider_keys.move import start_key_stores
from app.gateway.provider_keys.profile import ProfileRenderer
from deerflow.config.app_config import get_app_config, reset_app_config
from deerflow.config.managed_models import ManagedModelStore
from deerflow.persistence.engine import get_session_factory
from deerflow.persistence.provider_keys import ProviderKeyRepository

COMPANY = "/api/company-model-keys"
SAVED = "saved-stand-in-key-through-the-route-0001"
OTHER = "saved-stand-in-key-through-the-route-0002"
SEARCH = "saved-stand-in-key-for-a-search-0003"
SEED = "seed-stand-in-key-environment-0004"


@pytest.fixture(autouse=True)
def leaves_no_held_key():
    """A start fills the key holder: what it holds does not outlive a test."""
    from deerflow.config import company_keys

    yield
    company_keys.forget()


def started(app, monkeypatch, **environment: str):
    """The deployment's environment, rendered as ``gateway/run.sh`` renders it, and a Gateway start on it."""
    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    base = Path(os.environ["DEER_FLOW_CONFIG_PATH"]).with_name("config.yaml")
    monkeypatch.setenv("DEER_FLOW_CONFIG_PATH", str(base))
    base.with_name("config.effective.yaml").unlink(missing_ok=True)
    base.write_text(ProfileRenderer(PROFILE).render(os.environ), encoding="utf-8")
    reset_app_config()
    app.state.provider_keys, _ = asyncio.run(start_key_stores(get_session_factory(), get_app_config()))
    return app


def keys():
    return asyncio.run(company.keys(get_session_factory()))


def earlier_rows() -> set[str]:
    return set(asyncio.run(ProviderKeyRepository(get_session_factory()).stored()))


def _history(limit=50):
    return asyncio.run(ProviderKeyRepository(get_session_factory()).events(limit=limit))


def _legacy(value=SAVED):
    from app.gateway.provider_keys.cipher import ProviderKeyCipher

    sealed = ProviderKeyCipher.from_environ(os.environ).wrap("DEEPSEEK_API_KEY", value)
    asyncio.run(ProviderKeyRepository(get_session_factory()).put("DEEPSEEK_API_KEY", sealed, actor_id="admin-0", actor_email="earlier@example.com"))


def _moved(response):
    assert response.status_code == 409
    assert response.json() == MOVED


@pytest.mark.parametrize("request_key", [_put, _test])
def test_model_key_requests_redirect_administrators(gateway, monkeypatch, request_key, provider):  # noqa: F811
    admin = _admin(started(gateway, monkeypatch))

    _moved(request_key(admin, "deepseek", {"key": SAVED}))
    assert not provider.seen
    assert not keys() and not earlier_rows()
    assert _history() == []


def test_delete_clears_only_the_legacy_copy(gateway, monkeypatch):  # noqa: F811
    _legacy()
    admin = _admin(started(gateway, monkeypatch))
    _legacy(OTHER)
    (before,) = keys()
    result = admin.request("DELETE", "/api/provider-keys/deepseek", headers=_csrf(admin))
    assert result.json()["action"] == "removed"
    assert result.json()["provider"]["product_key"] == "absent"
    assert not earlier_rows()
    (after,) = keys()
    assert (before.id, before.version) == (after.id, after.version)
    assert company.read_key(after, company.cipher()).key == SAVED
    events = _history()
    assert [(event["variable"], event["action"]) for event in events] == [("DEEPSEEK_API_KEY", action) for action in ("removed", "added", "added")]
    assert _history(1) == events[:1]
    for limit in (0, 201):
        with pytest.raises(ValueError):
            _history(limit)


def test_delete_cannot_remove_a_migrated_key(gateway, monkeypatch):  # noqa: F811
    _legacy()
    admin = _admin(started(gateway, monkeypatch))
    assert not earlier_rows()
    _moved(admin.request("DELETE", "/api/provider-keys/deepseek", headers=_csrf(admin)))
    (stored,) = keys()
    listing = admin.get(COMPANY)
    assert listing.is_success
    assert [item["id"] for item in listing.json()["keys"]] == [stored.id]
    assert SAVED not in listing.text


def test_status_includes_only_search_settings(gateway, monkeypatch):  # noqa: F811
    _legacy()
    admin = _admin(started(gateway, monkeypatch))
    _legacy(OTHER)
    _install_search(gateway, monkeypatch)
    view = admin.get(WEB).json()
    assert [row["source"] for row in view["rows"]] == ["builtin"]
    assert [row["id"] for row in view["offers"]] == [item.id for item in ProfileRenderer(PROFILE).providers if item.kind == "tools"]


def test_history_excludes_company_updates(gateway, monkeypatch):  # noqa: F811
    _legacy()
    _admin(started(gateway, monkeypatch))
    (row,) = keys()
    asyncio.run(company.change(get_session_factory(), row, company.Actor("admin", "Admin"), "replaced", key=OTHER))
    assert asyncio.run(company.events(get_session_factory()))[0]["action"] == "replaced"
    events = _history(1)
    assert [event["action"] for event in events] == ["added"]
    assert _history() == events


def _operator_file(tmp_path: Path, **fields) -> str:
    house = {"name": "house", "display_name": "House", "model_provider": "deepseek", "use": "deerflow.models.patched_deepseek:PatchedChatDeepSeek", "model": "deepseek-v4-pro", "api_key": "$DEEPSEEK_API_KEY"}
    path = tmp_path / "operator-models.yaml"
    path.write_text(yaml.safe_dump({"format": 2, "models": [house], **fields}), encoding="utf-8")
    return str(path)


def test_no_search_key_is_added_or_replaced_where_the_provider_keeps_the_keys(gateway, monkeypatch, tmp_path):  # noqa: F811
    app = started(gateway, monkeypatch)
    admin = _admin(app)
    _legacy()
    app = started(gateway, monkeypatch, DEEPSEEK_API_KEY=SEED)
    _install_search(app, monkeypatch)
    assert _change(admin, "add", 0, SEARCH).is_success

    app = started(gateway, monkeypatch, DEEPSEEK_API_KEY=SEED, HARTMESH_MODELS_FILE=_operator_file(tmp_path, company_keys={"allowed": False}))
    probe = _install_search(app, monkeypatch)
    view = admin.get(WEB).json()
    assert view["provider_keeps_keys"] and view["offers"] == []
    _moved(_put(admin, "deepseek", {"key": OTHER}))
    _moved(admin.request("DELETE", "/api/provider-keys/deepseek", headers=_csrf(admin)))
    assert _change(admin, "replace", 1, OTHER).status_code == 422
    assert _change(admin, "remove", 1).is_success
    assert _change(admin, "add", 2, SEARCH).status_code == 422
    probe.assert_not_called()
    app = started(gateway, monkeypatch, HARTMESH_MODELS_FILE=_operator_file(tmp_path))
    _install_search(app, monkeypatch)
    assert not admin.get(WEB).json()["provider_keeps_keys"]
    assert _change(admin, "add", 2, SEARCH).is_success


def test_the_providers_policy_still_protects_an_unmigrated_model_key(gateway, monkeypatch, tmp_path):  # noqa: F811
    app = started(gateway, monkeypatch, DEEPSEEK_API_KEY=SEED, HARTMESH_MODELS_FILE=_operator_file(tmp_path, company_keys={"allowed": False}))
    admin = _admin(app)
    _legacy()
    before = _history()
    blocked = admin.delete("/api/provider-keys/deepseek", headers=_csrf(admin))
    assert (blocked.status_code, blocked.json()["detail"]["code"]) == (409, "operator_model_file")
    assert earlier_rows() == {"DEEPSEEK_API_KEY"}
    assert _history() == before


def test_search_changes_only_write_the_company_search_store(gateway, monkeypatch):  # noqa: F811
    app = started(gateway, monkeypatch)
    admin = _admin(app)
    _install_search(app, monkeypatch)
    original = get_app_config().get_tool_config("web_search").model_dump()
    assert not earlier_rows()
    for version, action, value in ((0, "add", SEARCH), (1, "replace", OTHER)):
        result = _change(admin, action, version, value)
        assert (result.status_code, result.json()["chosen"]) == (200, "company:tavily")
        assert not earlier_rows()
        assert keys() == []
        (saved,) = asyncio.run(search_keys.read(get_session_factory())).keys
        assert company.read_key(saved, company.cipher()).key == value
        assert get_app_config().get_tool_config("web_search").model_dump() == original
    assert _change(admin, "remove", 2).json()["chosen"] == "builtin"
    assert not asyncio.run(search_keys.read(get_session_factory())).keys
    assert not earlier_rows()
    assert _history() == []


@pytest.mark.parametrize(
    "method,path,body",
    [
        ("PUT", "/api/managed-models", {"config": {"name": "mine", "provider": "openai-compatible", "model": "example-chat", "base_url": "https://llm.example.test/v1", "api_key": SAVED}}),
        ("POST", "/api/managed-models/import", {"connection": {"provider": "openai-compatible", "base_url": "https://llm.example.test/v1", "api_key": SAVED}, "model": "example-chat"}),
    ],
)
def test_managed_model_writes_answer_409(gateway, monkeypatch, method, path, body):  # noqa: F811
    app = started(gateway, monkeypatch)
    admin = _admin(app)

    refused = admin.request(method, path, json=body, headers=_csrf(admin))
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == {"code": "saved_models_moved", "message": "Models are no longer saved here; they are added to the company's model keys."}
    assert SAVED not in refused.text
    assert not ManagedModelStore().path.exists()
    assert keys() == [] and earlier_rows() == set()


def test_events_include_provider_key_events_from_before_the_move(gateway, monkeypatch):  # noqa: F811
    _legacy()
    app = started(gateway, monkeypatch)
    _admin(app)
    assert earlier_rows() == set() and len(keys()) == 1

    events = _history()
    assert [(event["variable"], event["action"], event["actor_email"]) for event in events] == [("DEEPSEEK_API_KEY", "added", "earlier@example.com")]
