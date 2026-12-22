"""The Gateway's start activates the administrator's search, on the profile's own rendered configuration."""

import asyncio
import os
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from _config_singleton_guard import restore_config_singletons  # noqa: F401 -- autouse fixture
from support.search_rows import QUESTION
from support.search_rows.searxng import ROW as LOCAL
from support.search_rows.serper import ROW as SERPER
from support.search_rows.tavily import ROW as TAVILY
from support.search_standin import LEAK, STALL, Answer, SearchStandIn, failure_body
from test_provider_keys_routes import SEED, SENTINEL, _leftover, gateway  # noqa: F401 - fixture
from test_search_catalog import write as write_entry
from test_web_search_keys import AUTHOR

from deerflow.community import search_guard, search_runtime
from deerflow.community.search_guard import UNAVAILABLE_MESSAGES
from deerflow.config import company_keys
from deerflow.config.app_config import get_app_config, set_app_config
from deerflow.config.product_pack import ProductPackConfig
from deerflow.config.search_catalog import carried
from deerflow.config.tool_config import ToolConfig
from deerflow.persistence.engine import get_session_factory
from deerflow.tools.tools import get_available_tools


@pytest.fixture(autouse=True)
def leaves_no_held_key(monkeypatch):
    for item in carried().values():
        for setting in item.key.settings:
            monkeypatch.delenv(setting, raising=False)
    yield
    company_keys.forget()


@pytest.fixture
def running(gateway, monkeypatch):  # noqa: F811
    """``langgraph_runtime`` itself, with everything after the key stores left out."""
    from app.gateway.deps import langgraph_runtime
    from deerflow.extensions.registry import ExtensionRegistry

    @asynccontextmanager
    async def stand_in(_config):
        yield object()

    sessions = get_session_factory()
    for name in ("deerflow.runtime.checkpointer.async_provider.make_checkpointer", "deerflow.runtime.make_stream_bridge", "deerflow.runtime.make_store"):
        monkeypatch.setattr(name, stand_in)
    for name in ("deerflow.persistence.engine.init_engine_from_config", "deerflow.persistence.engine.close_engine", "app.gateway.chat_storage.close_chat_storage_host", "app.gateway.deps._pin_provider_accounts_to_their_issuer"):
        monkeypatch.setattr(name, AsyncMock())
    monkeypatch.setattr("deerflow.runtime.events.store.make_run_event_store", lambda _config: object())
    monkeypatch.setattr("deerflow.persistence.thread_meta.make_thread_store", lambda *_: object())
    gateway.state.extensions = ExtensionRegistry().build()
    gateway.state.provider_keys = None

    @asynccontextmanager
    async def start(config):
        factories = iter([sessions])
        monkeypatch.setattr("deerflow.persistence.engine.get_session_factory", lambda: next(factories, None))
        async with langgraph_runtime(gateway, config):
            yield gateway.state

    return start


def _search(config, name="web_search"):
    (tool,) = (item for item in get_available_tools(groups=["web"], include_mcp=False, include_upload_tool=False, app_config=config) if item.name == name)
    return tool


def _call(name="web_search", **args):
    return {"type": "tool_call", "name": name, "args": {"query": QUESTION, **args}, "id": "call-test"}


def _at(server):
    """The running configuration, its built-in search at an address that is not the default one."""
    config = get_app_config()
    original = config.get_builtin_search_tool("web_search")
    local = original.model_copy(update={"base_url": server.base, "timeout": 2, "max_results": 1})
    return config.model_copy(update={"builtin_search_tools": [local]})


def test_a_saved_key_is_moved_before_the_search_is_chosen_and_still_answers(running, monkeypatch):
    store = _leftover()

    async def scenario():
        async with SearchStandIn() as primary, SearchStandIn() as local:
            TAVILY.point(monkeypatch, primary.base)
            primary.answer = Answer(200, TAVILY.results("web_search"))
            for _ in range(2):
                config = _at(local)
                set_app_config(config)
                async with running(config) as state:
                    view = await state.search_service.describe()
                    assert view["chosen"] == "company:tavily"
                    assert [row["id"] for row in view["rows"]] == ["builtin", "company:tavily"]
                    assert await store.stored() == {}
                    assert "TAVILY_API_KEY" not in os.environ
                    assert "Standin" in (await _search(config).ainvoke(_call())).content
                assert state.search_service is None and search_runtime._registration is None
            assert len(primary.requests) == 2 and not local.requests
            assert all(SENTINEL in str(request) for request in primary.requests)

    asyncio.run(scenario())


