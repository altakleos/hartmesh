"""The three tables for a synth's tasks, and who may read an assignment, added to an installation that has scheduled tasks and assignments.

The revision and the one before it are read from the migration file, so its
number and ``down_revision`` are changed there alone.
"""

from datetime import UTC, datetime
from importlib import import_module

import pytest
import sqlalchemy as sa
from alembic import command
from test_migration_0059_synths import EARLIER, Seed
from test_migration_0059_synths import template as template

from deerflow.persistence import (
    bootstrap,
    models,  # noqa: F401 -- register the application schema
)
from deerflow.persistence.base import Base

(FILE,) = (path.stem for path in (bootstrap._MIGRATIONS_DIR / "versions").glob("*_tasks_of_synths.py"))
MIGRATION = import_module(f"deerflow.persistence.migrations.versions.{FILE}")
REVISION, PREVIOUS = MIGRATION.revision, MIGRATION.down_revision
TABLES = DETAILS, PIECES, ACTS = "scheduled_task_details", "scheduled_task_pieces", "scheduled_task_acts"
SYNTH_TASK = dict(id="weekly", user_id="ana", title="Weekly report", prompt="Write it.", schedule_type="cron", schedule_spec={"cron": "0 9 * * 1"}, timezone="UTC", status="enabled", context_mode="agent_work")


@pytest.fixture
def before(template):
    """Released schedules of every kind, their history, a synth and its assignment."""
    database = template.copy()
    database.upgrade(PREVIOUS)
    seed = Seed(database)
    common = dict(user_id="ana", timezone="Europe/Madrid", schedule_type="cron", schedule_spec={"cron": "0 * * * *"}, context_mode="fresh_thread_per_run")
    seed.add("scheduled_tasks", **common | dict(id="hourly", title="Look", prompt="Look.", status="enabled", next_run_at=EARLIER, standing_notes=["Short"], web_notice={"id": "n", "failures": 1, "last_failure_at": "2026-03-01"}))
    seed.add("scheduled_tasks", **common | dict(id="here", title="Here", prompt="Go on.", status="paused", context_mode="reuse_thread", thread_id="chat", origin_thread_id="chat"))
    seed.add("scheduled_tasks", **common | dict(id="once", title="Once", prompt="Do it.", status="completed", schedule_type="once", schedule_spec={"run_at": EARLIER.isoformat()}))
    seed.add("scheduled_task_runs", id="first", task_id="hourly", thread_id="chat-1", scheduled_for=EARLIER, trigger="scheduled", status="success", occurrence_seq=1)
    seed.add("scheduled_task_runs", id="waiting", task_id="hourly", thread_id="chat-2", scheduled_for=EARLIER, trigger="manual", status="queued", occurrence_seq=2)
    seed.add("agent_definition_revisions", revision="brief", owner_id="ana", config={"name": "maya"}, soul="Write.")
    seed.add(
        "agent_instances",
        id="maya",
        principal_id="agent:maya",
        name="Maya",
        owner_id="ana",
        creator_id="ana",
        definition_revision="brief",
        status="provisioning",
        sharing="shared",
        owner_set_how="created",
        creation_id="made",
        creation_request={"name": "Maya"},
    )
    seed.add(
        "agent_work",
        id="work",
        instance_id="maya",
        creator_id="ana",
        objective="Review",
        success_criteria="A list",
        priority="normal",
        definition_revision="brief",
        assignment_revision=1,
        revision=2,
        status="open",
        sources=[{"path": "guide.md"}],
        review_required=True,
        review_state="none",
    )
    seed.flush()
    return database


def _add(database, table, **values):
    seed = Seed(database)
    seed.add(table, **values)
    seed.flush()


def _details(**changes):
    return dict(task_id="weekly", instance_id="maya", sources=[], own_name=False, given_by="ana", given_at=EARLIER, results_from=EARLIER, revision=1) | changes


def _layout(database):
    def read(connection):
        inspector = sa.inspect(connection)
        return {
            table: (
                {column["name"]: (str(column["type"]), column["nullable"], column["default"]) for column in inspector.get_columns(table)},
                inspector.get_pk_constraint(table)["constrained_columns"],
                [(key["constrained_columns"], key["referred_table"], key["options"].get("ondelete")) for key in inspector.get_foreign_keys(table)],
                sorted((index["name"], tuple(index["column_names"]), bool(index["unique"])) for index in inspector.get_indexes(table)),
            )
            for table in TABLES
        }

    return database.run(read)


def _work(database, *columns):
    """``{id: the columns}`` of the assignments."""

    def read(connection):
        table = sa.Table("agent_work", sa.MetaData(), autoload_with=connection)
        return {row[0]: tuple(row[1:]) for row in connection.execute(sa.select(table.c.id, *(table.c[name] for name in columns)))}

    return database.run(read)


def _assign(database, work_id, creator="ana", *, synth="maya", after=None):
    """An assignment as the release before wrote it; ``after`` is the one it follows."""
    _add(
        database,
        "agent_work",
        id=work_id,
        instance_id=synth,
        creator_id=creator,
        objective="Go on",
        success_criteria="A list",
        priority="normal",
        definition_revision="brief",
        assignment_revision=1,
        revision=1,
        status="open",
        sources=[],
        review_required=False,
        review_state="none",
    )
    if after is not None:
        request = {"source_work_id": after, "attempt_id": "a"}
        _add(database, "agent_work_events", id="e-" + work_id, instance_id=synth, work_id=work_id, actor_id="agent:" + synth, actor_kind="nonhuman", operation_id="o-" + work_id, action="derived", request=request, result={})


