"""A row moved into a versioned list sends the request it sent before.

Each bundled row is rendered twice: as the bundle renders it, and as a row of a
customer's ``format: 2`` file, with and without its ``model_provider``. Both are
built by the production model factory and their first HTTP request is captured
and compared with thinking off, on, and on with an effort.
"""

import importlib
import json
import os
import pkgutil
import re
import socket

import httpx
import pytest
import yaml
from test_compose_operator_models import PROFILE
from test_model_lists import key_store, site  # noqa: F401 -- fixtures

from app.gateway.provider_keys.profile import RenderRefused
from deerflow.config.model_config import ModelConfig
from deerflow.config.model_lists import ListFault, _entry
from deerflow.config.model_provider_catalog import load_providers
from deerflow.reflection import resolve_class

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
    # The bundle's row gives no thinking and keeps sending what it sent; the
    # carried entry gives this model the thinking its documentation names, so
    # a list that names the model asks for it.
    ("claude-sonnet-5-5", "thinking"): (None, {"type": "adaptive", "display": "summarized"}),
}


class Sent(BaseException):
    pass


@pytest.fixture(autouse=True)
def _no_ambient_credentials(monkeypatch):
    """Keep a developer's or runner's own keys out of captured requests and failure output.

    The clients read some credentials from the environment on their own
    (``ANTHROPIC_AUTH_TOKEN``, ``OPENAI_ORG_ID``); each test sets only decoys.
    """
    for var in list(os.environ):
        if re.search(r"(_API_KEY|_TOKEN|_SECRET|_ORG_ID|_PROJECT_ID|_CREDENTIALS)$", var):
            monkeypatch.delenv(var)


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
    for (row, field), expected in FILLED.items():
        if row == name and field != "url" and after["body"] and (before["body"].get(field), after["body"].get(field)) == expected:
            del after["body"][field]
            seen.add((name, field))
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
        rows = [{k: v for k, v in row.items() if k != "model_provider"} for row in rows]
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
    # The bundle's Atlas Cloud row with the class its retired thinking row had:
    # no carried entry has that class at that address.
    (row,) = [{k: v for k, v in r.items() if k != "model_provider"} for r in _bundle_rows() if r["name"] == "atlascloud-deepseek-v3.2"]
    row["use"] = "deerflow.models.patched_openai:PatchedChatOpenAI"
    tenant.write_text(yaml.safe_dump({"format": 2, "models": [row]}))
    with pytest.raises(RenderRefused) as err:
        renderer.render(dict(env, HARTMESH_MODELS_FILE=str(tenant)))
    message = str(err.value)
    assert "models[0]: model_provider" in message and "class and address" in message
    assert "DeepSeek" not in message and "atlascloud" not in message


@pytest.mark.parametrize("with_provider", [True, False])
def test_a_novita_row_on_the_plain_openai_class_stops_the_render(every_setting, with_provider):
    renderer, tenant, env = every_setting
    (row,) = [r for r in _bundle_rows() if r["model_provider"] == "novita"]
    if not with_provider:
        del row["model_provider"]
    row["use"] = "langchain_openai:ChatOpenAI"
    with pytest.raises(RenderRefused, match="models\\[0\\]"):
        _render(renderer, env, [row], tenant)
    # A row found by its class and address names the class; one with its provider may leave it out.
    if with_provider:
        del row["use"]
    else:
        row["use"] = "deerflow.models.patched_stepfun:PatchedChatStepFun"
    assert _render(renderer, env, [row], tenant)[row["name"]]["use"] == "deerflow.models.patched_stepfun:PatchedChatStepFun"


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
        ("openai", "OPENAI_API_KEY", {"when_thinking_disabled": {"base_url": "https://elsewhere.example.net/v1"}}, "when_thinking_disabled.base_url"),
        ("openai", "OPENAI_API_KEY", {"supports_thinking": True, "when_thinking_enabled": {"base_url": "https://elsewhere.example.net/v1"}}, "when_thinking_enabled.base_url"),
        ("gemini", "GEMINI_API_KEY", {"when_thinking_disabled": {"vertexai": True}}, "when_thinking_disabled.vertexai"),
        ("openai", "OPENAI_API_KEY", {"when_thinking_disabled": {"marker_url": "https://elsewhere.example.net"}}, "when_thinking_disabled.(key)"),
        ("deepseek", "DEEPSEEK_API_KEY", {"when_thinking_disabled": {"api_key": None}}, "when_thinking_disabled.api_key"),
        ("gemini", "GEMINI_API_KEY", {"reasoning": {"thinking": "optional", "effort": {"values": ["true"], "default": "true", "path": "vertexai"}}}, "reasoning.effort.path.vertexai"),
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


