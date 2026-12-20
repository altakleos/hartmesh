"""``/api/provider-keys`` and ``/api/managed-models`` once ``company_model_keys`` holds the model keys.

The Gateway is the one ``test_provider_keys_routes`` builds on the compose
profile's rendered config, with its key stores started as a Gateway start
starts them (``start_key_stores``). A PUT for a model provider's setting writes
a ``company_model_keys`` row at each provider the setting's rows name, with
``first`` set and those rows on it; with ``company_keys.allowed: false`` in the
models file it answers 409. A PUT for a search setting writes the
``provider_keys`` table. The saved-model routes answer 409 to PUT and import,
and neither the ``provider_keys`` table nor the saved-models file gets a model key.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest
import yaml
from _config_singleton_guard import restore_config_singletons  # noqa: F401 -- autouse fixture
from test_company_keys import ANSWER, agent, ask
from test_move_saved_keys import provider  # noqa: F401 - fixture
from test_provider_keys_routes import _ADMIN, PROFILE, _admin, _csrf, _put, gateway  # noqa: F401 - fixture

from app.gateway.provider_keys import company
from app.gateway.provider_keys.move import start_key_stores
from app.gateway.provider_keys.profile import ProfileRenderer
from deerflow.config.app_config import get_app_config, reset_app_config
from deerflow.config.managed_models import ManagedModelStore
from deerflow.persistence.engine import get_session_factory
from deerflow.persistence.provider_keys import ProviderKeyRepository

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


def listed(client) -> list[str]:
    return [model["name"] for model in client.get("/api/models").json()["models"]]


def test_put_writes_a_first_company_row_with_the_setting_rows(gateway, monkeypatch, provider):  # noqa: F811
    app = started(gateway, monkeypatch, DEEPSEEK_API_KEY=SEED)
    admin = _admin(app)

    added = _put(admin, "deepseek", {"key": SAVED})
    assert added.status_code == 200, added.text
    assert (added.json()["action"], added.json()["provider"]["source"], added.json()["provider"]["product_key"]) == ("added", "product", "set")
    assert SAVED not in added.text

    (key,) = keys()
    assert (key.provider, key.setting, key.first, [model["name"] for model in key.models]) == ("deepseek", "DEEPSEEK_API_KEY", True, ["deepseek-v4"])
    assert company.read_key(key, company.cipher()).key == SAVED
    # Nothing in the old table or file.
    assert earlier_rows() == set() and not ManagedModelStore().path.exists()

    assert "deepseek-v4" in listed(admin)
    config = get_app_config()
    assert ask(agent("deepseek-v4", config)) == ANSWER
    assert [request.key for request in provider.seen] == [SAVED]
    provider.seen.clear()
    provider.refused = {SAVED}
    assert ask(agent("deepseek-v4", config)) == ANSWER
    # The profile's own retries may ask the refused key again before the provider's answers.
    assert list(dict.fromkeys(request.key for request in provider.seen)) == [SAVED, SEED]
    assert provider.seen[-1].key == SEED


def test_put_and_delete_change_the_company_row(gateway, monkeypatch):  # noqa: F811
    app = started(gateway, monkeypatch)
    admin = _admin(app)

    assert _put(admin, "deepseek", {"key": SAVED}).status_code == 200
    replaced = _put(admin, "deepseek", {"key": OTHER})
    assert replaced.status_code == 200, replaced.text
    assert replaced.json()["action"] == "replaced"
    (key,) = keys()
    assert company.read_key(key, company.cipher()).key == OTHER
    assert "deepseek-v4" in listed(admin)

    status = {entry["provider"]: entry for entry in admin.get("/api/provider-keys").json()["providers"]}
    assert (status["deepseek"]["source"], status["deepseek"]["product_key"], status["deepseek"]["changed_by"]) == ("product", "set", _ADMIN["email"])

    removed = admin.request("DELETE", "/api/provider-keys/deepseek", headers=_csrf(admin))
    assert removed.status_code == 200, removed.text
    assert (removed.json()["action"], removed.json()["provider"]["source"]) == ("removed", "none")
    assert keys() == []
    assert "deepseek-v4" not in listed(admin)

    events = admin.get("/api/provider-keys/events").json()["events"]
    assert [(event["variable"], event["action"], event["actor_email"]) for event in events] == [
        ("DEEPSEEK_API_KEY", "removed", _ADMIN["email"]),
        ("DEEPSEEK_API_KEY", "replaced", _ADMIN["email"]),
        ("DEEPSEEK_API_KEY", "added", _ADMIN["email"]),
    ]
    assert earlier_rows() == set()


def _operator_file(tmp_path: Path, **fields) -> str:
    house = {"name": "house", "display_name": "House", "model_provider": "deepseek", "use": "deerflow.models.patched_deepseek:PatchedChatDeepSeek", "model": "deepseek-v4-pro", "api_key": "$DEEPSEEK_API_KEY"}
    path = tmp_path / "operator-models.yaml"
    path.write_text(yaml.safe_dump({"format": 2, "models": [house], **fields}), encoding="utf-8")
    return str(path)


def test_provider_keys_put_is_409_when_company_keys_are_disallowed(gateway, monkeypatch, tmp_path):  # noqa: F811
    app = started(gateway, monkeypatch)
    admin = _admin(app)
    assert _put(admin, "deepseek", {"key": SAVED}).status_code == 200
    before = [(key.id, key.version) for key in keys()]

    app = started(gateway, monkeypatch, DEEPSEEK_API_KEY=SEED, HARTMESH_MODELS_FILE=_operator_file(tmp_path, company_keys={"allowed": False}))
    assert admin.get("/api/provider-keys").json()["refusal"]["code"] == "operator_model_file"
    for provider_id, key in (("deepseek", OTHER), ("anthropic", OTHER)):
        refused = _put(admin, provider_id, {"key": key})
        assert (refused.status_code, refused.json()["detail"]["code"]) == (409, "operator_model_file"), refused.text
    assert [(key.id, key.version) for key in keys()] == before
    assert earlier_rows() == set()

    # Where the operator's file lets the company keep its own keys, they are saved as anywhere else.
    app = started(gateway, monkeypatch, HARTMESH_MODELS_FILE=_operator_file(tmp_path))
    assert admin.get("/api/provider-keys").json()["refusal"] is None
    assert _put(admin, "deepseek", {"key": OTHER}).json()["action"] == "replaced"
    (key,) = keys()
    assert company.read_key(key, company.cipher()).key == OTHER
    assert earlier_rows() == set()


def test_search_key_put_writes_the_provider_keys_table(gateway, monkeypatch):  # noqa: F811
    app = started(gateway, monkeypatch)
    admin = _admin(app)

    added = _put(admin, "tavily", {"key": SEARCH})
    assert (added.status_code, added.json()["provider"]["source"]) == (200, "product"), added.text
    assert earlier_rows() == {"TAVILY_API_KEY"}
    assert keys() == []
    assert get_app_config().get_tool_config("web_search").model_dump()["api_key"] == SEARCH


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
    from app.gateway.provider_keys.cipher import ProviderKeyCipher

    sealed = ProviderKeyCipher.from_environ(os.environ).wrap("DEEPSEEK_API_KEY", SAVED)
    asyncio.run(ProviderKeyRepository(get_session_factory()).put("DEEPSEEK_API_KEY", sealed, actor_id="admin-0", actor_email="earlier@example.com"))
    app = started(gateway, monkeypatch)
    admin = _admin(app)
    assert earlier_rows() == set() and len(keys()) == 1

    events = admin.get("/api/provider-keys/events").json()["events"]
    # The move itself is not a change the page shows: its history takes added, replaced and removed.
    assert [(event["variable"], event["action"], event["actor_email"]) for event in events] == [("DEEPSEEK_API_KEY", "added", "earlier@example.com")]
