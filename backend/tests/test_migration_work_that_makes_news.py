"""The index that leaves out what a repeating task makes, added to an installation that has assignments."""

from importlib import import_module

import sqlalchemy as sa
from alembic import command
from test_migration_0059_synths import template as template
from test_migration_tasks_of_synths import before as before

from deerflow.persistence import bootstrap
from deerflow.persistence.agent_instances.work import AgentWorkRow

(FILE,) = (path.stem for path in (bootstrap._MIGRATIONS_DIR / "versions").glob("*_work_that_makes_news.py"))
MIGRATION = import_module(f"deerflow.persistence.migrations.versions.{FILE}")
REVISION, PREVIOUS = MIGRATION.revision, MIGRATION.down_revision


def _indexes(database):
    return database.run(lambda connection: {index["name"]: index["column_names"] for index in sa.inspect(connection).get_indexes("agent_work")})


def test_it_comes_and_goes_and_no_row_changes(before):
    before.upgrade(PREVIOUS)
    contents, earlier = before.contents(), _indexes(before)
    before.upgrade(REVISION)
    assert _indexes(before) == earlier | {"ix_agent_work_news": ["instance_id"]} == {index.name: [column.name for column in index.columns] for index in AgentWorkRow.__table__.indexes}
    before.downgrade(PREVIOUS)
    assert _indexes(before) == earlier and before.contents() == contents


def test_the_way_back_goes_on_past_the_column_and_up_again(before):
    """From an installation of before the column: up, down to where it began, and up."""
    contents, start = before.contents(), before.version()
    before.upgrade(REVISION)
    present = _indexes(before)
    before.downgrade(start[0][0])
    assert before.version() == start and before.contents() == contents and "ix_agent_work_news" not in _indexes(before)
    before.upgrade(REVISION)
    assert _indexes(before) == present


def test_an_index_that_is_there_already_is_kept(template):
    """A new database is made whole and only then marked."""
    database = template.copy()
    database.upgrade(REVISION)
    present = _indexes(database)
    command.stamp(database.config, PREVIOUS)
    database.upgrade(REVISION)
    assert _indexes(database) == present
