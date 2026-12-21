"""What the keys of one model share: a custom agent's settings, the factory's refusals, and the identifier people are sent.

Each configuration comes from a config file read by ``get_app_config()``;
company keys reach it through ``company_keys.hold``, the call the Gateway
makes (see ``test_company_keys``). Requests go to a stand-in for the model
provider, which keeps a record of them.
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest
import yaml
from langchain.agents import create_agent
from langchain_core.rate_limiters import InMemoryRateLimiter
from test_company_keys import ANSWER, PROVIDER_KEY, RELAY, ask, key, keys_asked, lists, models_route, stand_in  # noqa: F401 - fixtures
from test_company_keys import agent as row_agent
from test_company_model_keys import ADD, ROOT, admin, last, remote  # noqa: F401 - fixtures
from test_provider_keys_routes import gateway  # noqa: F401 - the fixture admin uses

from deerflow.agents.middlewares.llm_error_handling_middleware import LLMErrorHandlingMiddleware
from deerflow.config import company_keys
from deerflow.config.app_config import get_app_config
from deerflow.config.company_keys import CompanyKey
from deerflow.models import factory
from deerflow.models.factory import create_chat_model

TEMPERATURE = 0.3
OUTPUT_LIMIT = 900
MODEL_LIMIT = 12000

CLAUDE_ROW = f"""  - name: claude
    display_name: Claude Test Model
    model_provider: anthropic
    use: langchain_anthropic:ChatAnthropic
    model: claude-test
    api_key: {PROVIDER_KEY}
    max_retries: 0
    max_tokens: 1024
"""


def _custom_agent(monkeypatch, name: str = "proofreader") -> str:
    """A custom agent of the current user on ``large``, kept as the agent store keeps it, with its own settings."""
    from deerflow.config import paths as paths_module
    from deerflow.runtime.user_context import get_effective_user_id

    monkeypatch.setattr(paths_module, "_paths", None)
    folder = Path(os.environ["DEER_FLOW_HOME"]) / "users" / get_effective_user_id() / "agents" / name
    folder.mkdir(parents=True)
    body = {"name": name, "model": "large", "model_settings": {"temperature": TEMPERATURE, "max_tokens": OUTPUT_LIMIT}}
    (folder / "config.yaml").write_text(yaml.safe_dump(body), encoding="utf-8")
    return name


def _refusing(providers, **entry):
    """The catalogue's providers, where the relay's entry carries settings its client refuses."""
    relay = providers["relay"]
    return {**providers, "relay": relay.model_copy(update={"entry": {**relay.entry, **entry}})}


def _warnings_for(caplog, row: str) -> list[str]:
    """The warnings logged about one row by name, not about any other."""
    return [record.getMessage() for record in caplog.records if record.args and record.args[0] == row]


def _lead_agent_models(monkeypatch, agent_name: str):
    """What ``_make_lead_agent`` builds for a run of the custom agent: its model and its fallback chain."""
    import deerflow.tools as tools_module
    from deerflow.agents.lead_agent import agent as lead_agent_module

    built = {}

    def middlewares(*args, **kwargs):
        built["fallbacks"] = kwargs["model_fallbacks"]
        return []

    monkeypatch.setattr(tools_module, "get_available_tools", lambda **kwargs: [])
    monkeypatch.setattr(lead_agent_module, "build_middlewares", middlewares)
    monkeypatch.setattr(lead_agent_module, "create_agent", lambda **kwargs: built.setdefault("model", kwargs["model"]))
    lead_agent_module._make_lead_agent({"configurable": {"agent_name": agent_name}}, app_config=get_app_config())
    return built["model"], built["fallbacks"]


def _embedded_client_models(agent_name: str):
    """What ``DeerFlowClient`` builds for the custom agent: its model and its fallback chain."""
    from deerflow.client import DeerFlowClient

    client = DeerFlowClient(agent_name=agent_name)
    built = {}

    def middlewares(*args, **kwargs):
        built["fallbacks"] = kwargs["model_fallbacks"]
        return []

    with (
        patch("deerflow.client.create_agent", side_effect=lambda **kwargs: built.setdefault("model", kwargs["model"])),
        patch("deerflow.client.build_middlewares", side_effect=middlewares),
        patch("deerflow.client.apply_prompt_template", return_value="prompt"),
        patch("deerflow.client.get_enabled_skills_for_config", return_value=[]),
        patch.object(client, "_get_tools", return_value=[]),
        patch("deerflow.runtime.checkpointer.get_checkpointer", return_value=None),
    ):
        client._ensure_agent(client._get_runnable_config("thread-1"))
    return built["model"], built["fallbacks"]


def own_keys(config, row: str) -> list[str]:
    """The row's own keys in its line; the other models standing in after them are left out.

    They lead the line: a stand-in mixed in among them fails here.
    """
    line = list(config.get_model_config(row).fallbacks)
    own = [name for name in line if config.row_of(name) == row]
    assert line[: len(own)] == own
    return own


def _graph(model, fallbacks, name: str = "large"):
    """A run's graph from what was built: the model, its stand-ins, and the middleware that switches between them."""
    errors = LLMErrorHandlingMiddleware(app_config=get_app_config(), primary_model_name=name, fallback_models=fallbacks)
    return create_agent(model=model, tools=[], middleware=[errors], context_schema=dict)