# Which settings move a request is a fact of the installed client classes, so
# it is found by building each class with each of its fields set and looking
# at the request it sends, never by a list of names. Every field that moves the
# address, the key or a proxy must then be refused wherever a row can put it.
SWEEP = "https://sweep.invalid/v1"
PROBES = (SWEEP, True, None, {"api_endpoint": SWEEP, "base_url": SWEEP, "proxy": SWEEP})
DECOYS = {"GOOGLE_API_KEY": "decoy-google", "GEMINI_API_KEY": "decoy-gemini", "OPENAI_API_KEY": "decoy-openai", "ANTHROPIC_API_KEY": "decoy-anthropic", "DEEPSEEK_API_KEY": "decoy-deepseek"}
AMBIENT = ("DEEPSEEK_API_BASE", "OPENAI_BASE_URL", "OPENAI_API_BASE", "ANTHROPIC_BASE_URL", "GOOGLE_GENAI_USE_VERTEXAI", "GOOGLE_APPLICATION_CREDENTIALS", "GOOGLE_CLOUD_PROJECT", "GOOGLE_CLOUD_LOCATION")
PROXIES = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")
CHANNELS = {
    "": lambda f, v: {f: v},
    "model_kwargs.": lambda f, v: {"model_kwargs": {f: v}},
    "when_thinking_enabled.": lambda f, v: {"supports_thinking": True, "when_thinking_enabled": {f: v}},
    "when_thinking_disabled.": lambda f, v: {"when_thinking_disabled": {f: v}},
    "when_thinking_enabled.model_kwargs.": lambda f, v: {"supports_thinking": True, "when_thinking_enabled": {"model_kwargs": {f: v}}},
    "when_thinking_disabled.model_kwargs.": lambda f, v: {"when_thinking_disabled": {"model_kwargs": {f: v}}},
    # The factory writes a requested effort at the contract's path.
    "reasoning.effort.path.": lambda f, v: {"reasoning": {"thinking": "optional", "effort": {"values": ["true"], "default": "true", "path": f}}},
    "reasoning.effort.path.model_kwargs.": lambda f, v: {"reasoning": {"thinking": "optional", "effort": {"values": ["true"], "default": "true", "path": f"model_kwargs.{f}"}}},
}
CATALOGUE = {}
for _provider in load_providers(None).providers.values():
    if _provider.key.settings:
        CATALOGUE.setdefault(_provider.use, _provider)


def _classes(provider):
    """The provider's class and DeerFlow's subclasses of it.

    A row names a subclass only where the provider has an address field; the
    factory may also choose one by model name (a Gemini model), so each is swept.
    """
    yield provider.use
    import deerflow.models

    for module in pkgutil.iter_modules(deerflow.models.__path__):
        importlib.import_module(f"deerflow.models.{module.name}")
    pending = [resolve_class(provider.use)]
    while pending:
        for sub in pending.pop().__subclasses__():
            pending.append(sub)
            if sub.__module__.startswith("deerflow.models."):
                yield f"{sub.__module__}:{sub.__qualname__}"


@pytest.fixture
def destination(monkeypatch, tmp_path):
    from deerflow.config.app_config import AppConfig
    from deerflow.config.sandbox_config import SandboxConfig
    from deerflow.models.factory import create_chat_model

    seen, reached = [], []

    def send(self, request, **kwargs):
        seen.append((request, sorted(str(k) for k, v in getattr(self, "_mounts", {}).items() if v is not None)))
        raise Sent

    def refuse(*args, **kwargs):
        reached.append(repr(args[1:2]))
        raise OSError("no network in this test")

    monkeypatch.setattr(httpx.Client, "send", send)
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: refuse(None, a[0]))
    for var in AMBIENT + PROXIES:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("CLOUDSDK_CONFIG", str(tmp_path))
    for var, value in DECOYS.items():
        monkeypatch.setenv(var, value)

    def where(row, thinking=False):
        """Where the first request goes: scheme, host, port, key headers, proxies, other connections."""
        seen.clear()
        reached.clear()
        try:
            config = AppConfig(sandbox=SandboxConfig(use="test"), models=[row])
            create_chat_model(name=row["name"], thinking_enabled=thinking, app_config=config, attach_tracing=False).invoke("test")
        except Sent:
            request, proxies = seen[0]
            keys = {h: request.headers.get(h) for h in HEADERS if request.headers.get(h)}
            return request.url.scheme, request.url.host, request.url.port, keys, proxies, list(reached)
        except Exception:  # noqa: BLE001 - a client that cannot be built or fails sends nothing
            pass
        return ("connected", list(reached)) if reached else None

    return where


def _movers(provider, use, where):
    model = provider.models[0].id if provider.models else "sample"
    row = dict(provider.settings(model, "row-key"), name="sweep", model=model, use=use)
    home = where(row)
    # Computed before the assert, so that a failure shows only whether each
    # key header holds the row's key, never what it holds.
    holds = {h: v in ("row-key", "Bearer row-key") for h, v in home[3].items()} if home and len(home) == 6 else {}
    assert holds and all(holds.values()), (use, holds)
    found = {}
    for field in sorted(get_names(use)):
        if field == "model_kwargs":
            continue  # the channel whose keys are each swept here as fields
        for value in PROBES:
            tries = [{**row, field: value}]
            if field in ModelConfig.model_fields:
                tries.append({**row, "model_kwargs": {field: value}})
            if any(where(t) not in (None, home) for t in tries):
                found.setdefault(field, value)
                break
    return found


def get_names(use):
    from langchain_core.utils.utils import get_pydantic_field_names

    return get_pydantic_field_names(resolve_class(use))


@pytest.mark.filterwarnings("ignore::UserWarning")  # the clients warn of every probe value
@pytest.mark.parametrize("use", sorted(CATALOGUE))
def test_no_setting_that_moves_a_request_is_taken_from_a_row(destination, use):
    provider = CATALOGUE[use]
    setting = provider.key.settings[0]
    taken = []
    for cls in _classes(provider):
        movers = _movers(provider, cls, destination)
        # The sweep sees a move: the provider's own address field, where it has one, moves the request.
        assert movers and (provider.address_field is None or provider.address_field in movers), (cls, sorted(movers))
        for field, value in movers.items():
            for place, put in CHANNELS.items():
                raw = {"name": "sweep", "display_name": "Sweep", "model": "sample", "model_provider": provider.id, "api_key": f"${setting}", **put(field, value)}
                if cls != provider.use and provider.address_field is not None:
                    raw["use"] = cls
                try:
                    _entry(raw, load_providers(None).providers)
                except ListFault as err:
                    if not str(err).startswith(f"{place}{field}: "):
                        taken.append((cls, place, field, str(err)))
                else:
                    taken.append((cls, place, field, "accepted"))
    assert not taken, "\n".join(map(repr, taken))
