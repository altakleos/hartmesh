"""Measure interrupted Home writes on the hosted, mounted PostgreSQL bundle."""

import hashlib
import json
import os
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

if os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("HARTMESH_REQUIRE_BUNDLE_INSTANCES") != "1":
    pytest.skip("requires the hosted mounted bundle", allow_module_level=True)

from _compose_recheck import bundle_interval, held_window, settlement_bound
from test_compose_instance_acceptance import (
    MARKER,
    await_attempt,
    await_execution_ready,
    container_absent,
    eventually,
    held_attempt,
    new_conversation,
    read_workspace_attachment,
    required,
    sql,
    synth_artifact,
    work_path,
    workspace,
)
from test_compose_instance_acceptance import compose as compose
from test_compose_instance_acceptance import session as session

pytestmark = pytest.mark.live


def interrupt_write(compose, session, instance, space, container):
    """Refuse only this writer's final SQL update, after the real file step: the owner saves a file to the library."""
    operation = uuid.uuid4().hex
    trigger = "acceptance_write_" + operation
    path = "library/" + operation + ".txt"
    predicate = f"space_id={sql(space)} AND operation_id={sql(operation)}"
    compose.psql(
        f"CREATE FUNCTION {trigger}() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'synthetic final commit refusal'; END $$; "
        f"CREATE TRIGGER {trigger} BEFORE UPDATE OF phase ON storage_space_file_operations FOR EACH ROW "
        f"WHEN (OLD.space_id={sql(space)} AND OLD.operation_id={sql(operation)} AND NEW.phase='complete' AND NEW.result->>'resolution' IS NULL) EXECUTE FUNCTION {trigger}()"
    )
    try:
        response = session.request(
            "PUT",
            f"/api/agent-instances/{instance}/home/content",
            params={"operation_id": operation, "path": path.removeprefix("library/")},
            content=MARKER,
            expected=409,
        )
        cutoff = time.monotonic()
        assert response.json()["reason"] == "storage-busy"
        assert compose.psql("SELECT phase FROM storage_space_file_operations WHERE " + predicate) == "pending"
        assert compose.invoke(["docker", "exec", container, "cat", "/mnt/spaces/home/" + path]).stdout.encode() == MARKER
    finally:
        compose.psql(f"DROP TRIGGER {trigger} ON storage_space_file_operations; DROP FUNCTION {trigger}()")
    return operation, predicate, cutoff


def interrupt_during_chat(compose, session, context, identity, space, interval):
    thread = new_conversation(session, context)["thread_id"]
    token = uuid.uuid4().hex
    directory = Path(required("EVIDENCE"))
    armed, waiting = directory / ("armed-" + token), directory / ("waiting-" + token)
    active = f"thread_id={sql(thread)} AND user_id={sql(session.user['id'])} AND status='running' AND metadata_json->>'agent_instance_id'={sql(context['instance']['id'])}"

    with ThreadPoolExecutor(max_workers=1) as client:
        armed.touch(exist_ok=False)
        try:
            reply = client.submit(session.run, thread, message="acceptance:file:final:" + token)
            eventually(waiting.is_file, timeout=45, interval=0.1)
            run_id = compose.psql("SELECT run_id FROM runs WHERE " + active)
            assert run_id and workspace(compose, context)[0] == identity
            operation, predicate, cutoff = interrupt_write(compose, session, context["instance"]["id"], space, identity["container_id"])
            # Keep the same chat live across two normal maintenance intervals.
            time.sleep(held_window(interval))
            assert compose.psql("SELECT run_id FROM runs WHERE " + active) == run_id
            assert compose.psql("SELECT phase FROM storage_space_file_operations WHERE " + predicate) == "pending"
            assert not reply.done() and workspace(compose, context)[0] == identity
        finally:
            # Include the client's remaining delivery and terminal polling time.
            eligible = time.monotonic()
            armed.unlink(missing_ok=True)
            waiting.unlink(missing_ok=True)
        run = reply.result(timeout=120)
    assert run["run_id"] == run_id and run["status"] == "success"
    marker = hashlib.sha256(token.encode("ascii")).hexdigest()
    messages = session.request("GET", f"/api/langgraph/threads/{thread}/state").json()["values"]["messages"]
    assert any(message.get("type") == "ai" and marker in str(message.get("content")) for message in messages)
    return (
        operation,
        predicate,
        cutoff,
        eligible,
        {"thread_id": thread, "run_id": run_id, "status": run["status"]},
    )


