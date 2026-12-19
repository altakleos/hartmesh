"""A row moved into a versioned list sends the request it sent before.

Each bundled row is rendered twice: as the bundle renders it, and as a row of a
customer's ``format: 2`` file, with and without its ``model_provider``. Both are
built by the production model factory and their first HTTP request is captured
and compared with thinking off, on, and on with an effort.
"""

import json

import httpx
import pytest
import yaml
from test_compose_operator_models import PROFILE
from test_model_lists import key_store, site  # noqa: F401 -- fixtures

from app.gateway.provider_keys.profile import RenderRefused
from deerflow.config.model_provider_catalog import load_providers

FILES = sorted((PROFILE / "providers/models").glob("*.yaml"))
BUNDLE = [(yaml.safe_load(f.read_text(encoding="utf-8")), f.stem) for f in FILES]
SETTINGS = sorted({data["env"] for data, _ in BUNDLE})
HEADERS = ("authorization", "x-api-key", "x-goog-api-key")
MODES = [(False, None), (True, None), (True, "high")]

# Where a row gives no address, the carried entry names the one its class uses
# by default; where a row gives no field outside the thinking group, the entry
# may give it. Each such difference is listed here and nowhere else.
FILLED = {
    # The entry's own address for a class that has its own default: the path
    # differs, the host does not.
    ("deepseek-v4", "url"): ("https://api.deepseek.com/v1/chat/completions", "https://api.deepseek.com/chat/completions"),
    # The carried entry gives a temperature this row does not.
    ("kimi-k2.5", "temperature"): (None, 1.0),
}


class Sent(BaseException):
    pass


@pytest.fixture
def capture(monkeypatch):
    from deerflow.config.app_config import AppConfig
    from deerflow.config.sandbox_config import SandboxConfig
    from deerflow.models.factory import create_chat_model

    seen = []

    def send(self, request, **kwargs):
        request.read()
        seen.append(request)
        raise Sent

    monkeypatch.setattr(httpx.Client, "send", send)
    for var in ("DEEPSEEK_API_BASE", "OPENAI_BASE_URL", "OPENAI_API_BASE", "ANTHROPIC_BASE_URL", "GOOGLE_GENAI_USE_VERTEXAI"):
        monkeypatch.delenv(var, raising=False)

    def call(row, environ, thinking=False, effort=None):
        values = {k: environ[v[1:]] if isinstance(v, str) and v.startswith("$") else v for k, v in row.items()}
        config = AppConfig(sandbox=SandboxConfig(use="test"), models=[values])
        seen.clear()
        try:
            create_chat_model(name=row["name"], thinking_enabled=thinking, reasoning_effort=effort, app_config=config, attach_tracing=False).invoke("test")
        except Sent:
            request = seen[0]
            body = json.loads(request.content) if request.content else None
            return {"url": str(request.url), "keys": {h: request.headers.get(h) for h in HEADERS if request.headers.get(h)}, "body": body}
        except ValueError as exc:
            return {"refused": str(exc)}
        raise AssertionError("no request was sent")

    return call


def _render(renderer, env, rows=None, path=None):
    if rows is not None:
        path.write_text(yaml.safe_dump({"format": 2, "models": rows}))
        env = dict(env, HARTMESH_MODELS_FILE=str(path))
    return {row["name"]: row for row in yaml.safe_load(renderer.render(env))["models"]}


def _bundle_rows():
    return [dict(row) for data, _ in BUNDLE for row in data["models"]]


def _difference(name, before, after, seen):
    """Return the request ``after`` with the listed differences put back."""
    if "refused" in before or "refused" in after:
        return after
    after = json.loads(json.dumps(after))
    expected = FILLED.get((name, "url"))
    if expected and (before["url"], after["url"]) == expected:
        after["url"] = before["url"]
        seen.add((name, "url"))
    expected = FILLED.get((name, "temperature"))
    if expected and after["body"] and (before["body"].get("temperature"), after["body"].get("temperature")) == expected:
        del after["body"]["temperature"]
        seen.add((name, "temperature"))
    return after


