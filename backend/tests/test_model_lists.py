"""Deployment lists resolve identically for startup and operator inspection."""

import ipaddress
import json
import os
import shutil
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import yaml
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from test_compose_operator_models import PROFILE, _base_environ

from app.connections import cli
from app.connections.store import ConnectionStore
from app.gateway.provider_keys.cipher import PREVIOUS_WRAPPING_KEY_ENV, WRAPPING_KEY_ENV, ProviderKeyCipher
from app.gateway.provider_keys.profile import ProfileRenderer, RenderRefused
from deerflow.persistence.company_models import CompanyModelEvent, CompanyModelKey
from deerflow.persistence.provider_keys import ProviderKeyRow


def row(name, **kwargs):
    return {"name": name, "display_name": name.title(), "model": name, "model_provider": "harbor", "api_key": "$HARBOR_ACCESS_KEY", **kwargs}


@pytest.fixture
def key_store(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'deerflow.db'}")
    ProviderKeyRow.__table__.create(engine)
    CompanyModelKey.__table__.create(engine)
    CompanyModelEvent.__table__.create(engine)
    store = ConnectionStore(sessionmaker(engine), None, None)
    monkeypatch.setattr(cli, "_load_service", lambda: SimpleNamespace(store=store, close=engine.dispose))
    yield store
    engine.dispose()


@pytest.fixture
def site(tmp_path, monkeypatch, key_store):
    root = tmp_path / "bundle"
    for d in ("gateway", "providers", "examples/product"):
        shutil.copytree(PROFILE / d, root / d)
    pack = root / "examples/product"
    template = yaml.safe_load((PROFILE / "config.yaml").read_text())
    template["product_pack"]["path"] = str(pack)
    (root / "config.yaml").write_text(yaml.safe_dump(template))
    shared = pack / "models/models.yaml"
    shared.write_text(yaml.safe_dump({"format": 2, "models": [row("blue"), row("gray"), row("gold")], "default": "gray", "try_again": {"not_answering": {"first": 3, "longest": 17}}}))
    tenant = tmp_path / "candidate.yaml"
    tenant.write_text(
        yaml.safe_dump(
            {
                "format": 2,
                "models": [row("gray", temperature=0.1), row("rose")],
                "leave_out": ["gold"],
                "default": "blue",
                "company_keys": {"first": True},
                "web_search": {"default": "standard"},
                "try_again": {"not_answering": {"longest": 22}},
            }
        )
    )
    env = _base_environ(HARTMESH_PROFILE_DIR=str(root), HARBOR_ACCESS_KEY="synthetic-value", DEER_FLOW_CONFIG_PATH=str(tmp_path / "config.yaml"))
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("HARTMESH_MODELS_FILE", raising=False)
    renderer = ProfileRenderer(root)
    (tmp_path / "config.yaml").write_text(renderer.render(env))
    return renderer, shared, tenant, env


def test_overlay_and_check(site, capsys):
    renderer, shared, tenant, env = site
    original = renderer.render(env)
    assert [r["name"] for r in yaml.safe_load(original)["models"]] == ["gray", "blue", "gold"]
    doc = yaml.safe_load(renderer.render(dict(env, HARTMESH_MODELS_FILE=str(tenant))))
    assert [r["name"] for r in doc["models"]] == ["blue", "gray", "rose"]
    assert doc["models"][1]["temperature"] == 0.1
    assert doc["model_policy"]["company_keys"] == dict(first=True, allowed=True)
    assert doc["model_policy"]["web_search"] == {"default": "standard"}
    assert cli.main(["models", "--check", str(tenant)]) == 0
    report = capsys.readouterr().out
    for text in ["replaces", "new", "gold", "rose", "HARBOR_ACCESS_KEY", "limit recognised", "not_answering", "22", "pack", "customer"]:
        assert text in report
    assert "synthetic-value" not in report
    assert renderer.render(env) == original


