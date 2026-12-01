"""Rehearse an in-place upgrade of the Compose bundle on existing data, and the way back.

Four phases run in file order on the disposable, hosted bundle; each is one test
and records its evidence in ``upgrade-rehearsal.json``:

1. The older release's published bundle starts on an empty data disk. An
   administrator and a second person sign up; one personal AI assistant and one
   company AI employee are created through the product's routes; the assistant
   is shared with the second person; each agent is given a file and run once,
   so it writes and presents a file. What the product then shows is saved.
2. The stack stops, the Spaces are quiesced and the data disk is copied. The
   candidate bundle replaces the older one on the same ``.env`` and starts.
3. The saved data is compared before any new run: threads open, every stored
   link serves the same file, the stored files keep their size and time, the
   agents are listed as before and nothing is pending. Then each agent runs
   again. Checks that concern one upgrade only live in ``UPGRADE_CHECKS``.
4. The way back, as dispatched. ``bundle``: the older bundle starts on the
   upgraded data. ``snapshot``: the disk copy of phase 2 replaces the disk and
   the older bundle starts on it. Either way, the earlier files open and the
   agents run again.

A scripted model writes the same bytes at the same path in every run, so a new
run cannot prove an old file survived. Old files are checked before any run of
a phase; their stored size and modification time carry the proof.
"""

import hashlib
import json
import os
import uuid
from pathlib import Path

import httpx
import pytest

if os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("HARTMESH_VERIFY_UPGRADE_REHEARSAL") != "1":
    pytest.skip("requires the hosted upgrade rehearsal", allow_module_level=True)

from _compose_upgrade_rehearsal import (
    HOLDER_LABEL_FILTER,
    HOLDER_NAME_FILTERS,
    HOME_FILES,
    RUNTIME_INSTANCE_FIELDS,
    RUNTIME_SPACE_FIELDS,
    WAY_BACK_CHOICES,
    DataDisk,
    Evidence,
    agent_identities,
    bundle_images,
    fstab_block,
    message_digest,
    mounts_below,
    observation_gaps,
    observation_problems,
    quiesce_problems,
    receipts,
    run_upgrade_checks,
    stored_agents,
)
from test_compose_instance_acceptance import ARTIFACT, MARKER, Bundle, Person, await_execution_ready, eventually, required

pytestmark = pytest.mark.live

DEFINITION = "rehearsal-agent"
MEMBER_EMAIL = "rehearsal-member@example.com"
MEMBER_PASSWORD = "Rehearsal-Member-2026!"
GIVEN = MARKER + b"-given-before-the-upgrade"
PRESENTED = "/mnt/user-data/outputs/acceptance.txt"


def digest(content):
    return hashlib.sha256(content).hexdigest()


def bundle_at(directory):
    bundle = Bundle()
    bundle.command = ["docker", "compose", "--project-directory", str(directory), "--env-file", required("HARTMESH_BUNDLE_ENV_FILE")]
    return bundle


class Rehearsal:
    """What the four phases share: the two bundles, the data disk, the people and what was saved."""

    def __init__(self):
        self.way_back = required("REHEARSAL_WAY_BACK")
        assert self.way_back in WAY_BACK_CHOICES, self.way_back
        self.release = required("REHEARSAL_FROM_RELEASE")
        self.directory = Path(required("EVIDENCE"))
        self.env_file = Path(required("HARTMESH_BUNDLE_ENV_FILE"))
        self.older, self.candidate = bundle_at(required("REHEARSAL_OLDER_DIR")), bundle_at(required("REHEARSAL_CANDIDATE_DIR"))
        self.images = {name: bundle_images((Path(required(variable)) / "images.txt").read_text(encoding="utf-8")) for name, variable in (("older", "REHEARSAL_OLDER_DIR"), ("candidate", "REHEARSAL_CANDIDATE_DIR"))}
        assert self.images["candidate"] == {"backend": required("REHEARSAL_BACKEND_IMAGE"), "frontend": required("REHEARSAL_FRONTEND_IMAGE")}
        assert self.images["older"] != self.images["candidate"], "the candidate must differ from the release it replaces"
        self.disk = DataDisk(Path(required("REHEARSAL_DISK_IMAGE")), Path(required("REHEARSAL_DISK_COPY")))
        self.evidence = Evidence(self.directory / "upgrade-rehearsal.json", from_release=self.release, way_back=self.way_back, images=self.images)
        self.admin = self.member = None
        self.agents = {}
        self.conversations = {}
        self.saved = {}

    def person(self, name):
        return {"admin": self.admin, "member": self.member}[name]

    def close_people(self):
        for person in (self.admin, self.member):
            if person is not None:
                person.client.close()
        self.admin = self.member = None

    def write(self, name, document):
        (self.directory / name).write_text(json.dumps(document, indent=2, sort_keys=True), encoding="utf-8")


