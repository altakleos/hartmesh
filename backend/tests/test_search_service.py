import json
from dataclasses import replace
from types import SimpleNamespace

import pytest
import pytest_asyncio
from test_search_catalog import COMPOSE, write
from test_web_search_keys import AUTHOR
from test_web_search_keys import store as store

from app.gateway.provider_keys import company, search_service
from deerflow.community.search_runtime import SearchResult
from deerflow.config.search_catalog import load_searches
from deerflow.config.tool_config import ToolConfig
from deerflow.persistence.company_models import CompanyModelCheck, SearchHealth
from deerflow.persistence.provider_keys import ProviderKeyRow

PICTURE = COMPOSE / "examples/product/models/providers/harbor.png"


@pytest_asyncio.fixture
async def env(store, monkeypatch):
    async with store.kw["bind"].begin() as db:
        for table in (CompanyModelCheck.__table__, SearchHealth.__table__, ProviderKeyRow.__table__):
            await db.run_sync(table.create)
    catalog = load_searches(None, True)
    config = SimpleNamespace(model_policy={}, get_builtin_search_tool=lambda name: ToolConfig(name=name, group="web", use="local", base_url="http://custom.invalid"))
    e = SimpleNamespace(store=store, catalog=catalog, config=config, environ={}, calls=[], result=SearchResult("ok"))

    async def probe(tool, *, classify):
        e.calls.append(tool)
        return e.result

    monkeypatch.setattr(search_service, "check_search", probe)
    return e


async def start(e):
    s = search_service.SearchService(e.store, e.config, e.catalog, e.environ)
    await s.refresh()
    return s


@pytest.mark.asyncio
async def test_default_then_manual_choice_survives_restart_without_showing_a_key(env):
    env.environ.update(EXA_API_KEY="operator-test", TAVILY_API_KEY="another-test")
    service = await start(env)
    assert (await service.describe())["chosen"] == "provider:tavily"
    env.config.model_policy["web_search"] = {"default": "exa"}
    service = await start(env)
    assert (await service.describe())["chosen"] == "provider:exa"
    data = await service.change(AUTHOR, "choose", "builtin", 0)
    assert data["chosen"] == "builtin"
    assert data["by"] == AUTHOR.label
    assert "operator-test" not in json.dumps(data)
    assert (await (await start(env)).describe())["chosen"] == "builtin"
    with pytest.raises(company.Conflict, match="stale"):
        await service.change(AUTHOR, "choose", "provider:exa", 0)


@pytest.mark.asyncio
async def test_unverified_entry_allows_maintenance_but_blocks_new_setup(env):
    secret = "example-company-key-1234"
    env.catalog.verification = False
    service = await start(env)
    assert not (await service.describe())["offers"]
    with pytest.raises(company.Conflict):
        await service.change(AUTHOR, "add", "exa", 0, secret)
    assert not env.calls
    env.catalog.verification = True
    result = await service.change(AUTHOR, "add", "exa", 0, secret)
    assert result["chosen"] == "company:exa"
    assert secret not in json.dumps(result)
    assert result["rows"][-1]["last_four"] == "1234"
    env.catalog.verification = False
    service = await start(env)
    selected, _, _ = await service.resolve("web_search")
    assert selected.model_extra["api_key"].get_secret_value() == secret
    assert (await service.resolve("image_search"))[0] is None
    assert (await service.resolve("web_fetch"))[0].name == "web_fetch"
    result = await service.change(AUTHOR, "replace", "company:exa", result["version"], "short")
    assert result["rows"][-1]["last_four"] is None
    assert result["after_removal"] == "builtin"
    result = await service.change(AUTHOR, "remove", "company:exa", result["version"])
    assert result["chosen"] == "builtin"
    assert len(result["rows"]) == 1


@pytest.mark.asyncio
async def test_locked_installation_cannot_probe_or_add(env):
    env.config.model_policy = {"company_keys": {"allowed": False}}
    service = await start(env)
    data = await service.describe()
    assert data["provider_keeps_keys"]
    assert not data["offers"]
    with pytest.raises(company.Conflict):
        await service.change(AUTHOR, "add", "exa", 0, "dummy")
    assert not env.calls


@pytest.mark.asyncio
@pytest.mark.parametrize("result,code", [(SearchResult("limit", 429, "limit_reached"), "at_limit"), (SearchResult("refused", 401, "key_refused"), "key_refused"), (SearchResult("no_answer"), "slow")])
async def test_failed_probe_never_installs_a_key(env, result, code):
    service = await start(env)
    env.result = result
    with pytest.raises(company.Conflict, match=code):
        await service.change(AUTHOR, "add", "exa", 0, "dummy")
    assert len(env.calls) == 1
    assert (await service.describe())["version"] == 0


