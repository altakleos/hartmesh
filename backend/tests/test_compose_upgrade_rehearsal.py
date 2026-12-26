"""Rehearse an in-place upgrade of the Compose bundle on existing data, and the way back.

Four phases run in file order on the disposable, hosted bundle; each is one test
and records its evidence in ``upgrade-rehearsal.json``. What the two releases
are is read from their bundles and their databases, never from a version
number, and decides what is created and what is checked:

1. The older release's published bundle starts on an empty data disk and data
   is created through its routes, its operator commands and, for what no route
   leaves behind, SQL and the host: in the ``agents`` scenario on a release with
   AI assistants and employees, the people and agents of
   ``_compose_upgrade_rehearsal.AGENTS``; in the ``no-agents`` scenario one
   ordinary conversation on an installation that offers no agents.
2. The stack stops, the Spaces are quiesced and the data disk is copied. When
   the upgrade turns agents into synths, two interrupted first starts are
   rehearsed on that copy and the copy is put back after each: one with
   ``--scale storage-init=0`` and one whose Gateway is killed while a Home's
   files move. Then the candidate bundle starts on the same ``.env``.
3. The upgraded data is checked before any new run: the start-up lines,
   ``ai list`` and ``ai status``, the files each move left, who reads which
   conversation and file. The moves built to wait are then settled as the
   runbook says, and new runs use the product.
4. The way back, as dispatched. ``snapshot``: the disk copy replaces the disk and
   the older bundle with its own ``.env`` starts on it; ``ai list``, ``ai
   status``, the pending operations, the Homes and the conversations are what
   was saved, and a file opens. ``bundle`` is offered only between two releases
   of the same kind: the older bundle starts on the upgraded data.

Each check records ``passed``, ``failed``, ``not-run`` or ``not-applicable`` in
the evidence and the phase fails afterwards for any that did not pass, so one
run shows every mismatch.
"""

import hashlib
import json
import os
import time
import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
import pytest
import yaml

if os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("HARTMESH_VERIFY_UPGRADE_REHEARSAL") != "1":
    pytest.skip("requires the hosted upgrade rehearsal", allow_module_level=True)

from _compose_administrators_fixture import compare_return as compare_administrators_return
from _compose_administrators_fixture import compare_upgrade as compare_administrators_upgrade
from _compose_connection_fixture import GRANTS, compare_candidate_write, compare_restore, compare_upgrade
from _compose_gateway_restart import start_gateway, stop_gateway
from _compose_search_key_fixture import compare_return as compare_search_key_return
from _compose_search_key_fixture import compare_upgrade as compare_search_key_upgrade
from _compose_upgrade_rehearsal import (
    ACCESS,
    AGENTS,
    ASSIGNMENT_TABLES,
    ASSIGNMENTS,
    DEFAULT_MODEL,
    FIRST_PAGE_CHECKS,
    HOLDER_LABEL_FILTER,
    HOLDER_NAME_FILTERS,
    HOME_FILES,
    KEPT_MODEL,
    MARKED_MODEL,
    MODEL_CHECKS,
    MODELS_PATH,
    OPEN,
    PERSON_EMAILS,
    PERSON_PASSWORD,
    RESTORED_TABLES,
    RUNTIME_INSTANCE_FIELDS,
    RUNTIME_SPACE_FIELDS,
    SCENARIOS,
    SYNTH_START_CHECKS,
    TENANT_ROLES,
    TENANT_ROLES_PATH,
    TENANT_STARTERS,
    TENANT_STARTERS_PATH,
    UNTOUCHED_TABLES,
    WAY_BACK_CHOICES,
    Checks,
    DataDisk,
    Evidence,
    NotExercised,
    Pair,
    access_problems,
    agent_identities,
    assignments_given,
    bundle_images,
    default_catalogue_evidence,
    expected_listing,
    expected_status_counts,
    fstab_block,
    listed_product,
    listing_problems,
    literal,
    live,
    log_lines,
    message_observation,
    migration_line,
    mounts_below,
    move_problems,
    moved_line,
    observation_gaps,
    observation_problems,
    over_limit_line,
    owner_over_limit_line,
    ownerless_line,
    owners_over,
    pair_refusal,
    pending_lifecycle_sql,
    pending_space_operation_sql,
    protected_mark_sql,
    quiesce_problems,
    reading_problems,
    receipts,
    refused_readings,
    relabel_line,
    release_pack,
    release_product,
    removed_keys_warning,
    row_problems,
    scenario_env,
    schedule_problems,
    starter_row,
    stored_agents,
    stored_assignment_problems,
    surplus_line,
    telegram_thread_sql,
    top_entries,
    tree_problems,
    waiting_for,
    waiting_line,
    with_marked_models,
)
from test_compose_instance_acceptance import ARTIFACT, MARKER, Bundle, Person, activate, await_attempt, await_execution_ready, eventually, required, synth_path, work_path

pytestmark = pytest.mark.live

DEFINITION = "rehearsal-agent"
BRIEF = "Complete the assigned work using the offered tools."
GIVEN = MARKER + b"-given-before-the-upgrade"
PRESENTED = "/mnt/user-data/outputs/acceptance.txt"
MODULE = Path(__file__).with_name("_compose_upgrade_rehearsal.py")
# The conversations whose messages, presented files and Homes are compared across the upgrade and the way back.
# Agents with a change left pending are paused on the older release, so their conversations are compared by the
# readers' checks and by the Homes' files instead.
OBSERVED = {"agents": ("private-admin", "employee-admin"), "synths": ("private-admin", "shared-member"), "no-agents": ("chat-admin",)}
# Homes read through the older release's Space routes in an observation, and by whom.
OBSERVED_HOMES = {"agents": {"private": "admin", "employee": "admin"}}
KEPT = {path: f"kept before the upgrade at {path}\n".encode() for path in ("library/kept.txt", "before-upgrade/kept.txt")}
MOVE_TIMEOUT = 300


def digest(content):
    return hashlib.sha256(content).hexdigest()


def bundle_at(directory):
    bundle = Bundle()
    bundle.command = ["docker", "compose", "--project-directory", str(directory), "--env-file", required("HARTMESH_BUNDLE_ENV_FILE")]
    bundle.directory = Path(directory)
    return bundle


class Rehearsal:
    """What the four phases share: the two bundles, the data disk, the people and what was saved."""

    def __init__(self):
        self.way_back = required("REHEARSAL_WAY_BACK")
        self.scenario = required("REHEARSAL_SCENARIO")
        assert self.way_back in WAY_BACK_CHOICES and self.scenario in SCENARIOS, (self.way_back, self.scenario)
        self.release = required("REHEARSAL_FROM_RELEASE")
        self.directory = Path(required("EVIDENCE"))
        self.env_file = Path(required("HARTMESH_BUNDLE_ENV_FILE"))
        self.older, self.candidate = bundle_at(required("REHEARSAL_OLDER_DIR")), bundle_at(required("REHEARSAL_CANDIDATE_DIR"))
        self.images = {name: bundle_images((bundle.directory / "images.txt").read_text(encoding="utf-8")) for name, bundle in (("older", self.older), ("candidate", self.candidate))}
        assert self.images["candidate"] == {"backend": required("REHEARSAL_BACKEND_IMAGE"), "frontend": required("REHEARSAL_FRONTEND_IMAGE")}
        assert self.images["older"] != self.images["candidate"], "the candidate must differ from the release it replaces"
        self.pair = Pair(*(release_product((bundle.directory / "compose.yaml").read_text(encoding="utf-8")) for bundle in (self.older, self.candidate)))
        self.disk = DataDisk(Path(required("REHEARSAL_DISK_IMAGE")), Path(required("REHEARSAL_DISK_COPY")))
        self.evidence = Evidence(self.directory / "upgrade-rehearsal.json", from_release=self.release, way_back=self.way_back, scenario=self.scenario, images=self.images)
        self.evidence.declare(self.pair.kind, self.scenario, self.way_back)
        self.checks = Checks(self.evidence)
        self.env = scenario_env(self.scenario)
        self.people, self.user_ids, self.instances, self.threads, self.readers, self.homes, self.space_operations = {}, {}, {}, {}, {}, {}, {}
        self.assignments = {}
        self.saved, self.start_logs = {}, {}

    def ran_agents(self):
        """The agents that ran, and so may hold a workspace."""
        if self.data != "agents":
            return sorted(self.instances)
        return sorted(name for name, agent in AGENTS.items() if name in self.instances and any(conversation.ran for conversation in agent.conversations))

    def set_homes(self, bundle, names):
        """Each named agent's Home: its instance, its slot and the slot's volume on the host."""
        listed = {item["id"]: item for item in ai(bundle, "list", "--all")["instances"]}
        volumes = inventory()
        for name in names:
            slot = listed[self.instances[name]["id"]]["space"]["slot_id"]
            self.homes[name] = {"id": self.instances[name]["id"], "slot": slot, "volume": volumes[slot]["mount_path"]}

    @property
    def data(self):
        """Which data this rehearsal creates: the old agents, synths, or an installation without agents."""
        if self.scenario == "no-agents":
            return "no-agents"
        return self.pair.older

    @property
    def upgrades_agents(self):
        return self.pair.kind == "agents-to-synths"

    def person(self, label):
        return self.people[label]

    def close_people(self):
        for person in self.people.values():
            person.client.close()
        self.people = {}

    def write(self, name, document):
        (self.directory / name).write_text(json.dumps(document, indent=2, sort_keys=True, default=str), encoding="utf-8")

    def require_phase(self, number):
        assert self.evidence.phase(number)["completed"], f"phase {number} did not complete; nothing after it can be rehearsed"


@pytest.fixture(scope="module")
def rehearsal():
    state = Rehearsal()
    try:
        yield state
    finally:
        state.close_people()
        state.evidence.save()


# What the host and the stack do ------------------------------------------------------------------------------------


def host(command, volume, *, timeout=600):
    """Run one of the module's host commands as root on a Space volume."""
    result = Bundle.invoke(["sudo", "python3", "-I", str(MODULE), command, str(volume)], timeout=timeout)
    return json.loads(result.stdout.splitlines()[-1])


def inventory():
    raw = json.loads(Bundle.invoke(["sudo", "cat", "/srv/hartmesh/spaces/inventory.v2.json"]).stdout)
    return {entry["slot_id"]: entry for entry in raw["volumes"]}


def ai(bundle, *args, accept=(0,), timeout=180):
    """An operator command whose exit status may be one of *accept*; its one JSON document."""
    bootstrap = (
        'cd /app/backend && exec setpriv --reuid=1000 --regid=1000 --groups="$(stat -c %g /var/run/docker.sock)" '
        "--inh-caps=-all --no-new-privs env HOME=/tmp/gateway-home DOCKER_CONFIG=/tmp/gateway-home/.docker PYTHONPATH=. "
        '/app/backend/.venv/bin/python -m app.gateway.agent_instances "$@"'
    )
    result = bundle.run("exec", "-T", "gateway", "sh", "-c", bootstrap, "agent_instances", *args, check=False, timeout=timeout)
    assert result.stdout.strip(), f"ai {args[0]} printed nothing (exit {result.returncode}): {result.stderr[-2000:]}"
    document = json.loads(result.stdout.splitlines()[-1])
    assert document["command"] == args[0] and result.returncode in accept and document["returncode"] == result.returncode, document
    return document


def bring_up(r, bundle, label, *extra, wait=True, wait_timeout=900):
    """``hm up -d [--wait]``; the Gateway's and the one-shot's logs of this start are kept even when it fails."""
    arguments = ["up", "-d", *(["--wait", "--wait-timeout", str(wait_timeout)] if wait else []), *extra]
    result = bundle.run(*arguments, check=False, timeout=wait_timeout + 300)
    logs = bundle.run("logs", "--no-color", "--no-log-prefix", "gateway", "storage-init", check=False, timeout=300).stdout
    (r.directory / f"up-{label}.log").write_text(result.stdout + result.stderr + "\n" + logs, encoding="utf-8")
    r.start_logs[label] = logs
    assert result.returncode == 0, f"{label}: hm up failed\n{result.stderr[-3000:]}\n{logs[-3000:]}"
    return logs


def gateway_logs(r, bundle, label):
    logs = bundle.run("logs", "--no-color", "--no-log-prefix", "gateway", "storage-init", check=False, timeout=300).stdout
    (r.directory / f"logs-{label}.log").write_text(logs, encoding="utf-8")
    return logs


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
    """Close the workspace of every agent that ran; an agent that never ran has none.

    An agent left paused by a pending change may refuse the command; what is still held is
    refused by the quiesce that follows every stop, so the answers are kept, not judged here.
    """
    answers = {}
    for name in r.ran_agents():
        closed = ai(bundle, "close-workspace", r.instances[name]["id"], accept=(0, 1))
        answers[name] = closed.get("verdict") or closed.get("error")
        if closed["returncode"] == 0:
            assert closed["verdict"] in ("closed", "already_closed"), closed
    r.saved.setdefault("closed_workspaces", []).append(answers)