def test_an_installation_that_chose_nothing_keeps_its_own_search(running, monkeypatch):
    monkeypatch.setenv("EXA_API_KEY", SEED)
    monkeypatch.setenv("TAVILY_API_KEY", SEED)

    async def scenario():
        async with SearchStandIn() as local:
            async with running(_at(local)) as state:
                assert (await state.search_service.describe())["chosen"] == "provider:tavily"

    asyncio.run(scenario())


def test_a_configuration_without_a_built_in_search_keeps_its_own_tools(running):
    async def scenario():
        config = get_app_config().model_copy(update={"builtin_search_tools": []})
        async with running(config) as state:
            assert getattr(state, "search_service", None) is None
            assert search_runtime._registration is None
            assert state.search_in_configuration is True
        async with SearchStandIn() as local, running(_at(local)) as state:
            assert state.search_in_configuration is False

    asyncio.run(scenario())


FAILURES = {
    "limit": Answer(432, failure_body()),
    "refused": Answer(401, failure_body()),
    "failing": Answer(500, failure_body()),
    "unreadable": Answer(200, b"<html>not a search</html>"),
    "silent": STALL,
}


@pytest.mark.parametrize("fault", FAILURES)
def test_the_built_in_search_answers_in_the_same_call_and_nobody_in_the_conversation_is_told(running, monkeypatch, caplog, fault):
    monkeypatch.setenv("TAVILY_API_KEY", SEED)
    monkeypatch.setitem(search_guard.DEFAULT_LIMITS, "web_search", 1.0)

    async def scenario():
        async with SearchStandIn() as primary, SearchStandIn() as local:
            TAVILY.point(monkeypatch, primary.base)
            local.answer = Answer(200, LOCAL.results("web_search"))
            config = _at(local)
            async with running(config) as state:
                tool = _search(config)
                assert (await state.search_service.describe())["chosen"] == "provider:tavily"
                primary.answer = FAILURES[fault]
                events = [item async for item in tool.astream_events(_call(), version="v2")]
                reply = events[-1]["data"]["output"]
                assert reply.status == "success" and "Standin" in reply.content
                assert [event["event"] for event in events] == ["on_tool_start", "on_tool_end"]
                for told in (*LEAK, "avily", SEED, "built-in", "limit"):
                    assert told not in str(events)
                assert QUESTION.encode() in local.requests[0][-1] or QUESTION.replace(" ", "+").encode() in local.requests[0][-1]
                local.answer = Answer(500)
                failed = await tool.ainvoke(_call())
                assert (failed.status, failed.content) == ("error", UNAVAILABLE_MESSAGES["web_search"])
                await state.search_service.health.drain()
        assert SEED not in caplog.text

    asyncio.run(scenario())


