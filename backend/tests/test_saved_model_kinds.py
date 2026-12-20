"""Saved models, their routes and two clients read model providers from bundled data.

Saved models (``/api/managed-models``) are called from the bundled entries in
``deerflow/config/model_providers`` and ``saved_model_kinds.json``, which
holds what that release knew beyond them. Each test below changes the data and
sees the reader follow it, or pins what the earlier release offered as written
literals, so that the data cannot vouch for itself. What each kind of saved
model sends is pinned by ``test_saved_model_requests``.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from test_managed_provider_presets import store, wire  # noqa: F401 - fixtures
from test_saved_model_requests import NOT_NAMED, PROVIDER_IDS, TABLE_NAMED

from app.gateway import model_discovery
from app.gateway.routers import managed_models as router
from deerflow.config import model_provider_catalog
from deerflow.config.app_config import AppConfig
from deerflow.config.managed_models import ManagedModel
from deerflow.models.factory import create_chat_model
from deerflow.models.patched_deepseek import _is_moonshot_k31_request

ADMIN = SimpleNamespace(state=SimpleNamespace(user=SimpleNamespace(system_role="admin")))
DEEPSEEK_CLIENT = "deerflow.models.patched_deepseek:PatchedChatDeepSeek"
OPENAI_CLIENT = "langchain_openai:ChatOpenAI"
# What the earlier release's form offered, in its order.
OFFERED = [
    ("openai", "OpenAI"),
    ("anthropic", "Anthropic"),
    ("deepseek", "DeepSeek"),
    ("qwen-cn", "Alibaba Cloud Bailian / Qwen (China)"),
    ("doubao", "Volcengine / Doubao (Beijing, API)"),
    ("doubao-coding", "Volcengine (Coding Plan)"),
    ("byteplus-agent-plan", "BytePlus (Agent Plan)"),
    ("moonshot-cn", "Moonshot / Kimi (China)"),
    ("zhipu-cn", "Zhipu (China, API)"),
    ("zai", "Z.AI (International, API)"),
    ("minimax", "MiniMax (International, API)"),
    ("minimax-cn", "MiniMax (China, API)"),
    ("stepfun", "StepFun"),
    ("openai-compatible", "Custom OpenAI-compatible"),
]


def change_entry(monkeypatch, provider_id, **changes):
    """The release's entries, with one model provider's changed as given."""
    providers = dict(model_provider_catalog._defaults())
    providers[provider_id] = providers[provider_id].model_copy(update=changes)
    monkeypatch.setattr(model_provider_catalog, "_defaults", lambda: providers)
    return providers[provider_id]


def change_model(monkeypatch, provider_id, model_id, **entry):
    found = model_provider_catalog._defaults()[provider_id]
    models = [model.model_copy(update={"entry": {**model.entry, **entry}}) if model.id == model_id else model for model in found.models]
    return change_entry(monkeypatch, provider_id, models=models)


# What the earlier release offered: guards, pinned as literals.


@pytest.mark.asyncio
async def test_the_form_offers_the_earlier_kinds_in_their_order():
    listed = (await router.list_model_providers(ADMIN))["providers"]
    assert [(item["id"], item["display_name"]) for item in listed] == OFFERED
    assert [item["id"] for item in listed] == list(PROVIDER_IDS)
    assert [(item["requires_api_key"], item["custom_endpoint"]) for item in listed] == [(True, False)] * 13 + [(False, True)]


@pytest.mark.parametrize("provider", ["gemini", "mimo", "novita", "atlascloud"])
def test_a_model_provider_the_earlier_release_did_not_offer_is_refused(provider):
    assert provider in model_provider_catalog._defaults()
    with pytest.raises(ValueError):
        ManagedModel(provider=provider, model="any", api_key="test-key")


@pytest.mark.parametrize("provider,model", [(provider, model) for provider, models in NOT_NAMED.items() for model in models])
def test_a_model_the_entries_learned_later_keeps_the_earlier_request(provider, model):
    learned = ManagedModel(name="saved", provider=provider, model=model, api_key="test-key").runtime_config()
    unknown = ManagedModel(name="saved", provider=provider, model="unlisted-model", api_key="test-key").runtime_config()
    exclude = {"model", "display_name"}
    assert learned.model_dump(exclude=exclude) == unknown.model_dump(exclude=exclude)
    assert not learned.supports_thinking and not learned.supports_vision and learned.context_window is None


@pytest.mark.parametrize("model", ["deepseek-flash", "deepseek-v4-flash"])
def test_a_field_the_earlier_release_did_not_send_stays_out(model):
    assert model_provider_catalog._defaults()["deepseek"].settings(model, "k")["supports_vision"] is True
    runtime = ManagedModel(provider="deepseek", model=model, api_key="test-key").runtime_config()
    assert not runtime.supports_vision
    assert runtime.supports_thinking


# Readers that follow the data: each was red while it read the table.


@pytest.mark.asyncio
async def test_a_kinds_name_is_its_entrys(monkeypatch):
    change_entry(monkeypatch, "stepfun", name="Step Example")
    listed = (await router.list_model_providers(ADMIN))["providers"]
    assert {"id": "stepfun", "display_name": "Step Example", "requires_api_key": True, "custom_endpoint": False} in listed
    runtime = ManagedModel(provider="stepfun", model="step-x", api_key="test-key").runtime_config()
    assert runtime.display_name == "Step Example · step-x"
    assert runtime._managed_provider == "Step Example"


def test_a_saved_model_is_called_with_its_entry(monkeypatch):
    change_entry(monkeypatch, "anthropic", entry={"max_tokens": 8192, "reasoning": {"thinking": "unsupported", "dialect": "none"}})
    change_model(monkeypatch, "anthropic", "claude-sonnet-4-5-20250929", when_thinking_enabled={"thinking": {"type": "enabled", "budget_tokens": 2048}})
    assert ManagedModel(provider="anthropic", model="unlisted-model", api_key="test-key").runtime_config().max_tokens == 8192
    known = ManagedModel(provider="anthropic", model="claude-sonnet-4-5-20250929", api_key="test-key").runtime_config()
    assert known.when_thinking_enabled == {"thinking": {"type": "enabled", "budget_tokens": 2048}}


def test_an_own_address_follows_the_entry_it_names(monkeypatch):
    change_entry(monkeypatch, "deepseek", address="https://deepseek.example.test")
    moved = ManagedModel(provider="openai-compatible", model="deepseek-chat", base_url="https://deepseek.example.test/v1").runtime_config()
    assert (moved.use, moved.model_extra.get("api_base"), moved.supports_thinking) == (DEEPSEEK_CLIENT, "https://deepseek.example.test/v1", True)
    earlier = ManagedModel(provider="openai-compatible", model="deepseek-chat", base_url="https://api.deepseek.com/v1").runtime_config()
    assert (earlier.use, earlier.model_extra.get("base_url"), earlier.supports_thinking) == (OPENAI_CLIENT, "https://api.deepseek.com/v1", False)


@pytest.mark.asyncio
@pytest.mark.parametrize("provider,listing,url,header", [("openai", {"path": "/v2/models"}, "https://api.openai.com/v1/v2/models", "authorization"), ("stepfun", {"key_in": "x-api-key"}, "https://api.stepfun.com/v1/models", "x-api-key")])
async def test_discovery_lists_the_way_the_entry_says(monkeypatch, provider, listing, url, header):
    found = model_provider_catalog._defaults()[provider]
    change_entry(monkeypatch, provider, listing=found.listing.model_copy(update=listing))
    sent = []

    async def send(client, request, **kwargs):
        sent.append(request)
        return httpx.Response(200, request=request, json={"data": [{"id": "a"}]})

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    assert await model_discovery.fetch_model_catalog(ManagedModel(provider=provider, model="catalog", api_key="test-key")) == (["a"], False)
    assert str(sent[0].url).split("?")[0] == url
    assert header in sent[0].headers


@pytest.mark.asyncio
async def test_the_connection_check_asks_for_the_tool_where_the_data_says(monkeypatch, store, wire):  # noqa: F811
    from deerflow.config import saved_model_kinds

    kinds = dict(saved_model_kinds._KINDS)
    kinds["stepfun"] = kinds["stepfun"].model_copy(update={"forced_tool": True})
    monkeypatch.setattr(saved_model_kinds, "_KINDS", kinds)
    profile = ManagedModel(provider="stepfun", model="unlisted-model", api_key="secret-test-key")
    assert await router.test_model(ADMIN, router.SaveModelRequest(config=profile)) == {"ok": True, "message": "success"}
    choice = wire.requests[0][1]["tool_choice"]
    assert isinstance(choice, dict) and choice["function"]["name"] == "connection_check", choice


def _gpt6(base_url):
    entry = {"name": "gpt", "use": OPENAI_CLIENT, "model": "gpt-6-sol", "base_url": base_url, "api_key": "test-key", "use_responses_api": True, "temperature": 0.4, "top_p": 0.5}
    config = AppConfig.model_validate({"sandbox": {"use": "test"}, "models": [entry]})
    return create_chat_model("gpt", app_config=config, attach_tracing=False)


def test_gpt6_sampling_is_left_out_at_the_address_of_its_entry(monkeypatch):
    change_entry(monkeypatch, "openai", address="https://gateway.example.test/v1")
    at_the_entry = _gpt6("https://gateway.example.test/v1")
    assert (at_the_entry.temperature, at_the_entry.top_p) == (None, None)
    elsewhere = _gpt6("https://api.openai.com/v1")
    assert (elsewhere.temperature, elsewhere.top_p) == (0.4, 0.5)


def test_gpt6_sampling_is_left_out_at_the_carried_address():
    """A guard: without a pack, the release's entry gives the address, as the table did."""
    built = _gpt6("https://api.openai.com/v1")
    assert (built.temperature, built.top_p) == (None, None)
    assert _gpt6("https://api.openai.com/v1/").temperature == 0.4


