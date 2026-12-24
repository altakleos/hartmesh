"""One empty table, and no way back while a synth keeps a job."""

import pytest
import sqlalchemy as sa
from alembic import command
from test_migration_0059_synths import EARLIER, Seed
from test_migration_0059_synths import template as template

from deerflow.persistence import models  # noqa: F401 -- register the application schema
from deerflow.persistence.base import Base

PREVIOUS = "0087_administrator_sources"
REVISION = "0090_agent_instance_jobs"
TABLE = "agent_instance_jobs"


@pytest.fixture(scope="module")
def previous(template):
    database = template.copy()
    database.upgrade(PREVIOUS)
    seed = Seed(database)
    seed.add("agent_definition_revisions", revision="r", owner_id="ana", config={"name": "synth"}, soul="")
    seed.add(
        "agent_instances",
        id="synth",
        principal_id="agent:synth",
        name="Orchard helper",
        owner_id="ana",
        creator_id="ana",
        definition_revision="r",
        status="provisioning",
        generation=1,
        creation_id="c",
        creation_request={"name": "Orchard helper"},
        created_at=EARLIER,
        updated_at=EARLIER,
        sharing="private",
        owner_since=EARLIER,
        owner_set_how="created",
    )
    seed.flush()
    return database


@pytest.fixture
def before(template, previous):
    return template.copy(previous)


def _layout(database):
    def read(connection):
        inspector = sa.inspect(connection)
        columns = {column["name"]: (str(column["type"]), column["nullable"], column["default"]) for column in inspector.get_columns(TABLE)}
        keys = [(key["constrained_columns"], key["referred_table"], key["options"]) for key in inspector.get_foreign_keys(TABLE)]
        return columns, inspector.get_pk_constraint(TABLE)["constrained_columns"], keys, inspector.get_indexes(TABLE)

    return database.run(read)


def test_the_table_starts_empty_and_has_the_shape_of_a_new_database(before):
    earlier = before.contents()
    before.upgrade(REVISION)
    after = before.contents()
    assert {table: rows for table, rows in after.items() if table != "alembic_version"} == {**{table: rows for table, rows in earlier.items() if table != "alembic_version"}, TABLE: []}

    upgraded = _layout(before)
    command.stamp(before.config, PREVIOUS)
    before.upgrade(REVISION)
    assert (_layout(before), before.contents()) == (upgraded, after), "a second run changes nothing"

    def renew(connection):
        connection.execute(sa.text(f"DROP TABLE {TABLE}"))
        Base.metadata.tables[TABLE].create(connection)

    before.run(renew)
    assert _layout(before) == upgraded


def test_going_back_restores_everything_while_no_synth_keeps_a_job(before):
    earlier = before.contents()
    before.upgrade(REVISION)
    before.downgrade(PREVIOUS)
    assert before.contents() == earlier


def test_going_back_is_refused_while_a_synth_keeps_a_job(before):
    before.upgrade(REVISION)
    seed = Seed(before)
    seed.add(TABLE, instance_id="synth", needs=[])
    seed.flush()
    contents = before.contents()
    with pytest.raises(RuntimeError, match="Restore the copy made before the upgrade"):
        before.downgrade(PREVIOUS)
    assert before.version() == [(REVISION,)]
    assert before.contents() == contents
