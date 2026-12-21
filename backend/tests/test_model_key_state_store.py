"""States in the Gateway's database: written with their record, held, logged, read back at a start, ended when a key is replaced; and what ``cn models`` says of them.

Each case runs on ``test_move_saved_keys``'s deployment: the compose
profile's own renderer and catalogue, a database, and this release's start
(``Install.start``, the path the Gateway runs). States are begun and changed
through the Gateway's own write path; nothing in the product begins one yet.
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import yaml
from alembic import command
from sqlalchemy import create_engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from test_migration_0059_synths import template as template  # noqa: F401 -- fixture
from test_move_saved_keys import OTHER, OWN_ADDRESS, SAVED, SECRET, SEED, install, seeded  # noqa: F401 -- fixture

from app.gateway.provider_keys import company, model_choices
from app.gateway.provider_keys import key_states as state_store
from app.gateway.provider_keys.cipher import PREVIOUS_WRAPPING_KEY_ENV, WRAPPING_KEY_ENV
from deerflow.config import key_states
from deerflow.config.app_config import get_app_config
from deerflow.config.company_keys import KeyRef
from deerflow.persistence.engine import get_session_factory
from deerflow.persistence.model_key_states import ModelKeyState, ModelKeyStateEvent

DEEPSEEK = KeyRef("provider", "DEEPSEEK_API_KEY")
OPENAI_SEED = "seed-stand-in-key-environment-0006"
REPLACED = "replaced-stand-in-key-environment-0007"
NEW_SECRET = "n" * 44
NOW = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
ACTOR = company.Actor("admin-1", "admin")


@pytest.fixture(autouse=True)
def _no_states():
    key_states.forget_states()
    yield
    key_states.forget_states()


@pytest.fixture
def at(monkeypatch):
    """Set the wall clock states are timed by."""

    def set_to(moment: datetime) -> None:
        monkeypatch.setattr(key_states, "clock", lambda: moment)

    set_to(NOW)
    return set_to


def begin(subject: KeyRef, kind: str = "at_limit", *, model: str | None = None, provider: str = "deepseek"):
    return asyncio.run(state_store.begin(get_session_factory(), get_app_config(), subject, kind, model=model, provider=provider))


def change(subject: KeyRef, kind: str, *, model: str | None = None):
    return asyncio.run(state_store.change(get_session_factory(), get_app_config(), subject, kind, model=model))


def end(subject: KeyRef, *, model: str | None = None):
    return asyncio.run(state_store.end(get_session_factory(), subject, model=model, by="operator"))


def held(subject: KeyRef, model: str | None = None):
    return key_states.held_states().by_subject.get((subject, model))


def line(row: str) -> list[str]:
    """The line the next message asking *row* is built with."""
    return list(get_app_config().get_model_config(row).fallbacks)


def restart(install):  # noqa: F811
    """A new process on the same database: nothing held until the start reads it."""
    key_states.forget_states()
    return install.start()


def logged(caplog) -> list[str]:
    """What the state store logged; other loggers write to the same capture."""
    return [record.getMessage() for record in caplog.records if record.name == state_store.__name__]


def stored(install, table) -> list:  # noqa: F811
    engine = create_engine(f"sqlite:///{install.root / 'gateway.db'}")
    try:
        with Session(engine) as session:
            return list(session.scalars(select(table).order_by(table.id)))
    finally:
        engine.dispose()


def add_company_key(key: str = OTHER, models=("deepseek-v4-pro",)) -> str:
    return asyncio.run(company.change(get_session_factory(), company.new_key("deepseek", "https://api.deepseek.com", ACTOR, False), ACTOR, "added", key=key, models=[{"id": model} for model in models]))


def company_row(install, key_id: str):  # noqa: F811
    return next(row for row in install.company() if row.id == key_id)


# ── the tables ────────────────────────────────────────────────────────────────


def test_0070_adds_the_state_tables_and_downgrade_drops_them(template):
    db = template.blank()
    db.upgrade("0069_company_key_marks")
    before = db.contents()

    db.upgrade("0070_model_key_states")
    assert db.rows("model_key_states") == [] and db.rows("model_key_state_events") == []
    db.write(
        "INSERT INTO model_key_states (id, key_kind, key_ref, key_digest, model, provider, kind, began_at, due_at, wait_minutes, checked_at)"
        " VALUES ('one', 'provider', 'DEEPSEEK_API_KEY', NULL, '', 'deepseek', 'at_limit', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, 10, NULL)"
    )
    db.write("INSERT INTO model_key_state_events (key_kind, key_ref, model, kind, action, \"by\", \"at\") VALUES ('provider', 'DEEPSEEK_API_KEY', '', 'at_limit', 'began', 'check', CURRENT_TIMESTAMP)")
    with pytest.raises(IntegrityError):
        # One state for a subject.
        db.write(
            "INSERT INTO model_key_states (id, key_kind, key_ref, key_digest, model, provider, kind, began_at, due_at, wait_minutes, checked_at)"
            " VALUES ('two', 'provider', 'DEEPSEEK_API_KEY', NULL, '', 'deepseek', 'refused', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, 60, NULL)"
        )
    # Run again over the tables it made, it changes nothing.
    command.stamp(db.config, "0069_company_key_marks")
    db.upgrade("0070_model_key_states")
    assert len(db.rows("model_key_states")) == 1 and len(db.rows("model_key_state_events")) == 1

    db.downgrade("0069_company_key_marks")
    assert db.contents() == before


# ── writing a state ───────────────────────────────────────────────────────────


def test_a_state_is_written_with_its_record_held_and_logged_without_the_key(install, at, caplog):  # noqa: F811
    seeded(install, DEEPSEEK_API_KEY=SEED)
    install.start()

    with caplog.at_level(logging.INFO, logger="app.gateway.provider_keys.key_states"):
        began = begin(DEEPSEEK)

    assert held(DEEPSEEK) == began
    assert (began.kind, began.provider, began.began_at, began.wait, began.due_at, began.checked_at) == ("at_limit", "deepseek", NOW, 10, NOW + timedelta(minutes=10), NOW)
    (row,) = stored(install, ModelKeyState)
    assert (row.key_kind, row.key_ref, row.model, row.kind, row.wait_minutes) == ("provider", "DEEPSEEK_API_KEY", "", "at_limit", 10)
    assert row.key_digest and SEED not in row.key_digest
    (event,) = stored(install, ModelKeyStateEvent)
    assert (event.key_kind, event.key_ref, event.model, event.kind, event.action, event.by) == ("provider", "DEEPSEEK_API_KEY", "", "at_limit", "began", "check")
    (line,) = logged(caplog)
    assert "DEEPSEEK_API_KEY" in line and "deepseek" in line and "at_limit" in line and "began" in line
    assert SEED not in caplog.text and row.key_digest not in caplog.text

    caplog.clear()
    with caplog.at_level(logging.INFO, logger="app.gateway.provider_keys.key_states"):
        assert end(DEEPSEEK)
    assert held(DEEPSEEK) is None and stored(install, ModelKeyState) == []
    assert [(event.action, event.by) for event in stored(install, ModelKeyStateEvent)] == [("began", "check"), ("ended", "operator")]
    (line,) = logged(caplog)
    assert "DEEPSEEK_API_KEY" in line and "deepseek" in line and "at_limit" in line and "ended" in line


def test_a_company_keys_state_is_logged_as_a_companys_key(install, at, caplog):  # noqa: F811
    install.start()
    one = add_company_key()

    with caplog.at_level(logging.INFO, logger="app.gateway.provider_keys.key_states"):
        begin(KeyRef("company", one))

    (line,) = logged(caplog)
    assert "a company's key" in line and "deepseek" in line and "at_limit" in line
    assert one not in line and OTHER not in line


def test_the_same_kind_again_doubles_the_wait_and_another_kind_starts_at_its_first(install, at):  # noqa: F811
    seeded(install, DEEPSEEK_API_KEY=SEED)
    install.start()
    begin(DEEPSEEK)

    at(NOW + timedelta(minutes=10))
    again = change(DEEPSEEK, "at_limit")
    assert (again.began_at, again.wait, again.due_at, again.checked_at) == (NOW, 20, NOW + timedelta(minutes=30), NOW + timedelta(minutes=10))

    at(NOW + timedelta(minutes=30))
    other = change(DEEPSEEK, "refused")
    assert (other.kind, other.began_at, other.wait, other.due_at) == ("refused", NOW + timedelta(minutes=30), 60, NOW + timedelta(minutes=90))
    assert [(event.action, event.kind) for event in stored(install, ModelKeyStateEvent)] == [("began", "at_limit"), ("changed", "at_limit"), ("changed", "refused")]


# ── a restart, and a key replaced ─────────────────────────────────────────────


def test_states_survive_a_restart_with_their_start_and_wait(install, at):  # noqa: F811
    seeded(install, DEEPSEEK_API_KEY=SEED)
    install.start()
    one = add_company_key()
    begin(DEEPSEEK)
    begin(KeyRef("company", one), "not_answering", model="deepseek-v4-pro")
    at(NOW + timedelta(minutes=10))
    change(DEEPSEEK, "at_limit")

    restart(install)

    kept = held(DEEPSEEK)
    assert (kept.began_at, kept.wait, kept.due_at, kept.checked_at) == (NOW, 20, NOW + timedelta(minutes=30), NOW + timedelta(minutes=10))
    assert held(KeyRef("company", one), "deepseek-v4-pro").began_at == NOW
    # What runs are built from has them too: neither key of the row may be asked.
    assert get_app_config().answers("deepseek-v4") is False


def test_a_new_value_of_the_providers_key_ends_its_state_at_the_start(install, at):  # noqa: F811
    seeded(install, DEEPSEEK_API_KEY=SEED, OPENAI_API_KEY=OPENAI_SEED)
    install.start()
    other = next(row.name for row in get_app_config().rows() if row.name != "deepseek-v4")
    assert "deepseek-v4" in line(other)
    begin(DEEPSEEK)
    # The next message's line has it no more.
    assert "deepseek-v4" not in line(other)

    seeded(install, DEEPSEEK_API_KEY=REPLACED)
    restart(install)

    assert held(DEEPSEEK) is None and stored(install, ModelKeyState) == []
    assert [(event.action, event.by) for event in stored(install, ModelKeyStateEvent)] == [("began", "check"), ("ended", "replaced")]
    # And the next message after the start has it again.
    assert "deepseek-v4" in line(other)


def test_a_providers_key_no_longer_set_ends_its_state_at_the_start(install, at):  # noqa: F811
    seeded(install, DEEPSEEK_API_KEY=SEED, OPENAI_API_KEY=OPENAI_SEED)
    install.start()
    begin(DEEPSEEK)

    del install.seed["DEEPSEEK_API_KEY"]
    restart(install)

    assert held(DEEPSEEK) is None
    assert stored(install, ModelKeyStateEvent)[-1].by == "replaced"


def test_a_state_sealed_under_the_previous_secret_is_kept_and_sealed_again(install, at):  # noqa: F811
    seeded(install, DEEPSEEK_API_KEY=SEED)
    install.start()
    begin(DEEPSEEK)
    (sealed,) = stored(install, ModelKeyState)

    install.monkeypatch.setenv(WRAPPING_KEY_ENV, NEW_SECRET)
    install.monkeypatch.setenv(PREVIOUS_WRAPPING_KEY_ENV, SECRET)
    restart(install)
    assert held(DEEPSEEK) is not None
    (resealed,) = stored(install, ModelKeyState)
    assert resealed.key_digest != sealed.key_digest

    # The previous secret can go.
    install.monkeypatch.delenv(PREVIOUS_WRAPPING_KEY_ENV)
    restart(install)
    assert held(DEEPSEEK) is not None


def test_with_no_secret_a_state_has_no_digest_and_the_following_start_closes_it(install, at):  # noqa: F811
    seeded(install, DEEPSEEK_API_KEY=SEED)
    install.monkeypatch.delenv(WRAPPING_KEY_ENV)
    install.start()

    begin(DEEPSEEK)
    (row,) = stored(install, ModelKeyState)
    assert row.key_digest is None and held(DEEPSEEK) is not None

    restart(install)
    assert held(DEEPSEEK) is None
    assert stored(install, ModelKeyStateEvent)[-1].by == "replaced"


def test_replacing_or_removing_a_company_key_ends_its_states(install, at):  # noqa: F811
    seeded(install, DEEPSEEK_API_KEY=SEED)
    install.start()
    one = add_company_key()
    entry = f"deepseek-v4~{one}"
    assert entry in line("deepseek-v4")
    begin(KeyRef("company", one))
    # The next message's line leaves the key out while the state lasts.
    assert entry not in line("deepseek-v4")

    asyncio.run(company.change(get_session_factory(), company_row(install, one), ACTOR, "replaced", key=SAVED))
    assert held(KeyRef("company", one)) is None
    assert stored(install, ModelKeyStateEvent)[-1].by == "replaced"
    # A new value of the key: the next message's line has it again.
    assert entry in line("deepseek-v4")

    begin(KeyRef("company", one), "not_answering", model="deepseek-v4-pro")
    assert entry not in line("deepseek-v4")
    asyncio.run(company.change(get_session_factory(), company_row(install, one), ACTOR, "removed"))
    assert held(KeyRef("company", one), "deepseek-v4-pro") is None
    assert stored(install, ModelKeyStateEvent)[-1].by == "removed"
    assert stored(install, ModelKeyState) == []


def test_a_model_the_key_no_longer_reaches_ends_its_state(install, at):  # noqa: F811
    install.start()
    one = add_company_key(models=("deepseek-v4-pro", "deepseek-v4-flash"))
    begin(KeyRef("company", one), "gone", model="deepseek-v4-pro")
    begin(KeyRef("company", one), "not_answering", model="deepseek-v4-flash")

    asyncio.run(company.change(get_session_factory(), company_row(install, one), ACTOR, "selection", models=[{"id": "deepseek-v4-pro"}]))

    assert held(KeyRef("company", one), "deepseek-v4-pro") is not None
    assert held(KeyRef("company", one), "deepseek-v4-flash") is None
    assert [state.model for state in stored(install, ModelKeyState)] == ["deepseek-v4-pro"]


def test_states_stay_on_a_company_key_no_secret_opens(install, at):  # noqa: F811
    install.start()
    one = add_company_key()
    begin(KeyRef("company", one))

    install.monkeypatch.setenv(WRAPPING_KEY_ENV, NEW_SECRET)
    restart(install)

    assert held(KeyRef("company", one)) is not None


def test_replacing_a_migrated_key_ends_the_states_of_the_value_it_replaces(install, at):  # noqa: F811
    seeded(install, MOONSHOT_API_KEY=SEED)
    install.save_key("deepseek", SAVED)
    config = install.start()
    other = next(row.name for row in config.rows() if row.name != "deepseek-v4")
    asyncio.run(model_choices.choose_default(get_session_factory(), other, ACTOR))
    (row,) = [row for row in install.company() if row.setting == "DEEPSEEK_API_KEY"]
    begin(KeyRef("company", row.id))

    asyncio.run(company.change(get_session_factory(), row, ACTOR, "replaced", key=OTHER))
    assert held(KeyRef("company", row.id)) is None
    assert stored(install, ModelKeyStateEvent)[-1].by == "replaced"

    (row,) = [row for row in install.company() if row.setting == "DEEPSEEK_API_KEY"]
    begin(KeyRef("company", row.id))
    asyncio.run(company.change(get_session_factory(), row, ACTOR, "removed"))
    assert held(KeyRef("company", row.id)) is None
    assert stored(install, ModelKeyStateEvent)[-1].by == "removed"


# ── an entry is tied to the key value that actually failed ────────────────────


def begin_from(called, subject: KeyRef, kind: str = "at_limit", *, model: str | None = None):
    """``begin`` as the check calls it: with the configuration the failed call was built from."""
    return asyncio.run(state_store.begin(get_session_factory(), called, subject, kind, model=model, provider="deepseek"))


def test_a_company_key_replaced_after_the_failed_call_gets_no_state(install, at):  # noqa: F811
    seeded(install, DEEPSEEK_API_KEY=SEED)
    install.start()
    one = add_company_key()
    called = get_app_config()
    # Between the failed call and its state, an administrator saves another value under the same key.
    asyncio.run(company.change(get_session_factory(), company_row(install, one), ACTOR, "replaced", key=SAVED))

    assert begin_from(called, KeyRef("company", one)) is None
    assert held(KeyRef("company", one)) is None and stored(install, ModelKeyState) == []
    assert f"deepseek-v4~{one}" in line("deepseek-v4")
    # A call through the value now saved can still lead to a state.
    assert begin_from(get_app_config(), KeyRef("company", one)) is not None


def test_a_company_key_removed_after_the_failed_call_gets_no_state(install, at):  # noqa: F811
    install.start()
    one = add_company_key()
    called = get_app_config()
    # The only key goes, and with it the last model: the administrator said they know.
    asyncio.run(company.change(get_session_factory(), company_row(install, one), ACTOR, "removed", last_model=True))

    assert begin_from(called, KeyRef("company", one)) is None
    assert stored(install, ModelKeyState) == [] and stored(install, ModelKeyStateEvent) == []


def test_a_providers_key_set_again_after_the_failed_call_gets_no_state(install, at):  # noqa: F811
    from deerflow.config.app_config import reset_app_config

    seeded(install, DEEPSEEK_API_KEY=SEED)
    install.start()
    called = get_app_config()
    install.monkeypatch.setenv("DEEPSEEK_API_KEY", REPLACED)
    reset_app_config()

    assert begin_from(called, DEEPSEEK) is None
    assert stored(install, ModelKeyState) == []


def test_a_setting_key_entry_digests_the_value_that_failed(install, at):  # noqa: F811
    seeded(install, DEEPSEEK_API_KEY=SEED)
    install.start()
    called = get_app_config()
    # The process environment says otherwise, as after a change the configuration was not read again for.
    install.monkeypatch.setenv("DEEPSEEK_API_KEY", REPLACED)

    assert begin_from(called, DEEPSEEK) is not None
    install.monkeypatch.setenv("DEEPSEEK_API_KEY", SEED)
    restart(install)
    assert held(DEEPSEEK) is not None


def test_an_entry_for_a_deleted_company_key_is_cleared_on_start(install, at):  # noqa: F811
    from sqlalchemy import text

    install.start()
    one = add_company_key()
    begin(KeyRef("company", one))
    # The row goes without the change that closes its states, as a start's move may delete one.
    engine = create_engine(f"sqlite:///{install.root / 'gateway.db'}")
    try:
        with engine.begin() as connection:
            connection.execute(text("DELETE FROM company_model_keys WHERE id = :id"), {"id": one})
    finally:
        engine.dispose()

    restart(install)

    assert held(KeyRef("company", one)) is None and stored(install, ModelKeyState) == []
    assert [(event.action, event.by) for event in stored(install, ModelKeyStateEvent)] == [("began", "check"), ("ended", "removed")]


@pytest.mark.parametrize("how", ["company keys route", "migrated"])
def test_a_replaced_key_is_never_held_beside_the_state_it_ended(install, at, monkeypatch, how):  # noqa: F811
    """No message can be built between the two with the new value and the old value's state."""
    from deerflow.config import company_keys

    if how == "migrated":
        install.save_key("deepseek", SAVED)
    install.start()
    if how == "company keys route":
        subject = KeyRef("company", add_company_key())
    else:
        (row,) = [row for row in install.company() if row.setting == "DEEPSEEK_API_KEY"]
        subject = KeyRef("company", row.id)
    begin(subject)
    seen = []
    real = company_keys.hold

    def hold(keys, providers, *, version):
        seen.append(held(subject))
        return real(keys, providers, version=version)

    monkeypatch.setattr(company_keys, "hold", hold)
    if how == "company keys route":
        asyncio.run(company.change(get_session_factory(), company_row(install, subject.ref), ACTOR, "replaced", key=SAVED))
    else:
        asyncio.run(company.change(get_session_factory(), row, ACTOR, "replaced", key=OTHER))

    assert seen and all(state is None for state in seen)