@pytest.mark.asyncio
async def test_confirmed_limit_parks_key_but_never_stops_builtin(env):
    env.environ.update(TAVILY_API_KEY="operator-test")
    service = await start(env)
    chosen, record, _ = await service.resolve("web_search")
    assert chosen
    env.result = SearchResult("limit", 429, "limit_reached")
    await record(False, env.result)
    await service.health.drain()
    data = await service.describe()
    assert data["rows"][-1]["state"] == "at_limit"
    assert data["chosen"] == "provider:tavily"
    assert (await service.resolve("web_search"))[0] is None
    env.result = SearchResult("server")
    await record(True, env.result)
    await service.health.drain()
    assert (await service.describe())["rows"][0]["state"] == "not_answering"
    assert env.calls[-1].model_extra["base_url"] == "http://custom.invalid"
    env.environ["TAVILY_API_KEY"] = "new-value"
    service = await start(env)
    assert (await service.describe())["rows"][-1]["state"] == "working"
    assert (await service.resolve("web_search"))[0] is not None


@pytest.mark.asyncio
@pytest.mark.parametrize("result,word", [(SearchResult("refused", 403, "key_refused"), "refused"), (SearchResult("limit", 429, "limit_reached"), "at limit")])
async def test_command_and_gateway_agree_on_failing_key_and_never_show_its_value(env, result, word):
    from sqlalchemy.orm import Session

    env.environ.update(TAVILY_API_KEY="synthetic-only")
    service = await start(env)
    _, record, _ = await service.resolve("web_search")
    env.result = result
    await record(False, env.result)
    await service.health.drain()
    async with env.store.kw["bind"].connect() as db:

        def report(conn):
            with Session(conn) as session:
                return search_service.operator_report(session, {}, env.environ, env.catalog)

        lines, failing = await db.run_sync(report)
        assert len(failing) == 1
        assert any("Tavily" in line and "chosen" in line and word in line and "since" in line for line in lines)
        assert any("limit not recognised" in line for line in lines)
        assert "synthetic-only" not in repr((lines, failing))
        env.environ["TAVILY_API_KEY"] = "rotated"
        _, failing = await db.run_sync(report)
        assert not failing


@pytest.mark.asyncio
async def test_never_send_invalid_or_empty_values_and_limit_checks(env):
    service = await start(env)
    for key in ("", "two tokens", "a\nb", "a" * 4097):
        with pytest.raises(company.Conflict, match="invalid_key"):
            await service.change(AUTHOR, "add", "exa", 0, key)
    assert not env.calls
    env.result = SearchResult("refused", 401, "key_refused")
    for _ in range(5):
        with pytest.raises(company.Conflict, match="key_refused"):
            await service.change(AUTHOR, "add", "exa", 0, "dummy")
    with pytest.raises(company.Conflict, match="too_many"):
        await service.change(AUTHOR, "add", "exa", 0, "dummy")
    assert len(env.calls) == 5


@pytest.mark.asyncio
async def test_changed_adapter_cannot_reuse_a_stored_key(env):
    service = await start(env)
    await service.change(AUTHOR, "add", "exa", 0, "example")
    item = env.catalog.searches["exa"]
    env.catalog.searches["exa"] = item.model_copy(update={"tools": env.catalog.searches["serper"].tools})
    service = await start(env)
    assert (await service.resolve("web_search"))[0] is None
    assert (await service.describe())["rows"][-1]["state"] == "needs_replacing"


@pytest.mark.asyncio
async def test_earlier_form_keeps_saved_credentials_inactive(env):
    service = await start(env)
    await service.change(AUTHOR, "add", "exa", 0, "example")
    env.config.model_policy = {"mode": "earlier form"}
    service = await start(env)
    assert (await service.describe())["chosen"] == "builtin"
    assert (await service.resolve("web_search"))[0] is None


@pytest.mark.asyncio
async def test_failed_reload_never_continues_using_removed_key(env, monkeypatch):
    service = await start(env)
    saved = await service.change(AUTHOR, "add", "exa", 0, "example")

    async def unavailable(*args):
        raise RuntimeError("unavailable")

    with monkeypatch.context() as m:
        m.setattr(service.health, "load", unavailable)
        with pytest.raises(RuntimeError):
            await service.change(AUTHOR, "remove", "company:exa", saved["version"])
        assert (await service.resolve("web_search"))[0] is None
    assert (await service.describe())["chosen"] == "builtin"
    assert len((await service.describe())["rows"]) == 1


@pytest.mark.asyncio
async def test_provider_outage_survives_selection_without_secret(env, monkeypatch):
    monkeypatch.setattr(search_service.key_states, "_digest_keys", lambda _: None)
    env.environ.update(TAVILY_API_KEY="operator-test")
    service = await start(env)
    _, record, _ = await service.resolve("web_search")
    env.result = SearchResult("limit", 429, "limit_reached")
    await record(False, env.result)
    await service.health.drain()
    result = await service.change(AUTHOR, "choose", "builtin", 0)
    assert result["rows"][-1]["state"] == "at_limit"