@pytest.fixture
def every_setting(site, monkeypatch):  # noqa: F811 - imported fixture
    renderer, shared, tenant, env = site
    shared.unlink()
    env = dict(env, **{s: f"bundle-{s.lower()}" for s in SETTINGS})
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    return renderer, tenant, env


@pytest.mark.parametrize("with_provider", [True, False])
def test_bundle_rows_send_the_same_request_in_a_versioned_list(every_setting, capture, with_provider):
    renderer, tenant, env = every_setting
    bundle = _render(renderer, env)
    rows = _bundle_rows()
    if not with_provider:
        rows = [{k: v for k, v in row.items() if k != "model_provider"} for row in rows if row["name"] != "atlascloud-qwen3-thinking"]
    listed = _render(renderer, env, rows, tenant)
    assert list(listed) == [row["name"] for row in rows]
    seen = set()
    for name in listed:
        for thinking, effort in MODES:
            before = capture(bundle[name], env, thinking, effort)
            after = capture(listed[name], env, thinking, effort)
            assert "refused" not in before, (name, thinking, effort)
            assert _difference(name, before, after, seen) == before, (name, thinking, effort)
    assert seen == set(FILLED)


def test_a_row_no_entry_fits_is_refused_with_the_reason(every_setting):
    renderer, tenant, env = every_setting
    (row,) = [{k: v for k, v in r.items() if k != "model_provider"} for r in _bundle_rows() if r["name"] == "atlascloud-qwen3-thinking"]
    tenant.write_text(yaml.safe_dump({"format": 2, "models": [row]}))
    with pytest.raises(RenderRefused) as err:
        renderer.render(dict(env, HARTMESH_MODELS_FILE=str(tenant)))
    message = str(err.value)
    assert "models[0]: model_provider" in message and "class and address" in message
    assert "qwen" not in message and "atlascloud" not in message


def test_a_carried_entry_sends_the_key_it_is_given(every_setting, capture, monkeypatch):
    _, _, env = every_setting
    monkeypatch.setenv("GOOGLE_API_KEY", "bundle-google")
    for provider in load_providers(None).providers.values():
        model = provider.models[0].id if provider.models else "sample"
        row = dict(provider.settings(model, "given-key"), name="probe", model=model)
        sent = capture(row, env)
        assert set(sent["keys"].values()) <= {"given-key", "Bearer given-key"} and sent["keys"], (provider.id, sent["keys"])


def test_the_bundled_gemini_row_sends_its_setting(every_setting, capture):
    renderer, _, env = every_setting
    (row,) = [r for r in _render(renderer, env).values() if r["model_provider"] == "gemini"]
    assert row["api_key"] == "$GEMINI_API_KEY" and "gemini_api_key" not in row
    assert capture(row, dict(env, GEMINI_API_KEY="bundle-gemini"))["keys"] == {"x-goog-api-key": "bundle-gemini"}


@pytest.mark.parametrize("field", ["gemini_api_key", "google_api_key"])
@pytest.mark.parametrize("with_provider", [True, False])
def test_an_older_gemini_key_field_is_taken_as_the_key(every_setting, capture, monkeypatch, field, with_provider):
    renderer, tenant, env = every_setting
    monkeypatch.setenv("GEMINI_API_KEY", "environment-gemini")
    row = {"name": "native", "display_name": "Native", "model": "native", "use": "langchain_google_genai:ChatGoogleGenerativeAI", field: "$GEMINI_API_KEY"}
    if with_provider:
        row["model_provider"] = "gemini"
    (rendered,) = [r for r in _render(renderer, env, [row], tenant).values()]
    assert rendered["api_key"] == "$GEMINI_API_KEY" and field not in rendered
    assert capture(rendered, dict(env, GEMINI_API_KEY="listed-gemini"))["keys"] == {"x-goog-api-key": "listed-gemini"}
    tenant.write_text(yaml.safe_dump({"format": 2, "models": [dict(row, api_key="$GEMINI_API_KEY")]}))
    with pytest.raises(RenderRefused, match="models\\[0\\]"):
        renderer.render(dict(env, HARTMESH_MODELS_FILE=str(tenant)))


