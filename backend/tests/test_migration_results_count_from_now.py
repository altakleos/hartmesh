"""What assignments came to counts as new only from the release that shows it, whatever ended since their columns were added.

The revision and the one before it are read from the migration file, so its
number and ``down_revision`` are changed there alone.
"""

from datetime import UTC, datetime, timedelta
from importlib import import_module

import pytest
import sqlalchemy as sa
from alembic import command
from test_migration_0059_synths import EARLIER
from test_migration_0059_synths import template as template
from test_migration_tasks_of_synths import REVISION as COLUMNS_ADDED
from test_migration_tasks_of_synths import SYNTH_TASK, _add, _assign, _details, _work
from test_migration_tasks_of_synths import before as before

from deerflow.agent_instances.work import UNRESOLVED
from deerflow.persistence import bootstrap

(FILE,) = (path.stem for path in (bootstrap._MIGRATIONS_DIR / "versions").glob("*_results_count_from_now.py"))
MIGRATION = import_module(f"deerflow.persistence.migrations.versions.{FILE}")
REVISION, PREVIOUS = MIGRATION.revision, MIGRATION.down_revision
TOKENS = ("total_input_tokens", "total_output_tokens", "total_tokens", "llm_call_count", "lead_agent_tokens", "subagent_tokens", "middleware_tokens")


@pytest.fixture
def between(before):
    """An installation that has the columns and has worked on since."""
    before.upgrade(COLUMNS_ADDED)
    # The first releases that had the column wrote nothing here for a new one.
    _assign(before, "since")
    before.upgrade(PREVIOUS)
    return before


def _at_a_set_time(database, *made):
    """A synth's task and a time of it for each of these assignments; None is one for which nothing was made."""
    _add(database, "scheduled_tasks", **SYNTH_TASK)
    for number, work_id in enumerate(made):
        time = f"time-{number}"
        _add(database, "scheduled_task_runs", id=time, task_id="weekly", thread_id=time, scheduled_for=EARLIER, trigger="scheduled", status="success", occurrence_seq=number + 1)
        _add(database, "scheduled_task_pieces", occurrence_id=time, task_id="weekly", work_id=work_id, repeats=True, due_at=EARLIER, starts=0, skipped=0)


def _since(database):
    return {work_id: since and (since if since.tzinfo else since.replace(tzinfo=UTC)) for work_id, (since,) in _work(database, "news_from").items()}


def test_nothing_from_before_is_new_also_when_it_was_given_after_the_columns_came(between):
    earlier, start = _since(between), datetime.now(UTC)
    assert earlier["work"] < start and earlier["since"] is None
    between.upgrade(REVISION)
    assert set(_since(between)) == {"work", "since"}
    assert all(start <= since <= datetime.now(UTC) for since in _since(between).values())


@pytest.mark.parametrize("status", UNRESOLVED)
def test_where_work_goes_on_it_counts_from_the_beginning_of_that_work(between, status):
    began = EARLIER + timedelta(days=1)
    for attempt_id, at, state in (("over", EARLIER, "failed"), ("now", began, status)):
        attempt = dict(activation_id=attempt_id, requester_id="ana", assignment_revision=1, instance_generation=1, definition_revision="brief", request={}, created_at=at)
        _add(between, "agent_work_attempts", id=attempt_id, work_id="since", status=state, settled_at=at if state == "failed" else None, **attempt)
    start = datetime.now(UTC)
    between.upgrade(REVISION)
    since = _since(between)
    assert since["since"] == began and since["work"] >= start


@pytest.mark.parametrize(("reason", "later", "told"), [("gateway_stopped", False, True), ("gateway_stopped", True, False), (None, False, False)], ids=["cut by the stop", "cut earlier", "ended by itself"])
def test_what_the_gateway_cut_when_it_stopped_for_the_update_is_told(between, reason, later, told):
    """That stop is the last thing that happened: no run of anybody began since."""
    began, cut = EARLIER + timedelta(days=1), EARLIER + timedelta(days=2)
    run = dict(assistant_id="lead_agent", user_id="ana", status="interrupted", metadata_json={}, kwargs_json={}, message_count=0, **dict.fromkeys(TOKENS, 0))
    _add(between, "runs", run_id="cut", thread_id="chat", stop_reason=reason, created_at=began, updated_at=cut, **run)
    # Somebody else's, cut a little later by the same stop, or begun after it.
    _add(between, "runs", run_id="other", thread_id="another", stop_reason="gateway_stopped", created_at=cut + timedelta(seconds=1) if later else began, updated_at=cut + timedelta(seconds=2), **run)
    attempt = dict(requester_id="ana", assignment_revision=1, instance_generation=1, definition_revision="brief", request={})
    _add(between, "agent_work_attempts", id="before", work_id="since", activation_id="before", run_id="gone", status="failed", created_at=EARLIER, settled_at=EARLIER, **attempt)
    _add(between, "agent_work_attempts", id="cut", work_id="since", activation_id="cut", run_id="cut", status="cancelled", created_at=began, settled_at=cut, **attempt)
    start = datetime.now(UTC)
    between.upgrade(REVISION)
    since = _since(between)
    assert since["work"] >= start and (since["since"] == began if told else since["since"] >= start)


def test_what_was_made_at_a_set_time_goes_on_without_it(between):
    """Without a value it is told apart from an older one only by the time it was made for."""
    _assign(between, "timed")
    _at_a_set_time(between, "timed", None)
    between.upgrade(REVISION)
    since = _since(between)
    assert since.pop("timed") is None
    assert set(since) == {"work", "since"} and None not in since.values()


def test_nothing_else_changes_so_that_what_waits_for_somebody_goes_on_waiting(between):
    """A question, a review and what a task at a set time came to each wait by a row of their own."""
    _add(between, "scheduled_tasks", **SYNTH_TASK)
    _add(between, "scheduled_task_details", **_details(results_from=EARLIER, opened_key="seen", opened_by="ana", opened_at=EARLIER + timedelta(days=1)))
    earlier, work = between.contents(), _work(between, "status", "review_state", "opened_key", "opened_by", "updated_at", "revision")
    between.upgrade(REVISION)
    later = between.contents()
    assert _work(between, "status", "review_state", "opened_key", "opened_by", "updated_at", "revision") == work
    for table in ("agent_work", "alembic_version"):
        assert earlier.pop(table) != later.pop(table)
    assert later == earlier and earlier["scheduled_task_details"]


def test_going_back_keeps_what_was_written(between):
    between.upgrade(REVISION)
    contents = between.contents()
    between.downgrade(PREVIOUS)
    kept = between.contents()
    assert contents.pop("alembic_version") != kept.pop("alembic_version") and kept == contents


def test_a_new_database_needs_nothing_of_it(template):
    database = template.copy()
    database.upgrade(REVISION)
    assert _work(database, "news_from") == {}

    def columns(connection):
        return {column["name"]: (str(column["type"]), column["nullable"]) for column in sa.inspect(connection).get_columns("agent_work")}

    shape = database.run(columns)
    command.stamp(database.config, PREVIOUS)
    database.upgrade(REVISION)
    assert database.run(columns) == shape