@pytest.mark.asyncio
async def test_registration_is_scoped_to_gateway_and_attention_tracks_chosen_search(env, monkeypatch):
    from contextlib import AsyncExitStack

    from deerflow.community import search_runtime

    app = SimpleNamespace(state=SimpleNamespace())
    env.config.product_pack = SimpleNamespace(path=None, model_verification=False)
    monkeypatch.setenv("TAVILY_API_KEY", "example")
    monkeypatch.delenv("DEER_FLOW_CONFIG_PATH", raising=False)
    async with AsyncExitStack() as stack:
        await search_service.register(app, stack, env.store, env.config)
        selected, record, _ = await search_runtime._resolve("web_search")
        assert selected
        service = app.state.search_service
        assert not service.needs_attention()
        env.result = SearchResult("limit", 429, "limit_reached")
        await record(False, env.result)
        await service.health.drain()
        assert service.needs_attention()
        await service.change(AUTHOR, "choose", "builtin", 0)
        assert not service.needs_attention()
        env.result = SearchResult("server")
        await record(True, env.result)
        await service.health.drain()
        assert service.needs_attention()
    assert await search_runtime._resolve("web_search") == (None, None, None)
    assert app.state.search_service is None


@pytest.mark.asyncio
@pytest.mark.parametrize("incident", [False, True])
@pytest.mark.parametrize("result,code", [(SearchResult("refused", 401, "key_refused"), "key_refused"), (SearchResult("no_answer"), "slow"), (SearchResult("limit", 429, "limit_reached"), "at_limit")])
async def test_failed_manual_check_returns_error_without_resetting_wait(env, incident, result, code):
    env.environ.update(TAVILY_API_KEY="operator-test")
    service = await start(env)
    target = service.targets["provider:tavily"]
    if incident:
        env.result = SearchResult("limit", 429, "limit_reached")
        await service.health.observe(target, env.result)
        await service.health.drain()
    before = service.health.get(target)
    assert (before is not None) == incident
    env.result = result
    with pytest.raises(company.Conflict, match=code):
        await service.change(AUTHOR, "check", "provider:tavily", 0)
    assert service.health.get(target) == before


@pytest.mark.asyncio
async def test_removal_names_the_other_search_that_takes_over_and_it_is_then_chosen(env):
    env.environ.update(EXA_API_KEY="operator-test")
    service = await start(env)
    saved = await service.change(AUTHOR, "add", "tavily", 0, "company-test")
    assert (saved["chosen"], saved["after_removal"]) == ("company:tavily", "Exa")
    removed = await service.change(AUTHOR, "remove", "company:tavily", saved["version"])
    assert removed["chosen"] == "provider:exa"
    selected, _, _ = await service.resolve("web_search")
    assert selected.model_extra["api_key"].get_secret_value() == "operator-test"


@pytest.mark.asyncio
async def test_a_pack_entry_is_listed_with_its_picture(env, tmp_path):
    file = write(tmp_path, picture="coast.png")
    file.with_suffix(".png").write_bytes(PICTURE.read_bytes())
    env.catalog = load_searches(tmp_path)
    service = await start(env)
    address = "/api/ai-models/web-search/pictures/coast"
    assert {offer["id"]: offer["picture"] for offer in (await service.describe())["offers"]}["coast"] == address
    saved = await service.change(AUTHOR, "add", "coast", 0, "company-test")
    assert (saved["rows"][-1]["id"], saved["rows"][-1]["picture"]) == ("company:coast", address)


@pytest.mark.asyncio
async def test_chooser_stays_named_when_somebody_else_only_maintains_keys(env):
    colleague = replace(AUTHOR, id="colleague", label="colleague@example.test")
    service = await start(env)
    added = await service.change(AUTHOR, "add", "exa", 0, "example-company-key-1234")
    chosen = (added["by"], added["at"])
    assert chosen[0] == AUTHOR.label
    data = await service.change(colleague, "replace", "company:exa", added["version"], "example-company-key-5678")
    assert (data["by"], data["at"]) == chosen
    data = await service.change(colleague, "add", "tavily", data["version"], "example-company-key-9012")
    data = await service.change(AUTHOR, "choose", "company:exa", data["version"])
    chosen = (data["by"], data["at"])
    data = await service.change(colleague, "remove", "company:tavily", data["version"])
    assert (data["by"], data["at"]) == chosen
    data = await (await start(env)).describe()
    assert (data["by"], data["at"]) == chosen
    # With the chosen key gone, nobody chose what is used now.
    data = await service.change(colleague, "remove", "company:exa", data["version"])
    assert (data["chosen"], data["by"], data["at"]) == ("builtin", None, None)


@pytest.mark.asyncio
async def test_nobody_is_named_for_a_search_used_in_place_of_the_chosen_one(env):
    env.environ.update(EXA_API_KEY="operator-test")
    service = await start(env)
    assert (await service.change(AUTHOR, "choose", "provider:exa", 0))["by"] == AUTHOR.label
    del env.environ["EXA_API_KEY"]
    data = await (await start(env)).describe()
    assert (data["chosen"], data["by"], data["at"]) == ("builtin", None, None)