@pytest.fixture(scope="module")
def rehearsal():
    state = Rehearsal()
    try:
        yield state
    finally:
        state.close_people()
        state.evidence.save()


# What the host and the stack do ------------------------------------------------------------------------------------


def bring_up(r, bundle, label, *, wait_timeout=900):
    """``hm up -d --wait``; the Gateway's and the one-shot's logs are kept even when it fails."""
    result = bundle.run("up", "-d", "--wait", "--wait-timeout", str(wait_timeout), check=False, timeout=wait_timeout + 300)
    logs = bundle.run("logs", "--no-color", "--no-log-prefix", "gateway", "storage-init", check=False, timeout=300)
    (r.directory / f"up-{label}.log").write_text(result.stdout + result.stderr + "\n" + logs.stdout, encoding="utf-8")
    assert result.returncode == 0, f"{label}: hm up -d --wait failed\n{result.stderr[-3000:]}\n{logs.stdout[-3000:]}"


def running_images(bundle):
    """The backend and frontend references the running containers were created from."""
    found = {}
    for service, component in (("gateway", "backend"), ("frontend", "frontend")):
        identity = bundle.run("ps", "--no-trunc", "--quiet", service).stdout.strip()
        assert len(identity) == 64, f"{service} is not running"
        (entry,) = json.loads(bundle.invoke(["docker", "inspect", identity]).stdout)
        assert entry["State"]["Running"], f"{service} is not running"
        found[component] = entry["Config"]["Image"]
    return found


def wait_ready(bundle):
    anonymous = Person(bundle)

    def through_proxy():
        try:
            response = anonymous.request("GET", "/health/ready", expected=(200, 502, 503, 504), timeout=5)
        except httpx.TransportError:
            return False
        return response.status_code == 200 and response.json()["status"] == "ready"

    try:
        eventually(through_proxy, timeout=180, interval=2)
        assert anonymous.request("GET", "/health").json()["storage"] == "ready"
    finally:
        anonymous.client.close()


def remove_holders(bundle):
    """Remove the workspaces, chat sandboxes, relays and probes of the stopped Gateway."""
    for filters in ([f"--filter={name}" for name in HOLDER_NAME_FILTERS], [f"--filter={HOLDER_LABEL_FILTER}"]):
        identities = bundle.invoke(["docker", "ps", "-aq", *filters]).stdout.split()
        if identities:
            bundle.invoke(["docker", "rm", "-f", *identities])


def close_workspaces(r, bundle):
    for instance in r.agents.values():
        closed = bundle.ai("close-workspace", instance["id"])
        assert closed["verdict"] in ("closed", "already_closed"), closed


def stop_and_quiesce(r, bundle, label):
    """Close each workspace, stop the stack, remove the holders and quiesce the Spaces."""
    close_workspaces(r, bundle)
    (r.directory / f"compose-before-down-{label}.log").write_text(bundle.run("logs", "--no-color", check=False, timeout=300).stdout, encoding="utf-8")
    bundle.run("down", "-t", "120", timeout=400)
    remove_holders(bundle)
    quiesced = bundle.run("run", "--rm", "-T", "storage-init", "quiesce", timeout=600)
    document = json.loads(quiesced.stdout.splitlines()[-1])
    assert not quiesce_problems(document), quiesce_problems(document)
    still = mounts_below(bundle.invoke(["findmnt", "-rn", "-o", "TARGET"]).stdout, Path("/srv/hartmesh/spaces"))
    assert not still, still
    return document