def test_a_saved_gpt6_model_leaves_sampling_out_whatever_a_pack_says(tmp_path):
    """A saved model is called at the release's address, so the release's entry decides, as before."""
    entry = json.loads((Path(model_provider_catalog.__file__).with_name("model_providers") / "openai.json").read_text(encoding="utf-8"))
    folder = tmp_path / "models/providers"
    folder.mkdir(parents=True)
    (folder / "openai.json").write_text(json.dumps({**entry, "address": "https://gateway.example.test/v1"}), encoding="utf-8")
    saved = ManagedModel(name="gpt", provider="openai", model="gpt-6-sol", api_key="test-key").runtime_config()
    config = AppConfig.model_validate({"sandbox": {"use": "test"}, "models": [saved], "product_pack": {"path": str(tmp_path)}})
    built = create_chat_model("gpt", app_config=config, thinking_enabled=True, reasoning_effort="high", attach_tracing=False, temperature=0.4, top_p=0.5)
    assert (built.temperature, built.top_p) == (None, None)


def test_the_gpt6_and_moonshot_k31_rules_apply_at_these_addresses_only():
    """Pinned: an entry that lists one of these models at another address would move a rule there."""
    from deerflow.models.factory import OPENAI_GPT6_MODELS
    from deerflow.models.patched_deepseek import MOONSHOT_K31_MODELS

    where = {model: model_provider_catalog.addresses_of(model) for model in sorted(OPENAI_GPT6_MODELS) + sorted(MOONSHOT_K31_MODELS)}
    assert where == {
        "gpt-6-astra": {"https://api.openai.com/v1"},
        "gpt-6-luna": {"https://api.openai.com/v1"},
        "gpt-6-sol": {"https://api.openai.com/v1"},
        "gpt-6.1-sol": {"https://api.openai.com/v1"},
        "gpt-6.1-terra": {"https://api.openai.com/v1"},
        "kimi-k3.1-pro": {"https://api.moonshot.cn/v1"},
        "kimi-k3.1-pro-highspeed": {"https://api.moonshot.cn/v1"},
    }