def stop(r, bundle, label, *, close=True):
    if close:
        try:
            close_workspaces(r, bundle)
        except AssertionError as failed:
            # A Gateway that is down holds no workspace open; what remains is removed as a holder below.
            r.saved.setdefault("closed_workspaces", []).append({"failed": str(failed)[-1000:]})
    (r.directory / f"compose-before-down-{label}.log").write_text(bundle.run("logs", "--no-color", check=False, timeout=300).stdout, encoding="utf-8")
    bundle.run("down", "-t", "120", timeout=400)
    remove_holders(bundle)


def quiesce(bundle):
    spaces = len(inventory())
    quiesced = bundle.run("run", "--rm", "-T", "storage-init", "quiesce", timeout=600)
    document = json.loads(quiesced.stdout.splitlines()[-1])
    assert not quiesce_problems(document, spaces=spaces), quiesce_problems(document, spaces=spaces)
    still = mounts_below(bundle.invoke(["findmnt", "-rn", "-o", "TARGET"]).stdout, Path("/srv/hartmesh/spaces"))
    assert not still, still
    return document


def stop_and_quiesce(r, bundle, label, *, close=True):
    """Close each workspace, stop the stack, remove the holders and quiesce the Spaces."""
    stop(r, bundle, label, close=close)
    return quiesce(bundle)


def back_to_the_copy(r, label):
    """After a rehearsed first start, put the disk copy back whatever that start left."""
    stop(r, r.candidate, label, close=False)
    quiesce(r.candidate)
    r.disk.restore()
    assert digest(r.env_file.read_bytes()) == r.saved["env_sha256"]


def fstab():
    """The host's fstab lines for the Spaces; a restore of the disk does not roll them back."""
    return fstab_block(Path("/etc/fstab").read_text(encoding="utf-8"))


def database_head(bundle):
    return bundle.psql("SELECT version_num FROM alembic_version")


def connection_fixture(r, bundle, action):
    """The source runs in the signed image with its own configuration, Python, app database and mounted files."""
    program = Path(__file__).with_name("_compose_connection_fixture.py").read_text(encoding="utf-8")
    instance = r.instances.get("shared", {}).get("id", "")
    output = bundle.gateway("python", "-c", program, action, r.user_ids["member"], instance, r.user_ids["admin"])
    result = json.loads(output.splitlines()[-1])
    if result.get("tables"):
        status = json.loads(bundle.gateway("python", "-m", "app.connections.cli", "status").splitlines()[-1])
        assert status["returncode"] == 0 and status["values"]["unreadable"] == 0
        assert sum(status["connections"].values()) == result["tables"]["service_connections"]["count"]
    return result


def search_key_fixture(r, bundle, action):
    """The same for the synthetic web-search key, saved as the administrator."""
    program = Path(__file__).with_name("_compose_search_key_fixture.py").read_text(encoding="utf-8")
    output = bundle.gateway("python", "-c", program, action, r.user_ids["admin"], required("HARTMESH_BUNDLE_ADMIN_EMAIL"))
    return json.loads(output.splitlines()[-1])


def administrators_fixture(bundle, action):
    """The same for who has the administrator role."""
    program = Path(__file__).with_name("_compose_administrators_fixture.py").read_text(encoding="utf-8")
    return json.loads(bundle.gateway("python", "-c", program, action).splitlines()[-1])


CANDIDATE_PRODUCT = Path("/srv/hartmesh/operator/product")


def pack_report(bundle):
    result = json.loads(bundle.gateway("python", "-m", "app.connections.cli", "pack").splitlines()[-1])
    assert result["returncode"] == 0, result
    return result["pack"]


def check_default_catalogue(r, source, *, fresh):
    admin, member = r.person("admin"), r.person("member")
    pack = pack_report(r.candidate)
    assert pack["state"] == "ready" and pack["source"] == str(CANDIDATE_PRODUCT)
    assert f"sha256 {pack['digest']}" in gateway_logs(r, r.candidate, "with-pack")
    operator = json.loads(r.candidate.gateway("python", "-m", "app.connections.cli", "services").splitlines()[-1])
    assert operator["returncode"] == 0
    evidence = default_catalogue_evidence(
        source,
        pack["digest"],
        admin.request("GET", "/api/features").json()["connection_sign_in"],
        operator,
        admin.request("GET", "/api/connections").json(),
        member.request("GET", "/api/connections").json(),
        fresh=fresh,
    )
    for identifier in evidence["hidden"]:
        refused = admin.request("PUT", f"/api/connections/services/{identifier}", json={"enabled": True}, expected=404)
        assert refused.json()["reason"] == "service-unknown"
    return evidence


def check_without_pack(r, candidate):
    bundle = r.candidate
    parked = CANDIDATE_PRODUCT.with_name("product.rehearsal")
    saved = pack_report(bundle)
    member = r.person("member")
    before = member.request("GET", "/api/connections").json()
    bundle.run("stop", "gateway")
    bundle.invoke(["sudo", "mv", str(CANDIDATE_PRODUCT), str(parked)])
    try:
        bring_up(r, bundle, "candidate-without-product", "gateway", "nginx")
        wait_ready(bundle)
        sign_in_again(r, bundle)
        admin, member = r.person("admin"), r.person("member")
        report = pack_report(bundle)
        assert report["state"] == "none" and report["offered"] == [] and report["digest"] is None
        listing = admin.request("GET", "/api/connections").json()
        assert listing["catalogue"] == "none" and listing["categories"] == []
        assert all(row["status"] == "no-longer-offered" for row in listing["services"])
        assert connection_fixture(r, bundle, "inspect") == candidate
        if candidate["tables"]["service_connections"]["count"]:
            rows = {row["service_id"]: row for row in report["orphans"]}
            assert rows["sample-mail"]["connections"]["personal"] == 1 and rows["sample-mail"]["enabled"]
            assert rows["sample-board"]["enabled"] and rows["sample-reach"]["connections"]["company"] == 1
            assert rows["sample-suite"]["client"]
            assert {row["service_id"] for row in listing["services"]} == {"sample-mail", "sample-reach"}
            [personal] = member.request("GET", "/api/connections").json()["services"]
            assert personal["service_id"] == "sample-mail" and personal["personal"]["state"] == "no-longer-offered"
        assert "product pack: none" in gateway_logs(r, bundle, "without-pack")
        name = "rehearsal-new-address"
        # The public-address check resolves the host even for a disabled definition.
        server = {"type": "http", "url": "https://example.com/mcp", "enabled": False}
        added = admin.request("POST", "/api/mcp/config/servers", json={"mcp_servers": {name: server}}).json()
        try:
            assert added["mcp_servers"][name]["url"] == server["url"]
        finally:
            admin.request("DELETE", f"/api/mcp/config/servers/{name}")
    finally:
        bundle.run("stop", "gateway")
        bundle.invoke(["sudo", "mv", str(parked), str(CANDIDATE_PRODUCT)])
        bring_up(r, bundle, "candidate-product-restored", "gateway", "nginx")
        wait_ready(bundle)
        sign_in_again(r, bundle)
    assert pack_report(bundle) == saved
    assert r.person("member").request("GET", "/api/connections").json() == before
    assert connection_fixture(r, bundle, "inspect") == candidate
    return {"state": report["state"], "retained": report["orphans"], "by_address": "saved", "restored_digest": saved["digest"]}


def check_personal_switch(r):
    """The member's own account stays switched on for the shared synth, to a service whose actions are not sorted.

    The older release has no pack, so what the synth is offered is read here first.
    """
    member = r.person("member")
    (row,) = [row for row in member.request("GET", f"/api/agent-instances/{r.instances['shared']['id']}/my-connections").json()["connections"] if row["service_id"] == "sample-mail"]
    (account,) = [service["personal"] for service in member.request("GET", "/api/connections").json()["services"] if service["service_id"] == "sample-mail"]
    assert row["granted"] is True and row["state"] == account["state"] and row["state"] not in ("switched-off", "no-longer-offered"), (row, account)
    # A shared synth gets the narrower tools, and there is no amount to choose.
    assert row["limited"] is True and row["limit_note"] and "choice" not in row and "choices" not in row, row
    return row


def check_connection_upgrade(r):
    saved = r.saved["connections"]
    action = "inspect-upgrade" if saved["tables"] else "inspect"
    candidate = connection_fixture(r, r.candidate, action)
    before_binding = candidate.pop("tables_before_host_binding", None)
    comparable = candidate if before_binding is None else {**candidate, "tables": before_binding}
    detail = compare_upgrade(saved, comparable)
    if before_binding is not None:
        detail["issued_hosts"] = "verified"
    r.saved["new_connection_tables"] = detail["new_empty_tables"]
    if GRANTS in saved["tables"] and "shared" in r.instances:
        detail["personal_switch"] = check_personal_switch(r)
    revision = os.environ.get("REHEARSAL_CANDIDATE_COMMIT") or required("GITHUB_SHA")
    with TemporaryDirectory() as folder:
        catalogue = release_pack(revision, Path(__file__).resolve().parents[2], Path(folder))
        assert (catalogue is not None) == bool(candidate["tables"]), "candidate schema and source pack disagree"
        if catalogue is not None:
            detail["default_catalogue"] = check_default_catalogue(r, catalogue, fresh=not r.saved["connections"]["tables"])
            detail["without_pack"] = check_without_pack(r, candidate)
    if r.way_back == "snapshot" and candidate["tables"]:
        assert connection_fixture(r, r.candidate, "candidate-write")["changed"]
        after = connection_fixture(r, r.candidate, "inspect")
        shared = r.instances["shared"]["id"] if r.scenario == "agents" else None
        grant = compare_candidate_write(candidate["tables"], after["tables"], r.user_ids["member"], shared)
        if grant is not None:
            detail["candidate_personal_grants"] = grant
    return detail


def check_restored_connections(r):
    restored = connection_fixture(r, r.older, "inspect")
    return compare_restore(r.saved["connections"], restored, r.saved.get("new_connection_tables", ()))


def agent_columns(bundle):
    return bundle.psql("SELECT COALESCE(string_agg(column_name, ',' ORDER BY column_name), '') FROM information_schema.columns WHERE table_name = 'agent_instances' AND column_name IN ('custody', 'sharing')")


def trees(r):
    """Every Home's files, folders, links and move record, read on the host."""
    return {name: host("tree", home["volume"]) for name, home in r.homes.items()}


def probe(r, name):
    return host("probe", r.homes[name]["volume"], timeout=60)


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


def sign_in_again(r, bundle, labels=("admin", "member")):
    r.close_people()
    for label in labels:
        email = required("HARTMESH_BUNDLE_ADMIN_EMAIL") if label == "admin" else PERSON_EMAILS[label]
        password = required("HARTMESH_BUNDLE_ADMIN_PASSWORD") if label == "admin" else PERSON_PASSWORD
        r.people[label] = sign_in(bundle, email, password)


def agents_ready(r):
    """Wait for agent execution before agents run; an installation without agents has none to wait for."""
    if r.data != "no-agents":
        await_execution_ready(r.people["admin"], timeout=180)


def open_conversation(person, instance):
    return person.request("POST", f"/api/agent-instances/{instance['id']}/conversations", json={"creation_id": uuid.uuid4().hex}, expected=201).json()["thread_id"]


def give_file(person, instance, thread, content):
    """A file given to an agent's conversation, as the run's attachment names it."""
    saved = person.request(
        "POST",
        f"/api/agent-instances/{instance['id']}/conversations/{thread}/files",
        params={"operation_id": uuid.uuid4().hex},
        files={"file": ("input.txt", content, "text/plain")},
        expected=201,
    ).json()
    assert saved["size"] == len(content) and saved.get("sha256") in (None, digest(content)), saved
    return [{"filename": "input.txt", "path": saved["sandbox_path"], "size": saved["size"], "status": "uploaded"}]


def run_and_present(person, thread, *, files=None, presented=PRESENTED):
    """One run that presents the scripted file, and the stored link that opens it."""
    run_id = person.run(thread, files=files)["run_id"]
    listed = person.request("GET", f"/api/threads/{thread}/presented-files").json()["files"]
    assert any(item["run_id"] == run_id and item["path"] == presented and item["available"] for item in listed), (thread, run_id, listed)
    assert person.request("GET", f"/api/threads/{thread}/artifacts{presented}").content == ARTIFACT, thread
    return run_id


