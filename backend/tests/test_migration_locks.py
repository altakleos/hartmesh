"""An upgrade beside a Gateway of the last release that goes on working: neither keeps the other waiting."""

import os
import threading
import time

import pytest
import sqlalchemy as sa
from test_migration_0059_synths import Database, Seed, Template, operator_lines
from test_migration_0104_memory_items import Going

from deerflow.persistence.migrations import _helpers

RELEASED = "0101_memory_numbers"
HEAD = "0104_memory_items"
STARTS = [RELEASED, "0102_conversations_begun_alone", "0103_where_conversations_begin"]
# The release before that. The first steps from there change a table before the others are asked for.
EARLIER = "0099_sign_in_synth"
CHATS, CONVERSATIONS, TASKS, WORK, PERSON, SYNTH = "threads_meta", "agent_conversations", "scheduled_tasks", "agent_work", "memory_clearings", "agent_instance_memory"


@pytest.fixture(scope="module")
def template(tmp_path_factory):
    if not os.environ.get("TEST_POSTGRES_URI"):
        pytest.skip("requires TEST_POSTGRES_URI (locks between sessions of PostgreSQL)")
    made = Template("postgres", tmp_path_factory.mktemp("locks"))
    try:
        yield made
    finally:
        made.close()


@pytest.fixture(scope="module")
def released(template):
    database = template.copy()
    seed = Seed(database)
    seed.person("ann")
    seed.add("agent_definition_revisions", revision="brief", owner_id="ann", config={"name": "brief"}, soul="Text")
    seed.synth("helper")
    seed.conversation("thread", "helper", "ann")
    seed.flush()
    database.upgrade(EARLIER)
    return database


@pytest.fixture
def before(template, released, request):
    database = template.copy(released)
    if request.param != EARLIER:
        database.upgrade(request.param)
    return database


def _use(connection, table):
    connection.execute(sa.text(f"SELECT 1 FROM {table} FOR UPDATE"))


def _others_exclusive(connection):
    """Whether another session holds a whole table at this moment."""
    held = sa.text("SELECT count(*) FROM pg_locks WHERE mode = 'AccessExclusiveLock' AND locktype = 'relation' AND granted AND pid <> pg_backend_pid() AND database = (SELECT oid FROM pg_database WHERE datname = current_database())")
    return bool(connection.scalar(held))


@pytest.mark.parametrize("before", STARTS, indirect=True)
@pytest.mark.parametrize(
    ("held", "asked"),
    [(PERSON, CONVERSATIONS), (CONVERSATIONS, PERSON), (SYNTH, CHATS), (CHATS, SYNTH), (PERSON, TASKS), (TASKS, SYNTH), (SYNTH, WORK), (WORK, PERSON)],
)
def test_a_session_that_uses_one_table_gets_the_next_at_once(before, held, asked):
    going, took, start = [], [], before.version()

    def work(connection):
        connection.execute(sa.text("SET LOCAL lock_timeout = '10s'"))
        _use(connection, held)
        going.append(Going(lambda: before.upgrade(HEAD)))
        # From a later start the table held may be none that is still to change.
        going[0].has_to_wait(connection, lines, or_ends=start != [(RELEASED,)])
        began = time.monotonic()
        _use(connection, asked)
        took.append(time.monotonic() - began)

    with operator_lines() as lines:
        before.run(work)
        assert going[0].ends() is None
    assert took[0] < 1
    assert before.version() == [(HEAD,)]


@pytest.mark.parametrize("before", [RELEASED], indirect=True)
def test_the_upgrade_holds_no_table_between_two_tries(before):
    """The table in use is the last one, so each try takes all others before it fails."""
    going = []

    def work(connection):
        _use(connection, SYNTH)
        going.append(Going(lambda: before.upgrade(HEAD)))
        going[0].has_to_wait(connection, lines)
        assert going[0].thread.is_alive()
        seen = []
        for _ in range(40):
            seen.append(_others_exclusive(connection))
            time.sleep(0.02)
        assert seen.count(True) < 10

    with operator_lines() as lines:
        before.run(work)
        assert going[0].ends() is None
    assert before.version() == [(HEAD,)]