def test_the_first_merge_after_a_state_changes_runs_off_the_event_loop(install, at, monkeypatch):  # noqa: F811
    import threading

    from deerflow.config import company_keys

    seeded(install, DEEPSEEK_API_KEY=SEED)
    install.start()
    get_app_config()
    threads = []
    real = company_keys.merge

    def merge(*args, **kwargs):
        threads.append(threading.current_thread())
        return real(*args, **kwargs)

    monkeypatch.setattr(company_keys, "merge", merge)
    for write in (lambda: begin(DEEPSEEK), lambda: change(DEEPSEEK, "at_limit"), lambda: end(DEEPSEEK)):
        threads.clear()
        write()
        assert threads and threading.main_thread() not in threads


def test_a_migrated_key_removed_without_the_secret_warms_the_merge_its_ended_states_change(install, at, monkeypatch):  # noqa: F811
    """Removing needs no secret; the states it ends still change the next merge, which runs in a worker thread."""
    import threading

    from deerflow.config import company_keys

    install.save_key("deepseek", SAVED)
    install.start()
    (row,) = [row for row in install.company() if row.setting == "DEEPSEEK_API_KEY"]
    subject = KeyRef("company", row.id)
    begin(subject)
    monkeypatch.delenv(WRAPPING_KEY_ENV)
    threads = []
    real = company_keys.merge

    def merge(*args, **kwargs):
        threads.append(threading.current_thread())
        return real(*args, **kwargs)

    monkeypatch.setattr(company_keys, "merge", merge)
    asyncio.run(company.change(get_session_factory(), row, ACTOR, "removed"))

    assert held(subject) is None
    assert threads and threading.main_thread() not in threads


