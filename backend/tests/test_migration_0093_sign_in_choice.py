"""A sign-in under way when the release changes names no choice, and one that names less is not forgotten on the way back."""

from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa
from alembic import command
from test_migration_0059_synths import Seed
from test_migration_0059_synths import template as template

from deerflow.persistence import models  # noqa: F401 -- register the application schema
from deerflow.persistence.base import Base

PREVIOUS = "0092_company_choice"
REVISION = "0093_sign_in_choice"
TABLE = "service_sign_ins"


@pytest.fixture(scope="module")
def previous(template):
    database = template.copy()
    database.upgrade(PREVIOUS)
    seed = Seed(database)
    seed.add(TABLE, state_hash="one", user_id="ana", service_id="fern-mail", scope="company", client_id="fennel-app", outcome=None)
    seed.flush()
    return database


@pytest.fixture
def before(template, previous):
    return template.copy(previous)


def _columns(database):
    return database.run(lambda connection: {column["name"]: (str(column["type"]), column["nullable"], column["default"]) for column in sa.inspect(connection).get_columns(TABLE)})


def _set(database, **values):
    table = Base.metadata.tables[TABLE]
    database.run(lambda connection: connection.execute(sa.update(table).values(**values)))


def test_a_sign_in_under_way_names_none_and_a_second_run_changes_nothing(before):
    [earlier] = before.rows(TABLE)
    before.upgrade(REVISION)
    assert before.rows(TABLE) == [{**earlier, "choice": None}]
    _set(before, choice="with")
    layout, contents = _columns(before), before.contents()
    command.stamp(before.config, PREVIOUS)
    before.upgrade(REVISION)
    assert (_columns(before), before.contents()) == (layout, contents)
    # A new database has the shape of the newest release, so the upgrade goes that far, too, and keeps what was named.
    before.upgrade("head")
    assert before.rows(TABLE) == [{**earlier, "choice": "with", "switches_on": False, "switch_seen_at": None, "synth_id": None, "switched_on": None}]
    layout = _columns(before)

    def renew(connection):
        connection.execute(sa.text(f"DROP TABLE {TABLE}"))
        Base.metadata.tables[TABLE].create(connection)

    before.run(renew)
    assert _columns(before) == layout


def test_a_question_keeps_whose_choice_ended_it(before):
    def held_by(connection):
        return {column["name"]: str(column["type"]) for column in sa.inspect(connection).get_columns("service_questions")}.get("held_by")

    assert before.run(held_by) is None
    before.upgrade(REVISION)
    assert before.run(held_by) == "VARCHAR(16)"
    before.downgrade(PREVIOUS)
    assert before.run(held_by) is None


@pytest.mark.parametrize(
    ("choice", "outcome", "minutes", "goes"),
    [(None, None, 5, True), ("with", None, 5, True), ("without", "connected", 5, True), ("without", None, -5, True), ("without", None, 5, False)],
    ids=["none", "with", "over", "too-late", "under-way"],
)
def test_the_way_back_waits_only_for_a_sign_in_that_would_give_too_much(before, choice, outcome, minutes, goes):
    before.upgrade(REVISION)
    _set(before, choice=choice, outcome=outcome, expires_at=datetime.now(UTC) + timedelta(minutes=minutes))
    if goes:
        before.downgrade(PREVIOUS)
        assert "choice" not in _columns(before)
        return
    contents = before.contents()
    with pytest.raises(RuntimeError, match="Cannot downgrade"):
        before.downgrade(PREVIOUS)
    assert before.contents() == contents
