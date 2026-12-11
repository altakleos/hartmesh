"""Prove personal sender isolation through authenticated runs on the signed, mounted candidate pair."""

import json
import os
import re
import secrets
import shutil
import subprocess
import uuid
from contextlib import ExitStack, contextmanager
from copy import copy
from pathlib import Path
from urllib.parse import quote, urlsplit

import pytest

if os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("HARTMESH_VERIFY_PERSONAL_SENDERS") != "signed":
    pytest.skip("requires the signed mounted bundle dispatch", allow_module_level=True)

from _compose_browser_session import verify_image
from _compose_connection_evidence import confirmed_browser_notice
from _compose_gateway_restart import start_gateway, stop_gateway
from test_compose_instance_acceptance import Person, await_execution_ready, eventually, required
from test_compose_instance_acceptance import compose as compose
from test_compose_instance_acceptance import session as session

pytestmark = pytest.mark.live
ROOT = Path(__file__).resolve().parents[2]


@contextmanager
def installed_mail_fixture(bundle, admin, tmp_path):
    profile = Path(required("HARTMESH_BUNDLE_PROJECT_DIR"))
    assert profile == Path("/opt/hartmesh") and bundle.runtime == "hartmesh-ci"
    fixture = tmp_path / "fixture"
    (fixture / "support").mkdir(parents=True)
    for name in ("personal_sender_gateway.py", "personal_sender_provider.py"):
        shutil.copyfile(ROOT / "docker/acceptance/connections" / name, fixture / name)
    for name in ("mcp_endpoint_stubs.py", "service_endpoint_stub.py", "service_examples.py"):
        shutil.copyfile(ROOT / "backend/tests/support" / name, fixture / "support" / name)
    (fixture / "support/__init__.py").touch()
    shutil.copytree(ROOT / "deploy/compose/examples/product", fixture / "product")
    launcher = (profile / "gateway/run.sh").read_text(encoding="utf-8")
    old = "uvicorn app.gateway.app:app"
    assert launcher.count(old) == 1
    (fixture / "run.sh").write_text(launcher.replace(old, "uvicorn --app-dir /fixture --factory personal_sender_gateway:create_app"), encoding="utf-8")
    for directory in (fixture, fixture / "support"):
        directory.chmod(0o755)
        for file in directory.iterdir():
            if file.is_file():
                file.chmod(0o644)
    overlay = tmp_path / "personal-senders.json"
    overlay.write_text(
        json.dumps(
            {
                "services": {
                    "gateway": {
                        "volumes": [f"{fixture}:/fixture:ro", f"{fixture}/run.sh:/opt/hartmesh/gateway/run.sh:ro"],
                        "environment": {
                            "HARTMESH_SYNTHETIC_PERSONAL_SENDERS": "signed-disposable",
                            "CONNECTION_FIXTURE_EXAMPLE_PATH": "/fixture/product",
                            "HARTMESH_PUBLIC_HOST": "workspace.example",
                            "HARTMESH_CONNECTION_VERIFY": "on",
                            "HARTMESH_PROVIDER_KEYS_SECRET": secrets.token_hex(32),
                        },
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    overlay.chmod(0o600)
    modified = copy(bundle)
    modified.command = [*bundle.command, "-f", str(profile / "compose.yaml"), "-f", str(overlay)]
    stop_gateway(bundle)
    try:
        start_gateway(modified, admin)
        yield
    finally:
        start_gateway(bundle, admin)


def provider(bundle, **args):
    cmd = [*bundle.command, "exec", "-T", "--user", "1000:1000", "gateway", "/app/backend/.venv/bin/python", "/fixture/personal_sender_provider.py"]
    result = subprocess.run(cmd, input=json.dumps(args), capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, "loopback provider did not confirm the operation"
    return json.loads(result.stdout)


def member(bundle, stack, label):
    person = Person(bundle)
    stack.callback(person.client.close)
    person.request("POST", "/api/v1/auth/register", json={"email": f"sender-{label}@example.com", "password": secrets.token_urlsafe(32)}, expected=201)
    person.user = person.request("GET", "/api/v1/auth/me").json()
    assert person.user["system_role"] == "user"
    return person


def connect_account(bundle, person, label):
    prefix = "/api/connections"
    started = person.request("POST", prefix + "/sample-mail/sign-in", json={"scope": "personal", "return_to": "/workspace"})
    issuer = started.json()["authorize_url"]
    target = urlsplit(provider(bundle, label=label, url=issuer))
    assert (target.scheme, target.netloc, target.path) == ("https", "workspace.example", prefix + "/callback")
    # Use the authenticated session; the sign-in code and state stay off logs and receipt files.
    returned = person.client.get(target.path + "?" + target.query)
    assert returned.status_code == 303 and "connection_return=1" in returned.headers["location"]
    assert person.request("GET", prefix + "?returned=1").json()["returned"]["outcome"] == "connected"


def chat_turn(person, thread, synth, phase, expected):
    path = f"/api/langgraph/threads/{thread}"
    nonce = uuid.uuid4().hex
    streamed = person.request(
        "POST",
        path + "/runs/stream",
        json={
            "assistant_id": "lead_agent",
            "input": {"messages": [{"type": "human", "content": f"acceptance:personal-sender:{phase}:{nonce}"}]},
            "context": {"mode": "flash", "model_name": "acceptance-model", "thinking_enabled": False, "subagent_enabled": False},
            "stream_mode": ["values"],
        },
    )
    match = re.fullmatch(rf"/api/threads/{thread}/runs/([0-9a-f-]{{36}})", streamed.headers["content-location"])
    assert match
    run_id = match[1]
    run_path = path + "/runs/" + run_id

    def committed():
        run = person.request("GET", run_path).json()
        assert run["thread_id"] == thread and run["run_id"] == run_id and run["status"] not in ("error", "timeout", "interrupted")
        if run["status"] != "success":
            return None
        messages = person.request("GET", path + "/state").json()["values"]["messages"]
        events = person.request("GET", run_path + "/messages").json()["data"]
        return confirmed_browser_notice(thread, run_id, expected, messages, events)

    message_id = eventually(committed, timeout=120, interval=1)
    rows = person.request("GET", f"/api/threads/{thread}/runs/{run_id}/events", params={"event_types": "middleware:connection_call"}).json()
    receipts = [row["content"]["changes"] for row in rows]
    assert [entry["outcome"] for entry in receipts] == ([] if phase == "withdrawn" else ["sending", "made"])
    for entry in receipts:
        assert (entry["service_id"], entry["scope"], entry["owner_user_id"], entry["instance_id"], entry["origin"]) == ("sample-mail", "personal", person.user["id"], synth, "message")
    if receipts:
        assert receipts[0]["call_id"] == receipts[1]["call_id"] == "call_personal_" + nonce and receipts[0]["connection_id"] == receipts[1]["connection_id"]
    return {
        "user": person.user["id"],
        "run": run_id,
        "message": message_id,
        "call": receipts[0]["call_id"] if receipts else None,
        "connection": receipts[0]["connection_id"] if receipts else None,
        "outcomes": [entry["outcome"] for entry in receipts],
    }


def test_signed_personal_senders(compose, session, tmp_path):
    revision = required("GITHUB_SHA")
    assert re.fullmatch("[a-f0-9]{40}", revision)
    output = Path(required("EVIDENCE")) / "personal-senders.json"
    record = {"complete": False, "stage": "install-offline-provider", "revision": revision, "run": required("GITHUB_RUN_ID"), "attempt": required("GITHUB_RUN_ATTEMPT"), "images": {}, "turns": []}
    try:
        with installed_mail_fixture(compose, session, tmp_path), ExitStack() as stack:
            record["stage"] = "verify-running-images"
            for component, service, ref in (("backend", "gateway", required("BACKEND_REF")), ("frontend", "frontend", required("HARTMESH_BROWSER_FRONTEND"))):
                assert re.fullmatch(rf"ghcr.io/altakleos/hartmesh-{component}@sha256:[0-9a-f]{{64}}", ref)
                image = verify_image(compose, service, ref)
                actual = compose.invoke(["docker", "image", "inspect", "--format", '{{index .Config.Labels "org.opencontainers.image.revision"}}', ref]).stdout.strip()
                assert actual == revision
                record["images"][component] = {**image, "revision": actual}
            await_execution_ready(session)
            record["stage"] = "configure-sign-in-and-members"
            session.request("PUT", "/api/connections/clients/sample-suite", json={"client_id": "sample-suite-test-client", "client_secret": "sample-suite-test-secret"})
            session.request("PUT", "/api/connections/services/sample-mail", json={"enabled": True})
            alpha, beta = (member(compose, stack, label) for label in ("alpha", "beta"))
            assert alpha.user["id"] != beta.user["id"]
            # The preceding mounted qualification created this shared synth. Remove the previous company grant so this trial uses personal accounts alone.
            [synth] = [row["id"] for row in session.request("GET", "/api/agent-instances", params={"filter": "mine"}).json()["instances"] if row["name"] == "Notice reader" and row["sharing"] == "shared"]
            root = f"/api/agent-instances/{synth}"
            for row in session.request("GET", root + "/connections").json()["connections"]:
                if row.get("given"):
                    session.request("DELETE", root + "/connections/" + quote(row["id"], safe=""), expected=204)
            for label, person in (("alpha", alpha), ("beta", beta)):
                record["stage"] = "authorize-and-grant-" + label
                session.request("PUT", root + "/sharing/" + person.user["id"])
                connect_account(compose, person, label)
                person.request("PUT", root + "/my-connections/sample-mail", expected=204)
            record["stage"] = "admit-both-participants"
            thread = alpha.request("POST", root + "/conversations", json={"creation_id": uuid.uuid4().hex}, expected=201).json()["thread_id"]
            alpha.request("POST", f"{root}/conversations/{thread}/participants", json={"user_id": beta.user["id"]}, expected=201)
            record.update(synth=synth, thread=thread)
            for label, person, phase in (("alpha", alpha, "read"), ("beta", beta, "read"), ("alpha", alpha, "withdrawn"), ("beta", beta, "read")):
                record["stage"] = f"turn-{len(record['turns']) + 1}-{label}-{phase}"
                before = provider(compose)
                if phase == "withdrawn":
                    person.request("DELETE", root + "/my-connections/sample-mail", expected=204)
                    assert provider(compose) == before
                expected = "Personal Sample Mail is unavailable." if phase == "withdrawn" else f"Personal notice for {label}."
                turn = chat_turn(person, thread, synth, phase, expected)
                after = provider(compose)
                for owner in ("alpha", "beta", "unknown"):
                    if phase == "read" and owner == label:
                        assert after[owner]["calls"] == before[owner]["calls"] + 1 and after[owner]["requests"] > before[owner]["requests"]
                    else:
                        assert after[owner] == before[owner]
                record["turns"].append({**turn, "account": label, "phase": phase, "before": before, "after": after})
            a, b, removed, kept = record["turns"]
            assert len({turn["run"] for turn in record["turns"]}) == 4 and a["connection"] != b["connection"] == kept["connection"] and removed["connection"] is None
            record["stage"] = "restore-installed-gateway"
        record["complete"] = True
        record["stage"] = "passed"
    finally:
        output.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