# ── the times in force ────────────────────────────────────────────────────────


def test_waits_come_from_the_customer_file(install, at, tmp_path):  # noqa: F811
    customer = tmp_path / "customer-models.yaml"
    entry = {"name": "deepseek-v4", "display_name": "DeepSeek V4", "model_provider": "deepseek", "use": "deerflow.models.patched_deepseek:PatchedChatDeepSeek", "model": "deepseek-v4-pro", "api_key": "$DEEPSEEK_API_KEY"}
    customer.write_text(yaml.safe_dump({"format": 2, "models": [entry], "try_again": {"not_answering": {"first": 5, "longest": 5}}}), encoding="utf-8")
    install.monkeypatch.setenv("HARTMESH_MODELS_FILE", str(customer))
    seeded(install, DEEPSEEK_API_KEY=SEED)
    install.start()

    began = begin(DEEPSEEK, "not_answering", model="deepseek-v4-pro")
    assert began.due_at == NOW + timedelta(minutes=5)
    for checks in range(1, 4):
        at(NOW + timedelta(minutes=5 * checks))
        again = change(DEEPSEEK, "not_answering", model="deepseek-v4-pro")
        assert (again.wait, again.due_at) == (5, NOW + timedelta(minutes=5 * checks + 5))


def test_another_installations_states_keep_the_packs_times(install, at):  # noqa: F811
    seeded(install, DEEPSEEK_API_KEY=SEED)
    install.start()

    waits = [begin(DEEPSEEK, "not_answering", model="deepseek-v4-pro").wait]
    for _ in range(4):
        waits.append(change(DEEPSEEK, "not_answering", model="deepseek-v4-pro").wait)
    assert waits == [2, 4, 8, 15, 15]


