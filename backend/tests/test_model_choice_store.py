"""Administrators' choices of models in the Gateway's database: the tables, a start, the writes, the guard on key changes, and ``cn models``.

Each case runs on ``test_move_saved_keys``' deployment: the compose profile's
own renderer and catalogue, a database, and this release's start
(``Install.start``, the path the Gateway runs). Choices and key changes go
through the Gateway's own write paths.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from datetime import UTC, datetime

import pytest
import yaml
from _config_singleton_guard import restore_config_singletons  # noqa: F401 -- autouse fixture
from alembic import command
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from test_migration_0059_synths import template as template  # noqa: F401 -- fixture
from test_model_key_state_store import cn  # noqa: F401 -- fixture
from test_move_saved_keys import ADMIN, OTHER, OWN_ADDRESS, SAVED, SEED, install, seeded  # noqa: F401 -- fixture

from app.gateway.provider_keys import company
from app.gateway.provider_keys.cipher import WRAPPING_KEY_ENV
from deerflow.config.app_config import get_app_config
from deerflow.persistence.engine import get_session_factory

ACTOR = company.Actor("admin-1", "admin")
COLLEAGUE = company.Actor("admin-2", "colleague")
DEEPSEEK = "https://api.deepseek.com"
SECOND = "saved-stand-in-key-in-the-product-0009"
FLASH = "deepseek:deepseek-v4-flash"
PRO = "deepseek:deepseek-v4-pro"


def tables():
    from deerflow.persistence.model_choices import ModelChoiceEvent, ModelDefaultChoice, ModelRowSwitch

    return ModelRowSwitch, ModelDefaultChoice, ModelChoiceEvent


def stored(install, table, order=None) -> list:  # noqa: F811
    engine = create_engine(f"sqlite:///{install.root / 'gateway.db'}")
    try:
        with Session(engine) as session:
            query = select(table)
            if order is not None:
                query = query.order_by(order)
            return list(session.scalars(query))
    finally:
        engine.dispose()


def events(install):  # noqa: F811
    _, _, event = tables()
    return [(row.action, row.name, row.actor_id) for row in stored(install, event, event.sequence)]


def add_key(*models: str, key: str = OTHER) -> str:
    return asyncio.run(company.change(get_session_factory(), company.new_key("deepseek", DEEPSEEK, ACTOR, False), ACTOR, "added", key=key, models=[{"id": model} for model in models]))


def key_row(install, key_id: str):  # noqa: F811
    return next(row for row in install.company() if row.id == key_id)


def remove(install, key_id: str, **options):  # noqa: F811
    return asyncio.run(company.change(get_session_factory(), key_row(install, key_id), ACTOR, "removed", **options))


def select_models(install, key_id: str, *models: str, **options):  # noqa: F811
    return asyncio.run(company.change(get_session_factory(), key_row(install, key_id), ACTOR, "selection", models=[{"id": model} for model in models], **options))


def switch(name: str, on: bool, actor=ACTOR):
    from app.gateway.provider_keys import model_choices

    return asyncio.run(model_choices.switch(get_session_factory(), name, on, actor))


def choose(name: str, actor=ACTOR, seen=None):
    from app.gateway.provider_keys import model_choices

    return asyncio.run(model_choices.choose_default(get_session_factory(), name, actor, seen=seen, company_pays=True))


def refused(act) -> tuple[str, dict | None]:
    with pytest.raises(company.Conflict) as caught:
        act()
    return str(caught.value), caught.value.facts


def names() -> list[str]:
    return [model.name for model in get_app_config().rows()]


# ── the tables ────────────────────────────────────────────────────────────────


def test_0072_adds_the_choice_tables_and_a_downgrade_refuses_while_a_row_is_off_or_a_person_chose(template):  # noqa: F811
    db = template.blank()
    db.upgrade("0071_model_key_notes")
    before = db.contents()

    db.upgrade("0072_model_choices")
    for table in ("model_row_switches", "model_default_choice", "model_choice_events"):
        assert db.rows(table) == []
    # Run again over the tables it made, it changes nothing.
    command.stamp(db.config, "0071_model_key_notes")
    db.upgrade("0072_model_choices")

    # A start's own record alone does not hold a downgrade back.
    db.write("INSERT INTO model_default_choice (id, name, kept, by_id, \"by\", \"at\") VALUES (1, 'm', :kept, 'gateway-upgrade', '', CURRENT_TIMESTAMP)", {"kept": True})
    db.write("INSERT INTO model_choice_events (action, name, actor_id, actor, \"at\") VALUES ('kept', 'm', 'gateway-upgrade', '', CURRENT_TIMESTAMP)")
    db.write("INSERT INTO model_choice_events (action, name, actor_id, actor, \"at\") VALUES ('upgraded', NULL, 'gateway-upgrade', '', CURRENT_TIMESTAMP)")
    db.write("INSERT INTO model_row_switches (name, off, by_id, \"by\", \"at\") VALUES ('n', :off, 'gateway-move', '', CURRENT_TIMESTAMP)", {"off": False})
    db.downgrade("0071_model_key_notes")
    assert db.contents() == before

    # A row switched off, even by the move: the earlier release would offer it again.
    db.upgrade("0072_model_choices")
    db.write("INSERT INTO model_row_switches (name, off, by_id, \"by\", \"at\") VALUES ('n', :off, 'gateway-move', '', CURRENT_TIMESTAMP)", {"off": True})
    with pytest.raises(Exception, match="switched off"):
        db.downgrade("0071_model_key_notes")
    db.write("UPDATE model_row_switches SET off = :off", {"off": False})
    # A person's act is kept, as the company keys keep theirs.
    db.write("INSERT INTO model_choice_events (action, name, actor_id, actor, \"at\") VALUES ('on', 'n', 'admin-1', 'admin', CURRENT_TIMESTAMP)")
    with pytest.raises(Exception, match="record"):
        db.downgrade("0071_model_key_notes")
    assert [row["name"] for row in db.rows("model_row_switches")] == ["n"]


# ── a start ───────────────────────────────────────────────────────────────────


def test_first_start_keeps_the_default_in_force_once_when_the_lists_name_none(install):  # noqa: F811
    switch_row, default_row, _ = tables()
    seeded(install, DEEPSEEK_API_KEY=SEED, MOONSHOT_API_KEY=SEED)
    install.start()

    (kept,) = stored(install, default_row)
    assert (kept.name, kept.kept, kept.by_id, kept.by) == ("deepseek-v4", True, "gateway-upgrade", "")
    assert events(install) == [("kept", "deepseek-v4", "gateway-upgrade"), ("upgraded", None, "gateway-upgrade")]
    facts = get_app_config().default_facts()
    assert (facts.name, facts.source, facts.by) == ("deepseek-v4", "upgrade", "")
    # Restarting changes nothing: no new record.
    install.start()
    assert len(events(install)) == 2 and stored(install, switch_row) == []
    # Nor does a kept default ask for the configuration to be read again.
    assert install.reread is False


def test_startup_sees_a_key_committed_after_the_cache_was_loaded(install):  # noqa: F811
    from app.gateway.provider_keys.model_choices import load_choices
    from deerflow.config import company_keys

    install.stop()
    config = get_app_config()
    add_key(FLASH.split(":")[1])
    company_keys.forget()
    asyncio.run(load_choices(get_session_factory(), config))
    (default,) = stored(install, tables()[1])
    assert (default.name, default.kept) == (FLASH, True)


def test_two_gateways_starting_together_keep_one_default(install, template):  # noqa: F811
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from app.gateway.provider_keys.model_choices import load_choices, switch
    from deerflow.config import company_keys

    install.stop()
    config = get_app_config()
    db = template.copy()
    db.upgrade("head")
    sessions = async_sessionmaker(db.engine, expire_on_commit=False)

    async def start_both():
        provider, first = FLASH.split(":")
        key = company.new_key(provider, DEEPSEEK, ACTOR, False)
        await company.change(sessions, key, ACTOR, "added", key=OTHER, models=[{"id": first}, {"id": PRO.split(":")[1]}])
        company_keys.forget()
        await asyncio.gather(load_choices(sessions, config), load_choices(sessions, config))

    asyncio.run(start_both())
    (default,) = db.rows("model_default_choice")
    assert default["name"] == FLASH
    assert sorted(event["action"] for event in db.rows("model_choice_events")) == ["kept", "upgraded"]

    async def switch_together():
        return await asyncio.gather(switch(sessions, PRO, False, ACTOR), switch(sessions, PRO, False, COLLEAGUE), return_exceptions=True)

    results = asyncio.run(switch_together())
    assert [str(item) for item in results if isinstance(item, company.Conflict)] == ["changed"]
    assert len([item for item in results if isinstance(item, dict)]) == 1
    assert [event["name"] for event in db.rows("model_choice_events") if event["action"] == "off"] == [PRO]


def test_first_start_keeps_the_default_of_the_configuration_it_was_handed(install, monkeypatch):  # noqa: F811
    from app.gateway.provider_keys.move import start_key_stores
    from deerflow.config.app_config import reset_app_config

    _, default_row, _ = tables()
    seeded(install, DEEPSEEK_API_KEY=SEED, MOONSHOT_API_KEY=SEED)
    install.stop()
    config = get_app_config()
    # A Gateway handed its configuration: no file to read again at its start.
    monkeypatch.setenv("DEER_FLOW_CONFIG_PATH", str(install.root / "absent.yaml"))
    reset_app_config()
    asyncio.run(start_key_stores(get_session_factory(), config))
    (kept,) = stored(install, default_row)
    assert (kept.name, kept.kept) == ("deepseek-v4", True)


def test_first_start_keeps_the_earlier_releases_default_when_its_saved_model_moves(install):  # noqa: F811
    from test_move_saved_keys import _without

    _, default_row, _ = tables()
    # The moved model comes after the file's own once it is the company's: read again, the file would put gamma first.
    install.save_model(name="beta", provider="deepseek", model="deepseek-v4-flash", api_key=SAVED)
    install.save_model(name="gamma", provider="openai", model="gpt-4o", api_key=OTHER)
    _without(install, "openai")
    assert install.today().default_row() == "beta"
    served = install.start()
    (kept,) = stored(install, default_row)
    assert (kept.name, kept.kept) == ("beta", True)
    assert [model.name for model in served.rows()] == ["beta", "gamma"] and served.default_facts().source == "upgrade"


def test_a_start_without_the_secret_over_stored_model_keys_leaves_the_upgrade_to_the_start_with_it(install, cn):  # noqa: F811
    from app.gateway.provider_keys.model_choices import NO_SECRET

    _, default_row, _ = tables()
    # The earlier release's own key gave its default; without the secret it is not moved, and not served.
    seeded(install, MOONSHOT_API_KEY=SEED)
    install.save_key("deepseek", SAVED)
    assert install.today().default_row() == "deepseek-v4"
    secret = os.environ[WRAPPING_KEY_ENV]
    install.monkeypatch.delenv(WRAPPING_KEY_ENV)
    served = install.start()
    assert install.company() == [] and served.default_row() == "kimi-k3.1-pro"
    assert stored(install, default_row) == [] and events(install) == []
    # The operator is told what holds it back and what to do.
    _, report = cn()
    assert f"earlier release's default: waiting, {NO_SECRET}" in report["choices"]
    # With the secret back the key moves, and the default it gave is the one kept.
    install.monkeypatch.setenv(WRAPPING_KEY_ENV, secret)
    served = install.start()
    (kept,) = stored(install, default_row)
    assert (kept.name, kept.kept, kept.model_provider, kept.model_id, kept.listed) == ("deepseek-v4", True, "deepseek", "deepseek-v4-pro", True)
    assert served.default_facts().source == "upgrade" and [event[0] for event in events(install)] == ["kept", "upgraded"]
    _, report = cn()
    assert not [line for line in report["choices"] if line.startswith("earlier release's default")]


@pytest.mark.parametrize("stored_key", ["none", "a search key only"])
def test_a_start_without_the_secret_and_no_stored_model_key_keeps_the_default_at_once(install, stored_key):  # noqa: F811
    from test_move_saved_keys import SEARCH

    _, default_row, _ = tables()
    seeded(install, MOONSHOT_API_KEY=SEED)
    if stored_key != "none":
        install.save_key("tavily", SEARCH)
    install.monkeypatch.delenv(WRAPPING_KEY_ENV)
    install.start()
    (kept,) = stored(install, default_row)
    assert (kept.name, kept.kept) == ("kimi-k3.1-pro", True)
    assert [event[0] for event in events(install)] == ["kept", "upgraded"]


def test_a_key_unreadable_under_a_present_secret_does_not_hold_the_upgrade_back(install):  # noqa: F811
    _, default_row, _ = tables()
    seeded(install, MOONSHOT_API_KEY=SEED)
    install.save_key("deepseek", SAVED)
    # A secret that does not open what the earlier release saved: the key moves sealed, marked unreadable.
    install.monkeypatch.setenv(WRAPPING_KEY_ENV, "b" * 44)
    install.start()
    assert [key.unreadable for key in install.company()] == [True]
    (kept,) = stored(install, default_row)
    assert (kept.name, kept.kept) == ("kimi-k3.1-pro", True)
    assert [event[0] for event in events(install)] == ["kept", "upgraded"]


def test_first_start_of_an_empty_installation_records_the_upgrade_with_nothing_to_keep(install):  # noqa: F811
    _, default_row, _ = tables()
    install.start()
    assert names() == [] and stored(install, default_row) == []
    assert events(install) == [("upgraded", None, "gateway-upgrade")]


def test_kept_default_given_back_when_the_lists_name_one(install):  # noqa: F811
    from app.gateway.provider_keys.model_choices import load_choices

    _, default_row, _ = tables()
    seeded(install, DEEPSEEK_API_KEY=SEED, MOONSHOT_API_KEY=SEED)
    config = install.start()
    named = config.model_copy(update={"model_policy": {**config.model_policy, "requested_default": "kimi-k3.1-pro"}})
    asyncio.run(load_choices(get_session_factory(), named))
    assert stored(install, default_row) == []
    assert events(install)[-1] == ("released", "deepseek-v4", "gateway-start")
    # Never kept again.
    asyncio.run(load_choices(get_session_factory(), config))
    assert stored(install, default_row) == [] and len(events(install)) == 3


def test_an_administrators_pick_outranks_a_new_lists_default(install):  # noqa: F811
    from app.gateway.provider_keys.model_choices import load_choices

    seeded(install, DEEPSEEK_API_KEY=SEED, MOONSHOT_API_KEY=SEED)
    config = install.start()
    choose("kimi-k3.1-pro")
    named = config.model_copy(update={"model_policy": {**config.model_policy, "requested_default": "deepseek-v4"}})
    asyncio.run(load_choices(get_session_factory(), named))
    _, default_row, _ = tables()
    (chosen,) = stored(install, default_row)
    assert (chosen.name, chosen.kept) == ("kimi-k3.1-pro", False)
    assert get_app_config().default_row() == "kimi-k3.1-pro"


def test_an_earlier_disabled_saved_model_is_converted_once(install):  # noqa: F811
    switch_row, _, _ = tables()
    install.save_model(name="kept", provider="openai-compatible", model="example-chat", base_url=OWN_ADDRESS, api_key=SAVED)
    install.save_model(name="switched-off", provider="openai-compatible", model="example-reasoner", base_url=OWN_ADDRESS, api_key=SAVED, enabled=False)
    config = install.start()

    (key,) = install.company()
    assert all("off" not in model for model in key.models)
    (row,) = stored(install, switch_row)
    assert (row.name, row.off, row.by_id, row.by) == ("switched-off", True, "gateway-move", "")
    assert row.at.replace(tzinfo=UTC) == key.added_at.replace(tzinfo=UTC)
    assert ("off", "switched-off", "gateway-move") in events(install)
    assert names() == ["kept"] and [info.name for info in config.row_infos()] == ["kept", "switched-off"]
    # A second start converts nothing more.
    recorded = events(install)
    install.start()
    assert events(install) == recorded and len(stored(install, switch_row)) == 1


def test_importing_a_disabled_model_on_an_existing_key(install):  # noqa: F811
    from app.gateway.provider_keys.move import MOVED
    from deerflow.persistence.company_models import CompanyModelEvent

    install.stop()
    provider, model_id = FLASH.split(":")
    key_id = add_key(model_id, key=SAVED)
    before = key_row(install, key_id)
    install.save_model(name="archive", provider=provider, model=PRO.split(":")[1], api_key=SAVED, enabled=False)
    install.start()
    key = key_row(install, key_id)
    (moved,) = [e for e in stored(install, CompanyModelEvent) if e.action == MOVED]
    assert moved.occurred_at > before.added_at
    (switch_record,) = stored(install, tables()[0])
    assert switch_record.at == moved.occurred_at
    assert key.version == before.version + 2
    latest = asyncio.run(company.events(get_session_factory()))[0]
    assert (latest["id"], latest["action"], latest["actor_id"]) == (key_id, "selection", "gateway-move")
    install.start()
    assert key_row(install, key_id).version == key.version


@pytest.mark.parametrize("missing_history", [False, True])
def test_switch_uses_the_keys_first_move_only(install, missing_history, caplog):  # noqa: F811
    from sqlalchemy import delete

    from app.gateway.provider_keys.move import MOVED, MOVER, move_saved_keys
    from deerflow.persistence.company_models import CompanyModelEvent

    provider, model_id = FLASH.split(":")
    install.save_model(name="first", provider=provider, model=model_id, api_key=SAVED)
    install.start()
    (key,) = install.company()
    (first,) = stored(install, CompanyModelEvent)
    assert first.action == MOVED
    install.save_model(name="archive", provider=provider, model=PRO.split(":")[1], api_key=SAVED, enabled=False)
    install.stop()
    sessions = get_session_factory()
    asyncio.run(move_saved_keys(sessions, get_app_config()))
    assert len([e for e in stored(install, CompanyModelEvent) if e.actor_id == MOVER.id]) == 2

    async def lose_history():
        async with sessions.begin() as db:
            await db.execute(delete(CompanyModelEvent))

    if missing_history:
        asyncio.run(lose_history())
    install.start()
    if missing_history:
        assert stored(install, tables()[0]) == []
        assert any(m.get("off") for m in key_row(install, key.id).models)
        assert "no move record" in caplog.text
    else:
        (switch_record,) = stored(install, tables()[0])
        assert switch_record.at == first.occurred_at


def test_a_moved_mark_on_a_name_the_lists_have_is_kept(install):  # noqa: F811
    switch_row, _, _ = tables()
    seeded(install, DEEPSEEK_API_KEY=SEED)
    install.save_model(name="deepseek-v4", provider="deepseek", model="deepseek-v4-flash", api_key=SAVED, enabled=False)
    install.start()

    (key,) = install.company()
    assert [model.get("off") for model in key.models] == [True]
    assert stored(install, switch_row) == []
    assert "deepseek-v4" in names()


# ── switching and choosing ────────────────────────────────────────────────────


def test_switch_writes_its_row_its_record_and_holds_it(install, caplog):  # noqa: F811
    seeded(install, DEEPSEEK_API_KEY=SEED, MOONSHOT_API_KEY=SEED)
    install.start()
    with caplog.at_level(logging.INFO, logger="app.gateway.provider_keys.model_choices"):
        facts = switch("kimi-k3.1-pro", False)
    assert (facts["name"], facts["on"], facts["by"]) == ("kimi-k3.1-pro", False, "admin") and facts["at"]
    assert names() == ["deepseek-v4"]
    assert events(install)[-1] == ("off", "kimi-k3.1-pro", "admin-1")
    assert "kimi-k3.1-pro switched off by admin" in caplog.text and SEED not in caplog.text
    switch("kimi-k3.1-pro", True)
    assert names() == ["deepseek-v4", "kimi-k3.1-pro"]


def test_repeating_a_switch_writes_nothing(install):  # noqa: F811
    switch_row, _, _ = tables()
    seeded(install, DEEPSEEK_API_KEY=SEED, MOONSHOT_API_KEY=SEED)
    install.start()
    first = switch("kimi-k3.1-pro", False)
    recorded, rows = events(install), [(row.name, row.by_id, row.at) for row in stored(install, switch_row)]

    # The same administrator again (the page's own retry): the row's facts, nothing written.
    assert switch("kimi-k3.1-pro", False) == first
    # A colleague who saw it on: refused, told who switched it off; it still names the first.
    code, facts = refused(lambda: switch("kimi-k3.1-pro", False, COLLEAGUE))
    assert code == "changed" and facts == first
    assert events(install) == recorded and [(row.name, row.by_id, row.at) for row in stored(install, switch_row)] == rows
    # A row never switched, asked on: nobody switched it, so it is not the asker's own act.
    code, facts = refused(lambda: switch("deepseek-v4", True))
    assert code == "changed" and facts == {"name": "deepseek-v4", "on": True, "by": None, "at": None}


def test_switching_off_the_default_and_the_last_row_get_separate_codes(install):  # noqa: F811
    seeded(install, DEEPSEEK_API_KEY=SEED, MOONSHOT_API_KEY=SEED)
    install.start()
    assert refused(lambda: switch("deepseek-v4", False))[0] == "default"
    switch("kimi-k3.1-pro", False)
    assert refused(lambda: switch("deepseek-v4", False))[0] == "only_model"
    assert refused(lambda: switch("no-such-model", False))[0] == "absent"
    assert names() == ["deepseek-v4"]


def test_choosing_a_default_and_what_the_page_saw(install):  # noqa: F811
    _, default_row, _ = tables()
    seeded(install, DEEPSEEK_API_KEY=SEED, MOONSHOT_API_KEY=SEED)
    install.start()
    switch("kimi-k3.1-pro", False)
    assert refused(lambda: choose("kimi-k3.1-pro"))[0] == "off"
    switch("kimi-k3.1-pro", True)

    facts = choose("kimi-k3.1-pro", seen="deepseek-v4")
    assert (facts["name"], facts["source"], facts["by"]) == ("kimi-k3.1-pro", "administrator", "admin")
    assert get_app_config().models[0].name == "kimi-k3.1-pro"
    recorded = events(install)
    # Chosen already, by this administrator: its facts again, nothing written.
    assert choose("kimi-k3.1-pro") == facts
    # Chosen already, by someone else: refused with the default's facts.
    code, seen = refused(lambda: choose("kimi-k3.1-pro", COLLEAGUE))
    assert code == "changed" and seen == facts
    # A colleague who still saw the earlier default: refused, nothing written.
    code, seen = refused(lambda: choose("deepseek-v4", COLLEAGUE, seen="deepseek-v4"))
    assert code == "changed" and seen["name"] == "kimi-k3.1-pro"
    assert events(install) == recorded
    # Without what the page saw, nothing is checked.
    assert choose("deepseek-v4", COLLEAGUE)["by"] == "colleague"
    (row,) = stored(install, default_row)
    assert (row.name, row.by_id, row.kept) == ("deepseek-v4", "admin-2", False)


def test_a_default_the_lists_or_the_upgrade_gave_is_nobodys_own_choice(install):  # noqa: F811
    seeded(install, DEEPSEEK_API_KEY=SEED, MOONSHOT_API_KEY=SEED)
    install.start()
    code, facts = refused(lambda: choose("deepseek-v4"))
    assert code == "changed" and (facts["name"], facts["source"]) == ("deepseek-v4", "upgrade")


# ── the guard on key changes ──────────────────────────────────────────────────


def test_removing_the_only_key_is_refused_until_the_last_model_is_acknowledged(install, caplog):  # noqa: F811
    install.start()
    one = add_key("deepseek-v4-pro")
    assert names() == [PRO]

    assert refused(lambda: remove(install, one))[0] == "last_model"
    assert names() == [PRO] and len(install.company()) == 1
    with caplog.at_level(logging.WARNING, logger="app.gateway.provider_keys.model_choices"):
        remove(install, one, last_model=True)
    assert install.company() == [] and names() == []
    assert get_app_config().default_row() is None
    (line,) = [record.getMessage() for record in caplog.records if record.name == "app.gateway.provider_keys.model_choices"]
    assert "admin" in line and one in line and "removed" in line and OTHER not in caplog.text


def test_an_empty_selection_needs_the_acknowledgement(install):  # noqa: F811
    install.start()
    one = add_key("deepseek-v4-pro")
    assert refused(lambda: select_models(install, one))[0] == "last_model"
    assert [model["id"] for model in key_row(install, one).models] == ["deepseek-v4-pro"]
    select_models(install, one, last_model=True)
    assert names() == []


def test_a_key_alone_holding_the_default_beside_other_rows_on_is_refused_as_default(install):  # noqa: F811
    seeded(install, DEEPSEEK_API_KEY=SEED)
    install.start()
    one = add_key("deepseek-v4-flash")
    choose(FLASH)
    assert refused(lambda: remove(install, one))[0] == "default"
    assert refused(lambda: remove(install, one, last_model=True))[0] == "default"
    assert refused(lambda: select_models(install, one))[0] == "default"
    assert get_app_config().default_row() == FLASH
    # With a second key serving FLASH, removing the first is fine.
    add_key("deepseek-v4-flash", key=SECOND)
    remove(install, one)
    assert get_app_config().default_row() == FLASH


def test_rows_already_off_leave_a_removal_as_last_model(install):  # noqa: F811
    seeded(install, DEEPSEEK_API_KEY=SEED)
    install.start()
    one = add_key("deepseek-v4-flash")
    choose(FLASH)
    switch("deepseek-v4", False)
    assert refused(lambda: remove(install, one))[0] == "last_model"
    remove(install, one, last_model=True)
    assert names() == []


def test_a_change_that_keeps_the_default_needs_no_acknowledgement(install):  # noqa: F811
    # A third model stays beside the default: still nothing to refuse.
    seeded(install, DEEPSEEK_API_KEY=SEED, MOONSHOT_API_KEY=SEED)
    install.start()
    one = add_key("deepseek-v4-flash")
    assert get_app_config().default_row() == "deepseek-v4"
    remove(install, one)
    assert names() == ["deepseek-v4", "kimi-k3.1-pro"]


def test_describe_carries_the_row_version(install):  # noqa: F811
    install.start()
    one = add_key("deepseek-v4-pro", "deepseek-v4-flash")
    assert company.describe(key_row(install, one), company.cipher(), {})["version"] == 1
    select_models(install, one, "deepseek-v4-pro")
    assert company.describe(key_row(install, one), company.cipher(), {})["version"] == 2


# ── the routes of "Provider keys" ─────────────────────────────────────────────


def test_provider_keys_refuse_emptying_the_list(install, caplog):  # noqa: F811
    from app.gateway.provider_keys.service import ProviderKeysRefused

    install.start()
    asyncio.run(install.service.put("deepseek", SAVED, **ADMIN))
    assert names() == ["deepseek-v4"]
    with caplog.at_level(logging.WARNING, logger="app.gateway.provider_keys.service"), pytest.raises(ProviderKeysRefused) as caught:
        asyncio.run(install.service.remove("deepseek", **ADMIN))
    assert (caught.value.code, caught.value.status) == ("last_model", 409)
    assert "confirm" not in caught.value.message.lower()
    assert "AI models" in caught.value.message
    (key,) = install.company()
    assert names() == ["deepseek-v4"]
    (line,) = [record.getMessage() for record in caplog.records if record.name == "app.gateway.provider_keys.service" and "refused" in record.getMessage()]
    assert key.id in line and "last_model" in line and SAVED not in caplog.text


def test_provider_keys_removal_of_the_defaults_only_key_is_refused_as_default(install):  # noqa: F811
    from app.gateway.provider_keys.service import ProviderKeysRefused

    install.start()
    asyncio.run(install.service.put("deepseek", SAVED, **ADMIN))
    add_key("deepseek-v4-flash")
    assert get_app_config().default_row() == "deepseek-v4"
    with pytest.raises(ProviderKeysRefused) as caught:
        asyncio.run(install.service.remove("deepseek", **ADMIN))
    assert (caught.value.code, caught.value.status) == ("default", 409)
    choose(FLASH)
    assert asyncio.run(install.service.remove("deepseek", **ADMIN))["action"] == "removed"


def test_provider_keys_setting_a_key_maps_the_guards_refusal(install, monkeypatch, caplog):  # noqa: F811
    from app.gateway.provider_keys import model_choices
    from app.gateway.provider_keys.service import ProviderKeysRefused

    install.start()
    asyncio.run(install.service.put("deepseek", SAVED, **ADMIN))
    (before,) = install.company()

    async def refuse(*args, **kwargs):
        raise company.Conflict("default")

    monkeypatch.setattr(model_choices, "keep_default", refuse)
    with caplog.at_level(logging.WARNING, logger="app.gateway.provider_keys.service"), pytest.raises(ProviderKeysRefused) as caught:
        asyncio.run(install.service.put("deepseek", SECOND, **ADMIN))
    assert (caught.value.code, caught.value.status) == ("default", 409)
    (after,) = install.company()
    assert (after.ciphertext, after.version) == (before.ciphertext, before.version)
    assert "change" in caught.value.message.lower() and "default" in caught.value.message.lower()
    assert before.id in caplog.text and SECOND not in caplog.text and SAVED not in caplog.text


# ── no wrapping secret ────────────────────────────────────────────────────────


def test_without_the_secret_nothing_is_converted_and_choices_still_work(install, cn):  # noqa: F811
    switch_row, _, _ = tables()
    install.save_model(name="kept", provider="openai-compatible", model="example-chat", base_url=OWN_ADDRESS, api_key=SAVED)
    install.save_model(name="switched-off", provider="openai-compatible", model="example-reasoner", base_url=OWN_ADDRESS, api_key=SAVED, enabled=False)
    install.start()
    # An earlier release's mark, as this release would find it on a key it did not move.
    engine = create_engine(f"sqlite:///{install.root / 'gateway.db'}")
    with Session(engine) as session:
        session.query(switch_row).delete()
        from deerflow.persistence.company_models import CompanyModelKey

        (key,) = session.scalars(select(CompanyModelKey))
        key.models = [dict(model, off=True) if model["name"] == "switched-off" else model for model in key.models]
        session.commit()
    engine.dispose()

    seeded(install, DEEPSEEK_API_KEY=SEED, MOONSHOT_API_KEY=SEED)
    install.monkeypatch.delenv(WRAPPING_KEY_ENV)
    install.start()
    assert stored(install, switch_row) == []
    assert [model.get("off") for model in install.company()[0].models] == [None, True]
    assert choose("kimi-k3.1-pro")["source"] == "administrator"
    assert switch("deepseek-v4", False)["on"] is False
    assert names() == ["kimi-k3.1-pro"]
    code, report = cn()
    day = datetime.now(UTC).date().isoformat()
    assert f"deepseek-v4: off, switched off by admin on {day}" in report["choices"]


def test_without_the_secret_a_provider_keys_removal_is_not_refused(install):  # noqa: F811
    install.save_key("deepseek", SAVED)
    install.start()
    (key,) = install.company()
    assert key.setting == "DEEPSEEK_API_KEY" and names() == ["deepseek-v4"]
    install.monkeypatch.delenv(WRAPPING_KEY_ENV)
    install.start()
    # Nothing is held without the secret, so the removal takes nothing from the list.
    assert asyncio.run(install.service.remove("deepseek", **ADMIN))["action"] == "removed"
    assert install.company() == []


# ── a setting joining or leaving a key renames the rows it serves ────────────


def test_a_setting_joining_the_only_key_renames_its_row_and_is_not_refused(install):  # noqa: F811
    install.start()
    add_key("deepseek-v4-pro", key=SAVED)
    assert names() == [PRO] and get_app_config().default_row() == PRO
    # The setting's row serves the same model under the setting's own name: nothing could be chosen before.
    asyncio.run(install.service.put("deepseek", SAVED, **ADMIN))
    assert names() == ["deepseek-v4"] and get_app_config().default_row() == "deepseek-v4"
    # Leaving gives the row its earlier name back.
    asyncio.run(install.service.remove("deepseek", **ADMIN))
    assert names() == [PRO] and get_app_config().default_row() == PRO


def off_rows() -> list[str]:
    return [info.name for info in get_app_config().row_infos() if info.off is not None]


def test_a_chosen_default_follows_its_model_when_a_setting_renames_its_row(install):  # noqa: F811
    seeded(install, MOONSHOT_API_KEY=SEED)
    install.start()
    add_key("deepseek-v4-pro", key=SAVED)
    choose(PRO)
    # The setting's row is the same model under the lists' name: the default is still the one chosen.
    asyncio.run(install.service.put("deepseek", SAVED, **ADMIN))
    facts = get_app_config().default_facts()
    assert (facts.name, facts.source, facts.by) == ("deepseek-v4", "administrator", "admin")
    asyncio.run(install.service.remove("deepseek", **ADMIN))
    facts = get_app_config().default_facts()
    assert (facts.name, facts.source) == (PRO, "administrator")


@pytest.mark.parametrize("rename", ["same value", "another value", "restart with the provider's key"])
def test_a_switched_off_model_stays_off_under_the_name_its_row_takes(install, rename):  # noqa: F811
    seeded(install, MOONSHOT_API_KEY=SEED)
    install.start()
    add_key("deepseek-v4-pro", key=SAVED)
    switch(PRO, False)
    if rename == "same value":
        asyncio.run(install.service.put("deepseek", SAVED, **ADMIN))
    elif rename == "another value":
        asyncio.run(install.service.put("deepseek", SECOND, **ADMIN))
    else:
        seeded(install, MOONSHOT_API_KEY=SEED, DEEPSEEK_API_KEY=SEED)
        install.start()
    assert names() == ["kimi-k3.1-pro"] and off_rows() == ["deepseek-v4"]
    # The switch keeps the name it was made under, and its maker.
    (row,) = stored(install, tables()[0])
    assert (row.name, row.off, row.by_id) == (PRO, True, ACTOR.id)


def test_a_row_switched_off_under_a_settings_name_stays_off_when_the_setting_leaves(install):  # noqa: F811
    seeded(install, MOONSHOT_API_KEY=SEED)
    install.start()
    add_key("deepseek-v4-pro", key=SAVED)
    asyncio.run(install.service.put("deepseek", SAVED, **ADMIN))
    switch("deepseek-v4", False)
    asyncio.run(install.service.remove("deepseek", **ADMIN))
    assert names() == ["kimi-k3.1-pro"] and off_rows() == [PRO]


def test_switching_a_renamed_row_on_takes_over_its_switch(install):  # noqa: F811
    seeded(install, MOONSHOT_API_KEY=SEED)
    install.start()
    add_key("deepseek-v4-pro", key=SAVED)
    switch(PRO, False)
    asyncio.run(install.service.put("deepseek", SAVED, **ADMIN))
    assert switch("deepseek-v4", True, COLLEAGUE)["on"] is True
    assert off_rows() == [] and [(row.name, row.off) for row in stored(install, tables()[0])] == [("deepseek-v4", False)]
    # Back under its earlier name, the model is still on.
    asyncio.run(install.service.remove("deepseek", **ADMIN))
    assert names() == ["kimi-k3.1-pro", PRO] and off_rows() == []


def test_swapping_every_model_of_the_only_key_is_refused_as_default(install):  # noqa: F811
    install.start()
    one = add_key("deepseek-v4-flash", "deepseek-v4-pro")
    choose(PRO)
    # No model of today stays: the new one must be added and chosen before the old ones go.
    code, _ = refused(lambda: select_models(install, one, "deepseek-flash"))
    assert code == "default"
    assert sorted(names()) == sorted([FLASH, PRO]) and get_app_config().default_row() == PRO


# ── a merge that fails ────────────────────────────────────────────────────────


@pytest.fixture
def failing_merge(monkeypatch, caplog):
    """Make every merge of the company's keys raise, with a text that must not reach the log."""
    from deerflow.config import company_keys

    def fail(*args, **kwargs):
        raise RuntimeError("text-of-the-failure")

    caplog.set_level(logging.ERROR)
    return lambda: monkeypatch.setattr(company_keys, "_merge", fail)