def test_the_upgrade_adds_three_empty_tables_and_columns_and_changes_nothing_else(before):
    earlier = before.contents()
    before.upgrade(REVISION)
    later = before.contents()
    assert [later.pop(table) for table in TABLES] == [[], [], []]
    assert later.pop("alembic_version") != earlier.pop("alembic_version")
    (was,), (now,) = earlier.pop("agent_work"), later.pop("agent_work")
    assert now.startswith(was.removesuffix(")"))
    assert later == earlier
    assert len(later["scheduled_tasks"]) == 3


def test_everybody_can_still_read_what_they_could_read(before):
    synth = dict(name="Juno", owner_id="ana", creator_id="ana", definition_revision="brief", status="provisioning", owner_set_how="created", creation_request={"name": "Juno"})
    _add(before, "agent_instances", **synth, id="juno", principal_id="agent:juno", sharing="private", creation_id="juno")
    _assign(before, "of-bo", "bo")
    _assign(before, "of-juno", synth="juno")
    before.upgrade(REVISION)
    assert _work(before, "open_to_everyone") == {"work": (True,), "of-bo": (True,), "of-juno": (None,)}


def test_what_a_synth_made_itself_goes_back_to_whoever_gave_the_first(before):
    _assign(before, "first", "bo")
    _assign(before, "second", "agent:maya", after="first")
    _assign(before, "third", "agent:maya", after="second")
    _assign(before, "lost", "agent:maya", after="gone")
    _assign(before, "round", "agent:maya", after="round")
    before.upgrade(REVISION)
    assert _work(before, "giver_id") == {"work": (None,), "first": (None,), "second": ("bo",), "third": ("bo",), "lost": (None,), "round": (None,)}


def test_nothing_that_ended_before_is_new(before):
    earliest = datetime.now(UTC)
    before.upgrade(REVISION)
    ((since, key, by),) = _work(before, "news_from", "opened_key", "opened_by").values()
    assert earliest <= (since if since.tzinfo else since.replace(tzinfo=UTC)) <= datetime.now(UTC)
    assert (key, by) == (None, None)


def test_an_upgraded_database_has_the_shape_of_a_new_one_and_a_second_run_changes_nothing(before):
    before.upgrade(REVISION)
    _add(before, "scheduled_tasks", **SYNTH_TASK)
    _add(before, DETAILS, **_details())
    upgraded, contents = _layout(before), before.contents()
    command.stamp(before.config, PREVIOUS)
    before.upgrade(REVISION)
    assert (_layout(before), before.contents()) == (upgraded, contents)

    def renew(connection):
        for table in TABLES:
            connection.execute(sa.text(f"DROP TABLE {table}"))
            Base.metadata.tables[table].create(connection)

    before.run(renew)
    assert _layout(before) == upgraded


def test_going_back_restores_everything_while_no_synth_has_a_task(before):
    earlier = before.contents()
    before.upgrade(REVISION)
    before.downgrade(PREVIOUS)
    assert before.contents() == earlier


@pytest.mark.parametrize(
    "rows",
    [
        [("scheduled_tasks", SYNTH_TASK)],
        [("scheduled_tasks", SYNTH_TASK | {"status": "cancelled"}), (DETAILS, _details(withdrawn_at=EARLIER))],
        [(DETAILS, _details(task_id="hourly", instance_id=None, done_when="A page"))],
        [(PIECES, dict(occurrence_id="first", task_id="hourly", repeats=True, due_at=EARLIER, starts=0, skipped=0))],
        [(ACTS, dict(instance_id="maya", operation_id="op", task_id="hourly", actor_id="ana", action="pause", request={}, result={}, created_at=EARLIER))],
    ],
    ids=["a synth's task", "one that was withdrawn", "more words for a released task", "a time that was kept", "an act that was kept"],
)
def test_going_back_is_refused_when_something_would_be_lost(before, rows):
    before.upgrade(REVISION)
    for table, values in rows:
        _add(before, table, **values)
    contents = before.contents()
    with pytest.raises(RuntimeError, match="Restore the copy made before the upgrade"):
        before.downgrade(PREVIOUS)
    assert before.version() == [(REVISION,)]
    assert before.contents() == contents


def _set(database, work_id, value):
    database.run(lambda connection: connection.execute(sa.text("UPDATE agent_work SET open_to_everyone = :value WHERE id = :id").bindparams(sa.bindparam("value", value, sa.Boolean), id=work_id)))


@pytest.mark.parametrize("value", [False, None])
def test_going_back_is_refused_while_the_release_before_would_show_what_is_closed(before, value):
    before.upgrade(REVISION)
    _set(before, "work", value)
    contents = before.contents()
    with pytest.raises(RuntimeError, match="open only to the person who gave it"):
        before.downgrade(PREVIOUS)
    assert (before.version(), before.contents()) == ([(REVISION,)], contents)
    _set(before, "work", True)
    before.downgrade(PREVIOUS)
    assert before.version() == [(PREVIOUS,)]


def test_a_private_synths_assignments_do_not_keep_anybody_from_going_back(before):
    before.upgrade(REVISION)
    before.run(lambda connection: connection.execute(sa.text("UPDATE agent_instances SET sharing = 'private'")))
    _set(before, "work", None)
    before.downgrade(PREVIOUS)
    assert before.version() == [(PREVIOUS,)]