def test_the_moonshot_k31_request_is_recognised_at_the_entrys_address(monkeypatch):
    payload = {"model": "kimi-k3.1-pro"}
    assert _is_moonshot_k31_request("https://api.moonshot.cn:443/v1/", payload)
    change_entry(monkeypatch, "moonshot-cn", address="https://kimi.example.test/v1")
    assert _is_moonshot_k31_request("https://kimi.example.test/v1", payload)
    assert not _is_moonshot_k31_request("https://api.moonshot.cn/v1", payload)
    assert not _is_moonshot_k31_request("http://kimi.example.test/v1", payload)
    assert not _is_moonshot_k31_request("https://kimi.example.test/v2", payload)


# The data itself.


def test_the_data_names_what_the_earlier_release_knew():
    from deerflow.config import saved_model_kinds

    assert saved_model_kinds.ADDRESS == "openai-compatible"
    assert list(saved_model_kinds._KINDS) == list(PROVIDER_IDS)
    for kind_id, kind in saved_model_kinds._KINDS.items():
        assert tuple(kind.models) == TABLE_NAMED.get(kind_id, ()), kind_id
    assert {kind.id for kind in saved_model_kinds.kinds() if kind.forced_tool} == {"openai", "anthropic", "openai-compatible"}


@pytest.mark.parametrize(
    "change",
    [
        {"gemini": {}},
        {"deepseek": {"models": ["deepseek-flash"], "left_out": {"deepseek-flash": ["context_window"]}}},
        {"openai": {"models": ["gpt-7"]}},
        {"openai": {"name": "Another"}},
        {"stepfun": {"chosen_address": True, "name": "Two addresses"}},
    ],
)
def test_data_that_does_not_fit_the_entries_is_refused(tmp_path, monkeypatch, change):
    from deerflow.config import saved_model_kinds

    document = json.loads(saved_model_kinds.DATA.read_text(encoding="utf-8"))
    document["kinds"].update(change)
    path = tmp_path / "kinds.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    monkeypatch.setattr(saved_model_kinds, "DATA", path)
    with pytest.raises(ValueError):
        saved_model_kinds._read()
