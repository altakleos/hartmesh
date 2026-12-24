"""The rehearsal of the administrators' upgrade, run without images: the older release is this code without the sources."""

import json
import sqlite3
from pathlib import Path

import _compose_administrators_fixture as fixture
import _signed_administrator_upgrade as signed
import pytest
import yaml
from _compose_upgrade_rehearsal import CHECKS, SCENARIOS, SUPPORTED_PAIRS, WAY_BACK_CHOICES, applicable
from support.account_installation import account_databases as account_databases
from support.account_installation import database_options as database_options
from support.account_installation import installation as installation

from app.gateway.auth.models import User

BEFORE = "0086_password_links"


@pytest.fixture
def directory(tmp_path, monkeypatch):
    """What an older release without the sources left behind."""
    from deerflow.config.app_config import reset_app_config

    for name in ("DEER_FLOW_CONFIG_PATH", "DEER_FLOW_HOME"):
        monkeypatch.setenv(name, str(tmp_path / "unused"))
    signed.rehearse("older", tmp_path, "snapshot")
    for name in ("deerflow.db", "saved.db"):
        with sqlite3.connect(tmp_path / name) as db:
            db.execute(f"DROP TABLE {fixture.TABLE}")
            db.execute("UPDATE alembic_version SET version_num = ?", (BEFORE,))
    (tmp_path / "older.json").write_text(json.dumps({"state": signed.look(tmp_path / "saved.db")}), encoding="utf-8")
    yield tmp_path
    reset_app_config()


def test_the_steps_hold_from_a_release_without_sources_to_this_one(directory):
    steps = signed.rehearse("candidate", directory, "snapshot")["steps"]
    assert steps["list"]["ana"] == [["provider", None, None]] and "made here" in steps["refused removal"]
    with sqlite3.connect(directory / "deerflow.db") as db:
        db.execute("UPDATE alembic_version SET version_num = 'one_of_a_later_release'")
    refused = signed.rehearse("return", directory, "bundle")["steps"]["older_image_on_upgraded_database"]
    assert "one_of_a_later_release" in refused


@pytest.mark.parametrize("way_back", WAY_BACK_CHOICES)
def test_an_older_image_that_starts_on_a_changed_schema_fails_the_way_back(directory, way_back):
    signed.rehearse("candidate", directory, way_back)
    # This code knows the schema it upgraded to, so in the place of the older image it starts.
    with pytest.raises(AssertionError, match=f"with the schema {BEFORE}, met .* and started"):
        signed.rehearse("return", directory, way_back)


@pytest.mark.parametrize("damage", ["UPDATE users SET system_role = 'admin' WHERE email = 'casey@example.com'", "UPDATE users SET token_version = token_version + 1 WHERE email = 'ana@example.com'"])
def test_a_role_or_a_session_that_changes_with_the_upgrade_fails_it(directory, damage):
    with sqlite3.connect(directory / "deerflow.db") as db:
        db.execute(damage)
    with pytest.raises(AssertionError, match="the candidate holds"):
        signed.rehearse("candidate", directory, "snapshot")


def test_sources_are_expected_for_whoever_is_an_administrator_and_not_deleted():
    person = {"role": "admin", "sessions": 0, "company": False, "deleted": False}
    saved = {"users": {"a": person, "b": {**person, "company": True}, "c": {**person, "deleted": True}, "d": {**person, "role": "user"}}, "sources": None}
    sources = [["a", "start", None, None, None], ["b", "provider", None, None, None]]
    assert fixture.expected_sources(saved) == sources
    fixture.compare_upgrade(saved, {**saved, "sources": sources})
    assert fixture.compare_return(saved, saved)["administrators"] == 3
    for wrong in (sources[:1], [*sources, ["d", "start", None, None, None]], None):
        with pytest.raises(AssertionError):
            fixture.compare_upgrade(saved, {**saved, "sources": wrong})
    with pytest.raises(AssertionError):
        fixture.compare_return(saved, {**saved, "sources": sources})


@pytest.mark.asyncio
async def test_the_tried_removal_answers_on_both_databases_and_is_undone(installation):
    toni = await installation.users.create_user(User(email="toni@example.com", system_role="admin", password_hash="x"))

    async def attempt():
        async with installation.engine.connect() as connection:
            before = await connection.run_sync(fixture.read)
            answer = await connection.run_sync(fixture.try_removal)
            await connection.rollback()
        return before, answer["refusal"]

    before, refusal = await attempt()
    assert refusal is None and before["users"][str(toni.id)]["role"] == "admin"
    assert await attempt() == (before, None), "nothing stays of the attempt"
    await installation.write("UPDATE administrator_sources SET source = 'here'")
    assert "made here" in (await attempt())[1]


def test_the_checks_apply_to_every_rehearsal_and_the_workflow_runs_the_three_images():
    for name in ("administrators-through-upgrade", "administrators-made-here", "administrators-after-the-way-back"):
        assert all(applicable(name, pair, scenario, way_back) for pair in SUPPORTED_PAIRS for scenario in SCENARIOS for way_back in WAY_BACK_CHOICES), CHECKS[name]
    root = Path(__file__).resolve().parents[2]
    steps = yaml.safe_load((root / ".github/workflows/upgrade-rehearsal.yml").read_text(encoding="utf-8"))["jobs"]["rehearsal"]["steps"]
    names = [step.get("name") for step in steps]
    index = names.index("Rehearse the administrators of a company sign-in on the signed images")
    assert names.index("Prefetch every pinned image of both bundles") < index < names.index("Upload evidence")
    script = steps[index]["run"]
    assert "--network none" in script and "--pull never" in script and '"$REHEARSAL_WAY_BACK"' in script
    assert script.index('phase older "$older"') < script.index('phase candidate "$REHEARSAL_BACKEND_IMAGE"') < script.index('phase return "$older"') < script.index("administrators.json")


def test_the_migration_it_tries_is_the_one_that_records_the_sources():
    from deerflow.persistence.bootstrap import _MIGRATIONS_DIR

    source = (Path(_MIGRATIONS_DIR) / "versions" / fixture.MIGRATION).read_text(encoding="utf-8")
    assert f'TABLE = "{fixture.TABLE}"' in source and f'down_revision = "{BEFORE}"' in source