def lifecycle(person, instance, action, **fields):
    """A lifecycle change of the older release, retried with its operation id until it completes."""
    url = f"/api/agent-instances/{instance['id']}"
    change = {"action": action, "operation_id": uuid.uuid4().hex, "generation": person.request("GET", url).json()["generation"], **fields}
    return eventually(lambda: (lambda answer: answer if answer["complete"] else None)(person.request("POST", url + "/lifecycle", json=change, expected=(200, 202)).json()), timeout=120, interval=2)


def observe(r, *, homes=True):
    """What the product shows of the saved data now: conversations, stored links and, on the older release, Home files.

    The links are the thread's stored ones and those of every presented file; an observation that
    shows nothing is refused, so that two empty observations never count as unchanged data.
    """
    conversations = {}
    for label in OBSERVED[r.data]:
        reader, thread = r.person(r.readers[label]), r.threads[label]
        values = reader.request("GET", f"/api/langgraph/threads/{thread}/state").json()["values"]
        artifacts = list(values.get("artifacts") or [])
        listed = reader.request("GET", f"/api/threads/{thread}/presented-files").json()["files"]
        paths = list(dict.fromkeys([*artifacts, *(item["path"] for item in listed if item["available"])]))
        conversations[label] = {
            **message_observation(values["messages"]),
            "artifacts": artifacts,
            "receipts": receipts(listed),
            "links": {path: digest(reader.request("GET", f"/api/threads/{thread}/artifacts/{path.lstrip('/')}").content) for path in paths},
        }
    observed_homes = {}
    if homes:
        for name, reader in OBSERVED_HOMES.get(r.data, {}).items():
            home = r.instances[name]["home_id"]
            observed_homes[name] = {path: r.person(reader).request("GET", f"/api/spaces/{home}/text", params={"path": path}).json()["sha256"] for path in HOME_FILES}
    observed = {"conversations": conversations, "homes": observed_homes}
    gaps = observation_gaps(observed)
    assert not gaps, gaps
    return observed


def pending_operations(bundle):
    document = ai(bundle, "pending")
    assert document.get("next_after") is None, document
    return sorted((item["space_id"], item["operation_id"]) for item in document["operations"])


# The data of each scenario ------------------------------------------------------------------------------------------


def people(r, labels):
    bundle = r.older
    r.people["admin"] = sign_in(bundle, required("HARTMESH_BUNDLE_ADMIN_EMAIL"), required("HARTMESH_BUNDLE_ADMIN_PASSWORD"), how="initialize")
    for label in labels:
        r.people[label] = sign_in(bundle, PERSON_EMAILS[label], PERSON_PASSWORD, how="register")
    r.user_ids = {label: person.user["id"] for label, person in r.people.items()}
    agents_ready(r)


def definition(label):
    """Each person's own custom agent, named for them so that no name is shared between people."""
    return f"{DEFINITION}-{label}"


def seed_old_agents(r, phase):
    """The people and agents of ``AGENTS``, through the older release's routes and operator commands, then SQL and the host."""
    bundle = r.older
    people(r, ("member", "leaver", "departed"))
    for label, person in r.people.items():
        person.request("POST", "/api/agents", json={"name": definition(label), "model": "acceptance-model", "skills": [], "mcp_plugins": [], "allowed_subagents": [], "soul": BRIEF}, expected=201)
    for name, agent in AGENTS.items():
        body = {"creation_id": uuid.uuid4().hex, "name": f"Rehearsal {name}", "definition_name": definition(agent.creator), "custody": "personal" if agent.kind == "assistant" else "company"}
        if agent.kind == "employee":
            body["supervisor_id"] = r.user_ids[agent.supervisor]
        r.instances[name] = r.person(agent.creator).request("POST", "/api/agent-instances", json=body, expected=201).json()
    for name, agent in AGENTS.items():
        for label, level in agent.grants.items():
            lifecycle(r.person(agent.creator), r.instances[name], "grant", member_id=r.user_ids[label], permissions=level)
    # A grant contains the agent's workspace; wait for the agents to qualify again before anyone opens a conversation.
    await_execution_ready(r.people["admin"], timeout=180)
    for name, agent in AGENTS.items():
        for conversation in agent.conversations:
            r.threads[conversation.label] = open_conversation(r.person(conversation.person), r.instances[name])
            r.readers[conversation.label] = conversation.person

    # Runs: each owner gives the file the scripted model reads, which a Home of the older release keeps for every conversation.
    runs = {}
    for name, agent in AGENTS.items():
        ran = [conversation for conversation in agent.conversations if conversation.ran]
        for index, conversation in enumerate(ran):
            files = give_file(r.person(conversation.person), r.instances[name], r.threads[conversation.label], GIVEN) if index == 0 else None
            runs[conversation.label] = run_and_present(r.person(conversation.person), r.threads[conversation.label], files=files)
    phase["runs"] = runs

    for name, agent in AGENTS.items():
        writer, url = r.person(agent.creator), f"/api/agent-instances/{r.instances[name]['id']}/home"
        for folder in sorted({path.split("/", 1)[0] for path in agent.files} - {"uploads"}):
            writer.request("POST", url + "/files", json={"operation_id": uuid.uuid4().hex, "action": "mkdir", "path": folder})
        for path in agent.files:
            writer.request("PUT", url + "/content", params={"path": path, "operation_id": uuid.uuid4().hex}, content=KEPT.get(path, f"{name}: {path}\n".encode()))
        for number in range(agent.bulk):
            writer.request("PUT", url + "/content", params={"path": f"bulk-{number:04d}.txt", "operation_id": uuid.uuid4().hex}, content=f"{number}\n".encode())
    for name, agent in AGENTS.items():
        for label in agent.revoked_by_supervisor:
            lifecycle(r.person(agent.supervisor), r.instances[name], "grant", member_id=r.user_ids[label], permissions=0)
        if agent.lifecycle is not None:
            answer = lifecycle(r.person(agent.creator), r.instances[name], agent.lifecycle)
            assert answer["instance"]["status"] == {"archive": "archived", "delete": "deleted"}[agent.lifecycle], answer

    for label in ("leaver", "departed"):
        r.people.pop(label).client.close()
    for label in ("leaver", "departed"):
        code, document = bundle.accounts("disable", PERSON_EMAILS[label])
        assert code == 0 and document["verdict"] in ("disabled", "already_disabled"), document
    code, document = bundle.accounts("release-seat", account_id=r.user_ids["departed"])
    assert code == 0 and document["released"] == r.user_ids["departed"], document
    phase["release_seat"] = document

    def released():
        listed = {item["id"]: item for item in ai(bundle, "list", "--all")["instances"]}
        spaces = [listed[r.instances[name]["id"]].get("space") or {} for name, agent in AGENTS.items() if agent.expect.status == "deleted"]
        return all(space.get("release") in (None, "done") for space in spaces)

    try:
        eventually(released, timeout=300, interval=15)
        phase["deleted_slots_released"] = True
    except AssertionError:
        phase["deleted_slots_released"] = False  # Recorded; the slot counts are read from ai status, not assumed.

    r.set_homes(bundle, live())
    close_workspaces(r, bundle)
    r.saved["phase_1"] = observe(r)

    # What no route leaves behind, written last: the older release's maintenance leaves all of it as it is.
    for name, agent in AGENTS.items():
        if agent.pending is not None:
            request = {"action": agent.pending.action}
            for key, value in agent.pending.request.items():
                request[key] = r.instances[name]["definition_revision"] if key == "definition_revision" else (r.user_ids[value] if key in ("member_id", "supervisor_id") else value)
            paused = agent.expect.status != "deleted"
            answer = bundle.psql(pending_lifecycle_sql(r.instances[name]["id"], uuid.uuid4().hex, r.user_ids[agent.pending.actor], request, paused=paused))
            assert answer == ("1:1" if paused else "1:0"), (name, answer)
        if agent.space_operation is not None:
            home = r.instances[name]["home_id"]
            if agent.space_operation == "copy":
                source = r.instances["employee"]["home_id"]
                request = {
                    "action": "copy",
                    "source_id": source,
                    "source_generation": int(bundle.psql(f"SELECT generation FROM storage_spaces WHERE id = '{source}'")),
                    "source_path": "outputs/acceptance.txt",
                    "destination_id": home,
                    "destination_path": "uploads/copied.txt",
                    "acknowledge_disclosure": False,
                }
            else:
                request = {"action": "backup", "backup_id": uuid.uuid4().hex}
            operation = uuid.uuid4().hex
            assert bundle.psql(pending_space_operation_sql(home, operation, r.user_ids[agent.creator], request)) == "1", name
            r.space_operations[name] = (home, operation)
        for conversation in agent.conversations:
            if conversation.protected:
                assert bundle.psql(protected_mark_sql(r.threads[conversation.label])) == "1"
            if conversation.telegram:
                column = bundle.psql("SELECT data_type FROM information_schema.columns WHERE table_name = 'threads_meta' AND column_name = 'metadata_json'")
                assert bundle.psql(telegram_thread_sql(r.threads[conversation.label], column)) == "1"
    # Recorded, not asserted here: the waiting line after the upgrade says whether the Home was full.
    phase["filled"] = {name: host("fill", r.homes[name]["volume"]) for name, agent in AGENTS.items() if agent.full}


def seed_synths(r, phase):
    """A private and a shared synth, each with a conversation that ran, on a release that already has synths."""
    people(r, ("member",))
    settings = {"model": "acceptance-model", "skills": [], "allowed_subagents": []}
    admin, member = r.person("admin"), r.person("member")
    for name, sharing in (("private", "private"), ("shared", "shared")):
        wanted = settings | ({"work_policy": {"review_required": False}} if sharing == "private" else {})
        r.instances[name] = admin.request("POST", "/api/agent-instances", json={"creation_id": uuid.uuid4().hex, "name": f"Rehearsal {name}", "sharing": sharing, "brief": BRIEF, "settings": wanted}, expected=201).json()
    shared = r.instances["shared"]["id"]
    assert admin.request("PUT", f"/api/agent-instances/{shared}/sharing/{r.user_ids['member']}").json()["outcome"] in ("done", "unchanged")
    runs = {}
    for label, name, person in (("private-admin", "private", admin), ("shared-member", "shared", member)):
        r.threads[label], r.readers[label] = open_conversation(person, r.instances[name]), "admin" if person is admin else "member"
        thread = r.threads[label]
        files = give_file(person, r.instances[name], thread, GIVEN)
        runs[label] = run_and_present(person, thread, files=files, presented=synth_path(thread, "outputs", "acceptance.txt"))
    phase["runs"] = runs
    seed_assignments(r, phase)
    r.set_homes(r.older, r.instances)
    close_workspaces(r, r.older)
    r.saved["phase_1"] = observe(r)


def held_by(r, label):
    """The synth of an assignment, as the acceptance module's work helpers take it."""
    return {"instance": r.instances[ASSIGNMENTS[label].synth]}


def accept(r, person, label, *, expected=200):
    """Accept the result that waits, as the page does: the exact outcome, and the request it waits by."""
    url = work_path(held_by(r, label), r.assignments[label])
    work = person.request("GET", url).json()
    request = person.request("GET", f"/api/human-input/{work['human_input_request_id']}").json()
    body = {
        "operation_id": uuid.uuid4().hex,
        "expected_revision": work["revision"],
        "expected_assignment_revision": work["assignment_revision"],
        "action": "accept",
        "outcome_id": work["outcome"]["id"],
        "evidence_revision": work["outcome"]["evidence_revision"],
        "basis": "outcome_statement",
        "acknowledge_unchecked_sources": True,
        "request_basis": {key: request[key] for key in ("id", "revision", "request_revision")},
    }
    return person.request("POST", url + "/commands", json=body, expected=expected).json()


def seed_assignments(r, phase):
    """Every assignment this older release can leave, given, worked on and accepted through its own routes.

    Where tasks start closed, whoever gave one opens it and accepts its result; before that the synth's owner accepted.
    """
    start_closed = r.person("admin").request("GET", "/api/features").json().get("synth_tasks") is True
    for label, given in assignments_given(start_closed).items():
        person, synth = r.person(given.giver), held_by(r, label)
        body = {"operation_id": uuid.uuid4().hex, "objective": given.objective, "success_criteria": f"Rehearsal {label}"}
        work = person.request("POST", work_path(synth), json=body, expected=201).json()
        r.assignments[label] = work["id"]
        if start_closed and given.synth == "shared" and not given.closed:
            person.request("PUT", work_path(synth, work["id"]) + "/open-to-everyone", json={"open": True})
        # The work before can still be leaving the only place there is.
        eventually(lambda: "activation_receipt" in activate(person, synth, work, expected=(200, 409)), timeout=60, interval=2)
        settled = await_attempt(person, synth, work["id"], {"succeeded", "failed"})
        if given.accepted:
            settled = accept(r, person if start_closed else r.person("admin"), label)
        assert (settled["status"], settled["attempt"]["status"]) == (given.status, "succeeded"), (label, settled)
    phase["assignments"] = r.assignments