def logged_class_only(caplog) -> bool:
    """The choices' own line names the error's class, and no line quotes its text."""
    own = [record.getMessage() for record in caplog.records if record.name == "app.gateway.provider_keys.model_choices"]
    return any("RuntimeError" in line for line in own) and "text-of-the-failure" not in caplog.text


def test_a_first_start_whose_merge_fails_starts_and_writes_nothing(install, failing_merge, caplog, monkeypatch):  # noqa: F811
    from deerflow.config import company_keys

    _, default_row, _ = tables()
    seeded(install, DEEPSEEK_API_KEY=SEED, MOONSHOT_API_KEY=SEED)
    working = company_keys._merge
    failing_merge()
    install.start()
    assert stored(install, default_row) == [] and events(install) == []
    assert logged_class_only(caplog)
    monkeypatch.setattr(company_keys, "_merge", working)
    install.start()
    assert [event[0] for event in events(install)] == ["kept", "upgraded"]


def test_a_switch_whose_merge_fails_applies_to_the_lists(install, failing_merge, caplog):  # noqa: F811
    seeded(install, DEEPSEEK_API_KEY=SEED, MOONSHOT_API_KEY=SEED)
    install.start()
    failing_merge()
    assert switch("kimi-k3.1-pro", False)["on"] is False
    assert [(row.name, row.off) for row in stored(install, tables()[0])] == [("kimi-k3.1-pro", True)]
    assert logged_class_only(caplog)