def fstab():
    """The host's fstab lines for the Spaces; a restore of the disk does not roll them back."""
    return fstab_block(Path("/etc/fstab").read_text(encoding="utf-8"))


def database_head(bundle):
    return bundle.psql("SELECT version_num FROM alembic_version")


# What the people do ------------------------------------------------------------------------------------------------


def sign_in(bundle, email, password, *, how="login"):
    person = Person(bundle)
    if how == "initialize":
        person.request("POST", "/api/v1/auth/initialize", json={"email": email, "password": password}, expected=201)
    if how == "register":
        person.request("POST", "/api/v1/auth/register", json={"email": email, "password": password}, expected=201)
    else:
        person.request("POST", "/api/v1/auth/login/local", data={"username": email, "password": password})
    person.user = person.request("GET", "/api/v1/auth/me").json()
    return person


def sign_in_both(r, bundle):
    r.close_people()
    r.admin = sign_in(bundle, required("HARTMESH_BUNDLE_ADMIN_EMAIL"), required("HARTMESH_BUNDLE_ADMIN_PASSWORD"))
    r.member = sign_in(bundle, MEMBER_EMAIL, MEMBER_PASSWORD)
    await_execution_ready(r.admin, timeout=180)


def create_agent(admin, custody, name):
    return admin.request("POST", "/api/agent-instances", json={"creation_id": uuid.uuid4().hex, "name": name, "definition_name": DEFINITION, "custody": custody}, expected=201).json()


def open_conversation(person, instance):
    return person.request("POST", f"/api/agent-instances/{instance['id']}/conversations", json={"creation_id": uuid.uuid4().hex}, expected=201).json()["thread_id"]


# The lowest level that may read what an agent presented: write to it and see its work.
MEMBER_LEVEL = 3


def share(admin, member, instance):
    url = f"/api/agent-instances/{instance['id']}"
    change = {"action": "grant", "operation_id": uuid.uuid4().hex, "generation": admin.request("GET", url).json()["generation"], "member_id": member.user["id"], "permissions": MEMBER_LEVEL}
    eventually(lambda: admin.request("POST", url + "/lifecycle", json=change, expected=(200, 202)).json()["complete"], timeout=120, interval=2)
    assert member.request("GET", url).json()["permissions"] == MEMBER_LEVEL


def give_file(admin, instance, thread, content):
    saved = admin.request(
        "POST",
        f"/api/agent-instances/{instance['id']}/conversations/{thread}/files",
        params={"operation_id": uuid.uuid4().hex},
        files={"file": ("input.txt", content, "text/plain")},
        expected=201,
    ).json()
    assert saved["path"] == "uploads/input.txt" and saved["sha256"] == digest(content) and saved["size"] == len(content)
    return [{"filename": "input.txt", "path": saved["sandbox_path"], "size": saved["size"], "status": "uploaded"}]


def run_each(r, *, files=None):
    """One run in every conversation; the run identities by conversation."""
    runs = {}
    for label, conversation in r.conversations.items():
        result = r.person(conversation["reader"]).run(conversation["thread_id"], files=(files or {}).get(label))
        runs[label] = result["run_id"]
    return runs


def assert_runs_presented(r, runs):
    """Each new run presented the file, and the stored link opens it."""
    for label, run_id in runs.items():
        conversation = r.conversations[label]
        reader, thread = r.person(conversation["reader"]), conversation["thread_id"]
        listed = reader.request("GET", f"/api/threads/{thread}/presented-files").json()["files"]
        assert any(item["run_id"] == run_id and item["path"] == PRESENTED and item["available"] for item in listed), (label, run_id, listed)
        assert reader.request("GET", f"/api/threads/{thread}/artifacts{PRESENTED}").content == ARTIFACT, label