def read_assignment(person, synth, work_id):
    """All that one person reads of an assignment, or the status they are refused with."""
    url = work_path(synth, work_id)
    answer = person.request("GET", url, expected=(200, 404))
    if answer.status_code != 200:
        return answer.status_code
    work = answer.json()
    read = {"work": work, "history": person.request("GET", url + "/history").json()["events"]}
    if work["human_input_request_id"]:
        read["request"] = person.request("GET", f"/api/human-input/{work['human_input_request_id']}").json()
    if work["outcome"]:
        read["file"] = person.request("GET", url + "/files/content", params={"path": "outputs/proof.txt"}).text
    return read


def read_assignments(r):
    return {f"{label} read by {reader}": read_assignment(r.person(reader), held_by(r, label), work_id) for label, work_id in r.assignments.items() for reader in ("admin", "member")}


def assignment_rows(bundle):
    return {table: json.loads(bundle.psql(f"SELECT COALESCE(json_agg(t ORDER BY t.id), '[]') FROM {table} t")) for table in ASSIGNMENT_TABLES}


def assignments_left(r):
    return {label: ASSIGNMENTS[label] for label in r.assignments}


def saved_assignments(r):
    """The rows of the assignments and what each person reads of them, once nothing more is added on the older release."""
    read = read_assignments(r)
    refused = sorted(name for name, value in read.items() if value == 404)
    assert refused == refused_readings(assignments_left(r)), refused
    assert all(value["file"] == "WORK-ACCEPTANCE-PROOF\n" for value in read.values() if value != 404 and value["work"]["outcome"])
    return {"read": read, "rows": assignment_rows(r.older)}


def seed_no_agents(r, phase):
    """An installation that offers no agents: one person's ordinary conversation with a presented file."""
    people(r, ("member",))
    admin = r.person("admin")
    thread = admin.thread()
    admin.upload(thread, GIVEN)
    r.threads["chat-admin"], r.readers["chat-admin"] = thread, "admin"
    phase["runs"] = {"chat-admin": run_and_present(admin, thread)}
    r.saved["phase_1"] = observe(r)


def schedule(person, title):
    # The scripted model answers this prompt in one step; one it does not know fails the run.
    body = {"title": title, "prompt": "acceptance:timing", "schedule_type": "cron", "schedule_spec": {"cron": "0 9 1 1 *"}, "timezone": "UTC"}
    return person.request("POST", "/api/scheduled-tasks", json=body).json()["id"]


def read_with_token(bundle, token, thread):
    return httpx.get(f"{bundle.url}/api/threads/{thread}", headers={"Authorization": f"Bearer {token}"}, trust_env=False, timeout=60).status_code


def conversations_of(account):
    return f"SELECT count(*) FROM threads_meta WHERE user_id = {literal(account['id'])}"


def seed_accounts(r, phase):
    """An account turned off, one whose seat was released and an access token, as the older release leaves them."""
    bundle, member = r.older, r.person("member")
    left = {}
    for label in ("leaver", "departed"):
        person = sign_in(bundle, PERSON_EMAILS[label], PERSON_PASSWORD, how="register")
        thread = person.thread()
        person.upload(thread, GIVEN)
        left[label] = {"id": person.user["id"], "thread": thread, "schedule": schedule(person, f"Rehearsal {label}")}
        person.client.close()
        code, document = bundle.accounts("disable", PERSON_EMAILS[label])
        assert code == 0 and document["verdict"] == "disabled", document
    code, document = bundle.accounts("release-seat", account_id=left["departed"]["id"])
    assert code == 0 and document["released"] == left["departed"]["id"], document
    # A release that remembers what an account leaves to do deletes the conversations itself; an earlier one keeps them.
    deletes = bundle.psql("SELECT count(*) FROM information_schema.tables WHERE table_name = 'account_work'") != "0"
    left["departed"]["conversations_kept"] = "0" if deletes else "1"
    if deletes:
        eventually(lambda: bundle.psql(conversations_of(left["departed"])) == "0", timeout=180, interval=3)
    # The released person's Space is emptied by a later pass, which the saved pending operations must not catch.
    eventually(lambda: not pending_operations(bundle), timeout=300, interval=5)

    thread = member.thread()
    token = member.request("POST", "/api/v1/auth/pats", json={"name": "rehearsal", "scopes": ["threads:read"]}, expected=201).json()["token"]
    # Assigned first: a failed assertion would write the arguments, and so the token, into the log and the evidence.
    status = read_with_token(bundle, token, thread)
    assert status == 200
    r.saved["accounts"] = {**left, "token": token, "token_thread": thread}
    phase["accounts"] = left


SEEDS = {"agents": seed_old_agents, "synths": seed_synths, "no-agents": seed_no_agents}


# The new chat's first page -----------------------------------------------------------------------------------------

PREFERENCES = "/api/v1/auth/preferences"


def install(r, target, text):
    """A file of the operator's, as the operator installs it."""
    with TemporaryDirectory() as folder:
        source = Path(folder) / target.name
        source.write_text(text, encoding="utf-8")
        r.older.invoke(["sudo", "install", "-m", "0644", str(source), str(target)])


def own(person):
    return {"X-Expected-User-Id": person.user["id"]}


def preferences(person):
    return person.request("GET", PREFERENCES, headers=own(person)).json()


def people_states(r):
    return {person["id"]: person["state"] for person in r.person("admin").request("GET", "/api/v1/people").json()["people"]}


def first_page_rows(bundle, where="TRUE"):
    """How many rows of new chats match; a release from before the table has none."""
    if bundle.psql("SELECT to_regclass('first_page_rows') IS NOT NULL") != "t":
        return 0
    return int(bundle.psql(f"SELECT count(*) FROM first_page_rows WHERE {where}"))


def seed_first_page(r, phase):
    """Who had an answer and who had none, one setting, and the people, as a release without the first page has them."""
    features = r.person("admin").request("GET", "/api/features").json()
    if features.get("first_page"):
        r.saved["first_page"] = phase["first_page"] = None
        r.evidence.already_in_older_release(FIRST_PAGE_CHECKS, "the older release already has the first page")
        return
    # The older release reads the same file, so it is where the candidate will look.
    assert [starter["id"] for starter in features["ui"]["starters"]] == [starter["id"] for starter in TENANT_STARTERS], features["ui"]
    ids = dict(r.user_ids)
    if r.data == "synths":
        newcomer = sign_in(r.older, PERSON_EMAILS["newcomer"], PERSON_PASSWORD, how="register")
        ids["newcomer"] = newcomer.user["id"]
        newcomer.client.close()
        eventually(lambda: not pending_operations(r.older), timeout=300, interval=5)
    # Without agents the member never ran anything; with synths they did.
    fresh, answered = ("newcomer", ["admin", "member"]) if r.data == "synths" else ("member", ["admin"])
    member = r.person("member")
    member.request("PATCH", PREFERENCES, headers=own(member), json={"notification_enabled": False}, expected=204)
    r.saved["first_page"] = phase["first_page"] = {
        "fresh": fresh,
        "answered": answered,
        "ids": ids,
        "preferences": preferences(member),
        "people": people_states(r),
        "rows": first_page_rows(r.older),
    }


def check_first_page(r):
    saved = r.saved["first_page"]
    bundle, admin, member = r.candidate, r.person("admin"), r.person("member")
    answered = sorted(saved["ids"][label] for label in saved["answered"])
    marked = json.loads(bundle.psql("SELECT COALESCE(json_agg(user_id), '[]') FROM first_page_rows WHERE key = 'before'"))
    assert (sorted(marked), first_page_rows(bundle)) == (answered, len(answered)), (marked, saved["ids"])
    features = admin.request("GET", "/api/features").json()
    assert features.get("first_page") is True and "starters" not in features["ui"], features

    day = datetime.now(UTC).date().isoformat()
    pages, replied = {}, {}
    for label in (*saved["answered"], saved["fresh"]):
        person = sign_in(bundle, PERSON_EMAILS[label], PERSON_PASSWORD) if label == "newcomer" else r.person(label)
        pages[label] = page = person.request("GET", "/api/first-page", params={"day": day}, headers=own(person)).json()
        assert page["rows"] == ([] if label in saved["answered"] else [starter_row()]), (label, page)
        assert page["synths"] == [], (label, page)
        if label == "admin":
            assert page["company"] and page["company"]["key"] == "company", page
        else:
            assert page["company"] is None, (label, page)
        # What the page greets by.
        replied[label] = preferences(person).get("first_reply_completed")
        assert (replied[label] is True) == (label in saved["answered"]), (label, replied[label])
        if label == "newcomer":
            person.client.close()
    company = admin.request("GET", "/api/first-page/company", headers=own(admin)).json()
    assert company["away"] is False and company["people"] >= 2, company
    member.request("GET", "/api/first-page/company", headers=own(member), expected=403)

    used = f"key = '{starter_row()['key']}' AND used_at IS NOT NULL"
    counts = first_page_rows(bundle, used), first_page_rows(bundle, "settled_at IS NOT NULL"), first_page_rows(bundle, f"user_id = {literal(saved['ids'][saved['fresh']])}")
    assert counts == (len(answered), len(answered), 0), counts
    assert preferences(member) == saved["preferences"], preferences(member)
    return {"marked": len(marked), "first_reply_completed": replied, "pages": pages, "company": company}


def check_restored_first_page(r):
    saved = r.saved["first_page"]
    assert people_states(r) == saved["people"], people_states(r)
    assert first_page_rows(r.older) == saved["rows"]
    assert preferences(r.person("member")) == saved["preferences"]
    assert not r.person("admin").request("GET", "/api/features").json().get("first_page")
    if saved["fresh"] == "newcomer":
        sign_in(r.older, PERSON_EMAILS["newcomer"], PERSON_PASSWORD).client.close()
    return {"people": len(saved["people"]), "rows": saved["rows"]}


# Models, synths and the rows nothing may change ------------------------------------------------------------------

# Whether the release's model lists know the mark at all: one that does not refuses the whole list.
KNOWS_MARK = "import pathlib, deerflow.config as c; print(any('starts_off' in p.read_text() for p in pathlib.Path(c.__file__).parent.glob('*.py')))"


def run_chat(bundle, person, thread, model=None):
    """One message the scripted model answers at once; the name of the model the run was given to."""
    context = {"thinking_enabled": False, "subagent_enabled": False, **({"model_name": model} if model else {})}
    body = {"assistant_id": "lead_agent", "input": {"messages": [{"type": "human", "content": "acceptance:timing"}]}, "context": context, "stream_mode": ["values"]}
    response = person.request("POST", f"/api/langgraph/threads/{thread}/runs/stream", json=body)
    run_id = response.headers["Content-Location"].rstrip("/").rsplit("/", 1)[-1]

    def ended():
        status, used = bundle.psql(f"SELECT status || '|' || COALESCE(model_name, '') FROM runs WHERE run_id = {literal(run_id)}").split("|")
        return (status, used) if status not in ("pending", "running") else None

    status, used = eventually(ended, timeout=120, interval=2)
    assert status == "success", (run_id, status)
    return used


def offered_models(person):
    return {model["name"] for model in person.request("GET", "/api/models").json()["models"]}


def seed_models(r, phase):
    """Two marked models, one of them switched by an administrator, and a chat with each, on a release that only reports the mark."""
    r.saved["models"] = None
    if r.person("admin").request("GET", "/api/features").json().get("where_text_goes") or r.older.gateway("python", "-c", KNOWS_MARK) != "True":
        r.evidence.already_in_older_release(MODEL_CHECKS, "the older release already acts on the mark, or does not know it")
        return
    listed = yaml.safe_load(r.older.invoke(["sudo", "cat", str(MODELS_PATH)]).stdout)
    install(r, MODELS_PATH, yaml.safe_dump(with_marked_models(listed), sort_keys=False))
    stop_gateway(r.older)
    start_gateway(r.older, r.person("admin"))
    agents_ready(r)
    admin = r.person("admin")
    assert offered_models(admin) >= {DEFAULT_MODEL, MARKED_MODEL, KEPT_MODEL}
    for on in (False, True):
        admin.request("PUT", "/api/ai-models/switch", json={"name": KEPT_MODEL, "on": on})
    # Its exit status also tells of models that failed a check, so only the report is read.
    report = r.older.run("exec", "-T", "--user", "1000:1000", "--workdir", "/app/backend", "--env", "PYTHONPATH=.", "gateway", "/app/backend/.venv/bin/python", "-m", "app.connections.cli", "models", check=False)
    marks = json.loads(report.stdout.splitlines()[-1])["marks"]
    assert any(MARKED_MODEL in line for line in marks) and not any(KEPT_MODEL in line for line in marks), marks
    chats = {}
    for name in (KEPT_MODEL, MARKED_MODEL):
        chats[name] = admin.thread()
        assert run_chat(r.older, admin, chats[name], name) == name
    r.saved["models"] = phase["models"] = {"chats": chats, "marks": marks}