def test_a_default_chosen_while_the_merge_fails_applies_to_the_lists(install, failing_merge, caplog):  # noqa: F811
    seeded(install, DEEPSEEK_API_KEY=SEED, MOONSHOT_API_KEY=SEED)
    install.start()
    failing_merge()
    assert choose("kimi-k3.1-pro")["name"] == "kimi-k3.1-pro"
    assert [(row.name, row.kept) for row in stored(install, tables()[1])] == [("kimi-k3.1-pro", False)]
    assert logged_class_only(caplog)


def test_a_company_key_removed_while_the_merge_fails_is_removed(install, failing_merge, caplog):  # noqa: F811
    install.start()
    one = add_key("deepseek-v4-pro")
    failing_merge()
    remove(install, one)
    assert install.company() == [] and logged_class_only(caplog)


@pytest.mark.parametrize("act", ["put", "remove"])
def test_a_provider_key_changed_while_the_merge_fails_is_changed(install, failing_merge, caplog, act):  # noqa: F811
    seeded(install, MOONSHOT_API_KEY=SEED)
    install.start()
    add_key("deepseek-v4-pro", key=SAVED)
    if act == "remove":
        asyncio.run(install.service.put("deepseek", SAVED, **ADMIN))
    failing_merge()
    if act == "put":
        asyncio.run(install.service.put("deepseek", SECOND, **ADMIN))
    else:
        asyncio.run(install.service.remove("deepseek", **ADMIN))
    assert logged_class_only(caplog)
    # The change is stored: the setting's key is the new value, or gone.
    wrapper = company.cipher()
    setting_keys = [company.read_key(key, wrapper).key for key in install.company() if key.setting == "DEEPSEEK_API_KEY"]
    assert setting_keys == ([SECOND] if act == "put" else [])