@pytest.mark.parametrize("omit_on", [None, "relay", "direct"])
def test_agent_settings_reach_each_key_of_the_asked_row(lists, stand_in, monkeypatch, omit_on):  # noqa: F811 - fixtures
    """Each key of a model is that model: a custom agent's settings go with each one, and with no other model."""
    text = lists.path.read_text(encoding="utf-8")
    if omit_on == "direct":
        text = text.replace("    timeout: 5\n", "    leaves_out: [temperature]\n    timeout: 5\n", 1)
    elif omit_on == "relay":
        lists.providers["relay"].entry["leaves_out"] = ["temperature"]
    # The model's own output limit, which a key asked without the agent's settings would send.
    lists.path.write_text(text.replace("    timeout: 5\n", f"    timeout: 5\n    max_tokens: {MODEL_LIMIT}\n", 1), encoding="utf-8")
    name = _custom_agent(monkeypatch)
    # The provider's key, a second OpenAI key, then a relay's key for the same model.
    lists.hold(key("one", 1, "gpt-4.1"), key("relay", 2, "vendor/large", provider="relay", address=RELAY))
    stand_in.refused = {PROVIDER_KEY, "one-stand-in"}

    for build in (lambda: _lead_agent_models(monkeypatch, name), lambda: _embedded_client_models(name)):
        stand_in.seen.clear()
        model, fallbacks = build()
        keys = [fallback for fallback in fallbacks if get_app_config().row_of(fallback.name) == "large"]
        assert [fallback.name for fallback in keys] == ["large~one", "large~relay"]
        # The row's keys lead its line, before any other model.
        assert list(fallbacks)[: len(keys)] == keys
        # Each key's place in the chain carries the agent's output limit, not the model's.
        assert [fallback.output_cap for fallback in keys] == [OUTPUT_LIMIT, OUTPUT_LIMIT]
        assert ask(_graph(model, fallbacks)) == ANSWER
        asked = [(r.key, r.host, r.body.get("temperature"), r.body.get("max_completion_tokens")) for r in stand_in.seen]
        assert asked == [
            (PROVIDER_KEY, "api.openai.com", None if omit_on == "direct" else TEMPERATURE, OUTPUT_LIMIT),
            ("one-stand-in", "api.openai.com", None if omit_on == "direct" else TEMPERATURE, OUTPUT_LIMIT),
            ("relay-stand-in", "relay.example.test", None if omit_on == "relay" else TEMPERATURE, OUTPUT_LIMIT),
        ]

    # Another model that stands in gets none of them.
    lists.hold()
    for build in (lambda: _lead_agent_models(monkeypatch, name), lambda: _embedded_client_models(name)):
        _, fallbacks = build()
        assert fallbacks and all(get_app_config().row_of(fallback.name) != "large" for fallback in fallbacks)
        # Each keeps its own settings (large-precise its own temperature), never the agent's.
        assert not [fallback.name for fallback in fallbacks if fallback.model.temperature == TEMPERATURE or fallback.model.max_tokens == OUTPUT_LIMIT]


