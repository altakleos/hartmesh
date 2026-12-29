"""From the release before the new chat's rows to this one, and back from a copy.

The database is built by Alembic at the released revision and filled through
its own tables, so it can stand in a rehearsal of the upgrade.
"""

import asyncio
import logging
import os
from datetime import UTC, datetime

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker
from test_first_page_routes import ROWS, write_list
from test_gateway_services import _RUN_MODEL
from test_migration_0059_synths import EARLIER, Seed, Template

from app.gateway import first_page
from deerflow.config import ui_config
from deerflow.config.app_config import AppConfig

RELEASED = "0086_password_links"


@pytest.fixture(scope="module", params=["sqlite", "postgres"])
def released(request, tmp_path_factory):
    """An installation of the release: somebody who had a reply, somebody new, and a chat nobody owns."""
    if request.param == "postgres" and not os.environ.get("TEST_POSTGRES_URI"):
        pytest.skip("requires TEST_POSTGRES_URI")
    made = Template(request.param, tmp_path_factory.mktemp("first-page"))
    try:
        database = made.copy()
        database.upgrade(RELEASED)
        seed = Seed(database)
        seed.person("ana")
        seed.person("ben")
        seed.add("runs", run_id="run-1", thread_id="old", user_id="ana", status="success", operation_kind="run", first_human_message="Hello", last_ai_message="Hi", metadata_json={}, created_at=EARLIER)
        seed.add("threads_meta", thread_id="ownerless", user_id=None, status="idle", metadata_json={}, created_at=EARLIER)
        seed.flush()
        yield made, database
    finally:
        made.close()


def offered(database, config, monkeypatch, *people):
    sessions = async_sessionmaker(database.engine, expire_on_commit=False)
    monkeypatch.setattr(first_page, "_sessions", lambda: sessions)

    async def read():
        return {person: [row["id"] for row in await first_page.page(config, person, datetime.now(UTC).date())] for person in people}

    return asyncio.run(read())


def test_the_upgrade_keeps_what_is_there_and_a_copy_brings_the_release_back(released, tmp_path, monkeypatch, caplog):
    made, database = released
    had = database.columns()
    # A synth's memory is stored in rows of its own since.
    had["agent_instance_memory"].remove("document")
    before = database.contents(had)
    copy = made.copy(database)
    upgraded = made.copy(database)

    upgraded.upgrade("head")

    after = upgraded.contents(had)
    changed = {name for name in before if before[name] != after[name]}
    assert changed == {"alembic_version"}

    # The list a configuration of the release could hold still starts, and is said to be unread once.
    write_list(tmp_path)
    monkeypatch.setattr(ui_config, "_said_starters_unread", False)
    planted = {"sandbox": {"use": "deerflow.sandbox.local:LocalSandboxProvider"}, "models": [_RUN_MODEL], "tenant_bundle": {"path": str(tmp_path)}, "ui": {"starters": [{"id": "old", "title": "Old", "prompt": "Old."}]}}
    with caplog.at_level(logging.WARNING, logger=ui_config.__name__):
        config = AppConfig.model_validate(planted)
        AppConfig.model_validate(planted)
    assert [record.getMessage() for record in caplog.records].count("ui.starters is not read any more; the new chat's rows come from starters.json") == 1

    assert offered(upgraded, config, monkeypatch, "ana", "ben") == {"ana": [], "ben": [row["id"] for row in ROWS]}

    # Going back is the copy made before the upgrade, not a downgrade of what was used since.
    assert copy.contents() == before
    assert copy.version() == [(RELEASED,)]