# ── racing writers ────────────────────────────────────────────────────────────


def test_a_switch_and_a_key_removal_racing_leave_the_default_offered(install):  # noqa: F811
    from app.gateway.provider_keys import model_choices

    seeded(install, DEEPSEEK_API_KEY=SEED)
    install.start()
    one = add_key("deepseek-v4-flash")
    choose(FLASH)
    row = key_row(install, one)

    async def both():
        return await asyncio.gather(
            model_choices.switch(get_session_factory(), "deepseek-v4", False, ACTOR),
            company.change(get_session_factory(), row, ACTOR, "removed"),
            return_exceptions=True,
        )

    switched, removal = asyncio.run(both())
    # In either order the switch goes through and the removal is refused: first as the default's
    # last key beside a row on, or, after the switch, as the last model.
    assert switched["on"] is False
    assert isinstance(removal, company.Conflict) and str(removal) in {"default", "last_model"}
    assert names() == [FLASH] and get_app_config().default_row() == FLASH
    assert [key.id for key in install.company()] == [one]


def test_a_default_chosen_while_its_key_is_removed_stays_offered(install):  # noqa: F811
    from app.gateway.provider_keys import model_choices

    seeded(install, DEEPSEEK_API_KEY=SEED)
    install.start()
    one = add_key("deepseek-v4-flash")
    row = key_row(install, one)

    async def both():
        return await asyncio.gather(
            model_choices.choose_default(get_session_factory(), FLASH, ACTOR, company_pays=True),
            company.change(get_session_factory(), row, ACTOR, "removed"),
            return_exceptions=True,
        )

    chosen, removal = asyncio.run(both())
    # One of the two is refused, whichever ran first; the default is offered either way.
    if isinstance(chosen, company.Conflict):
        assert str(chosen) == "absent" and not isinstance(removal, Exception)
        assert install.company() == [] and get_app_config().default_row() == "deepseek-v4"
    else:
        assert isinstance(removal, company.Conflict) and str(removal) == "default"
        assert [key.id for key in install.company()] == [one] and get_app_config().default_row() == FLASH