# ── what `cn models` says ─────────────────────────────────────────────────────


@pytest.fixture
def cn(install, monkeypatch, capsys):  # noqa: F811
    """``cn models`` as the deployer runs it beside the Gateway, on the same database: its status and its report."""
    from sqlalchemy.orm import sessionmaker

    from app.connections import cli
    from app.connections.store import ConnectionStore

    engine = create_engine(f"sqlite:///{install.root / 'gateway.db'}")
    monkeypatch.setattr(cli, "_load_service", lambda: SimpleNamespace(store=ConnectionStore(sessionmaker(engine), None, None), close=lambda: None))

    def models():
        code = cli.main(["models"])
        return code, json.loads(capsys.readouterr().out)

    yield models
    engine.dispose()


def test_cn_models_lists_states_and_exits_1_for_a_used_up_or_turned_away_setting_key(install, at, cn):  # noqa: F811
    seeded(install, DEEPSEEK_API_KEY=SEED, OPENAI_API_KEY=OPENAI_SEED)
    install.start()
    code, report = cn()
    assert code == 0 and report["returncode"] == 0 and report["states"] == []

    begin(DEEPSEEK)
    code, report = cn()
    assert code == 1 and report["returncode"] == 1
    (line,) = report["states"]
    assert line.startswith("DEEPSEEK_API_KEY") and "deepseek" in line and "at its limit" in line and NOW.isoformat() in line
    assert any("DEEPSEEK_API_KEY" in reason for reason in report["failing"])
    (digest,) = [row.key_digest for row in stored(install, ModelKeyState)]
    assert SEED not in json.dumps(report) and digest not in json.dumps(report)

    change(DEEPSEEK, "refused")
    assert cn()[0] == 1
    end(DEEPSEEK)
    assert cn()[0] == 0