@pytest.mark.parametrize("before", [RELEASED], indirect=True)
def test_once_the_upgrade_waits_in_line_postgresql_ends_a_circle(before, monkeypatch):
    monkeypatch.setattr(_helpers, "LOCK_ATTEMPTS", 1)
    going, waits = [], sa.text("SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock' AND datname = current_database()")
    failed = None

    def work(connection):
        _use(connection, PERSON)
        going.append(Going(lambda: before.upgrade(HEAD)))
        for _ in range(200):
            connection.execute(sa.text("SELECT pg_stat_clear_snapshot()"))
            if connection.scalar(waits):
                break
            time.sleep(0.05)
        else:
            raise AssertionError("The upgrade does not wait in line")
        _use(connection, CONVERSATIONS)

    began = time.monotonic()
    try:
        before.run(work)
    except sa.exc.DBAPIError as error:
        failed = error
    ended = going[0].ends()
    assert time.monotonic() - began < 20
    assert [error for error in (failed, ended) if error is not None and "deadlock detected" in str(error)]
    assert (failed is None) != (ended is None), "one of them goes on"
    assert before.version() == [(HEAD if ended is None else RELEASED,)]


@pytest.mark.parametrize("before", [EARLIER], indirect=True)
def test_an_upgrade_that_holds_a_table_already_lets_postgresql_end_a_circle(before):
    """A save of a synth's memory: the conversation's row, and then the memory's, whose table an earlier step has changed."""
    going, failed = [], None

    def work(connection):
        _use(connection, CHATS)
        going.append(Going(lambda: before.upgrade(HEAD)))
        going[0].has_to_wait(connection, lines)
        connection.execute(sa.text(f"SELECT 1 FROM {SYNTH} FOR UPDATE"))

    began = time.monotonic()
    with operator_lines() as lines:
        try:
            before.run(work)
        except sa.exc.DBAPIError as error:
            failed = error
        waited = time.monotonic() - began
        ended = going[0].ends()
    assert waited < 10
    assert (failed is None) != (ended is None), "one of them goes on"
    assert "deadlock detected" in str(failed or ended)
    assert before.version() == [(HEAD if ended is None else EARLIER,)]


@pytest.mark.parametrize("before", [RELEASED], indirect=True)
def test_only_a_table_that_others_can_use_counts_as_locked_before(before):
    def steps(connection):
        def locked():
            return connection.exec_driver_sql(_helpers._LOCKED_BEFORE).scalar()

        yield locked()
        connection.execute(sa.text(f"SELECT 1 FROM {PERSON}"))
        connection.execute(sa.text("UPDATE alembic_version SET version_num = version_num"))
        connection.execute(sa.text("CREATE TABLE made_here (n integer PRIMARY KEY)"))
        with connection.begin_nested():
            connection.execute(sa.text("CREATE TABLE made_later (n integer)"))
        connection.execute(sa.text("ALTER TABLE made_here ADD COLUMN more integer"))
        yield locked()
        for change in (f"ALTER TABLE {SYNTH} ADD COLUMN more integer", f"UPDATE {PERSON} SET user_id = user_id", f"CREATE TABLE points (n varchar(32) REFERENCES {CONVERSATIONS} (thread_id))"):
            with connection.begin_nested() as step:
                connection.execute(sa.text(change))
                yield locked()
                step.rollback()
            yield locked()

    assert before.run(lambda connection: list(steps(connection))) == [False, False, True, False, True, False, True, False]


@pytest.mark.parametrize("before", [RELEASED], indirect=True)
def test_the_upgrade_gets_its_turn_among_sessions_that_never_stop(before):
    done, worst = threading.Event(), []

    def use():
        # An engine belongs to one thread.
        database, longest = Database(before.backend, before.url), 0.0
        while not done.is_set():
            began = time.monotonic()

            def work(connection):
                for table in (CONVERSATIONS, PERSON, SYNTH):
                    connection.execute(sa.text(f"SELECT count(*) FROM {table}"))

            database.run(work)
            longest = max(longest, time.monotonic() - began)
            time.sleep(0.05)
        worst.append(longest)

    sessions = [threading.Thread(target=use, daemon=True) for _ in range(2)]
    for session in sessions:
        session.start()
    try:
        before.upgrade(HEAD)
    finally:
        done.set()
        for session in sessions:
            session.join(60)
    assert before.version() == [(HEAD,)]
    assert len(worst) == 2 and max(worst) < 10