def check_models(r):
    saved, admin = r.saved["models"], r.person("admin")
    agents_ready(r)
    assert admin.request("GET", "/api/features").json().get("where_text_goes") is True
    offered = offered_models(admin)
    assert {DEFAULT_MODEL, KEPT_MODEL} <= offered and MARKED_MODEL not in offered, offered
    own, marked = saved["chats"][KEPT_MODEL], saved["chats"][MARKED_MODEL]
    # What the browser of the older release kept by itself and hands over at its first visit.
    handed = {"chats": {own: KEPT_MODEL, marked: MARKED_MODEL}, "general": {"model_name": MARKED_MODEL, "mode": None}, "new_chats": {"model_name": None, "mode": None}}
    admin.request("POST", "/api/model-choices/from-browser", json=handed, expected=204)
    used = {name: run_chat(r.candidate, admin, saved["chats"][name]) for name in (KEPT_MODEL, MARKED_MODEL)}
    assert used == {KEPT_MODEL: KEPT_MODEL, MARKED_MODEL: DEFAULT_MODEL}, used
    kept = {name: admin.request("GET", f"/api/threads/{saved['chats'][name]}/model-choice").json() for name in used}
    assert all(choice["kept"] and choice["model_name"] == name for name, choice in kept.items()), kept
    return {"offered": sorted(offered), "answered_by": used}


def synth_facts(r):
    """The instructions and the people of each synth, as its owner reads them."""
    admin = r.person("admin")
    return {name: {part: admin.request("GET", f"/api/agent-instances/{r.instances[name]['id']}/{part}").json() for part in ("definition", "sharing")} for name in ("private", "shared")}


def seed_synth_facts(r, phase):
    r.saved["synths"] = None
    if r.person("admin").request("GET", "/api/features").json().get("synth_start"):
        r.evidence.already_in_older_release(SYNTH_START_CHECKS, "the older release already has the new beginning of a synth")
        return
    roles = r.person("admin").request("GET", "/api/agent-instances/roles").json()["roles"]
    assert [role["id"] for role in roles] == [role["id"] for role in TENANT_ROLES], roles
    r.saved["synths"] = phase["synths"] = synth_facts(r)


def check_synths_and_jobs(r):
    current = synth_facts(r)
    problems = reading_problems(r.saved["synths"], current)
    assert not problems, problems
    agents_ready(r)
    member = r.person("member")
    assert r.person("admin").request("GET", "/api/features").json().get("synth_start") is True
    jobs = member.request("GET", "/api/agent-instances/roles").json()["jobs"]
    assert [job["id"] for job in jobs] == [role["id"] for role in TENANT_ROLES], jobs
    (job,) = jobs
    body = {"creation_id": uuid.uuid4().hex, "name": "Rehearsal from a job", "sharing": "private", "brief": job["instructions"]["en"], "job": {"id": job["id"], "digest": job["digest"]}}
    created = member.request("POST", "/api/agent-instances", json=body, expected=201).json()
    return {"job": job["id"], "created": created["id"]}


def table_rows(bundle):
    """Every row of the tables, in one order; a release from before a table has none."""
    rows = {}
    for table in RESTORED_TABLES:
        present = bundle.psql(f"SELECT to_regclass('{table}') IS NOT NULL") == "t"
        rows[table] = json.loads(bundle.psql(f"SELECT COALESCE(json_agg(to_jsonb(t) ORDER BY to_jsonb(t)::text), '[]') FROM {table} t")) if present else []
    return rows


def check_rows(r, bundle, tables):
    current = table_rows(bundle)
    problems = row_problems(r.saved["rows"], current, tables)
    assert not problems, problems
    return {table: len(current[table]) for table in tables}


def check_restored_rows(r):
    counts = check_rows(r, r.older, RESTORED_TABLES)
    if r.saved["models"] is not None:
        offered = offered_models(r.person("admin"))
        assert {DEFAULT_MODEL, MARKED_MODEL, KEPT_MODEL} <= offered, offered
    return counts


# The rehearsed first starts of an upgrade that moves files ---------------------------------------------------------


def wait_for_moves(r, bundle, label, *, timeout=MOVE_TIMEOUT):
    """Until each Home that should move holds a complete record and each that should wait has said why.

    Never raises: what is still unsettled at the deadline is returned, and the checks that follow fail on it.
    """
    deadline, unsettled, logs = time.monotonic() + timeout, ["not looked at yet"], ""
    while unsettled and time.monotonic() < deadline:
        logs, unsettled = bundle.logs(), []
        for name, agent in live().items():
            phase = probe(r, name)["phase"]
            if agent.expect.waits is None and phase != "complete":
                unsettled.append(f"{name}: record {phase!r}")
            elif agent.expect.waits is not None and not log_lines(logs, waiting_line(r.homes[name]["id"], agent.expect.waits)):
                unsettled.append(f"{name}: no waiting line yet (record {phase!r})")
        if unsettled:
            time.sleep(5)
    (r.directory / f"moves-{label}.log").write_text(logs, encoding="utf-8")
    return logs, unsettled


def moved_homes_problems(r, current, *, names=None):
    problems = []
    for name in names or [name for name, agent in live().items() if agent.expect.waits is None]:
        problems += [f"{name}: {problem}" for problem in move_problems(r.saved["trees"][name], current[name])]
    return problems


def start_without_storage_init(r):
    """The first start of the candidate with storage preparation scaled to zero."""
    logs = bring_up(r, r.candidate, "candidate-without-storage-init", "--scale", "storage-init=0")
    wait_ready(r.candidate)
    problems = []
    if log_lines(logs, "storage-init: relabelled"):
        problems.append("storage preparation ran although it was scaled to zero")
    kinds = sorted({entry["kind"] for entry in inventory().values()})
    if "synth" in kinds or not {"assistant", "employee"} <= set(kinds):
        problems.append(f"the inventory should still hold the old kinds, it holds {kinds}")
    lines = log_lines(logs, "agents: upgrade to synths applied")
    if len(lines) != 1 or not lines[0].endswith(migration_line()):
        problems.append(f"the migration line is {lines}")
    logs, unsettled = wait_for_moves(r, r.candidate, "without-storage-init")
    problems += [f"move not settled: {item}" for item in unsettled]
    problems += moved_homes_problems(r, trees(r))
    problems += listing_problems(expected_listing(AGENTS, {name: instance["id"] for name, instance in r.instances.items()}, r.user_ids), ai(r.candidate, "list", "--all"))
    assert not problems, problems
    return {"kinds": kinds}


def gateway_killed_during_file_move(r):
    """Kill the Gateway while the Home with the most entries is moving, start again, and compare with the expected move."""
    name = max(live(), key=lambda label: AGENTS[label].bulk)
    # Starting nginx would wait for a healthy Gateway, which finishes the move during startup.
    r.candidate.run("up", "-d", "gateway", timeout=1200)
    gateway = r.candidate.run("ps", "--no-trunc", "--quiet", "gateway").stdout.strip()
    assert len(gateway) == 64, "the Gateway is not running"
    (container,) = json.loads(r.candidate.invoke(["docker", "inspect", gateway]).stdout)
    assert container["Config"]["Image"] == r.images["candidate"]["backend"]
    deadline, seen = time.monotonic() + 900, None
    while time.monotonic() < deadline:
        seen = probe(r, name)
        if seen["phase"] == "complete" or (seen["phase"] in ("moving", "placing") and seen["staged_entries"]):
            break
        time.sleep(0.05)
    r.candidate.run("kill", "-s", "SIGKILL", "gateway")
    (container,) = json.loads(r.candidate.invoke(["docker", "inspect", gateway]).stdout)
    assert not container["State"]["Running"] and container["State"]["ExitCode"] == 137, container["State"]
    at_kill = probe(r, name)
    interruption = {"home": name, "seen_before_kill": seen, "at_kill": at_kill, "gateway": gateway, "gateway_exit": container["State"]["ExitCode"]}
    r.write("move-interruption.json", interruption)
    (r.directory / "logs-before-kill.log").write_text(r.candidate.logs(), encoding="utf-8")
    bring_up(r, r.candidate, "candidate-after-kill")
    wait_ready(r.candidate)
    assert running_images(r.candidate) == r.images["candidate"]
    _logs, unsettled = wait_for_moves(r, r.candidate, "after-kill")
    current = trees(r)
    problems = [f"move not settled: {item}" for item in unsettled] + moved_homes_problems(r, current)
    if staging_left := [path for path in current[name]["dirs"] if path.startswith(".before-upgrade-moving")]:
        problems.append(f"the staging folder remains: {staging_left}")
    assert not problems, problems
    if at_kill["phase"] not in ("moving", "placing") or not at_kill["staged_entries"]:
        raise NotExercised(f"the Gateway was killed when the record of {name} said {at_kill!r}: no partially moved Home remained")
    return interruption


# Checks after the upgrade -------------------------------------------------------------------------------------------


def one_line(logs, fragment, expected, *, once=True):
    """The line holding *fragment*, which must end as expected: written once, or each time the same."""
    lines = log_lines(logs, fragment)
    assert lines and (len(lines) == 1 or not once) and all(line.endswith(expected) for line in lines), f"expected {'one line' if once else 'lines'} ending {expected!r}, found {lines}"
    return lines[0]


def check_database_head_log_line(r, logs):
    heads = r.evidence.document["database_head"]
    line = f"bootstrap: branch=versioned revision={heads['before']} -> upgrade head ({heads['after']})"
    assert log_lines(logs, line), f"the candidate's Gateway never logged {line!r}"


def check_relabel_line(r, logs):
    expected = relabel_line(r.saved["old_kinds"]["assistant"], r.saved["old_kinds"]["employee"])
    if expected is None:
        assert not log_lines(logs, "storage-init: relabelled"), log_lines(logs, "storage-init: relabelled")
        return "nothing to relabel"
    kinds = sorted({entry["kind"] for entry in inventory().values()})
    assert kinds == ["company", "synth", "user"], kinds
    return one_line(logs, "storage-init: relabelled", expected)


def check_migration_line(r, logs):
    return one_line(logs, "agents: upgrade to synths applied", migration_line(AGENTS if r.data == "agents" else {}))


def check_renderer_warning(r, logs):
    expected = removed_keys_warning(r.env)
    assert expected is not None and log_lines(logs, expected), f"no line {expected!r}"
    return expected


def check_synth_slots_prepared(r, logs):
    kinds = [entry["kind"] for entry in inventory().values()]
    assert kinds.count("synth") == int(r.env.get("HARTMESH_SYNTHS", 10)), kinds
    assert log_lines(logs, "agents=on;") and log_lines(logs, "agents: ready (") and not log_lines(logs, "agents: none"), "agents are not on"


def check_file_move_lines(r, logs):
    problems = []
    for name, agent in live().items():
        instance = r.homes[name]["id"]
        entries = len(top_entries(r.saved["trees"][name]))
        if agent.expect.waits is not None:
            if not log_lines(logs, waiting_line(instance, agent.expect.waits)):
                problems.append(f"{name}: no line {waiting_line(instance, agent.expect.waits)!r}")
        elif entries and len(log_lines(logs, moved_line(instance, entries))) != 1:
            problems.append(f"{name}: not once {moved_line(instance, entries)!r} ({log_lines(logs, instance)})")
        elif not entries and log_lines(logs, f"agents: files of synth {instance} moved"):
            problems.append(f"{name}: a moved line for a Home that held nothing")
    assert not problems, problems


def check_over_limit_lines(r, logs, status):
    synth = status["spaces"]["synth"]
    key, used = int(r.env["HARTMESH_SYNTHS"]), synth["in_use"]
    found = [one_line(logs, "is below the", over_limit_line(key, used), once=False)]
    # Above the limit, the empty verified slots are all classified as surplus.
    surplus = surplus_line(key, used, synth["prepared"], status["surplus"]["synth"])
    if surplus is None:
        assert not log_lines(logs, "free synth space"), log_lines(logs, "free synth space")
    else:
        found.append(one_line(logs, "free synth space", surplus, once=False))
    assert used == len(live()), f"ai status counts {used} synths in use; {len(live())} are not deleted"
    return found