@pytest.fixture
def messages_api(stand_in, monkeypatch):  # noqa: F811 - the imported fixture
    """The stand-in also answers Anthropic's messages API, by the key in its own header."""
    answer_openai = httpx.HTTPTransport.handle_request

    def handle(self, request):
        if not request.url.path.endswith("/messages"):
            return answer_openai(self, request)
        request.read()
        body = json.loads(request.content or b"{}")
        secret = request.headers.get("x-api-key", "")
        stand_in.seen.append(SimpleNamespace(key=secret, model=body.get("model"), host=request.url.host, body=body))
        if secret in stand_in.refused:
            return httpx.Response(503, json={"type": "error", "error": {"type": "overloaded_error", "message": "unavailable"}}, headers={"x-should-retry": "false"}, request=request)
        reply = {
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "model": body.get("model"),
            "content": [{"type": "text", "text": ANSWER}],
            "stop_reason": "end_turn",
            "stop_sequence": None,
            "usage": {"input_tokens": 1, "output_tokens": 1},
        }
        return httpx.Response(200, json=reply, request=request)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle)
    return stand_in


@pytest.mark.parametrize("cause", ["no-deployment-clients", "refused-setting"])
def test_keys_the_factory_refuses_leave_the_line(cause, lists, messages_api, monkeypatch, caplog):  # noqa: F811 - fixtures
    """The first key in the line, refused by the factory, gives way to the row's other keys; a model only that key brings is still listed, and building it raises."""
    if cause == "no-deployment-clients":
        # Where tenants write the addresses, a key at a typed-in address goes
        # through the deployment's own HTTP clients, which Anthropic's client
        # cannot take.
        monkeypatch.setenv("DEER_FLOW_TENANT_WRITTEN_ENDPOINTS", "on")
        lists.path.write_text(lists.path.read_text(encoding="utf-8") + CLAUDE_ROW, encoding="utf-8")
        held = CompanyKey(id="typed", sequence=1, provider="anthropic", address="https://claude.example.test", key="typed-secret-stand-in", models=("claude-test", "claude-other"), first=True, own_address=False)
        providers, row, alone = lists.providers, "claude", "anthropic:claude-other"
    else:
        # A model provider's entry with a setting its client refuses.
        providers = _refusing(lists.providers, max_retries="twice")
        held = key("relayed", 1, "vendor/large", "vendor/other", provider="relay", address=RELAY, first=True, secret="relayed-secret-stand-in")
        row, alone = "large", "relay:vendor/other"
    assert company_keys.hold([held], providers, version=1)

    with caplog.at_level("WARNING", logger="deerflow.config.company_keys"):
        config = get_app_config()

    # The provider's key answers.
    assert ask(row_agent(row, config)) == ANSWER
    assert keys_asked(messages_api) == [PROVIDER_KEY]
    # The row is as the lists give it, its other models included.
    listed = next(model for model in config.listed_models() if model.name == row)
    # Its line names the other models as stand-ins; everything else is the listed entry.
    assert config.get_model_config(row).model_dump(exclude={"fallbacks"}) == listed.model_dump(exclude={"fallbacks"})
    assert all(config.row_of(name) != row for name in config.get_model_config(row).fallbacks)
    assert f"{row}~" not in " ".join(model.name for model in config.models)
    # The row's one warning carries the key's id; the secret is absent from the log.
    (warning,) = _warnings_for(caplog, row)
    assert f"{held.provider} key {held.id}" in warning
    assert held.key not in caplog.text

    # A model only that key brings is still listed; building it raises.
    assert alone in [model.name for model in config.rows()]
    with pytest.raises(ValueError):
        create_chat_model(alone, app_config=config, attach_tracing=False)


def test_the_build_check_refuses_pacing_beside_a_rate_limiter_as_the_factory_does():
    """Pacing the factory will not combine with a client's own rate limiter: the check names it, as building it would."""
    from deerflow.config.app_config import AppConfig

    entry = {"name": "paced", "use": "langchain_openai:ChatOpenAI", "model": "gpt-4.1", "api_key": "paced-stand-in", "request_admission": {"requests_per_minute": 60}, "rate_limiter": InMemoryRateLimiter()}
    assert factory.build_refusal(entry) == "ValueError"
    paced = AppConfig.model_validate({"models": [entry], "sandbox": {"use": "test"}})
    with pytest.raises(ValueError, match="rate_limiter"):
        create_chat_model("paced", app_config=paced, attach_tracing=False)
    # Without the rate limiter the same entry passes the check.
    assert factory.build_refusal({name: value for name, value in entry.items() if name != "rate_limiter"}) is None


