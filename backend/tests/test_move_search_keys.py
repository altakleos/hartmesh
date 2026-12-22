"""A saved search can move only to its original destination."""

import asyncio
import os
from copy import deepcopy
from dataclasses import replace
from datetime import UTC
from pathlib import Path
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.gateway.provider_keys import company, search_keys, search_move
from app.gateway.provider_keys.cipher import PREVIOUS_WRAPPING_KEY_ENV, WRAPPING_KEY_ENV, ProviderKeyCipher
from app.gateway.provider_keys.profile import ProfileRenderer
from deerflow.persistence.company_models import CompanySearchKey, SearchChange
from deerflow.persistence.provider_keys import ProviderKeyEventRow, ProviderKeyRepository, ProviderKeyRow

pytestmark = pytest.mark.asyncio
SECRET = "test wrapping secret for old rows only"
VALUE = "synthetic-search-token-1234"
FIRST = "TAVILY_API_KEY"
SECOND = "SERPER_API_KEY"
ACTOR = company.Actor("account", "Admin")


@pytest_asyncio.fixture
async def store(monkeypatch, tmp_path):
    monkeypatch.setenv(WRAPPING_KEY_ENV, SECRET)
    monkeypatch.delenv(PREVIOUS_WRAPPING_KEY_ENV, raising=False)
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/keys.db")
    async with engine.begin() as db:
        for table in (CompanySearchKey, SearchChange, ProviderKeyRow, ProviderKeyEventRow):
            await db.run_sync(table.__table__.create)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    profile = ProfileRenderer(Path(__file__).resolve().parents[2] / "deploy/compose")
    bundled = {}
    for provider, fragment in zip(profile.providers, profile._catalog, strict=True):
        if provider.kind == "tools":
            bundled[provider.id] = SimpleNamespace(
                id=provider.id,
                key=SimpleNamespace(settings=[provider.variable]),
                check=SimpleNamespace(address=f"https://{provider.id}.example.test", key_in="bearer"),
                tools=[SimpleNamespace(**tool) for tool in fragment.tools],
                verified=None,
            )
    try:
        yield SimpleNamespace(sessions=sessions, profile=profile, old=ProviderKeyRepository(sessions), bundled=bundled, installed=deepcopy(bundled))
    finally:
        await engine.dispose()


async def save(store, variable=FIRST, key=VALUE, *, bound=None, actor="author"):
    encrypted = ProviderKeyCipher(SECRET).wrap(bound or variable, key)
    await store.old.put(variable, encrypted, actor_id=actor, actor_email="reader@example.test")


async def run(store):
    return await search_move.move_search_keys(store.sessions, store.profile, bundled=store.bundled, installed=store.installed)


async def test_preserves_order_author_and_history_without_choosing_a_search(store, monkeypatch, caplog):
    monkeypatch.setenv(FIRST, "operator")
    await save(store, SECOND, "short")
    await save(store, FIRST, "original", actor="earlier")
    await save(store)
    await save(store, "OPENAI_API_KEY")
    await save(store, "UNKNOWN_SETTING")
    events = await store.old.events()
    prior = await store.old.stored()
    assert await run(store)
    assert await run(store)
    after = await search_keys.read(store.sessions)
    assert os.environ[FIRST] == "operator"
    assert after.choice is None
    assert [key.provider for key in after.keys] == ["tavily", "serper"]
    assert [key.last_four for key in after.keys] == ["1234", None]
    assert [key.setting for key in after.keys] == [FIRST, SECOND]
    first, second = after.keys
    assert first.added_by == "reader@example.test"
    assert first.added_by_id == "author"
    assert first.added_at.replace(tzinfo=UTC) == prior[FIRST].changed_at
    assert first.ciphertext != prior[FIRST].ciphertext
    assert company.read_key(first, company.cipher()).key == VALUE
    assert company.read_key(second, company.cipher()).key == "short"
    assert await company.keys(store.sessions) == []
    assert await store.old.events() == events
    assert await store.old.stored() == {k: prior[k] for k in ("OPENAI_API_KEY", "UNKNOWN_SETTING")}
    async with store.sessions() as db:
        changes = list(await db.scalars(select(SearchChange).order_by(SearchChange.sequence)))
        assert [(event.action, event.key_id, event.actor_id) for event in changes] == [("moved", key.id, "gateway-move") for key in after.keys]
        assert VALUE not in repr([vars(event) for event in changes])
    assert VALUE not in caplog.text


@pytest.mark.parametrize("choice", [search_keys.Choice(None, "builtin"), search_keys.Choice("serper", "operator"), search_keys.Choice("serper", "company")])
async def test_import_keeps_explicit_choice_and_recent_credential(store, choice):
    await search_keys.add(store.sessions, ACTOR, "serper", search_keys.destination(store.bundled["serper"]), "new", version=0)
    old = await search_keys.read(store.sessions)
    await search_keys.choose(store.sessions, ACTOR, choice, version=old.version)
    await save(store)
    await save(store, SECOND, "conflicting")
    assert not await run(store)
    after = await search_keys.read(store.sessions)
    assert after.choice == choice
    assert [company.read_key(key, company.cipher()).key for key in after.keys] == ["new", VALUE]
    assert set(await store.old.stored()) == {SECOND}
    await save(store, SECOND, "new")
    assert await run(store)
    assert not await store.old.stored()
    final = await search_keys.read(store.sessions)
    assert final.version == after.version
    assert final.choice == choice
    assert [key.id for key in final.keys] == [key.id for key in after.keys]