def observe(r):
    """What the product shows of the saved data now: conversations, stored links and the Homes' files.

    The links are the thread's stored ones and those of every presented file; an observation that
    shows nothing is refused, so that two empty observations never count as unchanged data.
    """
    conversations = {}
    for label, conversation in r.conversations.items():
        reader, thread = r.person(conversation["reader"]), conversation["thread_id"]
        values = reader.request("GET", f"/api/langgraph/threads/{thread}/state").json()["values"]
        artifacts = list(values.get("artifacts") or [])
        listed = reader.request("GET", f"/api/threads/{thread}/presented-files").json()["files"]
        paths = list(dict.fromkeys([*artifacts, *(item["path"] for item in listed if item["available"])]))
        conversations[label] = {
            "messages": [message_digest(message) for message in values["messages"]],
            "artifacts": artifacts,
            "receipts": receipts(listed),
            "links": {path: digest(reader.request("GET", f"/api/threads/{thread}/artifacts/{path.lstrip('/')}").content) for path in paths},
        }
    homes = {name: {path: r.admin.request("GET", f"/api/spaces/{agent['home_id']}/text", params={"path": path}).json()["sha256"] for path in HOME_FILES} for name, agent in r.agents.items()}
    observed = {"conversations": conversations, "homes": homes}
    gaps = observation_gaps(observed)
    assert not gaps, gaps
    return observed


def assert_nothing_pending(bundle):
    pending = bundle.ai("pending")
    assert pending["operations"] == [] and pending.get("total", 0) == 0 and pending.get("next_after") is None, pending


# Checks that concern one upgrade ------------------------------------------------------------------------------------


def check_database_head_log_line(r):
    """The candidate's Gateway logged the database head it upgraded to, and that head is the one stored."""
    heads = r.evidence.document["database_head"]
    line = f"bootstrap: branch=versioned revision={heads['before']} -> upgrade head ({heads['after']})"
    assert line in r.candidate.logs(), f"the candidate's Gateway never logged {line!r}"


def check_agents_keep_their_identity(r):
    """`ai list` still names each agent, its owner, its supervisor and its Space."""
    assert agent_identities(r.candidate.ai("list")) == agent_identities(r.saved["ai_list"])


# One entry per check, keyed by a name the evidence repeats. Add the checks of a release here; a check that
# concerns another pair of releases raises `_compose_upgrade_rehearsal.NotApplicable` and is recorded as such.
UPGRADE_CHECKS = {
    "database-head-log-line": check_database_head_log_line,
    "agents-keep-their-identity": check_agents_keep_their_identity,
}


# The ways back -----------------------------------------------------------------------------------------------------


def way_back_by_bundle(r, phase):
    """The older bundle on the upgraded data, which an older Gateway accepts only if it knows the head."""
    stop_and_quiesce(r, r.candidate, "candidate")
    heads = r.evidence.document["database_head"]
    try:
        bring_up(r, r.older, "older-on-upgraded-data", wait_timeout=180 if heads["before"] != heads["after"] else 900)
    except AssertionError as failure:
        logs = r.older.run("logs", "--no-color", "--no-log-prefix", "gateway", check=False).stdout
        refusal = next((line for line in logs.splitlines() if "is not known to this build" in line), None)
        phase["older_gateway_refusal"] = refusal
        if refusal is not None:
            raise AssertionError(f"way_back=bundle is not open for this upgrade: the older Gateway refuses the database head {heads['after']} ({refusal}). Rehearse way_back=snapshot.") from failure
        raise
    assert running_images(r.older) == r.images["older"]
    wait_ready(r.older)
    sign_in_both(r, r.older)
    problems = observation_problems(r.saved["phase_3"], observe(r), exact=False)
    assert not problems, problems
    # The receipts of phase 3 hold the runs of both releases; the older release's runs are among them.
    for label, before in r.saved["phase_1"]["conversations"].items():
        assert {item["run_id"] for item in before["receipts"]} <= {item["run_id"] for item in r.saved["phase_3"]["conversations"][label]["receipts"]}
    assert database_head(r.older) == heads["after"]
    return r.older