# ── what `cn models` says ─────────────────────────────────────────────────────


def test_cn_models_dates_the_kept_default_on_a_new_database(install, cn):  # noqa: F811
    install.stop()
    add_key(FLASH.split(":")[1])
    install.start()
    code, report = cn()
    assert code == 0
    (default,) = stored(install, tables()[1])
    assert report["choices"][0] == f"default in force: {default.name}, kept at startup on {default.at.date()}"


def test_cn_models_lists_each_row_the_default_and_the_latest_choices(install, cn):  # noqa: F811
    seeded(install, DEEPSEEK_API_KEY=SEED, MOONSHOT_API_KEY=SEED)
    install.start()
    choose("kimi-k3.1-pro")
    switch("deepseek-v4", False)
    code, report = cn()
    assert code == 0
    day = datetime.now(UTC).date().isoformat()
    assert report["choices"][0] == f"default in force: kimi-k3.1-pro, chosen by admin on {day}"
    assert f"deepseek-v4: off, switched off by admin on {day}" in report["choices"] and "kimi-k3.1-pro: on" in report["choices"]
    assert report["choice_events"] == [f"{day} off deepseek-v4 by admin", f"{day} chosen kimi-k3.1-pro by admin", f"{day} upgraded by gateway-upgrade", f"{day} kept deepseek-v4 by gateway-upgrade"]
    assert SEED not in json.dumps(report)