def check_owner_over_limit_line(r, logs):
    per_user = int(r.env["HARTMESH_SYNTHS_PER_USER"])
    over = owners_over(AGENTS, per_user)
    assert over, "the data must hold a person above the limit"
    for label, owned in over.items():
        one_line(logs, f"agents: account {r.user_ids[label]} owns", owner_over_limit_line(r.user_ids[label], owned, per_user), once=False)
    named = {r.user_ids[label] for label in over}
    others = [line for line in log_lines(logs, "above HARTMESH_SYNTHS_PER_USER=") if not any(f"agents: account {account} owns" in line for account in named)]
    assert not others, f"a line for a person at or below the limit: {others}"


def check_ownerless_line(r, logs):
    count = sum(agent.expect.owner is None for agent in live().values())
    return one_line(logs, "synths have no owner", ownerless_line(count), once=False)


def check_listing(r, document):
    problems = listing_problems(expected_listing(AGENTS, {name: instance["id"] for name, instance in r.instances.items()}, r.user_ids), document)
    assert not problems, problems


def check_listing_moved(r, document):
    listed = {item["id"]: item for item in document["instances"]}
    problems = []
    for name, agent in live().items():
        item = listed[r.homes[name]["id"]]
        if item.get("upgrade_moved") is not (agent.expect.waits is None):
            problems.append(f"{name}: upgrade_moved is {item.get('upgrade_moved', 'absent')!r}")
    assert not problems, problems


def check_status_counts(r, status):
    expected = expected_status_counts(AGENTS if r.data == "agents" else {})
    assert status["instances"] == expected, f"{status['instances']} != {expected}"


def read(r, person, what, target):
    """One request of the readers' check: its status and its JSON body or bytes."""
    client = r.person(person)
    if what == "conversation":
        response = client.request("GET", f"/api/langgraph/threads/{r.threads[target]}/state", expected=(200, 403, 404))
    elif what == "presented":
        response = client.request("GET", f"/api/threads/{r.threads[target]}/artifacts{PRESENTED}", expected=(200, 403, 404))
    elif what == "before-upgrade":
        # The largest limit: a Home of the rehearsal holds hundreds of entries.
        response = client.request("GET", f"/api/agent-instances/{r.instances[target]['id']}/before-upgrade/files", params={"limit": 500}, expected=(200, 403, 404, 409))
    elif what == "before-upgrade-file":
        name, path = target
        response = client.request("GET", f"/api/agent-instances/{r.instances[name]['id']}/before-upgrade/files/content", params={"path": path}, expected=(200, 403, 404, 409))
    else:
        response = client.request("GET", f"/api/file-browser/v1/agents/{r.instances[target]['id']}/folder", expected=(200, 403, 404, 409))
    try:
        body = response.json()
    except ValueError:
        body = response.content
    return response.status_code, body


def check_readers(r):
    observed, problems = [], []
    for person, what, target, expected in ACCESS:
        status, body = read(r, person, what, target)
        observed.append((person, what, target, expected, status, body))
        if expected != OPEN or status != 200:
            continue
        if what == "presented" and body != ARTIFACT:
            problems.append(f"{person} opened {target}'s presented file and got other bytes")
        if what == "before-upgrade-file" and body != KEPT[target[1]]:
            problems.append(f"{person} opened {target} and got other bytes")
        if what == "before-upgrade":
            if body.get("truncated"):
                problems.append(f"{target}'s before-upgrade folder lists more than one page")
            names = sorted(entry["name"] for entry in body["files"])
            if names != top_entries(r.saved["trees"][target]):
                problems.append(f"{person} lists {names} in {target}'s before-upgrade folder")
        if what == "library" and body["files"]:
            problems.append(f"{target}'s library is not empty after the upgrade: {body['files']}")
    problems += access_problems(observed)
    r.write("readers.json", [[person, what, target, list(expected), status, body if isinstance(body, dict | list) else f"{len(body)} bytes"] for person, what, target, expected, status, body in observed])
    assert not problems, problems


def settle(bundle, space, operation):
    """``ai settle``, and with ``--discard`` when the operation cannot be settled, as the runbook says."""
    document = ai(bundle, "settle", "--space", space, "--operation", operation, accept=(0, 2))
    if document["verdict"] in ("settled-complete", "settled-failed"):
        return [document["verdict"]]
    discarded = ai(bundle, "settle", "--space", space, "--operation", operation, "--discard")
    assert discarded["verdict"] == "discarded", discarded
    return [document["verdict"], discarded["verdict"]]


def left_unfinished(r):
    """Leave in the candidate's database, while its Gateway is stopped, what earlier releases left unfinished; once.

    The older release may finish such things itself, so left there they would not show what the candidate does.
    """
    if "unfinished" in r.saved:
        return r.saved["unfinished"]
    bundle, member, departed = r.candidate, r.person("member"), r.saved["accounts"]["departed"]
    found = bundle.psql(conversations_of(departed))
    stuck, thread = schedule(member, "Rehearsal stuck"), member.thread()
    stop_gateway(bundle)
    try:
        # What a manual start that failed left of a due run: running, without the lease by which it would be found again.
        due = f"UPDATE scheduled_tasks SET status = 'running', next_run_at = now() - interval '1 hour', lease_owner = NULL, lease_expires_at = NULL WHERE id = {literal(stuck)} RETURNING id"
        # What releasing a seat kept: a conversation whose person has no account any more.
        kept = f"UPDATE threads_meta SET user_id = {literal(departed['id'])} WHERE thread_id = {literal(thread)} RETURNING thread_id"
        changed = bundle.psql(f"WITH due AS ({due}), kept AS ({kept}) SELECT (SELECT count(*) FROM due) || ':' || (SELECT count(*) FROM kept)")
        assert changed == "1:1", changed
    finally:
        start_gateway(bundle, r.person("admin"))
    agents_ready(r)
    r.saved["unfinished"] = {"stuck": stuck, "thread": thread, "found": found}
    return r.saved["unfinished"]


def check_accounts(r):
    """What the older release did to accounts is known, can be undone where it could, and is finished where it was not."""
    saved, bundle, admin = r.saved["accounts"], r.candidate, r.person("admin")
    leaver, departed = saved["leaver"], saved["departed"]
    status = read_with_token(bundle, saved["token"], saved["token_thread"])
    assert status == 200, "an access token of before the upgrade no longer works"
    listed = admin.request("GET", "/api/v1/people").json()
    states = {person["id"]: person["state"] for person in listed["people"]}
    first_page = r.saved.get("first_page")
    newcomer = {first_page["ids"]["newcomer"]: "on"} if first_page and "newcomer" in first_page["ids"] else {}
    assert states == {r.user_ids["admin"]: "on", r.user_ids["member"]: "on", leaver["id"]: "off", **newcomer} and listed["seats"]["in_use"] == 3 + len(newcomer), listed
    code, document = bundle.accounts("disable", required("HARTMESH_BUNDLE_ADMIN_EMAIL"))
    assert code == 1 and document["error"] == "last_administrator", document

    refused = Person(bundle)
    refused.request("POST", "/api/v1/auth/login/local", data={"username": PERSON_EMAILS["leaver"], "password": PERSON_PASSWORD}, expected=(401, 403))
    refused.client.close()
    answer = admin.request("POST", f"/api/v1/people/{leaver['id']}/turn-on", json={"act_id": str(uuid.uuid4())}).json()
    assert answer["person"]["state"] == "on", answer
    person = sign_in(bundle, PERSON_EMAILS["leaver"], PERSON_PASSWORD)
    person.request("GET", f"/api/langgraph/threads/{leaver['thread']}/state")
    # Turning on answers before the server has given back what was held.
    eventually(lambda: person.request("GET", f"/api/scheduled-tasks/{leaver['schedule']}").json()["status"] == "enabled", timeout=180, interval=3)
    person.client.close()

    code, document = bundle.accounts("enable", account_id=departed["id"])
    assert code == 1 and document["error"] == "released", document
    kept, found = conversations_of(departed), left_unfinished(r)["found"]
    assert found == departed["conversations_kept"], f"the upgraded database has {found} conversations of the released account, not {departed['conversations_kept']}"
    before = bundle.psql(kept)
    assert before == str(int(found) + 1), f"{before} conversations of the released account, with the one left there"
    # Repeated for an account an earlier release let go, the command deletes what was kept then.
    code, document = bundle.accounts("release-seat", account_id=departed["id"])
    assert code == 0 and document["released"] == departed["id"], document
    eventually(lambda: bundle.psql(kept) == "0", timeout=180, interval=3)
    return {"conversations_kept_by_the_older_release": found, "conversations_deleted_here": before}


def check_administrators_made_here(r):
    """Give and end the role on the page, give it with the command, and see the migration refuse to forget that."""
    admin, member, bundle = r.person("admin"), r.person("member"), r.candidate
    people = "/api/v1/people"

    def ask(what):
        body = {"act_id": str(uuid.uuid4()), "own_password": required("HARTMESH_BUNDLE_ADMIN_PASSWORD")}
        return admin.request("POST", f"{people}/{r.user_ids['member']}/{what}", json=body).json()["person"]["administrator"]

    def said(label):
        listed = admin.request("GET", people).json()["people"]
        return next(person["administrator"] for person in listed if person["id"] == r.user_ids[label])

    def member_is(role):
        assert member.request("GET", "/api/v1/auth/me").json()["system_role"] == role
        member.request("GET", people, expected=200 if role == "admin" else 403)

    first = said("admin")
    assert first["set_by"] == "start" and first["by"] is None and said("member") is None, first
    member_is("user")
    made = ask("make-administrator")
    assert made["set_by"] == "here" and made["by"]["kind"] == "you" and made["at"], made
    member_is("admin")
    assert ask("no-longer-administrator") is None
    member_is("user")
    free = administrators_fixture(bundle, "try-removal")["refusal"]
    assert free is None, free

    code, document = bundle.accounts("make-administrator", PERSON_EMAILS["member"])
    assert code == 0 and document["verdict"] == "made", document
    by_operator = said("member")
    assert by_operator["set_by"] == "here" and by_operator["by"]["kind"] == "provider", by_operator
    member_is("admin")
    refusal = administrators_fixture(bundle, "try-removal")["refusal"]
    assert refusal is not None, "a decision made here would be forgotten without a word"
    assert ask("no-longer-administrator") is None
    member_is("user")
    return {"since_the_start": first, "on_the_page": made, "by_the_operator": by_operator, "refused_removal": refusal}


def check_stuck_schedule(r):
    """Running without a lease, it runs once, to its end, and gets its next date; nothing runs it again."""
    url = f"/api/scheduled-tasks/{left_unfinished(r)['stuck']}"

    def look():
        member = r.person("member")
        return member.request("GET", url).json(), member.request("GET", url + "/runs").json()

    eventually(lambda: any(run["finished_at"] for run in look()[1]), timeout=300, interval=5)
    # The scheduler looks for due schedules every few seconds; a second run would have begun by then.
    time.sleep(30)
    task, runs = look()
    problems = schedule_problems(task, runs, datetime.now(UTC))
    assert not problems, problems
    return {"run_id": runs[0]["run_id"], "next_run_at": task["next_run_at"]}


def attention(r, person):
    """What waits for a person: the purpose of each question or review, otherwise the kind, and which assignment it is."""
    page = person.request("GET", "/api/attention", params={"limit": 100}).json()
    assert page["next_cursor"] is None, page
    labels = {work_id: label for label, work_id in r.assignments.items()}
    found = [(entry["request"]["purpose"], entry["request"]["work_id"]) if entry["kind"] == "request" else (entry["kind"], entry["work_id"]) for entry in page["entries"]]
    return sorted((kind, labels.get(work_id, work_id)) for kind, work_id in found)


def check_assignments(r):
    """Everybody reads what they read and is refused what they were; nothing that ended before is told as new."""
    current = read_assignments(r)
    r.write("assignments-after-upgrade.json", current)
    problems = reading_problems(r.saved["assignments"]["read"], current)
    problems += stored_assignment_problems(assignment_rows(r.candidate)["agent_work"], r.assignments)
    # What was open to the synth's people stays open to them, so either of them may answer.
    for reader in ("admin", "member"):
        if (found := attention(r, r.person(reader))) != (expected := waiting_for(reader, assignments_left(r))):
            problems.append(f"{reader}'s Attention has {found}, not {expected}")
    assert not problems, problems


