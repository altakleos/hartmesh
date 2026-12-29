"""Empty columns, and for tasks the day their prompt was written."""

import pytest
from alembic import command
from test_migration_0059_synths import Seed
from test_migration_0059_synths import template as template

from deerflow.persistence import models  # noqa: F401 -- register the application schema
from deerflow.persistence.base import Base

PREVIOUS = "0102_conversations_begun_alone"
REVISION = "0103_where_conversations_begin"
THREADS, TASKS, WORK = "threads_meta", "scheduled_tasks", "agent_work"
MOMENTS = ("goal_changed_at", "stop_condition_changed_at", "done_when_changed_at", "standing_notes_since")
ADDED = ((THREADS, ("began_at", "began_as")), (TASKS, ("prompt_changed_at", *MOMENTS)), (WORK, ("began_at",)))


@pytest.fixture(scope="module")
def previous(template):
    database = template.copy()
    seed = Seed(database)
    seed.person("ann")
    seed.add("agent_definition_revisions", revision="brief", owner_id="ann", config={"name": "brief"}, soul="Text")
    seed.synth("helper")
    seed.conversation("thread", "helper", "ann")
    seed.flush()
    database.upgrade(PREVIOUS)
    database.write(
        "INSERT INTO scheduled_tasks (id, user_id, context_mode, title, prompt, schedule_type, schedule_spec, timezone, status, overlap_policy, run_count, last_occurrence_seq, created_at, updated_at)"
        " VALUES ('task', 'ann', 'fresh_thread_per_run', 'Weekly', 'Summarize', 'interval', '{}', 'UTC', 'enabled', 'enqueue', 0, 0, '2026-03-01 12:00:00.000000', '2026-04-01 12:00:00.000000')"
    )
    return database


@pytest.fixture
def before(template, previous):
    return template.copy(previous)


def _shape(database, table):
    def read(connection):
        import sqlalchemy as sa

        return {column["name"]: (str(column["type"]), column["nullable"], column["default"]) for column in sa.inspect(connection).get_columns(table)}

    return database.run(read)


def test_the_upgrade_adds_the_columns_and_fills_the_tasks_from_the_day_they_were_made(before):
    earlier, threads, tasks = before.contents(), before.rows(THREADS), before.rows(TASKS)
    assert threads and tasks
    before.upgrade(REVISION)
    assert before.rows(THREADS) == [{**row, "began_at": None, "began_as": None} for row in threads]
    assert before.rows(TASKS) == [{**row, **dict.fromkeys(MOMENTS), "prompt_changed_at": row["created_at"]} for row in tasks]
    after = before.contents()
    others = {THREADS, TASKS, WORK, "alembic_version"}
    assert {table: rows for table, rows in after.items() if table not in others} == {table: rows for table, rows in earlier.items() if table not in others}

    command.stamp(before.config, PREVIOUS)
    before.upgrade(REVISION)
    assert before.contents() == after, "a second run changes nothing"


def test_a_fresh_database_has_the_same_columns(template, before):
    before.upgrade("head")
    fresh = template.blank()
    fresh.run(Base.metadata.create_all)
    for table, added in ADDED:
        for column in added:
            assert _shape(fresh, table)[column] == _shape(before, table)[column]


def test_going_back_drops_the_columns(before):
    earlier = before.contents()
    before.upgrade(REVISION)
    before.write("UPDATE threads_meta SET began_at = CURRENT_TIMESTAMP, began_as = 'branch'")
    before.downgrade(PREVIOUS)
    assert before.contents() == earlier
    before.upgrade(REVISION)
    assert {row["began_at"] for row in before.rows(THREADS)} == {None}


def test_going_back_from_a_database_without_the_columns_changes_nothing(before):
    earlier = before.contents()
    command.stamp(before.config, REVISION)
    before.downgrade(PREVIOUS)
    assert before.contents() == earlier