def test_cn_models_check_flags_a_candidate_against_stored_switches(install, cn, capsys, tmp_path):  # noqa: F811
    from app.connections import cli

    seeded(install, DEEPSEEK_API_KEY=SEED, MOONSHOT_API_KEY=SEED)
    install.start()
    candidate = tmp_path / "models.yaml"
    # A customer's file that keeps one of the two models.
    deepseek = {"name": "deepseek-v4", "display_name": "DeepSeek V4", "model": "deepseek-v4-pro", "model_provider": "deepseek", "api_key": "$DEEPSEEK_API_KEY"}
    kimi = {"name": "kimi-k3.1-pro", "display_name": "Kimi K3.1 Pro", "model": "kimi-k3.1-pro", "model_provider": "moonshot-cn", "api_key": "$MOONSHOT_API_KEY"}

    def check(*rows) -> tuple[int, list[str]]:
        candidate.write_text(yaml.safe_dump({"format": 2, "models": list(rows)}), encoding="utf-8")
        code = cli.main(["models", "--check", str(candidate)])
        report = json.loads(capsys.readouterr().out)
        assert "warnings" in report, report
        return code, report["warnings"]

    # deepseek-v4 is the default kept at the upgrade, nobody's pick: a file without it warns of nothing.
    assert get_app_config().default_facts().source == "upgrade"
    assert check(kimi) == (0, [])
    choose("kimi-k3.1-pro")
    switch("deepseek-v4", False)
    code, warnings = check(deepseek)
    assert code == 0
    assert warnings == [
        "with this file and today's switches, every model would be off",
        "this file leaves out kimi-k3.1-pro, the default admin chose; another model would be the default",
    ]