def test_cn_models_does_not_fail_for_a_companys_key_while_a_row_answers(install, at, cn):  # noqa: F811
    seeded(install, DEEPSEEK_API_KEY=SEED)
    install.start()
    one = add_company_key()
    begin(KeyRef("company", one))

    code, report = cn()

    assert code == 0
    (line,) = report["states"]
    assert "deepseek" in line and "at its limit" in line and OTHER not in line


def test_cn_models_exits_1_when_every_rows_model_is_in_a_state(install, at, cn):  # noqa: F811
    seeded(install, DEEPSEEK_API_KEY=SEED)
    install.start()
    config = get_app_config()
    for model in sorted({config.model_id_of(row.name) for row in config.rows()}):
        begin(DEEPSEEK, "not_answering", model=model)

    code, report = cn()

    assert code == 1
    assert "no model can answer" in report["failing"]
    assert all("not answering" in line for line in report["states"])


def test_cn_models_says_a_providers_limit_is_not_recognised(install, cn):  # noqa: F811
    """A provider whose catalogue entry lists no limit sign; how such a limit ends a message is pinned in ``test_model_key_state_runs``."""
    seeded(install, DEEPSEEK_API_KEY=SEED)
    install.start()

    _, report = cn()

    assert "deepseek: limit not recognised" in report["running"]


