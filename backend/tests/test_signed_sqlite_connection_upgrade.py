"""The offline SQLite rehearsal exchanges state between release images."""

import json
import shutil
import sqlite3
from pathlib import Path

import pytest
import yaml


def test_dispatch_uses_two_digest_pinned_sqlite_images_and_records_the_way_back():
    root = Path(__file__).resolve().parents[2]
    steps = yaml.safe_load((root / ".github/workflows/upgrade-rehearsal.yml").read_text())["jobs"]["rehearsal"]["steps"]
    names = [step.get("name") for step in steps]
    index = names.index("Rehearse populated SQLite connections on the signed images")
    assert names.index("Prefetch every pinned image of both bundles") < index < names.index("Upload evidence")
    assert steps[index]["if"] == "matrix.scenario == 'agents'"
    script = steps[index]["run"]
    assert "--network none" in script and "--pull never" in script
    assert 'phase older "$older"' in script and 'phase candidate "$REHEARSAL_BACKEND_IMAGE"' in script and 'phase return "$older"' in script
    assert '"$REHEARSAL_WAY_BACK"' in script and '"$EVIDENCE/sqlite-connections.json"' in script


@pytest.fixture(scope="module")
def older_image_data(tmp_path_factory):
    from _signed_sqlite_connection_upgrade import rehearse

    directory = tmp_path_factory.mktemp("sqlite-connection-upgrade")
    rehearse("older", directory, "snapshot")
    return directory


@pytest.fixture
def installation(older_image_data, tmp_path):
    shutil.copytree(older_image_data, tmp_path, dirs_exist_ok=True)
    return tmp_path


@pytest.fixture
def installed_pack(installation):
    from support.service_examples import EXAMPLE_PACK

    return shutil.copytree(EXAMPLE_PACK, installation / "product")


@pytest.mark.parametrize("way_back", ["snapshot", "bundle"])
def test_older_image_reads_the_appropriate_populated_database_after_the_way_back(installation, installed_pack, way_back):
    from _signed_sqlite_connection_upgrade import rehearse

    before = json.loads((installation / "older.json").read_text())
    candidate = rehearse("candidate", installation, way_back, installed_pack=installed_pack)
    restored = rehearse("return", installation, way_back)
    assert before["tables"]["service_connections"]["count"] == 2
    assert candidate["before_write"] == before
    assert candidate["after_write"] != before
    assert restored == (before if way_back == "snapshot" else candidate["after_write"])


def test_candidate_refuses_a_missing_installed_example_pack(installation):
    from _signed_sqlite_connection_upgrade import rehearse

    with pytest.raises(AssertionError, match="expected installed service pack state ready"):
        rehearse("candidate", installation, "snapshot", installed_pack=installation / "missing-product")


@pytest.mark.parametrize("statement", ["DELETE FROM mcp_oauth_tokens", "UPDATE mcp_oauth_tokens SET config_fingerprint = 'changed'"])
def test_changed_legacy_row_fails_candidate_admission(installation, installed_pack, statement):
    from _signed_sqlite_connection_upgrade import rehearse

    with sqlite3.connect(installation / "app.sqlite") as db:
        db.execute(statement)
    with pytest.raises(AssertionError, match="the pre-upgrade connection must survive|the upgrade changed the stored by-address token"):
        rehearse("candidate", installation, "snapshot", installed_pack=installed_pack)
