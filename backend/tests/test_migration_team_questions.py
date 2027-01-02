import pytest
from alembic import command
from test_migration_0059_synths import template as template

OLD = "0112_connection_binding"
NEW = "0113_team_questions"


def test_empty_upgrade_and_rollback_guard(template):
    db = template.copy()
    db.upgrade(OLD)
    db.write("INSERT INTO teams (id,name) VALUES ('a','Blue')")
    before = db.contents()
    db.upgrade(NEW)
    for table in ("team_question_periods", "team_questions", "team_question_claims"):
        assert db.rows(table) == []
    db.downgrade(OLD)
    assert db.contents() == before
    db.upgrade(NEW)
    db.write("INSERT INTO team_question_periods (id,team_id,started_at,is_current) VALUES ('p','a',CURRENT_TIMESTAMP,true)")
    db.write("INSERT INTO team_questions (id,period_id,words,sent_at,deadline) VALUES ('q','p','Blue?',CURRENT_TIMESTAMP,'2099-01-01')")
    command.stamp(db.config, OLD)
    db.upgrade(NEW)
    with pytest.raises(RuntimeError, match="question"):
        db.downgrade(OLD)
    assert db.version() == [(NEW,)]
    assert db.execute("SELECT words FROM team_questions") == [("Blue?",)]
