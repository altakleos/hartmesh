import json

import pytest
from test_migration_0059_synths import template as template
from test_team_policy import table, with_responses
from test_team_policy_pack import digest

OLD = "0113_team_questions"
NEW = "0114_team_responses"


def test_adopted_rules_survive_and_data_cannot_be_dropped(template):
    db = template.copy()
    db.upgrade(OLD)
    assert db.execute("SELECT version, revision, digest FROM team_policy") == [(1, 1, digest(table()))]
    custom = table(add={"member": True})
    db.write("UPDATE team_policy SET rules=:r,digest=:d,revision=5", {"r": json.dumps(custom, sort_keys=True, separators=(",", ":")), "d": digest(custom)})
    old = db.contents()
    db.upgrade(NEW)
    for store in ("team_responses", "team_tasks", "team_response_claims", "team_work_permissions"):
        assert db.rows(store) == []
    assert db.contents()["team_policy"] == old["team_policy"]
    db.downgrade(OLD)
    assert db.contents() == old
    db.write("DELETE FROM team_policy")
    db.upgrade(NEW)
    assert db.rows("team_policy") == []
    with pytest.raises(RuntimeError, match="policy"):
        db.downgrade(OLD)
    db.write("INSERT INTO team_policy VALUES (1,2,6,:r,:d)", {"r": json.dumps(with_responses()), "d": digest(with_responses())})
    with pytest.raises(RuntimeError, match="policy"):
        db.downgrade(OLD)
    db.write("UPDATE team_policy SET version=1,rules=:r,digest=:d,revision=7", {"r": json.dumps(table()), "d": digest(table())})
    db.write("INSERT INTO teams (id,name) VALUES ('a','Coast')")
    db.write("INSERT INTO team_question_periods (id,team_id,started_at,is_current) VALUES ('p','a',CURRENT_TIMESTAMP,true)")
    db.write("INSERT INTO team_questions (id,period_id,words,sent_at,deadline) VALUES ('q','p','Ship?',CURRENT_TIMESTAMP,'2099-01-01')")
    db.write("INSERT INTO team_tasks (id,team_id,question_id,setter,stay,created_at,instructions,run_at,zone,revision) VALUES ('t','a','q','b',1,CURRENT_TIMESTAMP,'Box','2099-01-01','UTC',1)")
    with pytest.raises(RuntimeError, match="team work"):
        db.downgrade(OLD)
    assert db.version() == [(NEW,)]
    assert db.execute("SELECT instructions FROM team_tasks") == [("Box",)]