@pytest.mark.parametrize("secret", [None, "short", "other secret with adequate length here"])
async def test_requires_a_working_secret_and_rotates_from_the_previous_one(store, monkeypatch, secret):
    await save(store)
    before = await store.old.stored()
    if secret:
        monkeypatch.setenv(WRAPPING_KEY_ENV, secret)
    else:
        monkeypatch.delenv(WRAPPING_KEY_ENV)
    assert not await run(store)
    assert await store.old.stored() == before
    assert (await search_keys.read(store.sessions)).version == 0
    monkeypatch.setenv(WRAPPING_KEY_ENV, "new wrapping secret long enough for tests")
    monkeypatch.setenv(PREVIOUS_WRAPPING_KEY_ENV, SECRET)
    assert await run(store)
    monkeypatch.delenv(PREVIOUS_WRAPPING_KEY_ENV)
    (row,) = (await search_keys.read(store.sessions)).keys
    assert company.read_key(row, company.cipher()).key == VALUE


@pytest.mark.parametrize("fault", ["binding", "address", "placement", "adapter", "setting", "missing", "profile", "ambiguous", "blank", "custom"])
async def test_never_guesses_a_destination_or_discards_an_unreadable_value(store, fault):
    await save(store, bound=SECOND if fault == "binding" else None, key=" " if fault == "blank" else VALUE)
    before = await store.old.stored()
    item = store.installed["tavily"]
    if fault == "address":
        item.check.address = "https://other.example.test"
    elif fault == "placement":
        item.check.key_in = "x-api-key"
    elif fault == "adapter":
        item.tools = store.bundled["serper"].tools
    elif fault == "setting":
        item.key.settings = ["OTHER_SETTING"]
    elif fault == "missing":
        del store.installed["tavily"]
    elif fault == "profile":
        store.profile = None
    elif fault == "ambiguous":
        store.installed["serper"].key.settings.append(FIRST)
    elif fault == "custom":
        store.profile._catalog = tuple(replace(fragment, tools=({"name": "web_search", "use": "another", "api_key": f"${FIRST}"},)) if fragment.env == FIRST else fragment for fragment in store.profile._catalog)
    assert not await run(store)
    assert await store.old.stored() == before
    assert await search_keys.read(store.sessions) == search_keys.Snapshot(0, None, ())


async def test_two_starts_only_record_one_move(store):
    await save(store)
    assert all(await asyncio.gather(run(store), run(store)))
    assert not await store.old.stored()
    after = await search_keys.read(store.sessions)
    assert len(after.keys) == 1
    assert after.version == 1


async def test_readback_checks_the_audit_entry_too(store):
    await save(store)
    before = await store.old.stored()
    async with store.sessions.begin() as db:
        await db.execute(text("CREATE TRIGGER drop_event AFTER INSERT ON web_search_changes BEGIN DELETE FROM web_search_changes; END"))
    assert not await run(store)
    assert await store.old.stored() == before
    assert await search_keys.read(store.sessions) == search_keys.Snapshot(0, None, ())


@pytest.mark.parametrize(
    "fault",
    [
        "UPDATE company_model_keys SET ciphertext='broken' WHERE id=NEW.id",
        "UPDATE company_model_keys SET setting='wrong' WHERE id=NEW.id",
        "DELETE FROM company_model_keys WHERE id=NEW.id",
        "DELETE FROM provider_keys WHERE variable=NEW.setting",
        "UPDATE provider_keys SET ciphertext='edited' WHERE variable=NEW.setting",
    ],
)
async def test_database_readback_and_compare_and_delete_are_atomic_across_keys(store, fault):
    await save(store)
    await save(store, SECOND)
    before = await store.old.stored()
    async with store.sessions.begin() as db:
        await db.execute(text(f"CREATE TRIGGER fault AFTER INSERT ON company_model_keys WHEN NEW.provider='serper' BEGIN {fault}; END"))
    assert not await run(store)
    assert await store.old.stored() == before
    assert await search_keys.read(store.sessions) == search_keys.Snapshot(0, None, ())


async def test_failure_writes_neither_credentials_nor_diagnostics_from_the_exception(store, monkeypatch, caplog):
    await save(store)
    before = await store.old.stored()

    def fail(*args):
        raise RuntimeError(VALUE)

    monkeypatch.setattr(search_keys, "_record", fail)
    assert not await run(store)
    assert await store.old.stored() == before
    assert await search_keys.read(store.sessions) == search_keys.Snapshot(0, None, ())
    assert VALUE not in caplog.text


