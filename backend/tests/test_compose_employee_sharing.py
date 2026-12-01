"""A synth's conversation is not published through installed Gateway routes, and its people read it."""

import json
import os
import uuid
from pathlib import Path

import pytest

if os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("HARTMESH_VERIFY_SHARED_SNAPSHOTS") != "1":
    pytest.skip("requires the mounted snapshot publication rehearsal", allow_module_level=True)

from _compose_browser_session import verify_image
from test_compose_instance_acceptance import MARKER, await_execution_ready, eventually, required
from test_compose_instance_acceptance import compose as compose
from test_compose_instance_acceptance import member as member
from test_compose_instance_acceptance import session as session

pytestmark = pytest.mark.live
SHARED = "/api/shared-conversations"
INSTANCES = "/api/agent-instances"


def share(owner, instance, person):
    url = f"{INSTANCES}/{instance['id']}"
    current = owner.request("GET", url).json()
    change = {"action": "grant", "operation_id": uuid.uuid4().hex, "generation": current["generation"], "member_id": person.user["id"], "permissions": 1}
    eventually(lambda: owner.request("POST", url + "/lifecycle", json=change, expected=(200, 202)).json()["complete"], timeout=120, interval=2)
    assert person.request("GET", url).json()["access"] == "shared"
    await_execution_ready(person, timeout=90)


def test_nobody_publishes_a_synths_conversation_and_a_colleague_reads_it_once_added(compose, session, member):
    result = {"backend": verify_image(compose, "gateway", required("BACKEND_REF"))}
    definition = session.request(
        "POST", "/api/agents", json={"name": "sharing-review", "model": "acceptance-model", "skills": [], "mcp_plugins": [], "allowed_subagents": [], "soul": "Use the available file tools for the requested report."}, expected=201
    ).json()
    instance = session.request("POST", INSTANCES, json={"creation_id": uuid.uuid4().hex, "name": "Report assistant", "definition_name": definition["name"], "custody": "company"}, expected=201).json()
    url = f"{INSTANCES}/{instance['id']}"
    share(session, instance, member)
    session.request("PUT", url + "/home/content", params={"path": "uploads/input.txt", "operation_id": uuid.uuid4().hex}, content=MARKER)
    source = member.request("POST", url + "/conversations", json={"creation_id": uuid.uuid4().hex}, expected=201).json()["thread_id"]
    assert member.run(source, message="acceptance:file:shared-" + uuid.uuid4().hex)["status"] == "success"
    state = f"/api/langgraph/threads/{source}/state"

    def publication(person, code):
        draft = person.request("GET", SHARED + "/draft", params={"thread_id": source}, expected=404).json()
        posted = person.request("POST", SHARED, json={"thread_id": source, "snapshot": "a" * 64}, expected=404).json()
        assert draft == posted == code

    refused = {"detail": {"code": "conversation-unavailable"}}
    publication(member, refused)
    publication(session, {"detail": "This synth is not available.", "reason": "unavailable"})
    session.request("GET", state, expected=404)
    people = f"{url}/conversations/{source}/participants"
    added = member.request("POST", people, json={"user_id": session.user["id"]}, expected=201).json()
    assert added["added_by"] == member.user["id"]
    session.request("GET", state)
    publication(session, refused)
    result.update(source=source, complete=True)
    (Path(required("EVIDENCE")) / "agent-sharing.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