def test_a_new_thinking_model_takes_its_thinking_from_the_row(every_setting, capture):
    renderer, tenant, env = every_setting
    row = {
        "name": "novel",
        "display_name": "Novel",
        "model": "novel-thinker",
        "model_provider": "anthropic",
        "api_key": "$ANTHROPIC_API_KEY",
        "supports_thinking": True,
        "when_thinking_enabled": {"thinking": {"type": "enabled", "budget_tokens": 2048}},
        "max_tokens": 8192,
    }
    (rendered,) = _render(renderer, env, [row], tenant).values()
    assert "reasoning" not in rendered
    assert capture(rendered, env, True)["body"]["thinking"] == {"type": "enabled", "budget_tokens": 2048}
    earlier = {k: v for k, v in row.items() if k not in ("model_provider", "display_name")}
    earlier["use"] = "langchain_anthropic:ChatAnthropic"
    tenant.write_text(yaml.safe_dump({"models": [earlier]}))
    (before,) = _render(renderer, dict(env, HARTMESH_MODELS_FILE=str(tenant))).values()
    for thinking, effort in MODES:
        assert capture(rendered, env, thinking, effort) == capture(before, env, thinking, effort)


@pytest.mark.parametrize(
    "provider,setting,fields,field",
    [
        ("gemini", "GEMINI_API_KEY", {"use": "langchain_openai:ChatOpenAI"}, "use"),
        ("gemini", "GEMINI_API_KEY", {"use": "langchain_anthropic:ChatAnthropic"}, "use"),
        ("openai", "OPENAI_API_KEY", {"use": "deerflow.models.patched_deepseek:PatchedChatDeepSeek"}, "use"),
        ("anthropic", "ANTHROPIC_API_KEY", {"use": "langchain_openai:ChatOpenAI"}, "use"),
        ("novita", "NOVITA_API_KEY", {"use": "deerflow.models.patched_deepseek:PatchedChatDeepSeek"}, "use"),
        ("gemini", "GEMINI_API_KEY", {"client_options": {"api_endpoint": "https://elsewhere.example.net"}}, "client_options"),
        ("gemini", "GEMINI_API_KEY", {"client_options": "https://elsewhere.example.net"}, "client_options"),
        ("anthropic", "ANTHROPIC_API_KEY", {"anthropic_api_url": "https://elsewhere.example.net"}, "anthropic_api_url"),
        ("openai", "OPENAI_API_KEY", {"openai_proxy": "https://elsewhere.example.net"}, "openai_proxy"),
        ("openai", "OPENAI_API_KEY", {"marker_endpoint": "https://elsewhere.example.net"}, "(key)"),
        ("openai", "OPENAI_API_KEY", {"use": "langchain_google_genai:ChatGoogleGenerativeAI", "api_key": None, "gemini_api_key": "$OPENAI_API_KEY"}, "use"),
        ("gemini", "GEMINI_API_KEY", {"vertexai": True}, "vertexai"),
        ("gemini", "GEMINI_API_KEY", {"project": "elsewhere-project", "location": "elsewhere-1"}, "location"),
        ("gemini", "GEMINI_API_KEY", {"credentials": {"file": "elsewhere.json"}}, "credentials"),
        ("gemini", "GEMINI_API_KEY", {"client_args": {"proxy": "https://elsewhere.example.net"}}, "client_args"),
    ],
)
def test_a_row_cannot_send_its_key_elsewhere(every_setting, provider, setting, fields, field):
    renderer, tenant, env = every_setting
    row = {"name": "moved", "display_name": "Moved", "model": "sample", "model_provider": provider, "api_key": "$" + setting, **fields}
    tenant.write_text(yaml.safe_dump({"format": 2, "models": [row]}))
    with pytest.raises(RenderRefused) as err:
        renderer.render(dict(env, HARTMESH_MODELS_FILE=str(tenant)))
    assert str(err.value).startswith(f"customer models.yaml: models[0]: {field}: ")
    assert "elsewhere" not in str(err.value)