async def test_same_search_before_move_after_two_starts_and_on_recovery(store, monkeypatch):
    from contextlib import AsyncExitStack
    from datetime import datetime, timedelta

    from support.search_rows import QUESTION
    from support.search_rows.exa import ROW as EXA
    from support.search_rows.searxng import ROW as LOCAL
    from support.search_standin import Answer, SearchStandIn
    from test_search_wiring import assembled, config

    from app.gateway.provider_keys import move, search_service
    from deerflow.config.tool_config import ToolConfig
    from deerflow.persistence.company_models import SearchHealth

    async with store.sessions.kw["bind"].begin() as db:
        await db.run_sync(SearchHealth.__table__.create)
    await save(store, "EXA_API_KEY")
    monkeypatch.setattr(move, "_renderer", lambda env: store.profile)
    for item in store.bundled.values():
        monkeypatch.delenv(item.key.settings[0], raising=False)
    app = SimpleNamespace(state=SimpleNamespace())
    async with SearchStandIn() as primary, SearchStandIn() as local:
        EXA.point(monkeypatch, primary.base)
        primary.answer = Answer(200, EXA.results("web_search"))
        local.answer = Answer(200, LOCAL.results("web_search"))
        builtin = ToolConfig(name="web_search", group="web", use=LOCAL.tools["web_search"], base_url=local.base, timeout=4, max_results=1)
        current = config(builtin_search_tools=[builtin])
        current = current.model_copy(update={"tools": [current.tools[0].model_copy(update={"api_key": VALUE})]})._build_name_indexes()
        args = {"query": QUESTION}
        with monkeypatch.context() as legacy:
            legacy.setattr("deerflow.community.exa.tools.get_app_config", lambda: current)
            assert "Standin" in await assembled(current)["web_search"].ainvoke(args)
        current = current.model_copy(update={"tools": [builtin]})._build_name_indexes()
        for _ in range(2):
            async with AsyncExitStack() as stack:
                await search_service.register(app, stack, store.sessions, current)
                service = app.state.search_service
                assert (await service.describe())["chosen"] == "company:exa"
                assert not await store.old.stored()
                assert len((await search_keys.read(store.sessions)).keys) == 1
                tool = assembled(current)["web_search"]
                assert "Standin" in await tool.ainvoke(args)
        assert len(primary.requests) == 3
        assert all(VALUE in str(r[2]) for r in primary.requests)
        assert not local.requests
        async with AsyncExitStack() as stack:
            await search_service.register(app, stack, store.sessions, current)
            service = app.state.search_service
            tool = assembled(current)["web_search"]
            primary.answer = Answer(500, {"message": "internal failure"})
            assert "Standin" in await tool.ainvoke(args)
            await service.health.drain()
            assert (await service.describe())["rows"][-1]["state"] == "not_answering"
            assert QUESTION.encode() not in primary.requests[-1][3]
            n = len(primary.requests)
            assert "Standin" in await tool.ainvoke(args)
            assert len(primary.requests) == n
            primary.answer = Answer(200, EXA.results("web_search"))
            service.health.clock = lambda: datetime.now(UTC) + timedelta(days=10)
            await tool.ainvoke(args)
            await service.health.drain()
            assert "Standin" in await tool.ainvoke(args)
            assert len(primary.requests) == n + 2
            assert len(local.requests) == 3


@pytest.mark.parametrize("fault", ["secret", "transaction"])
async def test_retained_setting_still_masks_an_operator_value(store, monkeypatch, fault):
    from contextlib import AsyncExitStack

    from sqlalchemy.orm import Session
    from test_search_wiring import config

    from app.gateway.provider_keys import move, search_service
    from deerflow.persistence.company_models import SearchHealth

    async with store.sessions.kw["bind"].begin() as db:
        await db.run_sync(SearchHealth.__table__.create)
    await save(store)
    monkeypatch.setenv(FIRST, "operator")
    monkeypatch.setattr(move, "_renderer", lambda env: store.profile)
    if fault == "secret":
        monkeypatch.setenv(WRAPPING_KEY_ENV, "different synthetic wrapping value")
    else:

        async def failed(*args):
            raise RuntimeError("write failed")

        monkeypatch.setattr(search_move, "_write", failed)
    app = SimpleNamespace(state=SimpleNamespace())
    async with AsyncExitStack() as stack:
        await search_service.register(app, stack, store.sessions, config())
        assert FIRST in await store.old.stored()
        service = app.state.search_service
        assert "provider:tavily" not in service.options
        async with store.sessions.kw["bind"].connect() as db:

            def report(conn):
                with Session(conn) as session:
                    return search_service.operator_report(session, {}, os.environ, service.catalog)

            lines, _ = await db.run_sync(report)
            assert not any("Tavily" in line and "provider" in line for line in lines)


async def test_search_key_alone_can_hold_the_saved_model_import(store, monkeypatch):
    from app.gateway.provider_keys import move

    await save(store)
    assert await run(store)
    monkeypatch.setenv(WRAPPING_KEY_ENV, "another synthetic wrapping value")
    assert await move._shut(store.sessions, company.cipher()) == ([FIRST], [])