def way_back_by_snapshot(r, phase):
    """The disk copy of phase 2 and the older bundle with its own `.env`."""
    stop_and_quiesce(r, r.candidate, "candidate")
    r.disk.restore()
    phase["env_restored"] = digest(r.env_file.read_bytes()) == r.saved["env_sha256"]
    assert phase["env_restored"], "the restored disk holds another .env than the one the older release started with"
    bring_up(r, r.older, "older-on-restored-disk")
    assert running_images(r.older) == r.images["older"]
    wait_ready(r.older)
    sign_in_both(r, r.older)
    # Exactly the saved state: no conversation, receipt or file of phase 3 is back.
    problems = observation_problems(r.saved["phase_1"], observe(r), exact=True)
    assert not problems, problems
    listing = r.older.ai("list")
    assert stored_agents(listing) == stored_agents(r.saved["ai_list"]), "`ai list` differs from the saved one"
    assert database_head(r.older) == r.evidence.document["database_head"]["before"]
    status = r.older.ai("status")
    assert status["instances"] == r.saved["ai_status"]["instances"], status["instances"]
    return r.older


WAY_BACK = {"bundle": way_back_by_bundle, "snapshot": way_back_by_snapshot}


# The phases --------------------------------------------------------------------------------------------------------


def test_phase_1_install_the_older_release_and_create_its_data(rehearsal):
    r, phase = rehearsal, rehearsal.evidence.phase(1)
    phase["release"] = r.release
    bring_up(r, r.older, "older-first-start")
    phase["images"] = running_images(r.older)
    assert phase["images"] == r.images["older"]
    wait_ready(r.older)
    r.admin = sign_in(r.older, required("HARTMESH_BUNDLE_ADMIN_EMAIL"), required("HARTMESH_BUNDLE_ADMIN_PASSWORD"), how="initialize")
    r.member = sign_in(r.older, MEMBER_EMAIL, MEMBER_PASSWORD, how="register")
    await_execution_ready(r.admin, timeout=180)

    r.admin.request("POST", "/api/agents", json={"name": DEFINITION, "model": "acceptance-model", "skills": [], "mcp_plugins": [], "allowed_subagents": [], "soul": "Complete the assigned work using the offered tools."}, expected=201)
    r.agents = {"assistant": create_agent(r.admin, "personal", "Rehearsal AI assistant"), "employee": create_agent(r.admin, "company", "Rehearsal AI employee")}
    r.conversations = {
        "assistant": {"reader": "admin", "agent": "assistant", "thread_id": open_conversation(r.admin, r.agents["assistant"])},
        "employee": {"reader": "admin", "agent": "employee", "thread_id": open_conversation(r.admin, r.agents["employee"])},
    }
    share(r.admin, r.member, r.agents["assistant"])
    # A grant contains the assistant's workspace; wait for the agents to qualify again before anyone opens a conversation.
    await_execution_ready(r.admin, timeout=180)
    r.conversations["shared-assistant"] = {"reader": "member", "agent": "assistant", "thread_id": open_conversation(r.member, r.agents["assistant"])}

    files = {label: give_file(r.admin, r.agents[label], r.conversations[label]["thread_id"], GIVEN) for label in ("assistant", "employee")}
    phase["runs"] = run_each(r, files=files)
    assert_runs_presented(r, phase["runs"])
    phase["people"] = {"administrator": r.admin.user["id"], "second_person": r.member.user["id"]}
    phase["agents"] = {name: {"id": agent["id"], "home_id": agent["home_id"], "custody": agent["custody"]} for name, agent in r.agents.items()}
    phase["conversations"] = r.conversations

    # The "before" evidence is taken with every workspace closed and the data written to the disk. Reading
    # the stored files may touch a workspace, so they are read first, the workspaces are closed again and
    # the operator's lists are the last reads before the stack stops.
    close_workspaces(r, r.older)
    r.saved["phase_1"] = observe(r)
    close_workspaces(r, r.older)
    os.sync()
    r.saved["ai_list"], r.saved["ai_status"] = r.older.ai("list"), r.older.ai("status")
    assert_nothing_pending(r.older)
    r.saved["env_sha256"] = digest(r.env_file.read_bytes())
    r.write("ai-list-before.json", r.saved["ai_list"])
    r.write("ai-status-before.json", r.saved["ai_status"])
    r.write("stored-files-before.json", r.saved["phase_1"])
    heads = r.evidence.document["database_head"] = {"before": database_head(r.older)}
    phase["database_head"] = heads["before"]
    phase["fstab"] = fstab()
    r.evidence.document["excluded_from_ai_list_comparison"] = {"instance": list(RUNTIME_INSTANCE_FIELDS), "space": list(RUNTIME_SPACE_FIELDS)}
    phase["passed"] = True
    r.evidence.save()