def test_cn_models_says_a_state_without_the_secret_does_not_survive_a_restart(install, at, cn):  # noqa: F811
    seeded(install, DEEPSEEK_API_KEY=SEED, OPENAI_API_KEY=OPENAI_SEED)
    install.monkeypatch.delenv(WRAPPING_KEY_ENV)
    install.start()
    begin(DEEPSEEK)

    _, report = cn()

    (line,) = report["states"]
    assert "DEEPSEEK_API_KEY" in line and WRAPPING_KEY_ENV in line and "restart" in line


# ── a key no setting names ────────────────────────────────────────────────────


def kept_in_its_file(deployment) -> KeyRef:
    """A saved model the move leaves in its file (a key no secret opens holds the saved models): no setting names its key."""
    deployment.save_key("deepseek", SAVED)
    deployment.save_model(name="alpha", provider="openai-compatible", model="example-chat", base_url=OWN_ADDRESS, api_key=OTHER)
    deployment.monkeypatch.setenv(WRAPPING_KEY_ENV, "b" * 44)
    deployment.start()
    ref = get_app_config().key_ref_of("alpha")
    assert ref.kind == "provider" and ref.ref == "row:alpha"
    return ref


def test_a_state_of_a_key_no_setting_names_is_sealed_and_survives_a_restart(install, at, cn):  # noqa: F811
    ref = kept_in_its_file(install)
    begin(ref, provider="openai-compatible")

    (row,) = stored(install, ModelKeyState)
    assert row.key_digest and OTHER not in row.key_digest
    _, report = cn()
    (line,) = report["states"]
    # Named as people know the model, never by the store's own token; the secret was set.
    assert "alpha" in line and "row:" not in line and WRAPPING_KEY_ENV not in line
    assert not any("row:" in reason for reason in report["failing"])
    restart(install)
    assert held(ref) is not None


def test_a_new_value_of_a_key_no_setting_names_ends_its_state_at_the_start(install, at):  # noqa: F811
    ref = kept_in_its_file(install)
    begin(ref, provider="openai-compatible")
    config = get_app_config()
    other = [model.model_validate({**model.model_dump(), "api_key": REPLACED}) if config.key_ref_of(model.name) == ref else model for model in config.models]
    changed = config.model_copy(update={"models": other})

    asyncio.run(state_store.load_states(get_session_factory(), changed))

    assert held(ref) is None
    assert [(event.action, event.by) for event in stored(install, ModelKeyStateEvent)][-1] == ("ended", "replaced")


