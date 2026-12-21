"""Web searches share the company key store, never the model list."""

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from test_migration_0059_synths import template as template

from app.gateway.provider_keys import company, search_keys
from app.gateway.provider_keys.cipher import PREVIOUS_WRAPPING_KEY_ENV, WRAPPING_KEY_ENV
from deerflow.persistence.company_models import CompanyModelKey, CompanySearchKey, SearchChange

AUTHOR = company.Actor("a", "Admin")
HOST = "https://search.example.test"
CHOICE = search_keys.Choice("catalog", "company")


def test_existing_rows_remain_model_keys_and_downgrade_keeps_search_history(template):
    db = template.blank()
    db.upgrade("0075_model_inventory")
    db.write("""INSERT INTO company_model_keys (id, address, ciphertext, added_by_id, added_by, added_at, models, "first", version)
                 VALUES ('m', 'example', 'sealed', 'a', 'Admin', CURRENT_TIMESTAMP, '[]', false, 1)""")
    before = db.contents()
    db.upgrade("head")
    assert db.rows("company_model_keys")[0]["purpose"] == "model"
    assert db.rows("web_search_changes") == []
    db.write("""INSERT INTO web_search_changes (action, actor_id, actor, occurred_at, provider, source)
                 VALUES ('choose', 'a', 'Admin', CURRENT_TIMESTAMP, 'catalog', 'company')""")
    with pytest.raises(RuntimeError, match="search"):
        db.downgrade("0075_model_inventory")
    db.write("DELETE FROM web_search_changes")
    db.downgrade("0075_model_inventory")
    assert db.contents() == before


@pytest_asyncio.fixture
async def store(monkeypatch, tmp_path):
    monkeypatch.setenv(WRAPPING_KEY_ENV, "a" * 40)
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/keys.db")
    async with engine.begin() as db:
        for table in [CompanyModelKey.__table__, SearchChange.__table__]:
            await db.run_sync(table.create)
    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_search_key_is_sealed_destination_bound_and_not_a_model(store):
    key = "sample-value-for-tests-only"
    await search_keys.add(store, AUTHOR, CHOICE.provider, HOST, key, version=0)
    snapshot = await search_keys.read(store)
    assert snapshot.choice == CHOICE
    assert key not in repr(snapshot)
    assert await company.keys(store) == []
    (row,) = snapshot.keys
    assert row.last_four == "only"
    assert row.ciphertext != key
    assert company.read_key(row, company.cipher()).key == key
    row.address = "https://other.example.test"
    assert company.read_key(row, company.cipher()) is None
    async with store() as db:
        assert (await db.scalar(select(CompanySearchKey))).id == row.id
        assert (await db.scalar(select(CompanyModelKey.id))) is None
        event = await db.scalar(select(SearchChange))
        assert event.actor == AUTHOR.label
        assert event.action == "add"
        assert key not in repr(vars(event))


@pytest.mark.asyncio
async def test_stale_save_cannot_override_choice_and_replacement_keeps_it(store):
    await search_keys.add(store, AUTHOR, CHOICE.provider, HOST, "short", version=0)
    snapshot = await search_keys.read(store)
    (row,) = snapshot.keys
    assert row.last_four is None
    builtin = search_keys.Choice(None, "builtin")
    await search_keys.choose(store, AUTHOR, builtin, version=snapshot.version)
    with pytest.raises(company.Conflict):
        await search_keys.replace(store, AUTHOR, row.id, HOST, "lost", version=snapshot.version)
    newer = await search_keys.read(store)
    assert newer.choice == builtin
    await search_keys.replace(store, AUTHOR, row.id, HOST, "updated", version=newer.version)
    final = await search_keys.read(store)
    assert final.choice == builtin
    assert company.read_key(final.keys[0], company.cipher()).key == "updated"
    await search_keys.remove(store, AUTHOR, row.id, version=final.version)
    removed = await search_keys.read(store)
    assert removed.keys == ()
    assert removed.choice == builtin


@pytest.mark.asyncio
async def test_removing_selected_search_clears_choice_and_key_in_one_commit(store):
    await search_keys.add(store, AUTHOR, CHOICE.provider, HOST, "value", version=0)
    snapshot = await search_keys.read(store)
    await search_keys.remove(store, AUTHOR, snapshot.keys[0].id, version=snapshot.version)
    removed = await search_keys.read(store)
    assert removed.keys == ()
    assert removed.choice is None
    assert removed.version > snapshot.version


@pytest.mark.asyncio
async def test_rotation_rewraps_both_purposes_without_reusing_a_model_binding(store, monkeypatch):
    await search_keys.add(store, AUTHOR, CHOICE.provider, HOST, "search value", version=0)
    model = company.new_key(CHOICE.provider, HOST, AUTHOR, False)
    model.ciphertext = company.cipher().wrap(company.binding(model), "model value")
    async with store.begin() as db:
        db.add(model)
    monkeypatch.setenv(PREVIOUS_WRAPPING_KEY_ENV, "a" * 40)
    monkeypatch.setenv(WRAPPING_KEY_ENV, "b" * 40)
    await company.rewrap(store)
    monkeypatch.delenv(PREVIOUS_WRAPPING_KEY_ENV)
    (search,) = (await search_keys.read(store)).keys
    (listed,) = await company.keys(store)
    assert company.read_key(search, company.cipher()).key == "search value"
    assert company.read_key(listed, company.cipher()).key == "model value"
    search.id = listed.id
    search.ciphertext = listed.ciphertext
    assert company.read_key(search, company.cipher()) is None


@pytest.mark.asyncio
async def test_a_failed_event_rolls_back_the_new_key(store, monkeypatch):
    def fail(*args):
        raise RuntimeError("offline")

    monkeypatch.setattr(search_keys, "_record", fail)
    with pytest.raises(RuntimeError, match="offline"):
        await search_keys.add(store, AUTHOR, CHOICE.provider, HOST, "secret", version=0)
    assert await search_keys.read(store) == search_keys.Snapshot(0, None, ())


@pytest.mark.asyncio
async def test_a_second_save_cannot_add_another_key_for_the_same_search(store):
    await search_keys.add(store, AUTHOR, CHOICE.provider, HOST, "first", version=0)
    snapshot = await search_keys.read(store)
    with pytest.raises(company.Conflict):
        await search_keys.add(store, AUTHOR, CHOICE.provider, HOST, "second", version=snapshot.version)
    after = await search_keys.read(store)
    assert after.version == snapshot.version
    assert len(after.keys) == 1
    assert company.read_key(after.keys[0], company.cipher()).key == "first"
