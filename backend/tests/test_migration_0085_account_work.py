"""An empty table and a mark on what is recorded, and no way back while an earlier release would lose or misread it."""

import pytest
import sqlalchemy as sa
from alembic import command
from test_migration_0059_synths import EARLIER, Seed
from test_migration_0059_synths import template as template

from deerflow.persistence import models  # noqa: F401 -- register the application schema
from deerflow.persistence.base import Base

PREVIOUS = "0084_batch_item_stop"
REVISION = "0085_account_work"


@pytest.fixture(scope="module")
def previous(template):
    database = template.copy()
    database.upgrade(PREVIOUS)
    return database


@pytest.fixture
def before(template, previous):
    database = template.copy(previous)
    database.write("INSERT INTO account_acts (id, account_id, act, actor_kind, issuer, subject, at, detail) VALUES ('act', 'ana', 'turned_off', 'operator', 'https://id.example', 'sub-ana', '2026-01-01 00:00:00+00:00', '{}')")
    return database


def _columns(database):
    def read(connection):
        inspector = sa.inspect(connection)
        columns = {column["name"]: (str(column["type"]), column["nullable"], column["default"]) for column in inspector.get_columns("account_work")}
        return columns, inspector.get_pk_constraint("account_work")["constrained_columns"], sorted(column["name"] for column in inspector.get_columns("account_acts"))

    return database.run(read)


def test_the_table_starts_empty_and_every_act_so_far_changed_something(before):
    before.upgrade(REVISION)
    assert before.rows("account_work") == []
    assert [bool(row["changed"]) for row in before.rows("account_acts")] == [True]
    upgraded, after = _columns(before), before.contents()

    command.stamp(before.config, PREVIOUS)
    before.upgrade(REVISION)
    assert (_columns(before), before.contents()) == (upgraded, after), "a second run changes nothing"

    def renew(connection):
        connection.execute(sa.text("DROP TABLE account_work"))
        Base.metadata.tables["account_work"].create(connection)

    before.run(renew)
    assert _columns(before) == upgraded
    assert set(upgraded[2]) == set(Base.metadata.tables["account_acts"].c.keys())


def test_going_back_restores_everything_while_nothing_is_left_to_do(before):
    earlier = before.contents()
    before.upgrade(REVISION)
    before.downgrade(PREVIOUS)
    assert before.contents() == earlier


@pytest.mark.parametrize("stored", ["work", "a request that changed nothing"])
def test_going_back_is_refused_when_something_would_be_lost(before, stored):
    before.upgrade(REVISION)
    seed = Seed(before)
    if stored == "work":
        seed.add("account_work", account_id="ana", kind="stopping", act_id="act", started_at=1.0, asked_at=1.0, deadline_at=2.0, tries=1, state="running", can_retry=True, detail={}, epoch=1, lease_expires_at=0.0)
    else:
        seed.add("account_acts", id="again", account_id="ana", act="turned_off", actor_kind="operator", issuer="https://id.example", subject="sub-ana", at=EARLIER, detail={}, changed=False)
    seed.flush()
    contents = before.contents()
    with pytest.raises(RuntimeError, match="Cannot downgrade"):
        before.downgrade(PREVIOUS)
    assert before.version() == [(REVISION,)]
    assert before.contents() == contents