def check_assignments_go_on(r):
    """The result is its giver's to accept, and the owner's answer lets the giver's work go on."""
    agents_ready(r)
    admin, member = r.person("admin"), r.person("member")
    # Their account is on again by now, and nobody ever shared the synth with them.
    stranger = sign_in(r.candidate, PERSON_EMAILS["leaver"], PERSON_PASSWORD)
    try:
        opened = [label for label, work_id in r.assignments.items() if read_assignment(stranger, held_by(r, label), work_id) != 404]
        assert not opened, opened
        assert attention(r, stranger) == []
    finally:
        stranger.client.close()

    refused = accept(r, admin, "member-to-accept", expected=403)
    assert refused["reason"] == "not-giver", refused
    accepted = accept(r, member, "member-to-accept")
    assert accepted["status"] == "completed" and accepted["review"]["actor_id"] == r.user_ids["member"], accepted

    synth, work_id = held_by(r, "member-asks"), r.assignments["member-asks"]
    before = member.request("GET", work_path(synth, work_id)).json()
    question = admin.request("GET", f"/api/human-input/{before['human_input_request_id']}").json()
    body = {"operation_id": uuid.uuid4().hex, "expected_request_revision": question["request_revision"], "expected_assignment_revision": question["assignment_revision"], "text": "The second one."}
    answered = admin.request("POST", f"/api/human-input/{question['id']}/responses", json=body).json()
    assert answered["started"] is True, answered

    def ended():
        work = member.request("GET", work_path(synth, work_id)).json()
        return work if work["attempt"]["id"] != before["attempt"]["id"] and work["attempt"]["status"] in ("succeeded", "failed") else None

    work = eventually(ended, timeout=180, interval=2)
    # As its giver's work, though somebody else answered.
    assert (work["status"], work["attempt"]["requester_id"]) == ("submitted", r.user_ids["member"]), work
    assert work["outcome"]["statement"] == "Acceptance outcome: the answer was used.", work
    now = assignments_left(r)
    now["member-to-accept"] = replace(now["member-to-accept"], status="completed", accepted=True)
    now["member-asks"] = replace(now["member-asks"], status="submitted")
    waiting = attention(r, admin), attention(r, member)
    assert waiting == (waiting_for("admin", now), waiting_for("member", now)), waiting
    return {"answered": question["id"], "attempt": work["attempt"]["id"]}


def check_task_at_a_set_time(r):
    """The owner's private synth does it once, and only then it waits for them."""
    agents_ready(r)
    admin, member = r.person("admin"), r.person("member")
    # The least distance is a minute, by the Gateway's clock.
    due = datetime.now(UTC) + timedelta(seconds=90)
    body = {
        "operation_id": uuid.uuid4().hex,
        "instance_id": r.instances["private"]["id"],
        "objective": "acceptance:work:outcome",
        "name": "Rehearsal at a set time",
        "schedule_type": "once",
        "schedule_spec": {"run_at": due.isoformat()},
        "timezone": "UTC",
    }
    task = admin.request("POST", "/api/synth-tasks", json=body, expected=201).json()["id"]

    def results():
        entries = admin.request("GET", "/api/attention", params={"limit": 100}).json()["entries"]
        return [entry for entry in entries if entry["kind"] != "request" and entry["task"]["id"] == task]

    first = eventually(results, timeout=360, interval=5)
    # The scheduler looks for due tasks every few seconds; a second time would have begun by then.
    time.sleep(30)
    assert results() == first and len(first) == 1, results()
    assert (first[0]["kind"], first[0]["result"]) == ("result", "Acceptance outcome: outputs/proof.txt written."), first
    assert datetime.fromisoformat(first[0]["at"]) >= due, first
    times = r.candidate.psql(f"SELECT count(*) || ':' || count(DISTINCT work_id) FROM scheduled_task_pieces WHERE task_id = {literal(task)}")
    assert times == "1:1", times
    member.request("GET", f"/api/synth-tasks/{task}", expected=404)
    assert task not in json.dumps(member.request("GET", "/api/attention", params={"limit": 100}).json())
    return {"task": task, "due": due.isoformat(), "ended": first[0]["at"]}


def check_restored_assignments(r):
    saved = r.saved["assignments"]
    problems = reading_problems(saved["read"], read_assignments(r))
    current = assignment_rows(r.older)
    problems += [f"the rows of {table} are not the saved ones" for table, rows in saved["rows"].items() if current[table] != rows]
    assert not problems, problems
    return {table: len(rows) for table, rows in current.items()}


def finish_waiting_moves(r):
    """Settle each pending operation, grow each full Home offline, and see every move finish."""
    outcome, problems = {}, []
    for name, (space, operation) in r.space_operations.items():
        # One operation the command refuses must not keep the others, or the full Home, from being rehearsed.
        try:
            outcome[name] = settle(r.candidate, space, operation)
        except AssertionError as refused:
            problems.append(f"{name}: ai settle answered {str(refused)[-1500:]}")
    settled = [name for name in r.space_operations]
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline and any(probe(r, name)["phase"] != "complete" for name in settled):
        time.sleep(5)
    settled_logs = gateway_logs(r, r.candidate, "after-settle")
    full = [name for name, agent in live().items() if agent.expect.waits == "full"]
    resized_logs = ""
    if full:
        stop(r, r.candidate, "candidate-before-resize")
        try:
            for name in full:
                grown = r.candidate.run("run", "--rm", "-T", "storage-init", "resize", r.homes[name]["slot"], "2", check=False, timeout=900)
                outcome[name] = json.loads(grown.stdout.splitlines()[-1]) if grown.stdout.strip() else {"exit": grown.returncode, "stderr": grown.stderr[-2000:]}
                if outcome[name].get("returncode") != 0 or outcome[name].get("verdict") != "grown":
                    problems.append(f"{name}: resize answered {outcome[name]}")
        finally:
            # Whatever the resize answered, the stack comes back for the checks and the way back that follow.
            bring_up(r, r.candidate, "candidate-after-resize")
            wait_ready(r.candidate)
            sign_in_again(r, r.candidate)
        deadline = time.monotonic() + MOVE_TIMEOUT
        while time.monotonic() < deadline and any(probe(r, name)["phase"] != "complete" for name in full):
            time.sleep(5)
        resized_logs = gateway_logs(r, r.candidate, "after-waiting-moves")
    current = trees(r)
    problems += moved_homes_problems(r, current, names=[*settled, *full])
    for names, logs in ((settled, settled_logs), (full, resized_logs)):
        for name in names:
            expected = moved_line(r.homes[name]["id"], len(top_entries(r.saved["trees"][name])))
            if len(log_lines(logs, expected)) != 1:
                problems.append(f"{name}: expected one line {expected!r}, found {log_lines(logs, expected)}")
    assert not problems, problems
    return outcome


def check_moves_pending(before, after, waiting):
    assert (before, after) == (waiting, 0), f"upgrade_moves_pending was {before!r} with {waiting} moves waiting, then {after!r}"


def new_runs(r):
    """New conversations, each given its file again, run and present it."""
    runs = {}
    agents_ready(r)
    if r.data == "no-agents":
        runs["chat-admin"] = run_and_present(r.person("admin"), r.threads["chat-admin"])
        return runs
    for name, person in (("private", "admin"), ("shared", "member"), *((("employee", "admin"),) if "employee" in r.instances else ())):
        client = r.person(person)
        thread = open_conversation(client, r.instances[name])
        files = give_file(client, r.instances[name], thread, GIVEN + b"-after-the-upgrade")
        runs[name] = run_and_present(client, thread, files=files, presented=synth_path(thread, "outputs", "acceptance.txt"))
    return runs


# The ways back -----------------------------------------------------------------------------------------------------


def check_bundle_rollback(r):
    """Run the current bundle's offline check with its database and Space mounts available."""
    bundle = r.candidate
    # An operator close retains a journal for the next Gateway startup to reconcile.
    stop_gateway(bundle)
    start_gateway(bundle, r.person("admin"))
    agents_ready(r)
    stop_gateway(bundle)
    result = bundle.run(
        "run",
        "--rm",
        "--no-deps",
        "-T",
        "--entrypoint",
        "sh",
        "gateway",
        "/opt/hartmesh/gateway/as-user.sh",
        "/app/backend/.venv/bin/python",
        "-m",
        "app.gateway.agent_instances",
        "check-rollback",
        check=False,
        timeout=300,
    )
    (r.directory / "check-rollback.log").write_text(result.stdout + result.stderr, encoding="utf-8")
    assert result.returncode == 0 and result.stdout.strip(), result.stdout[-2000:] + result.stderr[-2000:]
    document = json.loads(result.stdout.splitlines()[-1])
    assert document["command"] == "check-rollback" and document["returncode"] == 0, document
    assert document["checked"] == document["total"] and document["blocked"] == 0 and document["blockers"] == [], document
    r.write("check-rollback.json", document)
    return document


def way_back_by_bundle(r, phase):
    """The older bundle on the upgraded data, between two releases of the same kind."""
    heads = r.evidence.document["database_head"]

    def older_starts():
        if r.saved.get("new_connection_tables"):
            raise AssertionError("an older bundle cannot run on a new database revision; rehearse way_back=snapshot")
        phase["rollback_check"] = check_bundle_rollback(r)
        stop_and_quiesce(r, r.candidate, "candidate", close=False)
        try:
            bring_up(r, r.older, "older-on-upgraded-data", wait_timeout=180 if heads["before"] != heads["after"] else 900)
        except AssertionError:
            logs = r.older.run("logs", "--no-color", "--no-log-prefix", "gateway", check=False).stdout
            refusal = next((line for line in logs.splitlines() if "is not known to this build" in line), None)
            phase["older_gateway_refusal"] = refusal
            if refusal is not None:
                raise AssertionError(f"the older Gateway refuses the database head {heads['after']} ({refusal}); rehearse way_back=snapshot") from None
            raise
        assert running_images(r.older) == r.images["older"]
        wait_ready(r.older)
        sign_in_again(r, r.older)
        problems = observation_problems({**r.saved["phase_3"], "homes": {}}, observe(r, homes=False), exact=False)
        assert database_head(r.older) == heads["after"]
        assert not problems, problems

    r.checks.run("older-bundle-on-upgraded-data", older_starts)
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
    sign_in_again(r, r.older)

    def restored():
        problems = []
        listing = ai(r.older, "list", "--all")
        r.write("ai-list-restored.json", listing)
        # Whether a Space verifies is observed at start; a Home filled to its last block may not. Every other one must.
        observed = ("verified", "reason")
        if [without(agent, observed) for agent in stored_agents(listing)] != [without(agent, observed) for agent in stored_agents(r.saved["ai_list"])]:
            problems.append("`ai list --all` differs from the saved one")
        full = {r.homes[name]["id"] for name, agent in AGENTS.items() if agent.full and name in r.homes}
        unverified = [item["id"] for item in listing["instances"] if item.get("status") != "deleted" and item["id"] not in full and (item.get("space") or {}).get("verified") is not True]
        if unverified:
            problems.append(f"Homes not verified after the restore: {unverified}")
        status = ai(r.older, "status")
        if status["instances"] != r.saved["ai_status"]["instances"]:
            problems.append(f"ai status instances {status['instances']} != {r.saved['ai_status']['instances']}")
        if pending_operations(r.older) != r.saved["pending"]:
            problems.append(f"pending operations {pending_operations(r.older)} != {r.saved['pending']}")
        if database_head(r.older) != r.evidence.document["database_head"]["before"]:
            problems.append("the database head is not the older one")
        current = trees(r)
        for name, saved in r.saved["trees"].items():
            problems += [f"{name} Home: {problem}" for problem in tree_problems(saved, current[name])]
        # Exactly the saved state: no conversation, receipt or file of the candidate is back, and the files open.
        problems += observation_problems(r.saved["phase_1"], observe(r), exact=True)
        assert not problems, problems

    r.checks.run("restored-older-release", restored)
    if r.pair.kind == "synths-to-synths":
        r.checks.run("rows-after-restore", lambda: check_restored_rows(r))
        r.checks.run("connection-data-after-restore", lambda: check_restored_connections(r))
        if r.saved["first_page"] is not None:
            r.checks.run("first-page-after-restore", lambda: check_restored_first_page(r))
    if r.data == "synths":
        r.checks.run("assignments-after-restore", lambda: check_restored_assignments(r))
    return r.older


def without(agent, fields):
    """An agent of ``ai list`` without some facts of its Space."""
    if not isinstance(agent.get("space"), dict):
        return agent
    return {**agent, "space": {key: value for key, value in agent["space"].items() if key not in fields}}


WAY_BACK = {"bundle": way_back_by_bundle, "snapshot": way_back_by_snapshot}


# The phases --------------------------------------------------------------------------------------------------------


