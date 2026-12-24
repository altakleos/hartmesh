"""The rehearsal of stored JSON that holds a NUL, against the real migration on both databases."""

import json
from pathlib import Path

import _compose_stored_text_fixture as fixture
import pytest
import sqlalchemy as sa
import yaml
from _compose_upgrade_rehearsal import CHECKS, SCENARIOS, SUPPORTED_PAIRS, WAY_BACK_CHOICES, applicable
from test_migration_0059_synths import template as template

BEFORE, REPAIRED = "0087_administrator_sources", "0088_stored_nul"


@pytest.mark.parametrize(
    ("stored", "kept"),
    [
        (r'{"a": "x\u0000y"}', r'{"a": "xy"}'),
        (r'{"a": "x\\u0000y"}', r'{"a": "x\\u0000y"}'),
        (r'{"a": "x\\\u0000y"}', r'{"a": "x\\y"}'),
        (r'{"a": "\u00001\u00e9\n"}', r'{"a": "1\u00e9\n"}'),
    ],
)
def test_only_an_escaped_nul_is_taken_out(stored, kept):
    assert fixture.without_nul(stored) == kept
    assert json.loads(kept)["a"] == json.loads(stored)["a"].replace("\x00", "")


def test_the_message_it_sends_holds_both_a_nul_and_the_typed_escape():
    assert "\x00" in fixture.SENT and r"\u0000" in fixture.SHOWN and "\x00" not in fixture.SHOWN
    document = json.dumps({"text": fixture.SENT})
    assert json.loads(fixture.without_nul(document)) == {"text": fixture.SHOWN}


def state(database="postgresql", *, repairs=False, blocked=(fixture.WEB_COLUMN, fixture.TELEGRAM_COLUMN), sent=fixture.SENT):
    documents = {name: {"1": json.dumps({"text": sent})} for name in (fixture.WEB_COLUMN, fixture.TELEGRAM_COLUMN)}
    return {"database": database, "repairs": repairs, "documents": documents, "blocked": sorted(blocked)}


def test_what_the_older_release_left_must_be_blocked_unless_it_repairs_itself():
    assert fixture.check_saved(state()) == [fixture.WEB_COLUMN, fixture.TELEGRAM_COLUMN]
    assert fixture.check_saved(state(repairs=True, blocked=(), sent=fixture.SHOWN)) == []
    for wrong in (state(blocked=()), state(blocked=[fixture.WEB_COLUMN]), state(repairs=True), {**state(repairs=True, blocked=()), "documents": {}}):
        with pytest.raises(AssertionError):
            fixture.check_saved(wrong)


def test_the_upgrade_must_take_out_the_nul_and_nothing_else():
    clean = state(repairs=True, blocked=(), sent=fixture.SHOWN)
    assert fixture.compare_upgrade(state(), clean)["freed"] == state()["blocked"]
    lost_typed = state(repairs=True, blocked=(), sent=fixture.SHOWN.replace(r"\u0000", ""))
    for wrong in (state(repairs=True), {**clean, "documents": {}}, lost_typed, state(repairs=True, blocked=(), sent=fixture.SHOWN + ".")):
        with pytest.raises(AssertionError):
            fixture.compare_upgrade(state(), wrong)
    lite = state("sqlite", blocked=())
    fixture.compare_upgrade(lite, {**lite, "repairs": True})
    with pytest.raises(AssertionError):
        fixture.compare_upgrade(lite, {**clean, "database": "sqlite"})


def test_the_way_back_must_bring_the_saved_text_with_its_nul():
    assert fixture.compare_return(state(), state()) == {"blocked": state()["blocked"]}
    with pytest.raises(AssertionError):
        fixture.compare_return(state(), state(blocked=(), sent=fixture.SHOWN))


def test_the_fixture_follows_the_real_migration(template, monkeypatch):
    database = template.copy()
    database.upgrade(BEFORE)
    monkeypatch.setattr(fixture, "repairs", lambda: False)
    database.run(lambda connection: fixture.seed(connection, "someone"))
    saved = database.run(fixture.read)
    assert list(saved["documents"]) == [fixture.TELEGRAM_COLUMN]
    assert saved["blocked"] == ([fixture.TELEGRAM_COLUMN] if database.backend == "postgres" else [])
    database.upgrade(REPAIRED)
    monkeypatch.undo()
    candidate = database.run(fixture.read)
    assert candidate["repairs"] and candidate["blocked"] == []
    fixture.compare_upgrade(saved, candidate)
    assert (candidate["documents"] == saved["documents"]) == (database.backend == "sqlite")
    database.run(lambda connection: fixture.seed(connection, "someone"))
    assert database.run(lambda connection: connection.scalar(sa.text("SELECT count(*) FROM telegram_outbox"))) == 1, "a release that repairs gets no NUL of ours"


def test_the_checks_apply_to_every_rehearsal_and_the_sqlite_images_read_the_same_fixture():
    for name in ("stored-text-blocks-the-older-release", "stored-text-through-upgrade", "stored-text-after-the-way-back"):
        assert all(applicable(name, pair, scenario, way_back) for pair in SUPPORTED_PAIRS for scenario in SCENARIOS for way_back in WAY_BACK_CHOICES), CHECKS[name]
    root = Path(__file__).resolve().parents[2]
    steps = yaml.safe_load((root / ".github/workflows/upgrade-rehearsal.yml").read_text(encoding="utf-8"))["jobs"]["rehearsal"]["steps"]
    [script] = [step["run"] for step in steps if step.get("name") == "Rehearse populated SQLite connections on the signed images"]
    assert "dst=/proof/_compose_stored_text_fixture.py,readonly" in script
