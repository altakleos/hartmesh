"""Qualify edited sandbox decisions on the signed HartMesh browser bundle."""

import json
import os
from pathlib import Path

import pytest

if os.environ.get("HARTMESH_REQUIRE_BUNDLE_INSTANCES") != "1" or not os.environ.get("FILES_BROWSER_REVISION"):
    pytest.skip("requires the hosted browser bundle", allow_module_level=True)

from _compose_browser_session import signed_in_browser
from _compose_edited_browser import DECISION_ARTIFACT, edit_and_answer
from test_compose_instance_acceptance import await_execution_ready, required
from test_compose_instance_acceptance import compose as compose
from test_compose_instance_acceptance import session as session
from test_compose_workspace_files import image_pair

pytestmark = pytest.mark.live

READ_POLICY = """
import json
import os
import sqlite3
import sys
from pathlib import Path

path = Path(os.environ.get("DEERFLOW_POLICY_DB", "/tmp/deerflow-network-policy.sqlite3"))
with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as db:
    db.row_factory = sqlite3.Row
    event = db.execute("SELECT * FROM events WHERE request_id = ?", (sys.argv[1],)).fetchone()
    grant = db.execute("SELECT * FROM grants WHERE host = ? AND port = ?", (event["host"], event["port"])).fetchone()
print(json.dumps({"event": dict(event), "grant": dict(grant) if grant else None}))
"""


@pytest.mark.parametrize("decision", ["allow_temporary", "deny"])
def test_edited_turn_keeps_its_thread_and_records_the_browser_decision(compose, session, decision):
    await_execution_ready(session)
    images = image_pair(compose)
    evidence = Path(required("EVIDENCE"))
    thread_id = session.thread()
    endpoint = f"/api/threads/{thread_id}"
    artifact_path = endpoint + "/artifacts/mnt/user-data/outputs/" + DECISION_ARTIFACT

    def read_policy(request_id):
        sandbox = compose.sandbox(thread_id)
        sandbox_id = sandbox["Config"]["Labels"]["deerflow.sandbox_id"]
        (relay,) = [entry["Id"] for entry in compose.containers() if (labels := entry["Config"].get("Labels") or {}).get("deerflow.role") == "network-proxy" and labels.get("deerflow.sandbox_id") == sandbox_id]
        return json.loads(compose.invoke(["docker", "exec", relay, "python", "-c", READ_POLICY, request_id], timeout=15).stdout)

    session.request("GET", artifact_path, expected=404)
    with signed_in_browser(compose, session) as page:

        def read_effect():
            artifact = page.request.get(compose.url + artifact_path, timeout=30_000)
            if decision == "allow_temporary":
                assert artifact.status == 200
                assert artifact.body() == b"approved once\n"
                return {"status": artifact.status, "writes": 1}
            assert artifact.status == 404
            return {"status": artifact.status, "writes": 0}

        result = edit_and_answer(page, session, compose.url, thread_id, decision, read_policy, evidence, read_effect=read_effect)
    assert image_pair(compose) == images
    result.update(
        complete=True,
        revision=required("FILES_BROWSER_REVISION"),
        images=images,
        submitted_by="chromium",
    )
    (evidence / f"edited-approval-{decision}.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