def test_phase_1_install_the_older_release_and_create_its_data(rehearsal):
    r, phase = rehearsal, rehearsal.evidence.phase(1)
    failed = len(r.checks.failed)
    phase.update(release=r.release, pair=r.pair.kind, scenario=r.scenario)
    refusal = pair_refusal(r.pair, r.way_back)
    assert refusal is None, refusal
    if r.pair.kind == "synths-to-synths":
        install(r, TENANT_STARTERS_PATH, json.dumps(TENANT_STARTERS))
        install(r, TENANT_ROLES_PATH, json.dumps(TENANT_ROLES))
    bring_up(r, r.older, "older-first-start")
    phase["images"] = running_images(r.older)
    assert phase["images"] == r.images["older"]
    wait_ready(r.older)
    columns = agent_columns(r.older)
    phase["agent_columns"] = columns
    SEEDS[r.data](r, phase)
    if r.pair.kind == "synths-to-synths":
        r.saved["connections"] = phase["connections"] = connection_fixture(r, r.older, "seed")
        if r.data == "synths":
            seed_accounts(r, phase)
            r.saved["assignments"] = saved_assignments(r)
            r.write("assignments-before.json", r.saved["assignments"])
        seed_models(r, phase)
        seed_first_page(r, phase)
        if r.data == "synths":
            seed_synth_facts(r, phase)
        # Last: whatever the older release still wrote is in it.
        r.saved["rows"] = table_rows(r.older)
    r.saved["search_key"] = phase["search_key"] = search_key_fixture(r, r.older, "seed")
    r.saved["administrators"] = phase["administrators"] = administrators_fixture(r.older, "inspect")

    def older_is_what_its_bundle_says():
        assert columns == {"agents": "custody", "synths": "sharing"}[r.pair.older], f"the older database has the agent columns {columns!r}"
        listed = listed_product(ai(r.older, "list", "--all"))
        assert listed in (None, r.pair.older), f"`ai list` shows {listed}, the bundle prepares {r.pair.older}"
        return columns

    r.checks.run("older-release-is-what-its-bundle-says", older_is_what_its_bundle_says)
    kinds = [entry["kind"] for entry in inventory().values()]
    r.saved["old_kinds"] = {kind: kinds.count(kind) for kind in ("assistant", "employee")}
    phase["slot_kinds"] = sorted(kinds)
    os.sync()
    r.saved["ai_list"], r.saved["ai_status"], r.saved["pending"] = ai(r.older, "list", "--all"), ai(r.older, "status"), pending_operations(r.older)
    assert r.saved["pending"] == sorted(r.space_operations.values()), (r.saved["pending"], r.space_operations)
    r.saved["env_sha256"] = digest(r.env_file.read_bytes())
    r.write("ai-list-before.json", r.saved["ai_list"])
    r.write("ai-status-before.json", r.saved["ai_status"])
    r.write("stored-files-before.json", r.saved["phase_1"])
    heads = r.evidence.document["database_head"] = {"before": database_head(r.older)}
    phase.update(database_head=heads["before"], fstab=fstab(), people=r.user_ids, agents={name: {"id": item["id"], "home_id": item.get("home_id")} for name, item in r.instances.items()}, conversations=r.threads)
    r.evidence.document["excluded_from_ai_list_comparison"] = {"instance": list(RUNTIME_INSTANCE_FIELDS), "space": list(RUNTIME_SPACE_FIELDS)}
    phase["completed"] = True
    r.checks.require_none_failed(failed)
    phase["passed"] = True
    r.evidence.save()


def test_phase_2_copy_the_data_disk_and_start_the_candidate(rehearsal):
    r, phase = rehearsal, rehearsal.evidence.phase(2)
    r.require_phase(1)
    failed = len(r.checks.failed)
    r.close_people()
    stop(r, r.older, "older")
    # Read with the stack down and before the Spaces leave: what the disk copy holds.
    r.saved["trees"] = trees(r)
    r.write("homes-before.json", r.saved["trees"])
    phase["quiesce"] = quiesce(r.older)
    r.disk.snapshot()
    copied = r.disk.copy.stat()
    phase["disk_copy"] = {"path": str(r.disk.copy), "apparent_bytes": copied.st_size, "allocated_bytes": copied.st_blocks * 512}
    if r.upgrades_agents and r.data == "agents":
        # storage-init=0 first: once storage preparation has run, the slots are relabelled and it proves nothing.
        r.checks.run("start-without-storage-init", lambda: start_without_storage_init(r))
        back_to_the_copy(r, "candidate-without-storage-init")
        r.checks.run("gateway-killed-during-file-move", lambda: gateway_killed_during_file_move(r))
        back_to_the_copy(r, "candidate-after-kill")
    # Replace the bundle: the candidate's directory and the same .env.
    source = Path(required("REHEARSAL_CANDIDATE_DIR")) / "examples/product"
    assert (source / "pack.json").is_file(), "candidate example pack is missing"
    r.candidate.invoke(["sudo", "cp", "-a", str(source), str(CANDIDATE_PRODUCT)])
    bring_up(r, r.candidate, "candidate-first-start")
    phase["images"] = running_images(r.candidate)
    assert phase["images"] == r.images["candidate"]
    wait_ready(r.candidate)
    assert digest(r.env_file.read_bytes()) == r.saved["env_sha256"], "the upgrade must run on the same .env"
    r.evidence.document["database_head"]["after"] = phase["database_head"] = database_head(r.candidate)
    phase["fstab"] = fstab()
    phase["completed"] = True
    r.checks.require_none_failed(failed)
    phase["passed"] = True
    r.evidence.save()


def test_phase_3_existing_data_works_on_the_candidate(rehearsal):
    r, phase = rehearsal, rehearsal.evidence.phase(3)
    r.require_phase(2)
    failed = len(r.checks.failed)
    sign_in_again(r, r.candidate)
    moving = r.upgrades_agents and r.data == "agents"
    if r.pair.kind == "synths-to-synths":
        # Before anything is done on the candidate.
        r.checks.run("rows-after-the-first-start", lambda: check_rows(r, r.candidate, UNTOUCHED_TABLES))
    if moving:
        _logs, phase["unsettled_moves"] = wait_for_moves(r, r.candidate, "first-start")
    # Read once the moves have settled: some start-up lines come after `up --wait` returns. The containers
    # are those of the first start, so a line written once at that start is there once.
    logs = gateway_logs(r, r.candidate, "first-start")
    status, listing = ai(r.candidate, "status"), ai(r.candidate, "list", "--all")
    r.write("ai-status-after-upgrade.json", status)
    r.write("ai-list-after-upgrade.json", listing)
    current = trees(r)
    r.write("homes-after-upgrade.json", current)
    r.checks.run("database-head-log-line", lambda: check_database_head_log_line(r, logs))
    r.checks.run("search-key-through-upgrade", lambda: compare_search_key_upgrade(r.saved["search_key"], search_key_fixture(r, r.candidate, "inspect")))
    r.checks.run("administrators-through-upgrade", lambda: compare_administrators_upgrade(r.saved["administrators"], administrators_fixture(r.candidate, "inspect")))
    # Before any new run: a new run rewrites the files these checks look at.
    r.checks.run("existing-data-unchanged", lambda: _existing_data_unchanged(r, current))
    if r.upgrades_agents:
        r.checks.run("storage-init-relabel-line", lambda: check_relabel_line(r, logs))
        r.checks.run("migration-line", lambda: check_migration_line(r, logs))
        r.checks.run("renderer-old-keys-warning", lambda: check_renderer_warning(r, logs))
        r.checks.run("ai-status-counts", lambda: check_status_counts(r, status))
    else:
        r.checks.run("agents-keep-their-identity", lambda: _same_identities(r, listing))
        if r.data == "synths":
            r.checks.run("assignments-through-upgrade", lambda: check_assignments(r))
        # Before any new run, so that nobody has had an answer only since the upgrade.
        if r.saved["first_page"] is not None:
            r.checks.run("first-page-through-upgrade", lambda: check_first_page(r))
        r.checks.run("connection-data-through-upgrade", lambda: check_connection_upgrade(r))
    if r.upgrades_agents and r.data == "no-agents":
        r.checks.run("synth-slots-prepared", lambda: check_synth_slots_prepared(r, logs))
        r.checks.run("ai-status-moves-pending", lambda: check_moves_pending(status.get("upgrade_moves_pending"), status.get("upgrade_moves_pending"), 0))
    if moving:
        waiting = sum(agent.expect.waits is not None for agent in live().values())
        r.checks.run("file-move-lines", lambda: check_file_move_lines(r, logs))
        r.checks.run("moved-files-keep-their-bytes", lambda: _moved(r, current))
        r.checks.run("over-limit-lines", lambda: check_over_limit_lines(r, logs, status))
        r.checks.run("owner-over-limit-line", lambda: check_owner_over_limit_line(r, logs))
        r.checks.run("ownerless-line", lambda: check_ownerless_line(r, logs))
        r.checks.run("ai-list-owner-and-sharing", lambda: check_listing(r, listing))
        r.checks.run("ai-list-upgrade-moved", lambda: check_listing_moved(r, listing))
        r.checks.run("conversation-and-file-readers", lambda: check_readers(r))
        r.checks.run("waiting-moves-finish", lambda: finish_waiting_moves(r))
        after = ai(r.candidate, "status")
        r.write("ai-status-after-waiting-moves.json", after)
        r.checks.run("ai-status-moves-pending", lambda: check_moves_pending(status.get("upgrade_moves_pending"), after.get("upgrade_moves_pending"), waiting))

    def runs_work():
        phase["runs"] = new_runs(r)
        return phase["runs"]

    r.checks.run("new-runs-work", runs_work)
    if r.pair.kind == "synths-to-synths":
        if r.saved["models"] is not None:
            r.checks.run("marked-models-and-chat-choices", lambda: check_models(r))
        if r.data == "synths" and r.saved["synths"] is not None:
            r.checks.run("synths-and-jobs-through-upgrade", lambda: check_synths_and_jobs(r))
    if r.data == "synths":
        r.checks.run("accounts-through-upgrade", lambda: check_accounts(r))
        r.checks.run("assignments-go-on", lambda: check_assignments_go_on(r))
        r.checks.run("task-at-a-set-time", lambda: check_task_at_a_set_time(r))
    r.checks.run("administrators-made-here", lambda: check_administrators_made_here(r))
    if r.data == "synths":
        # Last, so that a second run had the time of the checks before it to begin.
        r.checks.run("stuck-schedule-runs-again", lambda: check_stuck_schedule(r))
    if r.way_back == "bundle":
        # Saved for the way back only: a restored disk is compared with phase 1 instead.
        r.saved["administrators"] = administrators_fixture(r.candidate, "inspect")
        close_workspaces(r, r.candidate)
        os.sync()
        r.saved["phase_3"] = observe(r, homes=False)
    phase["completed"] = True
    r.checks.require_none_failed(failed)
    phase["passed"] = True
    r.evidence.save()


def _existing_data_unchanged(r, current):
    """Conversations and presented files as saved; Homes unchanged unless the upgrade moves their files."""
    observed = observe(r, homes=False)
    r.write("stored-files-after-upgrade.json", observed)
    moving = r.upgrades_agents and r.data == "agents"
    problems = observation_problems({**r.saved["phase_1"], "homes": {}}, observed, exact=False, hide_legacy_context=moving)
    if not moving:
        for name, saved in r.saved["trees"].items():
            problems += [f"{name} Home: {problem}" for problem in tree_problems(saved, current[name])]
    assert not problems, problems


def _same_identities(r, listing):
    assert agent_identities(listing) == agent_identities(r.saved["ai_list"])


def _moved(r, current):
    problems = moved_homes_problems(r, current)
    assert not problems, problems


def test_phase_4_the_way_back_restores_the_older_release(rehearsal):
    r, phase = rehearsal, rehearsal.evidence.phase(4)
    # The restore needs only the disk copy and the saved state of phases 1 and 2: a phase 3 that stopped
    # early must not cost the evidence of the way back. The bundle way back compares with phase 3.
    r.require_phase(2 if r.way_back == "snapshot" else 3)
    failed = len(r.checks.failed)
    phase["way_back"] = r.way_back
    older = WAY_BACK[r.way_back](r, phase)
    phase["images"] = running_images(older)
    phase["fstab"] = fstab()
    r.checks.run("search-key-after-the-way-back", lambda: compare_search_key_return(r.saved["search_key"], search_key_fixture(r, older, "inspect")))
    r.checks.run("administrators-after-the-way-back", lambda: compare_administrators_return(r.saved["administrators"], administrators_fixture(older, "inspect")))
    # Use the older release again where nothing was left paused.
    agents_ready(r)
    phase["runs"] = {}
    for label in OBSERVED[r.data]:
        thread = r.threads[label]
        presented = synth_path(thread, "outputs", "acceptance.txt") if r.data == "synths" else PRESENTED
        phase["runs"][label] = run_and_present(r.person(r.readers[label]), thread, presented=presented)
    phase["completed"] = True
    r.checks.require_none_failed(failed)
    phase["passed"] = True
    r.evidence.document["complete"] = True
    r.evidence.save()