def test_a_refused_key_after_the_providers_own_is_dropped_too(lists, stand_in, monkeypatch, caplog):  # noqa: F811 - fixtures
    """A refused key in the middle of the line goes; the provider's entry is never checked, and the key after it still answers."""
    checked = []
    real = factory.build_refusal

    def check(entry):
        checked.append(entry.get("api_key"))
        return real(entry)

    monkeypatch.setattr(factory, "build_refusal", check)
    refused = key("relayed", 1, "vendor/large", provider="relay", address=RELAY, secret="relayed-secret-stand-in")
    assert company_keys.hold([refused, key("one", 2, "gpt-4.1")], _refusing(lists.providers, max_retries="twice"), version=1)

    with caplog.at_level("WARNING", logger="deerflow.config.company_keys"):
        config = get_app_config()

    # The line was the provider's key, the relay's, then OpenAI's second key.
    assert config.get_model_config("large").model_extra["api_key"] == PROVIDER_KEY
    assert own_keys(config, "large") == ["large~one"]
    assert config.get_model_config("large~relayed") is None
    (warning,) = _warnings_for(caplog, "large")
    assert "relay key relayed" in warning
    # Only company keys were checked, never an entry asking with the provider's key.
    assert set(checked) == {"relayed-secret-stand-in", "one-stand-in"}
    stand_in.refused = {PROVIDER_KEY}
    assert ask(row_agent("large", config)) == ANSWER
    assert keys_asked(stand_in) == [PROVIDER_KEY, "one-stand-in"]


def test_a_keyless_row_keeps_its_refused_keys(lists, messages_api, monkeypatch, caplog):  # noqa: F811 - fixtures
    """A listed row whose own key is empty has only company keys: refused, they all stay, and building the row still raises."""
    monkeypatch.setenv("DEER_FLOW_TENANT_WRITTEN_ENDPOINTS", "on")
    keyless = CLAUDE_ROW.replace(f"api_key: {PROVIDER_KEY}", 'api_key: ""')
    lists.path.write_text(lists.path.read_text(encoding="utf-8") + keyless, encoding="utf-8")

    def typed(id: str, sequence: int) -> CompanyKey:
        return CompanyKey(id=id, sequence=sequence, provider="anthropic", address=f"https://{id}.example.test", key=f"{id}-secret-stand-in", models=("claude-test",), own_address=False)

    assert company_keys.hold([typed("north", 1), typed("south", 2)], lists.providers, version=1)
    with caplog.at_level("WARNING", logger="deerflow.config.company_keys"):
        config = get_app_config()

    assert config.key_of("claude") == "north"
    assert own_keys(config, "claude") == ["claude~south"]
    north, south = sorted(_warnings_for(caplog, "claude"))
    assert "anthropic key north" in north and "anthropic key south" in south
    with pytest.raises(ValueError):
        create_chat_model("claude", app_config=config, attach_tracing=False)


def test_model_listings_carry_the_listed_model_value(lists, monkeypatch):  # noqa: F811 - the imported fixture
    """The selected route does not affect the identifier seen by either reader."""
    from unittest.mock import AsyncMock

    from deerflow.client import DeerFlowClient

    lists.hold(key("relay", 1, "vendor/large", "vendor/other", provider="relay", address=RELAY, first=True))
    config = get_app_config()
    # The relay is asked first, with its own identifier for the model.
    assert config.get_model_config("large").model == "vendor/large"

    with models_route(monkeypatch) as routes:
        listed = {row["name"]: row["model"] for row in routes.get("/api/models").json()["models"]}
        assert listed == {name: name for name in ("large", "large-precise", "small", "relay:vendor/other")}
        assert routes.get("/api/models/large").json()["model"] == "large"
        monkeypatch.setattr("app.gateway.routers.models._reader", AsyncMock(return_value=(True, None)))
        listed = {model["name"]: model["model"] for model in routes.get("/api/models").json()["models"]}
        assert routes.get("/api/models/large").json()["model"] == "gpt-4.1"
    assert listed == {"large": "gpt-4.1", "large-precise": "gpt-4.1", "small": "gpt-4.1-mini", "relay:vendor/other": "vendor/other"}
    client = DeerFlowClient()
    assert {model["name"]: model["model"] for model in client.list_models()["models"]} == listed
    assert client.get_model("large")["model"] == "gpt-4.1"

    # A model no row of the lists is, reached first through the relay and then through OpenAI:
    # the identifier its own model provider gives it.
    text = lists.path.read_text(encoding="utf-8")
    lists.path.write_text(text.replace("    model: gpt-4.1\n", "    model: gpt-4.5\n"), encoding="utf-8")
    lists.hold(key("relay", 1, "vendor/large", provider="relay", address=RELAY, first=True), key("one", 2, "gpt-4.1"))
    assert get_app_config().get_model_config("openai:gpt-4.1").model == "vendor/large"
    with models_route(monkeypatch) as routes:
        listed = {model["name"]: model["model"] for model in routes.get("/api/models").json()["models"]}
    assert listed["openai:gpt-4.1"] == "gpt-4.1"


