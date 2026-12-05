"""Drive queued file admission through the shipped nginx, Gateway and file tool."""

import hashlib
import json
import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path

import pytest
from test_compose_instance_acceptance import await_execution_ready, eventually, required, sql
from test_compose_instance_acceptance import compose as compose
from test_compose_instance_acceptance import session as session

pytestmark = pytest.mark.live


@pytest.fixture
def browser_lifetime():
    with ExitStack() as stack:
        yield stack


@pytest.mark.parametrize("kind", ["ordinary", "synth"])
def test_queued_followups_read_their_own_file(compose, session, kind, browser_lifetime):
    await_execution_ready(session)
    instance = None
    if kind == "synth":
        instance = compose.psql(f"SELECT id FROM agent_instances WHERE status='active' AND owner_id={sql(session.user['id'])} AND name='Qualification synth'")
        assert instance
        thread = session.request("POST", f"/api/agent-instances/{instance}/conversations", json={"creation_id": uuid.uuid4().hex}, expected=201).json()["thread_id"]
    else:
        thread = session.thread()
    token = uuid.uuid4().hex
    evidence = Path(required("EVIDENCE"))
    armed, waiting = evidence / ("armed-" + token), evidence / ("waiting-" + token)
    endpoint = f"/api/threads/{thread}"
    receipts = []
    expected = []
    with ThreadPoolExecutor(max_workers=1) as client:
        armed.touch(exist_ok=False)
        try:
            source = client.submit(session.run, thread, message="acceptance:queue-source:" + token)
            eventually(waiting.is_file, timeout=90, interval=0.2)
            state = session.request("GET", endpoint + "/inputs").json()
            parent = state["active_run_id"]
            assert parent
            if kind == "synth":
                assert state["active_run_modes"] == ["queue"]
            submit = endpoint + f"/runs/{parent}/inputs"

            def submit_api(key, text, content):
                data = {"input": json.dumps({"request_id": key, "text": text, "mode": "queue", "context": {"mode": "flash", "model_name": "acceptance-model", "thinking_enabled": False}})}
                return session.request("POST", submit, data=data, files={"files": ("report.txt", content, "text/plain")}).json()

            from_browser = os.environ.get("HARTMESH_VERIFY_QUEUED_COMPOSER") == "1"
            if from_browser:
                from _compose_queued_file_composer import queued_file_composer

                send, page = browser_lifetime.enter_context(queued_file_composer(compose, session, thread, instance))
            else:
                send, page = None, None
            for index in range(2):
                key = uuid.uuid4().hex
                text = "acceptance:queue-read:" + key
                content = uuid.uuid4().hex.encode()
                entry = send(text, "report.txt", content) if send else submit_api(key, text, content)
                assert entry["files"] == [{"filename": "report.txt", "size": len(content)}]
                if index == 0 and not from_browser:
                    assert submit_api(key, text, content)["id"] == entry["id"]
                receipts.append(entry["id"])
                expected.append("Queued file SHA-256 " + hashlib.sha256(content).hexdigest())

            # Also cross nginx's default 1 MiB body limit, then cancel
            # while the source is held. No third child should ever run.
            large_file = b"x" * (1024 * 1024 + 1)
            cancelled = submit_api(uuid.uuid4().hex, "cancel this follow-up", large_file)
            assert cancelled["files"] == [{"filename": "report.txt", "size": len(large_file)}]
            session.request("DELETE", submit + "/" + cancelled["id"])
            if page:
                page.get_by_test_id("run-inputs").screenshot(path=evidence / f"queued-files-{kind}-composer.png")
        finally:
            armed.unlink(missing_ok=True)
            waiting.unlink(missing_ok=True)
        assert source.result(timeout=120)["status"] == "success"

    def finished():
        items = session.request("GET", endpoint + "/inputs").json()["items"]
        by_id = {row["id"]: row for row in items}
        assert len(by_id) == len(items) == 3
        assert by_id[cancelled["id"]]["status"] == "cancelled"
        delivered = [by_id[key] for key in receipts]
        for row in delivered:
            assert row["status"] not in {"not_applied", "cancelled"}, row["status"]
        if any(row["status"] != "applied" or not row.get("run_id") for row in delivered):
            return None
        child_ids = [row["run_id"] for row in delivered]
        assert len(set([parent, *child_ids])) == 3
        for child in child_ids:
            run = session.request("GET", f"/api/langgraph/threads/{thread}/runs/{child}").json()
            assert run["status"] not in {"error", "timeout", "interrupted"}, run["status"]
            if run["status"] != "success":
                return None
        return child_ids

    children = eventually(finished, timeout=180, interval=1)
    messages = session.request("GET", f"/api/langgraph/threads/{thread}/state").json()["values"]["messages"]
    answers = []
    for message in messages:
        if message.get("type") != "ai":
            continue
        content = message.get("content")
        if isinstance(content, list):
            content = "".join(block["text"] for block in content if isinstance(block, dict) and block.get("type") == "text")
        if isinstance(content, str) and content.startswith("Queued file SHA-256 "):
            answers.append(content)
    assert answers == expected
    if page:
        for answer in expected:
            page.get_by_text(answer, exact=True).first.wait_for(state="visible", timeout=30_000)
    (evidence / f"queued-files-{kind}.json").write_text(json.dumps({"thread": thread, "source": parent, "children": children, "answers": answers, "submitted_by": "chromium" if from_browser else "api"}), encoding="utf-8")