def test_cn_models_names_a_row_switched_off_by_the_move(install, cn):  # noqa: F811
    install.save_model(name="kept", provider="openai-compatible", model="example-chat", base_url=OWN_ADDRESS, api_key=SAVED)
    install.save_model(name="switched-off", provider="openai-compatible", model="example-reasoner", base_url=OWN_ADDRESS, api_key=SAVED, enabled=False)
    install.start()
    _, report = cn()
    (line,) = [line for line in report["choices"] if line.startswith("switched-off")]
    assert "earlier release" in line and "by" not in line.split(",")[1]


@pytest.mark.parametrize("cause", ["lists", "removed", "unticked", "unreadable"])
def test_cn_models_reports_every_model_off_whatever_the_cause(install, cn, cause):  # noqa: F811
    from app.connections.model_command import NONE_ON

    if cause == "lists":
        seeded(install, DEEPSEEK_API_KEY=SEED)
        install.start()
        assert names() == ["deepseek-v4"]
        install.seed.pop("DEEPSEEK_API_KEY")
        install.start()
    else:
        install.start()
        one = add_key("deepseek-v4-pro")
        if cause == "removed":
            remove(install, one, last_model=True)
        elif cause == "unticked":
            select_models(install, one, last_model=True)
        else:
            install.monkeypatch.setenv(WRAPPING_KEY_ENV, "z" * 44)
            install.start()
    code, report = cn()
    assert names() == []
    assert report["choices"][0] == NONE_ON
    assert code == 1 and report["failing"]