def test_the_gateway_merges_held_keys_in_a_worker_thread(admin, remote, monkeypatch):  # noqa: F811 - fixtures
    """After a change and at a start, the first merge, which may import a client's module, runs where no event loop waits."""
    from app.gateway.provider_keys.company import load
    from deerflow.persistence.engine import get_session_factory

    merged_on = []
    real = company_keys._merge

    def merge(base, snapshot, *states):
        try:
            asyncio.get_running_loop()
            merged_on.append("event loop")
        except RuntimeError:
            merged_on.append("worker thread")
        return real(base, snapshot, *states)

    monkeypatch.setattr(company_keys, "_merge", merge)
    key_id = last(admin.post(ROOT, json=ADD))["id"]
    assert merged_on and set(merged_on) == {"worker thread"}

    started_with = get_app_config()
    merged_on.clear()
    asyncio.run(load(get_session_factory(), started_with))
    assert merged_on == ["worker thread"]

    for change in (lambda: admin.put(f"{ROOT}/{key_id}", json={"key": "test-replacement-1234"}), lambda: admin.delete(f"{ROOT}/{key_id}")):
        merged_on.clear()
        assert change().status_code == 200
        assert merged_on and set(merged_on) == {"worker thread"}


def test_a_configuration_broken_after_a_change_keeps_the_change(admin, remote, monkeypatch, caplog):  # noqa: F811 - fixtures
    """The first merge after a stored change is a warm-up: when the configuration no longer loads, the change still stands."""
    from app.gateway.provider_keys import company
    from app.gateway.provider_keys.move import start_key_stores
    from deerflow.config import app_config
    from deerflow.persistence.engine import get_session_factory

    admin.app.state.provider_keys, _ = asyncio.run(start_key_stores(get_session_factory(), get_app_config()))
    hold, signature, load = company_keys.hold, app_config._get_config_signature, app_config._load_and_cache_app_config
    broken = []

    def held_then_broken(*args, **kwargs):
        held = hold(*args, **kwargs)
        broken.append(True)
        return held

    def changed(path):
        # Once held, the file reads as edited, so every later read loads it again.
        return object() if broken else signature(path)

    def refused(*args, **kwargs):
        if broken:
            raise ValueError("a configuration broken after the change")
        return load(*args, **kwargs)

    monkeypatch.setattr(company_keys, "hold", held_then_broken)
    monkeypatch.setattr(app_config, "_get_config_signature", changed)
    monkeypatch.setattr(app_config, "_load_and_cache_app_config", refused)
    changes = (
        (lambda: admin.post(ROOT, json=ADD), 1),
        (lambda: admin.post(ROOT, json={**ADD, "key": "another-sample-key-1234"}), 2),
        (lambda: admin.delete(f"{ROOT}/{asyncio.run(company.keys(get_session_factory()))[-1].id}"), 1),
    )
    with caplog.at_level("DEBUG", logger="app.gateway.provider_keys.company"):
        for change, stored in changes:
            broken.clear()
            caplog.clear()
            answer = change()
            assert broken, "the change was never held"
            assert answer.status_code == 200, answer.text
            assert len(asyncio.run(company.keys(get_session_factory()))) == stored
            assert any("ValueError" in record.getMessage() for record in caplog.records)