@pytest.mark.parametrize("workload", ["idle", "assignment", "chat", "restart"])
def test_idle_workspace_releases_interrupted_write(compose, session, workload):
    interval = bundle_interval(compose)
    await_execution_ready(session)
    agent = json.loads(compose.psql(f"SELECT json_build_object('id',id,'home_id',home_id) FROM agent_instances WHERE status='active' AND owner_id={sql(session.user['id'])} AND name='Qualification synth'"))
    context = new_conversation(session, {"instance": agent})
    session.run(context["thread_id"])
    identity, _ = workspace(compose, context)
    held = None
    if workload == "assignment":
        held, active = held_attempt(compose, session, context)
        assert active == identity
    space = agent["home_id"]
    chat = None
    if workload == "chat":
        operation, predicate, cutoff, eligible, chat = interrupt_during_chat(compose, session, context, identity, space, interval)
    else:
        operation, predicate, cutoff = interrupt_write(compose, session, agent["id"], space, identity["container_id"])
        eligible = cutoff
    if workload == "restart":
        compose.run("kill", "-s", "KILL", "gateway")
        assert workspace(compose, context)[0] == identity
        compose.run("up", "-d", "--wait", "--no-deps", "gateway", timeout=240)
        # No pass runs while the Gateway is down, so the restart is not part of the passes' bound.
        eligible = time.monotonic()
    if held:
        # Let two ordinary maintenance ticks pass with the assignment active.
        time.sleep(held_window(interval))
        assert workspace(compose, context)[0] == identity
        assert compose.psql("SELECT phase FROM storage_space_file_operations WHERE " + predicate) == "pending"
        stopped = session.request(
            "POST",
            work_path(context, held["id"]) + "/commands",
            json={
                "operation_id": uuid.uuid4().hex,
                "expected_revision": held["revision"],
                "expected_assignment_revision": held["assignment_revision"],
                "action": "stop",
                "attempt_id": held["attempt"]["id"],
            },
        ).json()
        assert stopped["attempt"]["id"] == held["attempt"]["id"]
        terminal = await_attempt(session, context, held["id"], {"cancelled", "failed", "succeeded"})["attempt"]
        assert terminal["id"] == held["attempt"]["id"]
        assert terminal["status"] == "cancelled", (terminal["status"], terminal.get("contained"))
        eligible = time.monotonic()
    expected_digest = hashlib.sha256(MARKER).hexdigest()

    def settled():
        # A put settles with the file it found: its path, size and digest.
        return compose.psql("SELECT phase,result->>'resolution',result->'value'->>'sha256' FROM storage_space_file_operations WHERE " + predicate) == "complete|host-settled|" + expected_digest

    bound = settlement_bound(interval)
    eventually(settled, timeout=max(1, eligible + bound - time.monotonic()), interval=1)
    confirmed = time.monotonic()
    assert confirmed - eligible < bound
    original = read_workspace_attachment(compose, identity["attachment_id"], timeout=10)
    assert original["phase"] == "fenced" and original["fence_reason"] == "outcome-uncertain"
    assert container_absent(compose, identity["container_id"])
    await_execution_ready(session)
    thread = new_conversation(session, context)["thread_id"]

    def fresh_turn():
        submitted = time.monotonic()
        turn = session.run(thread)
        return submitted, time.monotonic(), turn

    def fresh_workspace():
        identifier = compose.psql("SELECT id FROM storage_space_attachments WHERE actor_kind='nonhuman' AND actor_id=" + sql("agent:" + agent["id"]) + " AND phase='active'")
        return workspace(compose, context)[0] if identifier else None

    with ThreadPoolExecutor(max_workers=1) as client:
        future = client.submit(fresh_turn)
        fresh = eventually(fresh_workspace, timeout=120, interval=0.25)
        ready = time.monotonic()
        submitted, answered, run = future.result(timeout=120)
    synth_artifact(session, thread)
    assert fresh["attachment_id"] != identity["attachment_id"]
    receipt = {
        "backend": required("BACKEND_REF"),
        "database": "postgresql",
        "workload": workload,
        "operation": operation,
        "original": identity,
        "closure_reason": original["fence_reason"],
        "fresh": fresh,
        "run_id": run["run_id"],
        "recheck_seconds": interval,
        "settlement_bound_seconds": bound,
        "cutoff_to_settlement_seconds": confirmed - cutoff,
        "eligible_to_settlement_seconds": confirmed - eligible,
        "submission_to_observed_fresh_workspace_seconds": ready - submitted,
        "settlement_to_completed_answer_seconds": answered - confirmed,
    }
    if chat is not None:
        receipt["active_chat"] = chat
    (Path(required("EVIDENCE")) / f"workspace-settlement-{workload}.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