def test_cn_models_says_when_a_states_key_could_not_be_read(install, at, cn):  # noqa: F811
    """A key no setting names whose model the configuration no longer has: no digest, though the secret is set."""
    seeded(install, DEEPSEEK_API_KEY=SEED)
    install.start()
    begin(KeyRef("provider", "row:gone-model"))

    _, report = cn()

    (line,) = report["states"]
    assert "gone-model" in line and "row:" not in line and WRAPPING_KEY_ENV not in line and "restart" in line


def test_cn_models_reports_a_check_it_could_not_make(install, at, cn, monkeypatch):  # noqa: F811
    from deerflow.config import company_keys as merging

    seeded(install, DEEPSEEK_API_KEY=SEED)
    install.start()
    begin(DEEPSEEK)

    def broken(*args, **kwargs):
        raise RuntimeError("merge failed near a key")

    monkeypatch.setattr(merging, "merge", broken)
    code, report = cn()

    assert code == 1 and "error" not in report
    assert len(report["states"]) == 1
    assert any("could not be checked" in reason and "RuntimeError" in reason for reason in report["failing"])
    assert "near a key" not in json.dumps(report)


def test_the_digest_is_in_no_route_and_no_log(install, at, caplog):  # noqa: F811
    seeded(install, DEEPSEEK_API_KEY=SEED)
    with caplog.at_level(logging.DEBUG):
        install.start()
        begin(DEEPSEEK)
        restart(install)
    (digest,) = [row.key_digest for row in stored(install, ModelKeyState)]

    status = asyncio.run(install.service.status())
    assert digest not in json.dumps(status, default=str)
    assert digest not in caplog.text and SEED not in caplog.text


# ── the move at a start ───────────────────────────────────────────────────────

NEWER = "saved-stand-in-key-in-the-product-0009"


def test_a_moved_key_resealed_at_a_start_with_a_newer_saved_value_ends_its_state(install, at):  # noqa: F811
    install.save_key("deepseek", SAVED)
    install.start()
    (moved,) = install.company()
    subject = KeyRef("company", moved.id)
    begin(subject)
    assert held(subject) is not None
    # A Gateway still on the earlier release saves another value under Provider keys.
    install.save_key("deepseek", NEWER, actor_id="admin-2", actor_email="second@example.com")

    restart(install)

    (after,) = install.company()
    assert after.id == moved.id and company.read_key(after, company.cipher()).key == NEWER
    assert held(subject) is None and stored(install, ModelKeyState) == []
    assert [(event.action, event.by) for event in stored(install, ModelKeyStateEvent)] == [("began", "check"), ("ended", "replaced")]


def _two_saved_models_on_one_key(install):  # noqa: F811
    """Two models an earlier release saved with one key, moved at a start onto one company key; a state for each model."""
    install.save_model(name="alpha", provider="openai-compatible", model="example-chat", base_url=OWN_ADDRESS, api_key=SAVED)
    install.save_model(name="beta", provider="openai-compatible", model="example-reasoner", base_url=OWN_ADDRESS, api_key=SAVED)
    install.start()
    (moved,) = install.company()
    subject = KeyRef("company", moved.id)
    begin(subject, "not_answering", model="example-chat", provider="openai-compatible")
    begin(subject, "not_answering", model="example-reasoner", provider="openai-compatible")
    return moved, subject


def test_a_start_that_moves_a_model_off_its_key_ends_that_models_state_alone(install, at):  # noqa: F811
    moved, subject = _two_saved_models_on_one_key(install)
    # The earlier release saves beta again, now with another key.
    install.stop()
    install.save_model(name="beta", provider="openai-compatible", model="example-reasoner", base_url=OWN_ADDRESS, api_key=OTHER)

    restart(install)

    by_id = {key.id: [model["name"] for model in key.models] for key in install.company()}
    assert by_id[moved.id] == ["alpha"] and sorted(by_id.values()) == [["alpha"], ["beta"]]
    assert held(subject, "example-reasoner") is None
    assert held(subject, "example-chat") is not None
    assert [(row.model, row.action, row.by) for row in stored(install, ModelKeyStateEvent) if row.action != "began"] == [("example-reasoner", "ended", "removed")]


def test_a_start_that_moves_nothing_off_a_key_leaves_its_models_states(install, at):  # noqa: F811
    moved, subject = _two_saved_models_on_one_key(install)
    install.stop()
    # A third model saved with the same key joins it at the next start.
    install.save_model(name="gamma", provider="openai-compatible", model="example-coder", base_url=OWN_ADDRESS, api_key=SAVED)

    restart(install)

    ((key_id, names),) = [(key.id, sorted(model["name"] for model in key.models)) for key in install.company()]
    assert (key_id, names) == (moved.id, ["alpha", "beta", "gamma"])
    assert held(subject, "example-chat") is not None and held(subject, "example-reasoner") is not None
    assert [row.action for row in stored(install, ModelKeyStateEvent)] == ["began", "began"]