def test_phase_2_copy_the_data_disk_and_start_the_candidate(rehearsal):
    r, phase = rehearsal, rehearsal.evidence.phase(2)
    r.close_people()
    phase["quiesce"] = stop_and_quiesce(r, r.older, "older")
    r.disk.snapshot()
    copied = r.disk.copy.stat()
    phase["disk_copy"] = {"path": str(r.disk.copy), "apparent_bytes": copied.st_size, "allocated_bytes": copied.st_blocks * 512}
    # Replace the bundle: the candidate's directory and the same .env.
    bring_up(r, r.candidate, "candidate-first-start")
    phase["images"] = running_images(r.candidate)
    assert phase["images"] == r.images["candidate"]
    wait_ready(r.candidate)
    assert digest(r.env_file.read_bytes()) == r.saved["env_sha256"], "the upgrade must run on the same .env"
    r.evidence.document["database_head"]["after"] = phase["database_head"] = database_head(r.candidate)
    phase["fstab"] = fstab()
    phase["passed"] = True
    r.evidence.save()


def test_phase_3_existing_data_works_on_the_candidate(rehearsal):
    r, phase = rehearsal, rehearsal.evidence.phase(3)
    sign_in_both(r, r.candidate)
    # Before any new run: a new run rewrites the files these checks look at.
    problems = observation_problems(r.saved["phase_1"], observe(r), exact=False)
    assert not problems, problems
    assert r.member.request("GET", f"/api/agent-instances/{r.agents['assistant']['id']}").json()["permissions"] == MEMBER_LEVEL
    assert_nothing_pending(r.candidate)
    status = r.candidate.ai("status")
    assert status["storage"] == "ready" and status["execution"] == "ready" and status["attempts_unresolved"] == 0 and status["file_operations_pending"] == 0, status
    assert status["instances"] == r.saved["ai_status"]["instances"], status["instances"]
    r.evidence.document["checks"] = phase["checks"] = run_upgrade_checks(UPGRADE_CHECKS, r)

    phase["runs"] = run_each(r)
    assert_runs_presented(r, phase["runs"])
    assert_nothing_pending(r.candidate)
    # As in phase 1, what is saved for the way back is read with every workspace closed and the data on the disk.
    close_workspaces(r, r.candidate)
    os.sync()
    r.saved["phase_3"] = observe(r)
    r.write("stored-files-after-upgrade.json", r.saved["phase_3"])
    phase["passed"] = True
    r.evidence.save()


def test_phase_4_the_way_back_restores_the_older_release(rehearsal):
    r, phase = rehearsal, rehearsal.evidence.phase(4)
    phase["way_back"] = r.way_back
    older = WAY_BACK[r.way_back](r, phase)
    phase["images"] = running_images(older)
    phase["fstab"] = fstab()
    assert_nothing_pending(older)
    phase["runs"] = run_each(r)
    assert_runs_presented(r, phase["runs"])
    phase["passed"] = True
    r.evidence.document["complete"] = True
    r.evidence.save()