def test_a_tool_the_chosen_search_does_not_bring_stays_built_in(running, monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", SEED)
    monkeypatch.setenv("SERPER_API_KEY", SEED)

    async def scenario():
        async with SearchStandIn() as local:
            async with running(_at(local)) as state:
                service = state.search_service
                brought = {}
                for identifier in ("provider:tavily", "provider:serper"):
                    service.selected = service.options[identifier]
                    brought[identifier] = {name for name in ("web_search", "image_search", "web_fetch") if isinstance((await service.resolve(name))[0], ToolConfig)}
                return brought

    assert asyncio.run(scenario()) == {"provider:tavily": {"web_search"}, "provider:serper": {"web_search", "image_search"}}


def test_images_too_are_answered_by_the_built_in_search(running, monkeypatch):
    monkeypatch.setenv("SERPER_API_KEY", SEED)

    async def scenario():
        async with SearchStandIn() as primary, SearchStandIn() as local:
            SERPER.point(monkeypatch, primary.base)
            image = ToolConfig(name="image_search", group="web", use=LOCAL.tools["image_search"], base_url=local.base, timeout=2, max_results=1)
            config = _at(local)
            config = config.model_copy(update={"tools": [*(tool for tool in config.tools if tool.name != "image_search"), image], "builtin_search_tools": [*config.builtin_search_tools, image]})._build_name_indexes()
            async with running(config) as state:
                tool = _search(config, "image_search")
                primary.answer = Answer(200, SERPER.results("image_search"))
                assert "a-small.png" in (await tool.ainvoke(_call("image_search"))).content
                assert not local.requests
                primary.answer = Answer(403, failure_body())
                local.answer = Answer(200, LOCAL.results("image_search"))
                reply = await tool.ainvoke(_call("image_search"))
                assert reply.status == "success" and "Standin" in reply.content
                assert len(primary.requests) == 2 and len(local.requests) == 1
                local.answer = Answer(500)
                failed = await tool.ainvoke(_call("image_search"))
                assert (failed.status, failed.content) == ("error", UNAVAILABLE_MESSAGES["image_search"])
                await state.search_service.health.drain()

    asyncio.run(scenario())


def test_a_key_added_while_running_answers_until_its_limit_and_again_afterwards(running, monkeypatch, tmp_path):
    write_entry(tmp_path, verified=None)

    async def scenario():
        async with SearchStandIn() as primary, SearchStandIn() as local:
            TAVILY.point(monkeypatch, primary.base)
            works = primary.answer = Answer(200, TAVILY.results("web_search"))
            local.answer = Answer(200, LOCAL.results("web_search"))

            def config(offered):
                return _at(local).model_copy(update={"product_pack": ProductPackConfig(path=str(tmp_path), model_verification=offered)})

            async with running(config(True)) as state:
                service, tool = state.search_service, _search(config(True))
                view = await service.describe()
                assert view["chosen"] == "builtin"
                view = await service.change(AUTHOR, "add", "coast", view["version"], SENTINEL)
                assert view["chosen"] == "company:coast" and SENTINEL not in str(view)
                assert "Standin" in (await tool.ainvoke(_call())).content
                assert len(primary.requests) == 2 and not local.requests
                primary.answer = Answer(429, {"message": "balance used up"})
                assert (await tool.ainvoke(_call())).status == "success"
                await service.health.drain()
                assert QUESTION not in str(primary.requests[-1])

            # Neither the entry nor its key is offered to new setups any more.
            async with running(config(False)) as state:
                service, tool = state.search_service, _search(config(False))
                view = await service.describe()
                assert (view["chosen"], view["rows"][-1]["state"]) == ("company:coast", "at_limit")
                asked = len(primary.requests)
                assert (await tool.ainvoke(_call())).status == "success"
                assert len(primary.requests) == asked and len(local.requests) == 2
                primary.answer = works
                service.health.clock = lambda: datetime.now(UTC) + timedelta(days=1)
                await tool.ainvoke(_call())
                await service.health.drain()
                assert (await service.describe())["rows"][-1]["state"] == "working"
                assert (await tool.ainvoke(_call())).status == "success"
                assert len(primary.requests) == asked + 2 and len(local.requests) == 3

    asyncio.run(scenario())


def test_one_refusing_source_of_the_built_in_search_sets_nothing(running):
    engines = [{"name": name, "categories": ["general"], "enabled": True} for name in ("alpha", "beta")]

    def silent(*names):
        # One body answers both the search and the instance's list of sources.
        return Answer(200, {"results": [], "unresponsive_engines": [[name, "access denied"] for name in names], "engines": engines})

    async def scenario():
        async with SearchStandIn() as local:
            config = _at(local)
            async with running(config) as state:
                service, tool = state.search_service, _search(config)
                local.answer = silent("alpha")
                assert (await tool.ainvoke(_call())).status == "success"
                await service.health.drain()
                assert not service.needs_attention()
                assert (await service.describe())["rows"][0]["state"] == "working"
                local.answer = silent("alpha", "beta")
                assert (await tool.ainvoke(_call())).status == "error"
                await service.health.drain()
                assert service.needs_attention()

    asyncio.run(scenario())