# ── notes: a key refusing for no known reason ─────────────────────────────────


def note(subject: KeyRef, *, status: int = 403, code: str = "forbidden_here") -> bool:
    return asyncio.run(state_store.note(get_session_factory(), get_app_config(), subject, model="deepseek-v4-flash", provider="deepseek", status=status, code=code))


def test_a_note_is_no_state_and_survives_a_restart_while_its_key_keeps_its_value(install, at):  # noqa: F811
    from deerflow.persistence.model_key_states import ModelKeyNote

    seeded(install, DEEPSEEK_API_KEY=SEED, OPENAI_API_KEY=OPENAI_SEED)
    install.start()
    lined = line(next(row.name for row in get_app_config().rows() if row.name != "deepseek-v4"))
    assert "deepseek-v4" in lined

    assert note(DEEPSEEK) is True
    # Noted once: a second note of the key keeps the first.
    assert note(DEEPSEEK, status=401) is False
    assert key_states.noted() == {DEEPSEEK} and key_states.held_states().by_subject == {}
    assert line(next(row.name for row in get_app_config().rows() if row.name != "deepseek-v4")) == lined
    restart(install)
    assert key_states.noted() == {DEEPSEEK}
    ((status, code, digest),) = [(row.status, row.code, row.key_digest) for row in stored(install, ModelKeyNote)]
    assert (status, code) == (403, "forbidden_here") and digest and SEED not in digest

    seeded(install, DEEPSEEK_API_KEY=REPLACED, OPENAI_API_KEY=OPENAI_SEED)
    restart(install)
    assert key_states.noted() == frozenset() and stored(install, ModelKeyNote) == []


def test_replacing_or_removing_a_company_key_ends_its_note(install, at):  # noqa: F811
    from deerflow.persistence.model_key_states import ModelKeyNote

    seeded(install, DEEPSEEK_API_KEY=SEED)
    install.start()
    one = add_company_key()
    assert note(KeyRef("company", one)) is True

    asyncio.run(company.change(get_session_factory(), company_row(install, one), ACTOR, "replaced", key=SAVED))
    assert key_states.noted() == frozenset() and stored(install, ModelKeyNote) == []

    assert note(KeyRef("company", one)) is True
    asyncio.run(company.change(get_session_factory(), company_row(install, one), ACTOR, "removed"))
    assert key_states.noted() == frozenset() and stored(install, ModelKeyNote) == []


def test_cn_models_shows_a_note_with_its_status_and_code_and_exits_1_for_a_setting_key(install, at, cn):  # noqa: F811
    seeded(install, DEEPSEEK_API_KEY=SEED)
    install.start()
    one = add_company_key()
    assert note(KeyRef("company", one), status=401, code="key_off")
    code, report = cn()
    # A company's key noted: shown, and no failure while a row answers.
    assert code == 0
    (shown,) = report["states"]
    assert "refuses, reason unknown" in shown and "HTTP 401" in shown and "key_off" in shown and NOW.isoformat() in shown and OTHER not in shown

    assert note(DEEPSEEK)
    code, report = cn()
    assert code == 1 and report["returncode"] == 1
    assert any(entry.startswith("DEEPSEEK_API_KEY") and "refuses, reason unknown" in entry and "HTTP 403" in entry and "forbidden_here" in entry for entry in report["states"])
    assert any("DEEPSEEK_API_KEY" in reason and "refuses, reason unknown" in reason for reason in report["failing"])
    assert SEED not in json.dumps(report)


def test_0071_adds_the_notes_table_and_downgrade_drops_it(template):
    db = template.blank()
    db.upgrade("0070_model_key_states")
    before = db.contents()

    db.upgrade("0071_model_key_notes")
    assert db.rows("model_key_notes") == []
    db.write("INSERT INTO model_key_notes (id, key_kind, key_ref, key_digest, model, provider, began_at, status, code) VALUES ('one', 'provider', 'DEEPSEEK_API_KEY', NULL, 'm', 'deepseek', CURRENT_TIMESTAMP, 403, 'x')")
    with pytest.raises(IntegrityError):
        # One note for a key.
        db.write("INSERT INTO model_key_notes (id, key_kind, key_ref, key_digest, model, provider, began_at, status, code) VALUES ('two', 'provider', 'DEEPSEEK_API_KEY', NULL, 'm', 'deepseek', CURRENT_TIMESTAMP, 401, 'y')")
    command.stamp(db.config, "0070_model_key_states")
    db.upgrade("0071_model_key_notes")
    assert len(db.rows("model_key_notes")) == 1

    db.downgrade("0070_model_key_states")
    assert db.contents() == before