def test_cn_models_says_a_state_of_a_key_serving_only_rows_switched_off_is_not_in_use(install, cn, monkeypatch):  # noqa: F811
    from test_model_key_state_store import DEEPSEEK as DEEPSEEK_KEY
    from test_model_key_state_store import NOW, begin

    from deerflow.config import key_states

    monkeypatch.setattr(key_states, "clock", lambda: NOW)
    seeded(install, DEEPSEEK_API_KEY=SEED)
    install.start()
    add_key("deepseek-v4-flash")
    choose(FLASH)
    switch("deepseek-v4", False)
    begin(DEEPSEEK_KEY)

    code, report = cn()
    (line,) = report["states"]
    assert line.startswith("DEEPSEEK_API_KEY") and line.endswith("not in use: every model it serves is switched off")
    assert code == 0 and report["failing"] == []


def test_cn_models_says_a_note_of_a_key_serving_only_rows_switched_off_is_not_in_use(install, cn, monkeypatch):  # noqa: F811
    from test_model_key_state_store import DEEPSEEK as DEEPSEEK_KEY
    from test_model_key_state_store import NOW, note

    from deerflow.config import key_states

    monkeypatch.setattr(key_states, "clock", lambda: NOW)
    seeded(install, DEEPSEEK_API_KEY=SEED)
    install.start()
    add_key("deepseek-v4-flash")
    choose(FLASH)
    switch("deepseek-v4", False)
    assert note(DEEPSEEK_KEY)

    code, report = cn()
    (line,) = report["states"]
    assert "refuses, reason unknown" in line and line.endswith("not in use: every model it serves is switched off")
    assert code == 0 and report["failing"] == []