def test_search_report_uses_effective_config_and_fresh_database_without_probing(site, key_store, monkeypatch, capsys):
    from datetime import UTC, datetime

    from sqlalchemy import inspect, select
    from test_search_catalog import write

    from app.gateway.provider_keys import search_service
    from app.gateway.provider_keys.service import EFFECTIVE_CONFIG_NAME
    from deerflow.persistence.company_models import SearchChange

    renderer, shared, candidate, env = site
    write(shared.parent.parent)
    rendered = renderer.render(dict(env, HARTMESH_MODELS_FILE=str(candidate)))
    Path(env["DEER_FLOW_CONFIG_PATH"]).with_name(EFFECTIVE_CONFIG_NAME).write_text(rendered)
    monkeypatch.setenv("COAST_TOKEN", "synthetic-search-value")
    calls = []

    def report(session, config, environ, catalog):
        assert session.in_transaction()
        assert config == yaml.safe_load(rendered)
        assert environ["COAST_TOKEN"] == "synthetic-search-value"
        assert environ is not os.environ
        assert catalog.searches["coast"].name == "Coast"
        calls.append(True)
        if not inspect(session.connection()).has_table("web_search_changes"):
            return ["No stored choice"], []
        event = session.scalar(select(SearchChange))
        return [event.provider, event.source], ["Search key refused"]

    monkeypatch.setattr(search_service, "operator_report", report)
    assert cli.main(["models", "--check", str(candidate)]) == 0
    assert "web_search" not in json.loads(capsys.readouterr().out)
    assert not calls
    assert cli.main(["models"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["web_search"] == ["No stored choice"]
    assert result["failing"] == []
    with key_store.transaction(write=True) as session:
        SearchChange.__table__.create(session.connection())
        session.add(SearchChange(provider="coast", source="operator", occurred_at=datetime.now(UTC), actor="admin", actor_id="one", action="choose"))
    assert cli.main(["models"]) == 1
    reply = capsys.readouterr().out
    assert "synthetic-search-value" not in reply
    result = json.loads(reply)
    assert result["web_search"] == ["coast", "operator"]
    assert result["failing"] == ["Search key refused"]
    assert result["returncode"] == 1 and len(calls) == 2
    with key_store.transaction() as session:
        assert list(session.scalars(select(SearchChange.action))) == ["choose"]


def test_search_and_model_failures_are_both_reported(site, monkeypatch, capsys):
    from app.gateway.provider_keys import search_service

    _, _, _, env = site
    path = Path(env["DEER_FLOW_CONFIG_PATH"])
    config = yaml.safe_load(path.read_text())
    config["models"] = []
    path.write_text(yaml.safe_dump(config))
    monkeypatch.setattr(search_service, "operator_report", lambda *args: (["No reply"], ["Search unavailable"]))
    assert cli.main(["models"]) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["web_search"] == ["No reply"]
    assert set(result["failing"]) == {"no model can answer", "Search unavailable"}


BUILT_IN = "Built-in search · builtin"
OLD_KEY = "synthetic-saved-search-key-0001"


@pytest.fixture
def no_search_keys(monkeypatch):
    from deerflow.config.search_catalog import carried

    for item in carried().values():
        for setting in item.key.settings:
            monkeypatch.delenv(setting, raising=False)


def _searches(capsys, status=0):
    assert cli.main(["models"]) == status
    reply = capsys.readouterr().out
    for value in (OLD_KEY, "synthetic-environment-key"):
        assert value not in reply
    return json.loads(reply)


def _saved_search_key(key_store, monkeypatch, sealed_with="w" * 44):
    from datetime import UTC, datetime

    monkeypatch.setenv(WRAPPING_KEY_ENV, "w" * 44)
    with key_store.transaction(write=True) as session:
        sealed = ProviderKeyCipher(sealed_with).wrap("TAVILY_API_KEY", OLD_KEY)
        session.add(ProviderKeyRow(variable="TAVILY_API_KEY", ciphertext=sealed, changed_at=datetime.now(UTC), changed_by="Admin"))


_GIVE_IT = "Give the secret the key was saved under, and the next Gateway start moves it"


@pytest.mark.parametrize(
    "sealed_with, secret, previous, reason",
    [
        ("w" * 44, "w" * 44, None, "the Gateway moves it when it starts; if it could not, its log says why"),
        ("v" * 44, "w" * 44, None, "no secret given opens it"),
        ("w" * 44, None, None, f"{WRAPPING_KEY_ENV} is not set, and the Gateway start after it is set moves it"),
        ("w" * 44, "w" * 31, None, f"{WRAPPING_KEY_ENV} is shorter than 32 characters. {_GIVE_IT}"),
        ("w" * 44, "n" * 44, "w" * 31, f"{PREVIOUS_WRAPPING_KEY_ENV} is shorter than 32 characters. {_GIVE_IT}"),
        ("w" * 44, "n" * 31, "w" * 31, f"{WRAPPING_KEY_ENV} and {PREVIOUS_WRAPPING_KEY_ENV} are shorter than 32 characters. {_GIVE_IT}"),
        (
            "w" * 44,
            None,
            "w" * 31,
            f"{WRAPPING_KEY_ENV} is not set, and {PREVIOUS_WRAPPING_KEY_ENV} is shorter than 32 characters. Give the secret the key was saved under as {WRAPPING_KEY_ENV}, and the next Gateway start moves it",
        ),
    ],
    ids=["before-the-start-or-after-a-failed-import", "another-secret", "no-secret", "short-secret", "short-previous", "both-short", "no-secret-and-short-previous"],
)
def test_a_search_key_left_in_the_old_store_is_named_and_hides_the_environments(site, key_store, no_search_keys, monkeypatch, capsys, sealed_with, secret, previous, reason):
    _saved_search_key(key_store, monkeypatch, sealed_with)
    for name, value in ((WRAPPING_KEY_ENV, secret), (PREVIOUS_WRAPPING_KEY_ENV, previous)):
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)
    monkeypatch.setenv("TAVILY_API_KEY", "synthetic-environment-key")
    result = _searches(capsys)
    assert result["web_search"] == [f"{BUILT_IN} · chosen", f"Not moved: the search key saved for TAVILY_API_KEY: {reason}. No search uses it or that setting until then."]
    assert result["failing"] == []


def test_searches_from_every_source_are_listed_with_the_one_chosen(site, key_store, no_search_keys, monkeypatch, capsys):
    import asyncio
    from datetime import UTC, datetime

    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.gateway.provider_keys import company, search_keys
    from deerflow.config.search_catalog import carried
    from deerflow.persistence.company_models import SearchChange, SearchHealth

    monkeypatch.setenv(WRAPPING_KEY_ENV, "w" * 44)
    monkeypatch.setenv("EXA_API_KEY", "synthetic-environment-key")
    with key_store.transaction(write=True) as session:
        for table in (SearchChange, SearchHealth):
            table.__table__.create(session.connection())
        path = session.get_bind().url.database

    async def add():
        engine = create_async_engine(f"sqlite+aiosqlite:///{path}")
        actor = company.Actor("one", "Admin")
        await search_keys.add(async_sessionmaker(engine, expire_on_commit=False), actor, "tavily", search_keys.destination(carried()["tavily"]), OLD_KEY, version=0)
        await engine.dispose()

    asyncio.run(add())
    result = _searches(capsys)
    lines = result["web_search"]
    assert [line.split(" · ")[:2] for line in lines] == [["Built-in search", "builtin"], ["Tavily", "company"], ["Exa", "provider"]]
    assert [line for line in lines if "chosen" in line] == [lines[1]]
    assert all("limit not recognised" in line for line in lines[1:]) and "limit" not in lines[0]
    now = datetime.now(UTC)
    with key_store.transaction(write=True) as session:
        session.add(SearchHealth(source="builtin", generation="local", kind="not_answering", since=now, checked=now, wait=5))
    result = _searches(capsys, status=1)
    assert result["failing"] == result["web_search"][:1]
    assert "not answering since" in result["failing"][0]


@pytest.mark.parametrize(
    "fault",
    [
        {"default": "marker"},
        {"leave_out": ["marker"]},
        {"leave_out": ["gray"]},
        {"models": [row("marker", api_key="$DATABASE_URL")]},
        {"models": [row("marker", model_provider="marker")]},
        {"models": [row("marker"), row("marker")]},
        {"try_again": {"refused": {"first": 0}}},
        {"try_again": {"gone": {"longest": 1441}}},
        {"try_again": {"gone": {"first": 61}}},
        {"try_again": {"gone": {"first": True}}},
        {"marker": "marker"},
        {"models": [row("marker", extra_body={"text": "$DATABASE_URL"})]},
    ],
)
def test_render_and_check_refuse_at_location(site, fault, capsys):
    renderer, shared, tenant, env = site
    tenant.write_text(yaml.safe_dump({"format": 2, **fault}))
    with pytest.raises(RenderRefused) as err:
        renderer.render(dict(env, HARTMESH_MODELS_FILE=str(tenant)))
    assert "customer" in str(err.value) and "marker" not in str(err.value)
    assert cli.main(["models", "--check", str(tenant)]) == 1
    report = capsys.readouterr().out
    assert "customer" in report and "marker" not in report and "synthetic-value" not in report


@pytest.mark.parametrize("key", ["leave_out", "company_keys"])
def test_shared_forbids_local_settings(site, key, capsys):
    renderer, shared, tenant, env = site
    shared.write_text(yaml.safe_dump({"format": 2, key: []}))
    with pytest.raises(RenderRefused, match="pack"):
        renderer.render(env)
    assert cli.main(["models", "--check", str(tenant)]) == 1
    assert "pack" in capsys.readouterr().out


def test_empty_default_and_legacy_file(site, monkeypatch, capsys):
    renderer, shared, tenant, env = site
    shared.write_text(yaml.safe_dump({"format": 2, "models": [row("blue"), row("gray", api_key="$ORCHARD_ACCESS_KEY", model_provider="orchard")], "default": "gray"}))
    doc = yaml.safe_load(renderer.render(env))
    assert [r["name"] for r in doc["models"]] == ["blue"]

    config = Path(env["DEER_FLOW_CONFIG_PATH"])
    config.write_text(renderer.render(env))
    assert cli.main(["models"]) == 0
    out = capsys.readouterr().out
    assert "left out: ORCHARD_ACCESS_KEY is not set" in out and "blue" in out
    legacy = row("green", use="langchain_openai:ChatOpenAI", base_url="https://harbor.example.com/v1")
    del legacy["model_provider"]
    tenant.write_text(yaml.safe_dump({"models": [legacy]}))
    config.write_text(renderer.render(dict(env, HARTMESH_MODELS_FILE=str(tenant))))
    assert yaml.safe_load(config.read_text())["models"] == [dict(legacy, model_provider="harbor")]
    monkeypatch.setenv("HARTMESH_MODELS_FILE", str(tenant))
    assert cli.main(["models"]) == 0
    assert "earlier form" in capsys.readouterr().out
    tenant.write_text(yaml.safe_dump({"format": 2, "models": [legacy]}))
    assert cli.main(["models", "--check", str(tenant)]) == 0
    assert "blue" in capsys.readouterr().out


def remote(monkeypatch, answer):
    """Answer every outgoing listing in-process, through the public-only transport."""
    calls = []

    async def reply(self, request):
        calls.append(request)
        return answer(request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", reply)
    monkeypatch.setattr("deerflow.mcp.personal_network.resolve_host_addresses", lambda host: [ipaddress.ip_address("93.184.216.34")])
    return calls


def test_reach(site, monkeypatch, capsys):
    calls = remote(monkeypatch, lambda request: httpx.Response(200, json={"data": [{"id": "sail"}, {"id": "synthetic-value"}]}))
    assert cli.main(["models", "reach", "DATABASE_URL"]) == 1
    assert not calls
    assert cli.main(["models", "reach", "HARBOR_ACCESS_KEY"]) == 0
    # The public-only transport pins the checked address and keeps the host.
    assert len(calls) == 1 and calls[0].headers["Host"] == "harbor.example.com" and calls[0].url.path == "/v1/models"
    assert calls[0].headers["Authorization"] == "Bearer synthetic-value"
    report = capsys.readouterr().out
    assert "sail" in report and "synthetic-value" not in report


def _listed(site, monkeypatch, capsys, provider, setting, answer):
    renderer, shared, _, env = site
    shared.write_text(yaml.safe_dump({"format": 2, "models": [row("one", model_provider=provider, api_key="$" + setting)]}))
    monkeypatch.setenv(setting, "synthetic-key")
    Path(env["DEER_FLOW_CONFIG_PATH"]).write_text(renderer.render(dict(env, **{setting: "synthetic-key"})))
    calls = remote(monkeypatch, answer)
    assert cli.main(["models", "reach", setting]) == 0
    return calls, json.loads(capsys.readouterr().out)["models"][provider]


def test_reach_follows_every_page(site, monkeypatch, capsys):
    def answer(request):
        if "after_id" in request.url.params:
            return httpx.Response(200, json={"data": [{"id": "third"}], "has_more": False})
        return httpx.Response(200, json={"data": [{"id": "first"}, {"id": "second"}], "has_more": True, "last_id": "second"})

    calls, listed = _listed(site, monkeypatch, capsys, "anthropic", "ANTHROPIC_API_KEY", answer)
    assert len(calls) == 2 and calls[0].headers["x-api-key"] == "synthetic-key"
    assert listed == ["first", "second", "third"]


def test_reach_prints_gemini_identifiers_as_a_list_takes_them(site, monkeypatch, capsys):
    def answer(request):
        if "pageToken" in request.url.params:
            return httpx.Response(200, json={"models": [{"name": "models/sample-pro"}]})
        return httpx.Response(200, json={"models": [{"name": "models/sample-flash"}], "nextPageToken": "next"})

    calls, listed = _listed(site, monkeypatch, capsys, "gemini", "GEMINI_API_KEY", answer)
    assert len(calls) == 2 and calls[0].headers["x-goog-api-key"] == "synthetic-key"
    assert listed == ["sample-flash", "sample-pro"]


def test_reach_does_not_send_to_pending_address(site, monkeypatch):
    _, shared, _, _ = site
    provider = shared.parent / "providers/harbor.json"
    provider.write_text(provider.read_text().replace("https://harbor.example.com/v1", "https://alternate.example.com/v1"))
    calls = remote(monkeypatch, lambda request: pytest.fail("unexpected request"))
    assert cli.main(["models", "reach", "HARBOR_ACCESS_KEY"]) == 1
    assert not calls


def test_omitted_backup_does_not_block_start(site):
    renderer, shared, _, env = site
    shared.write_text(yaml.safe_dump({"format": 2, "models": [row("blue", fallbacks=["gray"]), row("gray", model_provider="orchard", api_key="$ORCHARD_ACCESS_KEY")]}))
    doc = yaml.safe_load(renderer.render(env))
    assert doc["models"][0]["fallbacks"] == []


def test_a_list_row_that_still_names_fallbacks_is_said_in_one_line(site, capsys):
    renderer, shared, tenant, env = site
    shared.write_text(yaml.safe_dump({"format": 2, "models": [row("blue"), row("gray", fallbacks=["blue"]), row("gold")]}))
    Path(env["DEER_FLOW_CONFIG_PATH"]).write_text(renderer.render(env))
    tenant.write_text(yaml.safe_dump({"format": 2, "models": [row("rose", fallbacks=["blue"])]}))

    assert cli.main(["models", "--check", str(tenant)]) == 0
    report = json.loads(capsys.readouterr().out)
    # The pack's row in the running lists, and both rows in the candidate.
    assert [line.split(":")[0] for line in report["running"] if "fallbacks" in line] == ["gray"]
    candidate = [line for line in report["candidate"] if "fallbacks" in line]
    assert [line.split(":")[0] for line in candidate] == ["gray", "rose"]


def test_bundle_rows_keep_their_settings(site):
    renderer, shared, _, env = site
    shared.unlink()
    keys = {}
    expected = []
    for f in sorted((PROFILE / "providers/models").glob("*.yaml")):
        fragment = yaml.safe_load(f.read_text())
        keys[fragment["env"]] = "demo"
        expected.extend(fragment["models"])
    active = yaml.safe_load(renderer.render({**env, **keys}))["models"]
    assert active == expected
    assert all(row["model_provider"] for row in active)


@pytest.mark.parametrize("seed,readable", [(None, True), ("seed-value", True), ("seed-value", False)])
def test_command_uses_stored_settings_without_applying_them(site, key_store, monkeypatch, capsys, seed, readable):
    renderer, shared, candidate, env = site
    name = "OPENAI_API_KEY"
    secret = "a" * 40
    saved = "saved-value"
    monkeypatch.setenv(WRAPPING_KEY_ENV, secret)
    if seed:
        monkeypatch.setenv(name, seed)
    else:
        monkeypatch.delenv(name, raising=False)
    with key_store.transaction(write=True) as db:
        db.add(ProviderKeyRow(variable=name, ciphertext=ProviderKeyCipher(secret if readable else "b" * 40).wrap(name, saved), changed_by="operator"))
    data = {"format": 2, "models": [row("model", model_provider="openai", api_key="$OPENAI_API_KEY")]}
    shared.write_text(yaml.safe_dump(data))
    candidate.write_text("format: 2\n")
    path = Path(env["DEER_FLOW_CONFIG_PATH"])
    path.write_text(renderer.render(dict(env, OPENAI_API_KEY=saved if readable else "")))
    calls = remote(monkeypatch, lambda request: httpx.Response(200, json={"data": [{"id": "sample"}, {"id": saved}]}))

    def headers():
        return [c.headers["Authorization"] for c in calls]

    assert cli.main(["models", "--check", str(candidate)]) == 0
    out = capsys.readouterr().out
    result = json.loads(out)
    assert result["candidate"][1] == result["running"][1] == ("default: model" if readable else "default: none")
    assert cli.main(["models", "reach", name]) == (0 if readable else 1)
    assert headers() == (["Bearer " + saved] if readable else [])
    out += capsys.readouterr().out
    assert saved not in out and "seed-value" not in out
    assert os.environ.get(name) == seed
    if seed:
        legacy = {"models": [{"name": "plain", "model": "plain", "use": "langchain_openai:ChatOpenAI", "api_key": "$OPENAI_API_KEY"}]}
        candidate.write_text(yaml.safe_dump(legacy))
        path.write_text(renderer.render(dict(env, OPENAI_API_KEY=seed, HARTMESH_MODELS_FILE=str(candidate))))
        assert cli.main(["models", "reach", name]) == 0
        assert headers()[-1] == "Bearer " + seed


def test_native_sdk_address_on_migration(site, monkeypatch, capsys):
    renderer, shared, candidate, env = site
    legacy = {"name": "plain", "display_name": "Plain", "model": "plain", "use": "langchain_anthropic:ChatAnthropic", "api_key": "$ANTHROPIC_API_KEY"}
    monkeypatch.setenv("ANTHROPIC_API_KEY", "synthetic")
    candidate.write_text(yaml.safe_dump({"models": [legacy]}))
    env = dict(env, HARTMESH_MODELS_FILE=str(candidate), ANTHROPIC_API_KEY="synthetic")
    assert yaml.safe_load(renderer.render(env))["models"] == [dict(legacy, model_provider="anthropic")]
    candidate.write_text("format: 2\n" + candidate.read_text())
    assert cli.main(["models", "--check", str(candidate)]) == 0
    preview = json.loads(capsys.readouterr().out)["candidate"]
    assert any("blue" in line for line in preview) and any("plain" in line for line in preview)
    candidate.write_text(yaml.safe_dump({"format": 2, "models": [dict(legacy, base_url="https://other.example.com")]}))
    with pytest.raises(RenderRefused, match="no model provider has this class and address"):
        renderer.render(env)


def test_preview_from_separate_process(site, key_store, tmp_path):
    import subprocess
    import sys

    renderer, shared, candidate, env = site
    secret = "x" * 40
    with key_store.transaction(write=True) as db:
        db.add(ProviderKeyRow(variable="OPENAI_API_KEY", ciphertext=ProviderKeyCipher(secret).wrap("OPENAI_API_KEY", "local-test-value"), changed_by="operator"))
    shared.write_text(yaml.safe_dump({"format": 2, "models": [row("unique", model_provider="openai", api_key="$OPENAI_API_KEY")]}))
    candidate.write_text("format: 2\n")
    config = yaml.safe_load(renderer.render(env))
    config["database"] = {"backend": "sqlite", "sqlite_dir": str(tmp_path)}
    Path(env["DEER_FLOW_CONFIG_PATH"]).write_text(yaml.safe_dump(config))
    process_env = dict(os.environ, **env)
    process_env[WRAPPING_KEY_ENV] = secret
    process_env.pop("OPENAI_API_KEY", None)
    process = subprocess.run([sys.executable, "-m", "app.connections.cli", "models", "--check", str(candidate)], text=True, capture_output=True, env=process_env, timeout=60)
    assert process.returncode == 0, process
    assert "default: unique" in json.loads(process.stdout)["candidate"]
    assert "local-test-value" not in process.stdout + process.stderr


@pytest.mark.parametrize("key_field", ["api_key", "gemini_api_key", "google_api_key"])
def test_legacy_native_key_fields(site, key_field):
    renderer, _, candidate, env = site
    model = {"use": "langchain_google_genai:ChatGoogleGenerativeAI", "name": "native", "model": "native", key_field: "$GEMINI_API_KEY"}
    env = dict(env, HARTMESH_MODELS_FILE=str(candidate), GEMINI_API_KEY="synthetic")
    for fields in ({}, {"format": 2}):
        candidate.write_text(yaml.safe_dump({"models": [model], **fields}))
        doc = yaml.safe_load(renderer.render(env))
        row = next(r for r in doc["model_policy"]["rows"] if r["name"] == "native")
        assert row["setting"] == "GEMINI_API_KEY"
        assert row["provider"] == "gemini"


def test_command_lists_company_key_labels(site, key_store, monkeypatch, capsys):
    from datetime import UTC, datetime

    monkeypatch.delenv(WRAPPING_KEY_ENV, raising=False)
    with key_store.transaction(write=True) as session:
        session.add(
            CompanyModelKey(id="one", provider="openai", address="https://api.openai.com/v1", ciphertext="wrapped-data", last_four="abcd", added_at=datetime.now(UTC), added_by_id="one", added_by="admin", models=[], first=False, version=1)
        )
    assert cli.main(["models"]) == 0
    report = capsys.readouterr().out
    assert WRAPPING_KEY_ENV in report and "openai" in report and "abcd" in report and "wrapped-data" not in report


EFFORT = {"thinking": "optional", "effort": {"values": ["low"], "path": "extra_body.thinking.effort"}}


@pytest.mark.parametrize(
    "fields,field,rule",
    [
        ({"supports_vision": "marker-value"}, "supports_vision", "bool_parsing"),
        ({"context_window": "marker-value"}, "context_window", "int_parsing"),
        ({"reasoning": {"thinking": "optional", "effort": {"values": ["low"], "path": "extra_body.marker"}}, "when_thinking_enabled": {"reasoning_effort": "low"}}, "(entry)", "conflicts with reasoning.effort.path"),
        ({"supports_thinking": True, "reasoning": {"thinking": "unsupported"}}, "(entry)", "value_error"),
        ({"display_name": " marker-value"}, "display_name", "expected a name"),
        *(({"reasoning": EFFORT, "when_thinking_enabled": {"extra_body": {"thinking": {"effort": value}}}}, "(entry)", "value_error") for value in ("marker\nvalue", "marker\\value", "marker'value", {"markerkey": 1}, ["marker"])),
        ({"reasoning": {**EFFORT, "effort": {"values": ["low"], "path": "extra_body"}}}, "reasoning", "the effort path must name a key inside a mapping"),
        ({"reasoning": EFFORT, "extra_body": {"thinking": {"effort": "marker"}}}, "(entry)", "profile-level sets an effort that is not one of"),
        ({"use": "marker_module:MarkerChat"}, "use", "not an installed client class"),
        ({"marker-sk_key": "marker-literal"}, "(key)", "a credential is given only as the row's api_key"),
        ({"markertop": {"x_token": "marker-literal"}}, "(key)", "a credential is given only as the row's api_key"),
        ({"extra_body": {"marker": "$OTHER_SETTING"}}, "extra_body", "a setting may be named only in api_key"),
        ({"markerfield": "$OTHER_SETTING"}, "(key)", "a setting may be named only in api_key"),
    ],
)
def test_a_wrong_field_is_named_with_its_rule(site, capsys, fields, field, rule):
    renderer, _, tenant, env = site
    tenant.write_text(yaml.safe_dump({"format": 2, "models": [row("sample", **fields)]}))
    with pytest.raises(RenderRefused) as err:
        renderer.render(dict(env, HARTMESH_MODELS_FILE=str(tenant)))
    (line,) = str(err.value).splitlines()
    assert line.startswith("customer models.yaml: models[0]: " + field) and rule in line
    assert "marker" not in line and "invalid model" not in line
    assert cli.main(["models", "--check", str(tenant)]) == 1
    report = capsys.readouterr().out
    assert field in report and rule in report and "marker" not in report


def test_a_default_left_out_is_said(site, monkeypatch, capsys):
    renderer, shared, tenant, env = site
    shared.write_text(yaml.safe_dump({"format": 2, "models": [row("blue"), row("gray", api_key="$ORCHARD_ACCESS_KEY", model_provider="orchard")], "default": "gray"}))
    said = "the lists' default gray is left out (ORCHARD_ACCESS_KEY is not set); blue is the default in its place"
    Path(env["DEER_FLOW_CONFIG_PATH"]).write_text(renderer.render(env))
    assert cli.main(["models"]) == 0
    assert said in json.loads(capsys.readouterr().out)["running"]
    shared.write_text(yaml.safe_dump({"format": 2, "models": [row("blue"), row("gray", api_key="$ORCHARD_ACCESS_KEY", model_provider="orchard")]}))
    Path(env["DEER_FLOW_CONFIG_PATH"]).write_text(renderer.render(env))
    tenant.write_text(yaml.safe_dump({"format": 2, "default": "gray"}))
    assert cli.main(["models", "--check", str(tenant)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert said in report["candidate"] and not any("left out;" in line or "is left out (" in line for line in report["running"])


PROVIDER_KEYS_CLOSED = "Provider keys: changes unavailable while the customer file is installed"


@pytest.mark.parametrize(
    "customer,closed",
    [
        ({"models": [{"name": "green", "model": "green", "use": "langchain_openai:ChatOpenAI", "base_url": "https://harbor.example.com/v1", "api_key": "$HARBOR_ACCESS_KEY"}]}, True),
        ({"format": 2, "models": [row("rose")], "company_keys": {"allowed": False}}, True),
        ({"format": 2, "models": [row("rose")]}, False),
    ],
    ids=["earlier-form", "keys-not-allowed", "keys-allowed"],
)
def test_provider_keys_are_said_closed_only_when_company_keys_are_not_allowed(site, monkeypatch, capsys, customer, closed):
    renderer, _, tenant, env = site
    tenant.write_text(yaml.safe_dump(customer))
    Path(env["DEER_FLOW_CONFIG_PATH"]).write_text(renderer.render(dict(env, HARTMESH_MODELS_FILE=str(tenant))))
    monkeypatch.setenv("HARTMESH_MODELS_FILE", str(tenant))
    assert cli.main(["models"]) == 0
    assert (PROVIDER_KEYS_CLOSED in json.loads(capsys.readouterr().out)["running"]) is closed


def test_a_schema_field_named_like_an_address_is_kept(site):
    renderer, _, tenant, env = site
    tenant.write_text(yaml.safe_dump({"format": 2, "models": [row("public", endpoint_policy="public")]}))
    doc = yaml.safe_load(renderer.render(dict(env, HARTMESH_MODELS_FILE=str(tenant))))
    assert next(r for r in doc["models"] if r["name"] == "public")["endpoint_policy"] == "public"


def test_a_versioned_file_without_models_needs_a_list_under_it(site, capsys):
    renderer, shared, tenant, env = site
    shared.unlink()
    tenant.write_text("format: 2\ndefault: sample\n")
    with pytest.raises(RenderRefused) as err:
        renderer.render(dict(env, HARTMESH_MODELS_FILE=str(tenant)))
    assert "customer models.yaml: models: neither this file nor the pack's list has models" in str(err.value)
    assert cli.main(["models", "--check", str(tenant)]) == 1
    assert "neither this file nor the pack's list has models" in capsys.readouterr().out
    tenant.write_text("format: 2\nmodels: []\n")
    doc = yaml.safe_load(renderer.render(dict(env, HARTMESH_MODELS_FILE=str(tenant))))
    assert doc["models"] == [] and doc["model_policy"]["default"] is None
