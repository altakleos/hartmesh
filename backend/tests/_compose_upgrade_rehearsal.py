"""The rules, the data and the host commands of the in-place upgrade rehearsal.

Nothing here needs Docker, a network or the live acceptance module, so the
ordinary suite can import it. The hosted module ``test_compose_upgrade_rehearsal``
drives the product through its routes; this module holds what that module
seeds and expects, the commands it gives the host for the data disk, and the
final check the workflow runs on the evidence (``python -m _compose_upgrade_rehearsal``).

It also runs as a script on the host, with only the standard library:
``env SCENARIO`` prints the ``.env`` of a scenario, and ``tree`` and ``fill``
read or fill one Space volume as root.
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import subprocess
import sys
import tarfile
import xml.etree.ElementTree as ET
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

PHASE_TESTS = (
    "test_phase_1_install_the_older_release_and_create_its_data",
    "test_phase_2_copy_the_data_disk_and_start_the_candidate",
    "test_phase_3_existing_data_works_on_the_candidate",
    "test_phase_4_the_way_back_restores_the_older_release",
)
WAY_BACK_CHOICES = ("bundle", "snapshot")
SCENARIOS = ("agents", "no-agents")
DATA_DIR = Path("/srv/hartmesh")
RELEASE_TAG = re.compile(r"v[0-9]+\.[0-9]+\.[0-9]+\+hartmesh\.[0-9]+")
IMAGE_PATTERNS = {component: re.compile(rf"ghcr\.io/altakleos/hartmesh-{component}@sha256:[0-9a-f]{{64}}") for component in ("backend", "frontend")}
# Two commands, because Docker ANDs filters of different keys and ORs the values of one key.
HOLDER_NAME_FILTERS = ("name=hartmesh-space-", "name=deer-flow-sandbox-", "name=deer-flow-netproxy-")
HOLDER_LABEL_FILTER = "label=hartmesh.storage.probe"
MIGRATION = "0059_synths"


# The .env of each scenario -------------------------------------------------------------------------------------------

# What every scenario shares with the standing bundle job, which pins it.
BASE_ENV = {
    "HARTMESH_TENANT": "ci",
    "HARTMESH_PUBLIC_HOST": "localhost",
    "HARTMESH_TRUSTED_PROXIES": "127.0.0.1",
    "HARTMESH_LISTEN": "127.0.0.1:2026",
    "HARTMESH_DATA_DIR": "/srv/hartmesh",
    "SANDBOX_RUNTIME": "hartmesh-ci",
    "SANDBOX_EGRESS": "allowlist",
    "POSTGRES_PASSWORD": "ci-postgres-password",
    "REDIS_PASSWORD": "ci-redis-password",
    "AUTH_JWT_SECRET": "ci-session-signing-secret-of-at-least-32-characters",
    "HARTMESH_LOCAL_PASSWORDS": "allowed",
    "HARTMESH_LOCAL_REGISTRATION": "open",
    "HARTMESH_MODELS_FILE": "/srv/hartmesh/operator/models.yaml",
    "ACCEPTANCE_API_KEY": "synthetic-local-only",
}
OLD_AGENT_KEYS = ("HARTMESH_AI_ASSISTANTS_PER_USER", "HARTMESH_AI_EMPLOYEES", "HARTMESH_AI_ASSISTANT_STORAGE_GIB", "HARTMESH_AI_EMPLOYEE_STORAGE_GIB")
SYNTH_KEYS = ("HARTMESH_SYNTHS", "HARTMESH_SYNTHS_PER_USER", "HARTMESH_SYNTH_STORAGE_GIB")
SCENARIO_ENV = {
    # Four people, one AI assistant each and five AI employees on the older release. The keys the candidate
    # reads are written before the upgrade, as the runbook asks, and set below what is in use: seven synths
    # against five, and three of them owned by one person against two.
    "agents": {
        "HARTMESH_USERS": "4",
        "HARTMESH_USER_STORAGE_GIB": "1",
        "HARTMESH_AI_ASSISTANTS_PER_USER": "1",
        "HARTMESH_AI_ASSISTANT_STORAGE_GIB": "1",
        "HARTMESH_AI_EMPLOYEES": "5",
        "HARTMESH_AI_EMPLOYEE_STORAGE_GIB": "1",
        "HARTMESH_SYNTHS": "5",
        "HARTMESH_SYNTHS_PER_USER": "2",
        "HARTMESH_SYNTH_STORAGE_GIB": "1",
        "HARTMESH_COMPANY_STORAGE_GIB": "1",
    },
    # An installation that offered no agents, upgraded without writing the new keys: it gets synths.
    "no-agents": {
        "HARTMESH_USERS": "3",
        "HARTMESH_USER_STORAGE_GIB": "1",
        "HARTMESH_AI_ASSISTANTS_PER_USER": "0",
        "HARTMESH_AI_ASSISTANT_STORAGE_GIB": "1",
        "HARTMESH_AI_EMPLOYEES": "0",
        "HARTMESH_AI_EMPLOYEE_STORAGE_GIB": "1",
        "HARTMESH_COMPANY_STORAGE_GIB": "1",
    },
}
# What storage preparation does with an absent synth key.
DEFAULT_SYNTHS, DEFAULT_SYNTHS_PER_USER, DEFAULT_SYNTH_GIB = 10, 5, 1


def scenario_env(scenario: str) -> dict[str, str]:
    if scenario not in SCENARIOS:
        raise ValueError(f"unknown scenario {scenario!r}")
    return {**BASE_ENV, **SCENARIO_ENV[scenario], "HARTMESH_PROVIDER_KEYS_SECRET": "rehearsal-only-connection-wrapping-secret", "HARTMESH_PRIVATE_ENDPOINTS": "host.docker.internal:18080"}


def render_env(values: Mapping[str, str]) -> str:
    return "".join(f"{key}={value}\n" for key, value in values.items())


def planned_spaces(values: Mapping[str, str], product: str) -> dict[str, int]:
    """The slots each kind of release prepares from one .env, by kind."""
    users = int(values["HARTMESH_USERS"])
    if product == "agents":
        return {"user": users, "assistant": users * int(values["HARTMESH_AI_ASSISTANTS_PER_USER"]), "employee": int(values["HARTMESH_AI_EMPLOYEES"]), "company": 1}
    return {"user": users, "synth": int(values.get("HARTMESH_SYNTHS", DEFAULT_SYNTHS)), "company": 1}


def removed_keys_warning(values: Mapping[str, str]) -> str | None:
    """The renderer's warning about the old agent keys that the .env still holds."""
    held = [key for key in OLD_AGENT_KEYS if key in values]
    if not held:
        return None
    one = len(held) == 1
    effective = (values.get("HARTMESH_SYNTHS", str(DEFAULT_SYNTHS)), values.get("HARTMESH_SYNTHS_PER_USER", str(DEFAULT_SYNTHS_PER_USER)), values.get("HARTMESH_SYNTH_STORAGE_GIB", str(DEFAULT_SYNTH_GIB)))
    return (
        f"render_config: warning: {', '.join(held)} {'is' if one else 'are'} no longer read and {'is' if one else 'are'} ignored; "
        f"synths follow HARTMESH_SYNTHS ({effective[0]}), HARTMESH_SYNTHS_PER_USER ({effective[1]}) and HARTMESH_SYNTH_STORAGE_GIB ({effective[2]}); "
        f"remove the old {'key' if one else 'keys'} from {values.get('HARTMESH_DATA_DIR', '/srv/hartmesh')}/.env"
    )


# Which releases these are ----------------------------------------------------------------------------------------------

_SERVICE = re.compile(r"^  ([a-z][a-z0-9-]*):\s*$")


def storage_init_keys(compose_yaml: str) -> set[str]:
    """The HARTMESH_ keys a bundle hands its storage-init service, read from compose.yaml."""
    keys, inside = set(), False
    for line in compose_yaml.splitlines():
        service = _SERVICE.match(line)
        if service:
            inside = service.group(1) == "storage-init"
        elif inside:
            found = re.match(r"^\s+(HARTMESH_[A-Z_]+):", line)
            if found:
                keys.add(found.group(1))
    return keys


def release_product(compose_yaml: str) -> str:
    """``agents`` for a bundle that prepares AI assistants and employees, ``synths`` for one that prepares synths."""
    keys = storage_init_keys(compose_yaml)
    synths, agents = "HARTMESH_SYNTHS" in keys, bool(keys & {"HARTMESH_AI_EMPLOYEES", "HARTMESH_AI_ASSISTANTS_PER_USER"})
    if synths == agents:
        raise ValueError(f"cannot tell what this bundle prepares from its storage keys {sorted(keys)}")
    return "synths" if synths else "agents"


@dataclass(frozen=True)
class Pair:
    """The older release and the candidate, by what each one is."""

    older: str
    candidate: str

    @property
    def kind(self) -> str:
        return f"{self.older}-to-{self.candidate}"

    @property
    def one_way(self) -> bool:
        """The upgrade relabels storage and changes the database for good: only the disk copy goes back."""
        return self.older != self.candidate


SUPPORTED_PAIRS = ("agents-to-synths", "synths-to-synths")


def pair_refusal(pair: Pair, way_back: str) -> str | None:
    """Why this dispatch cannot rehearse anything, or None."""
    if pair.kind not in SUPPORTED_PAIRS:
        return f"this rehearsal upgrades to a release with synths; the bundles are {pair.kind}"
    if pair.one_way and way_back == "bundle":
        return (
            "way_back=bundle cannot return from this upgrade: it relabels the storage slots and changes the database for good, "
            "so the older bundle refuses the upgraded data; dispatch way_back=snapshot to rehearse the restore of the disk copy"
        )
    return None


def listed_product(document: Mapping) -> str | None:
    """What an ``ai list`` document shows: ``agents`` (custody), ``synths`` (sharing), or None when it lists nobody."""
    instances = document.get("instances") or []
    if not instances:
        return None
    if all("custody" in item for item in instances):
        return "agents"
    if all("sharing" in item for item in instances):
        return "synths"
    raise ValueError("the agents are listed in two shapes at once")


# The data the rehearsal creates on a release with AI assistants and employees --------------------------------------------

# The people, and what their account is at the upgrade. "admin" is the installation's administrator.
PEOPLE = {"admin": "on", "member": "on", "leaver": "off", "departed": "released"}
PERSON_EMAILS = {"member": "rehearsal-member@example.com", "leaver": "rehearsal-leaver@example.com", "departed": "rehearsal-departed@example.com", "newcomer": "rehearsal-newcomer@example.com"}
PERSON_PASSWORD = "Rehearsal-Person-2026!"

# The tenant folder's starters in the form a release before the first page takes: a plain list.
TENANT_STARTERS_PATH = DATA_DIR / "operator/tenant/starters.json"
TENANT_STARTERS = [{"id": "rehearsal-starter", "title": "Rehearsal starter", "prompt": "Write the rehearsal note."}]


def starter_row() -> dict:
    """The row of a new chat that the tenant's old entry becomes."""
    (entry,) = TENANT_STARTERS
    words = {field: {"en": entry[key], "zh": entry[key]} for field, key in (("title", "title"), ("message", "prompt"))}
    return {"key": f"pack:{entry['id']}", "id": entry["id"], "does": "write", **words}


# Levels of the older product: chat 1, inspect 2, manage 4. Creator and supervisor hold 7.
CHAT, CHAT_AND_INSPECT, ALL = 1, 3, 7


@dataclass(frozen=True)
class Conversation:
    label: str
    person: str
    telegram: bool = False
    protected: bool = False
    # A run in it before the upgrade, which presents a file.
    ran: bool = False


@dataclass(frozen=True)
class Pending:
    """A lifecycle change left pending before the upgrade, written by SQL as the product writes one."""

    action: str
    actor: str
    request: Mapping = field(default_factory=dict)


@dataclass(frozen=True)
class Expect:
    """What the agent is after the upgrade."""

    sharing: str
    owner: str | None
    status: str
    people: frozenset = frozenset()
    previous: str | None = None
    reason: str | None = None
    pending: str | None = None  # complete, abandoned or kept
    waits: str | None = None  # why its file move waits: operation, file-change or full


@dataclass(frozen=True)
class Agent:
    kind: str  # assistant or employee
    creator: str
    expect: Expect
    supervisor: str | None = None  # employees only; an assistant's is its creator
    grants: Mapping = field(default_factory=dict)  # person -> level, given by the creator
    revoked_by_supervisor: tuple = ()  # people the supervisor takes off later
    files: tuple = ()  # Home paths written through the product, beside what runs write
    bulk: int = 0  # top-level files written through the product
    full: bool = False  # filled on the host until no block is free
    lifecycle: str | None = None  # archive or delete, through the product
    pending: Pending | None = None
    space_operation: str | None = None  # copy or backup, left pending by SQL
    conversations: tuple = ()

    @property
    def owner_before(self) -> str:
        return self.creator if self.kind == "assistant" else self.supervisor

    def grant_rows(self) -> dict[str, int]:
        """The access rows the older product holds for this agent when the upgrade starts."""
        rows = {self.creator: ALL}
        if self.kind == "employee":
            rows[self.supervisor] = ALL
        rows.update(self.grants)
        for person in self.revoked_by_supervisor:
            rows.pop(person, None)
        return rows


BULK_ENTRIES = 400
AGENTS = {
    # A private assistant whose Home already has a top-level library and before-upgrade.
    "private": Agent(
        kind="assistant",
        creator="admin",
        files=("library/kept.txt", "before-upgrade/kept.txt"),
        conversations=(Conversation("private-admin", "admin", ran=True),),
        expect=Expect(sharing="private", owner="admin", status="active"),
    ),
    # The member's assistant, which the administrator may chat with and inspect; a pending grant adds the leaver.
    "shared": Agent(
        kind="assistant",
        creator="member",
        grants={"admin": CHAT_AND_INSPECT},
        pending=Pending("grant", "member", {"member_id": "leaver", "permissions": CHAT}),
        conversations=(Conversation("shared-member", "member", ran=True), Conversation("shared-admin", "admin", ran=True)),
        expect=Expect(sharing="shared", owner="member", status="active", people=frozenset({"admin", "leaver"}), pending="complete"),
    ),
    # An employee the member may chat with; many top-level files make its move long enough to interrupt.
    "employee": Agent(
        kind="employee",
        creator="admin",
        supervisor="admin",
        grants={"member": CHAT},
        bulk=BULK_ENTRIES,
        conversations=(Conversation("employee-admin", "admin", ran=True, protected=True), Conversation("employee-telegram", "admin", telegram=True)),
        expect=Expect(sharing="shared", owner="admin", status="active", people=frozenset({"member"})),
    ),
    # A private assistant of the person whose account is turned off, with a backup left pending on its Home.
    "leaver-private": Agent(
        kind="assistant",
        creator="leaver",
        files=("uploads/leaver.txt",),
        pending=Pending("archive", "leaver"),
        space_operation="backup",
        conversations=(Conversation("leaver-private", "leaver"),),
        expect=Expect(sharing="private", owner="leaver", status="suspended", pending="complete", waits="operation"),
    ),
    # An employee supervised by that person, with a copy left pending on its Home.
    "leaver-employee": Agent(
        kind="employee",
        creator="admin",
        supervisor="leaver",
        files=("uploads/note.txt",),
        pending=Pending("suspend", "leaver"),
        space_operation="copy",
        conversations=(Conversation("leaver-employee", "leaver"),),
        expect=Expect(sharing="shared", owner=None, previous="leaver", reason="account-off", status="active", people=frozenset({"admin"}), pending="abandoned", waits="file-change"),
    ),
    # An employee supervised by the person whose seat is released; nobody else keeps access to it.
    "departed-employee": Agent(
        kind="employee",
        creator="admin",
        supervisor="departed",
        files=("uploads/note.txt",),
        revoked_by_supervisor=("admin",),
        pending=Pending("supervise", "admin", {"supervisor_id": "member"}),
        conversations=(Conversation("departed-employee", "departed"),),
        expect=Expect(sharing="shared", owner=None, previous="departed", reason="seat-released", status="active", pending="abandoned"),
    ),
    # That person's assistant, which the release of the seat deleted.
    "departed-private": Agent(
        kind="assistant",
        creator="departed",
        pending=Pending("adopt", "departed", {"definition_revision": None}),
        conversations=(Conversation("departed-private", "departed"),),
        expect=Expect(sharing="shared", owner="departed", status="deleted", pending="abandoned"),
    ),
    # A retired employee with a restore underway and a full Home.
    "retired": Agent(
        kind="employee",
        creator="admin",
        supervisor="admin",
        files=("uploads/note.txt",),
        full=True,
        lifecycle="archive",
        pending=Pending("restore", "admin"),
        expect=Expect(sharing="shared", owner="admin", status="suspended", pending="kept", waits="full"),
    ),
    # A deleted employee with a deletion still recorded as pending.
    "removed": Agent(
        kind="employee",
        creator="admin",
        supervisor="admin",
        lifecycle="delete",
        pending=Pending("delete", "admin"),
        expect=Expect(sharing="shared", owner="admin", status="deleted", pending="abandoned"),
    ),
}
WAIT_REASONS = {
    "full": "its space is full; grow it with si resize --kind synth <GiB>",
    "file-change": "a file change is pending; its owner accepts it on the synth's Files tab, or run ai settle",
    "operation": "an operation that is not a file change is pending; only ai settle settles it",
}
OWNERS_OVER_LIMIT_KEY = "HARTMESH_SYNTHS_PER_USER"


def conversations(agents: Mapping[str, Agent] = AGENTS) -> dict[str, tuple[str, Conversation]]:
    return {conversation.label: (name, conversation) for name, agent in agents.items() for conversation in agent.conversations}


def participants(conversation: Conversation) -> frozenset:
    """Who is in a conversation after the upgrade: its starter, unless their seat is released."""
    return frozenset() if PEOPLE[conversation.person] == "released" else frozenset({conversation.person})


def live(agents: Mapping[str, Agent] = AGENTS) -> dict[str, Agent]:
    return {name: agent for name, agent in agents.items() if agent.expect.status != "deleted"}


def counted(number: int, one: str, many: str) -> str:
    return f"{number} {one if number == 1 else many}"


def migration_line(agents: Mapping[str, Agent] = AGENTS) -> str:
    """The line the migration logs when it commits, for this data."""
    synths = live(agents)
    private = sum(agent.expect.sharing == "private" for agent in synths.values())
    owned = sum(agent.expect.owner is not None for agent in synths.values())
    alone = sum(agent.expect.owner is None and not agent.expect.people for agent in synths.values())
    if alone == 1:
        nobody = "1 synth without an owner is shared with nobody (give it an owner with ai assign-owner, or remove it with ai delete)"
    elif alone:
        nobody = f"{alone} synths without an owner are shared with nobody (give them an owner with ai assign-owner, or remove them with ai delete)"
    else:
        nobody = "0 synths without an owner are shared with nobody"
    kept = sum(len(agent.expect.people) for agent in synths.values())
    given = [conversation for _name, conversation in conversations(agents).values() if participants(conversation)]
    pending = [agent.expect.pending for agent in agents.values() if agent.pending is not None]
    return (
        f"agents: upgrade to synths applied ({MIGRATION}): {counted(len(synths), 'synth', 'synths')}, {private} private and {len(synths) - private} shared; "
        f"{owned} with an owner, {len(synths) - owned} without; {nobody}; "
        f"{counted(kept, 'person', 'people')} kept access; "
        f"{counted(len(given), 'conversation', 'conversations')} given participants, {sum(c.telegram for c in given)} of them Telegram; "
        f"pending changes: {pending.count('complete')} completed, {pending.count('abandoned')} abandoned, {pending.count('kept')} kept"
    )


def relabel_line(assistants: int, employees: int) -> str | None:
    total = assistants + employees
    if not total:
        return None
    return f"storage-init: relabelled {total} {'space' if total == 1 else 'spaces'} as synth ({assistants} assistant, {employees} employee)"


def moved_line(instance_id: str, entries: int) -> str:
    return f"agents: files of synth {instance_id} moved into its before-upgrade folder ({entries} entries)"


def waiting_line(instance_id: str, reason: str) -> str:
    return f"agents: file move of synth {instance_id} waits ({WAIT_REASONS[reason]})"


def over_limit_line(key: int, used: int) -> str | None:
    if key >= used:
        return None
    way_out = "the key is raised" if key == 0 else f"the key is raised or {used - key + 1} are deleted"
    return f"storage: HARTMESH_SYNTHS={key} is below the {counted(used, 'synth', 'synths')} in use; no synth can be added until {way_out}"


def surplus_line(key: int, used: int, prepared: int, free: int) -> str | None:
    surplus = min(prepared - max(key, used), free)
    if surplus <= 0:
        return None
    return (
        f"storage: {surplus} free synth {'space' if surplus == 1 else 'spaces'} beyond the larger of HARTMESH_SYNTHS={key} and the {counted(used, 'synth', 'synths')} in use "
        f"{'is' if surplus == 1 else 'are'} kept; remove one with forget <slot> when it is free"
    )


def owner_over_limit_line(account_id: str, owned: int, per_user: int) -> str:
    return f"agents: account {account_id} owns {owned} synths, above {OWNERS_OVER_LIMIT_KEY}={per_user}; they keep them all and can create one or receive one by hand-over only once they own fewer than {per_user}"


def ownerless_line(count: int) -> str:
    return f"agents: {count} synths have no owner; an administrator assigns their owners in the product, or the provider runs ai assign-owner when no administrator can sign in"


def schedule_problems(task: Mapping, runs: Sequence[Mapping], now: datetime) -> list[str]:
    """What is wrong with a recurring schedule that was due once: one run that succeeded, and its next date to come."""
    problems = []
    if [run["status"] for run in runs] != ["success"] or task["run_count"] != 1:
        problems.append(f"its runs are {[(run['status'], run.get('error')) for run in runs]}, counted as {task['run_count']}; expected one that succeeded")
    if task["status"] != "enabled":
        problems.append(f"it is {task['status']}")
    if not task["next_run_at"] or datetime.fromisoformat(task["next_run_at"]) <= now:
        problems.append(f"its next date is {task['next_run_at']}")
    return problems


@dataclass(frozen=True)
class Assignment:
    """One assignment the older release leaves: whose it is, what the scripted model does with it and how it then stands."""

    synth: str
    giver: str
    objective: str
    status: str
    accepted: bool = False
    # Read by its giver alone. An earlier release has no such assignment.
    closed: bool = False


# The shared synth's results wait to be accepted, as every brief has it unless it says otherwise. The private one's
# are done as they are reported: only such an end could be told as new after the upgrade.
ASSIGNMENTS = {
    "owner-finished": Assignment("shared", "admin", "acceptance:work:outcome", "completed", accepted=True),
    "member-finished": Assignment("shared", "member", "acceptance:work:outcome", "completed", accepted=True),
    "member-to-accept": Assignment("shared", "member", "acceptance:work:outcome", "submitted"),
    "member-asks": Assignment("shared", "member", "acceptance:work:ask", "blocked"),
    "private-finished": Assignment("private", "admin", "acceptance:work:outcome", "completed"),
    "member-keeps-closed": Assignment("shared", "member", "acceptance:work:outcome", "submitted", closed=True),
}
ASSIGNMENT_TABLES = ("agent_work", "agent_work_attempts", "agent_work_events", "human_input_requests", "human_input_responses", "human_input_events")
# Whether the Gateway can start work just now, and what this person may do: not what they read.
NOT_READ = frozenset({"execution_available", "availability", "execution_reason", "can_answer", "can_decide", "can_recover_response", "can_recover_management"})


def assignments_given(start_closed: bool) -> dict[str, Assignment]:
    """What an older release can leave: a closed one only where every assignment starts closed."""
    return {label: given for label, given in ASSIGNMENTS.items() if start_closed or not given.closed}


def refused_readings(assignments: Mapping[str, Assignment], readers: Sequence[str] = ("admin", "member")) -> list[str]:
    """Who does not read which one, though both of them use the shared synth."""
    return sorted(f"{label} read by {reader}" for label, given in assignments.items() for reader in readers if reader != given.giver and (given.closed or given.synth == "private"))


def waiting_for(person: str, assignments: Mapping[str, Assignment]) -> list[tuple[str, str]]:
    """What a person's Attention holds of these after the upgrade, by kind and label.

    An end that nobody had to accept waits for its giver only when the older release told of it already.
    """
    told_before, waiting = any(given.closed for given in assignments.values()), []
    for label, given in assignments.items():
        mine = given.giver == person
        if given.status == "blocked" and (mine or (given.synth == "shared" and not given.closed)):
            waiting.append(("information", label))
        elif given.status == "submitted" and mine:
            waiting.append(("review", label))
        elif given.status == "completed" and not given.accepted and mine and told_before:
            waiting.append(("result", label))
    return sorted(waiting)


def reading_problems(before, after, where: str = "") -> list[str]:
    """What a person read before must be there again, unchanged; a later release may say more beside it."""
    if isinstance(before, Mapping) and isinstance(after, Mapping):
        missing = [f"{where}/{key} is gone" for key in before if key not in NOT_READ and key not in after]
        return missing + [problem for key, value in before.items() if key not in NOT_READ and key in after for problem in reading_problems(value, after[key], f"{where}/{key}")]
    if isinstance(before, list) and isinstance(after, list) and len(before) == len(after):
        return [problem for index, (old, new) in enumerate(zip(before, after, strict=True)) for problem in reading_problems(old, new, f"{where}/{index}")]
    return [] if before == after else [f"{where} was {str(before)[:300]!r} and is {str(after)[:300]!r}"]


def stored_assignment_problems(rows: Sequence[Mapping], ids: Mapping[str, str], assignments: Mapping[str, Assignment] = ASSIGNMENTS) -> list[str]:
    """What only the upgraded rows show: without ``news_from`` nothing of an assignment is ever told as new, and a private synth's has no switch."""
    stored, problems = {row["id"]: row for row in rows}, []
    for label, work_id in ids.items():
        row, opened = stored.get(work_id), not assignments[label].closed if assignments[label].synth == "shared" else None
        if row is None:
            problems.append(f"{label} is not stored any more")
        elif not row["news_from"] or row["open_to_everyone"] is not opened:
            problems.append(f"{label} has news_from {row['news_from']!r} and open_to_everyone {row['open_to_everyone']!r}, expected a moment and {opened!r}")
    return problems


def owners_over(agents: Mapping[str, Agent], per_user: int) -> dict[str, int]:
    """The people who own more synths than one person may, and how many they own."""
    owned = {}
    for agent in live(agents).values():
        if agent.expect.owner is not None:
            owned[agent.expect.owner] = owned.get(agent.expect.owner, 0) + 1
    return {person: count for person, count in owned.items() if count > per_user}


def expected_listing(agents: Mapping[str, Agent], ids: Mapping[str, str], people: Mapping[str, str]) -> dict[str, dict]:
    """``ai list --all`` facts of each synth after the upgrade, by instance id."""

    def person(label):
        return None if label is None else people[label]

    return {
        ids[name]: {
            "sharing": agent.expect.sharing,
            "owner_id": person(agent.expect.owner),
            "previous_owner_id": person(agent.expect.previous),
            "ownerless_reason": agent.expect.reason,
            "status": agent.expect.status,
            "shared_with": len(agent.expect.people),
        }
        for name, agent in agents.items()
    }


def listing_problems(expected: Mapping[str, Mapping], document: Mapping) -> list[str]:
    listed = {item["id"]: item for item in document.get("instances") or []}
    problems = []
    for instance_id, facts in expected.items():
        item = listed.get(instance_id)
        if item is None:
            problems.append(f"{instance_id} is not listed")
            continue
        for key, value in facts.items():
            if key not in item:
                problems.append(f"{instance_id}: `ai list` has no field {key!r}")
            elif item[key] != value:
                problems.append(f"{instance_id}: {key} is {item[key]!r}, expected {value!r}")
    return problems


def expected_status_counts(agents: Mapping[str, Agent] = AGENTS) -> dict[str, int]:
    """``ai status`` ``instances`` after the upgrade."""
    counts = {"provisioning": 0, "active": 0, "suspended": 0, "deleted": 0, "ownerless": 0, "private": 0, "shared": 0}
    for agent in agents.values():
        counts[agent.expect.status] += 1
        if agent.expect.status != "deleted":
            counts[agent.expect.sharing] += 1
            counts["ownerless"] += agent.expect.owner is None
    return counts


# Who may read what after the upgrade -------------------------------------------------------------------------------------

OPEN = ("open",)


def refused(status: int, reason: str | None) -> tuple:
    return ("refused", status, reason)


# (person, what, target, expected). What: "conversation" (its state), "presented" (the file an old run presented),
# "before-upgrade" (the folder's top), "before-upgrade-file" (target is (agent, path)), "library" (its top).
ACCESS = (
    ("admin", "conversation", "private-admin", OPEN),
    ("member", "conversation", "private-admin", refused(404, "unavailable")),
    ("member", "conversation", "shared-member", OPEN),
    ("admin", "conversation", "shared-member", refused(404, "unavailable")),
    ("admin", "conversation", "shared-admin", OPEN),
    ("member", "conversation", "shared-admin", refused(404, "unavailable")),
    ("admin", "conversation", "employee-admin", OPEN),
    ("member", "conversation", "employee-admin", refused(404, "unavailable")),
    ("admin", "presented", "private-admin", OPEN),
    ("member", "presented", "private-admin", refused(404, "unavailable")),
    ("member", "presented", "shared-member", OPEN),
    ("admin", "presented", "shared-member", refused(404, "unavailable")),
    ("admin", "presented", "shared-admin", OPEN),
    ("member", "presented", "shared-admin", refused(404, "unavailable")),
    ("admin", "presented", "employee-admin", OPEN),
    ("member", "presented", "employee-admin", refused(404, "unavailable")),
    ("admin", "before-upgrade", "private", OPEN),
    ("member", "before-upgrade", "private", refused(404, "unavailable")),
    ("member", "before-upgrade", "shared", OPEN),
    ("admin", "before-upgrade", "shared", refused(403, "not-owner")),
    ("admin", "before-upgrade", "employee", OPEN),
    ("member", "before-upgrade", "employee", refused(403, "not-owner")),
    ("admin", "before-upgrade-file", ("private", "library/kept.txt"), OPEN),
    ("admin", "before-upgrade-file", ("private", "before-upgrade/kept.txt"), OPEN),
    ("admin", "library", "private", OPEN),
    ("member", "library", "shared", OPEN),
    ("admin", "library", "shared", OPEN),
)


def unpaired_refusals(matrix: Sequence[tuple] = ACCESS) -> list[tuple]:
    """Refusals without a person for whom the same request opens: a broken route would pass as a denial."""
    opened = {(what, json.dumps(target)) for _person, what, target, expected in matrix if expected == OPEN}
    return [(person, what, target) for person, what, target, expected in matrix if expected != OPEN and (what, json.dumps(target)) not in opened]


def access_problems(observed: Sequence[tuple]) -> list[str]:
    """Each (person, what, target, expected, status, body) observation against what it should be."""
    problems = []
    for person, what, target, expected, status, body in observed:
        if expected == OPEN:
            if status != 200:
                problems.append(f"{person} could not open {what} {target}: {status} {str(body)[:300]}")
            continue
        _, code, reason = expected
        found = body.get("reason") if isinstance(body, dict) else None
        if isinstance(body, dict) and isinstance(body.get("detail"), dict):
            found = found or body["detail"].get("reason") or body["detail"].get("code")
        if status != code or found != reason:
            problems.append(f"{person} on {what} {target}: answered {status} {found!r}, expected {code} {reason!r}")
    return problems


# The files of a Home, read on the host ------------------------------------------------------------------------------------

MACHINERY = ".agent-skill-packages"
BEFORE_UPGRADE = "before-upgrade"
NEW_FOLDERS = ("library", "conversations", "assignments")
RECORD = "synth-upgrade-move.json"
HASHED_BYTES = 64 << 20


def _sha256(path: Path) -> str | None:
    if path.stat().st_size > HASHED_BYTES:
        return None
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def tree(volume: Path) -> dict:
    """Every file, folder and link under a Space volume's ``data``, and its move record, without following links."""
    data, files, dirs, links = Path(volume) / "data", {}, [], {}
    for root, names, leaves in os.walk(data, followlinks=False):
        here = Path(root)
        for name in [*names, *leaves]:
            path = here / name
            relative = path.relative_to(data).as_posix()
            if path.is_symlink():
                links[relative] = os.readlink(path)
            elif path.is_dir():
                dirs.append(relative)
            else:
                files[relative] = [path.stat().st_size, _sha256(path)]
    record_path = Path(volume) / "control" / RECORD
    try:
        record = json.loads(record_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        record = None
    except (OSError, ValueError):
        record = "unreadable"
    return {"files": files, "dirs": sorted(dirs), "links": links, "record": record}


def probe(volume: Path) -> dict:
    """The phase of a Home's move record and any staging folder, cheaply enough to poll while a move runs."""
    record_path = Path(volume) / "control" / RECORD
    try:
        record = json.loads(record_path.read_text(encoding="utf-8"))
        phase = record.get("phase") if isinstance(record, dict) else "unreadable"
    except FileNotFoundError:
        phase = None
    except (OSError, ValueError):
        phase = "unreadable"
    data = Path(volume) / "data"
    staged, staged_entries = [], 0
    try:
        staged = sorted(name for name in os.listdir(data) if name.startswith(".before-upgrade-moving"))
        for folder in staged:
            staged_entries += len(os.listdir(data / folder))
    except FileNotFoundError:
        # The volume may not be mounted yet, or the staging folder was just placed.
        pass
    return {"phase": phase, "staging": staged, "staged_entries": staged_entries}


def fill(volume: Path, name: str = "rehearsal-fill.bin") -> dict:
    """Write one file into a Space's ``data`` until no block is left for a new file, owned like ``data``."""
    data = Path(volume) / "data"
    owner = data.stat()
    path = data / name
    written = 0
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o644)
    try:
        for size in (1 << 20, 1 << 16, 4096, 1):
            block = b"\0" * size
            while True:
                try:
                    count = os.write(descriptor, block)
                except OSError as exc:
                    if exc.errno not in (errno.ENOSPC, errno.EDQUOT):
                        raise
                    break
                written += count
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    os.chown(path, owner.st_uid, owner.st_gid)
    facts = os.statvfs(data)
    return {"path": path.relative_to(data).as_posix(), "bytes": written, "free_blocks": facts.f_bfree, "available_blocks": facts.f_bavail}


def top_entries(listing: Mapping) -> list[str]:
    """The names a move takes: every top-level entry but the skill packages."""
    names = {path.split("/", 1)[0] for path in [*listing["files"], *listing["dirs"], *listing["links"]]}
    return sorted(names - {MACHINERY})


def moved(listing: Mapping) -> dict:
    """What a Home holds after its files moved into the before-upgrade folder."""

    def target(path):
        return path if path.split("/", 1)[0] == MACHINERY else f"{BEFORE_UPGRADE}/{path}"

    entries = top_entries(listing)
    dirs = {target(path) for path in listing["dirs"]} | set(NEW_FOLDERS) | ({BEFORE_UPGRADE} if entries else set())
    return {"files": {target(path): value for path, value in listing["files"].items()}, "dirs": sorted(dirs), "links": {target(path): value for path, value in listing["links"].items()}, "entries": entries}


def move_problems(before: Mapping, after: Mapping) -> list[str]:
    """Compare a Home after its move with the Home before the upgrade, ignoring nothing but the skill packages' content."""
    expected, problems = moved(before), []

    def outside(path):
        return path.split("/", 1)[0] != MACHINERY

    files = {path: value for path, value in after["files"].items() if outside(path)}
    wanted = {path: value for path, value in expected["files"].items() if outside(path)}
    for path in sorted(set(wanted) | set(files)):
        if path not in files:
            problems.append(f"{path} is missing")
        elif path not in wanted:
            problems.append(f"{path} was not there before the upgrade")
        elif files[path][0] != wanted[path][0] or (None not in (files[path][1], wanted[path][1]) and files[path][1] != wanted[path][1]):
            problems.append(f"{path} changed: {wanted[path]} -> {files[path]}")
    problems += [f"folder {path} is missing" for path in expected["dirs"] if outside(path) and path not in after["dirs"]]
    extra = [path for path in after["dirs"] if outside(path) and path not in expected["dirs"]]
    problems += [f"folder {path} was not there before the upgrade" for path in extra]
    if after["links"] != expected["links"]:
        problems.append(f"links differ: {expected['links']} -> {after['links']}")
    record = after["record"]
    if not isinstance(record, dict) or record.get("phase") != "complete":
        problems.append(f"the move record is {record!r}")
    else:
        if sorted(record.get("entries") or []) != expected["entries"]:
            problems.append(f"the record names {sorted(record.get('entries') or [])}, the Home held {expected['entries']}")
        if record.get("landed") != {name: f"{BEFORE_UPGRADE}/{name}" for name in record.get("entries") or []}:
            problems.append(f"the record lands {record.get('landed')}")
    return problems


def record_phase(listing: Mapping) -> str | None:
    record = listing.get("record")
    return record.get("phase") if isinstance(record, dict) else record


def staging(listing: Mapping) -> list[str]:
    return [path for path in listing["dirs"] if "/" not in path and path.startswith(".before-upgrade-moving")]


# SQL for what the older product cannot be asked to leave behind -----------------------------------------------------------

_HEX = re.compile(r"[0-9a-f]{32}")


def literal(value) -> str:
    text = value if isinstance(value, str) else json.dumps(value, sort_keys=True, separators=(",", ":"))
    if "\x00" in text:
        raise ValueError("no NUL in SQL text")
    return "'" + text.replace("'", "''") + "'"


def pending_lifecycle_sql(instance_id: str, operation_id: str, actor_id: str, request: Mapping, *, paused: bool) -> str:
    """One pending lifecycle row as the product writes it: the agent paused one generation later.

    A row for an agent deleted since keeps it deleted, as a deletion by the host leaves it.
    Answers ``<rows inserted>:<agents paused>``.
    """
    if not _HEX.fullmatch(operation_id):
        raise ValueError("an operation id is 32 hex digits")
    agent = f"(SELECT {{}} FROM agent_instances WHERE id = {literal(instance_id)})"
    home = f"(SELECT generation FROM storage_spaces WHERE id = {agent.format('home_id')})"
    prior = "'active'" if not paused else agent.format("status")
    insert = (
        "INSERT INTO agent_lifecycle_operations (instance_id, operation_id, actor_id, generation, home_generation, home_id, request, attachment_ids, phase, prior_status, resolved_by) "
        f"VALUES ({literal(instance_id)}, {literal(operation_id)}, {literal(actor_id)}, {agent.format('generation')}, {home}, {agent.format('home_id')}, "
        f"{literal(dict(request))}, '[]', 'pending', {prior}, NULL) RETURNING instance_id"
    )
    pause = f"UPDATE agent_instances SET status = 'suspended', generation = generation + 1, updated_at = now() WHERE id = {literal(instance_id)} AND {'true' if paused else 'false'} RETURNING id"
    return f"WITH intent AS ({insert}), paused AS ({pause}) SELECT (SELECT count(*) FROM intent) || ':' || (SELECT count(*) FROM paused)"


def pending_space_operation_sql(space_id: str, operation_id: str, actor_id: str, request: Mapping) -> str:
    """An operation on a Space whose outcome nobody confirmed, at the Space's generation. Answers the rows inserted."""
    if not _HEX.fullmatch(operation_id):
        raise ValueError("an operation id is 32 hex digits")
    return (
        "WITH added AS (INSERT INTO storage_space_file_operations (space_id, operation_id, actor_kind, actor_id, generation, phase, request, result, created_at) "
        f"VALUES ({literal(space_id)}, {literal(operation_id)}, 'human', {literal(actor_id)}, (SELECT generation FROM storage_spaces WHERE id = {literal(space_id)}), "
        f"'pending', {literal(dict(request))}, NULL, now()) RETURNING space_id) SELECT count(*) FROM added"
    )


def protected_mark_sql(thread_id: str) -> str:
    """Count the protected mark whether the older release already recorded it or we added it."""
    identity = literal(thread_id)
    return (
        f"WITH added AS (INSERT INTO agent_protected_contexts (thread_id) VALUES ({identity}) "
        "ON CONFLICT (thread_id) DO NOTHING RETURNING thread_id) "
        "SELECT count(*) FROM (SELECT thread_id FROM added UNION "
        f"SELECT thread_id FROM agent_protected_contexts WHERE thread_id = {identity}) AS marks"
    )


def telegram_thread_sql(thread_id: str, column_type: str) -> str:
    """Mark a thread as begun in Telegram, as a Telegram chat's earlier thread is."""
    if column_type not in ("json", "jsonb"):
        raise ValueError(f"unexpected metadata column type {column_type!r}")
    merged = 'COALESCE(metadata_json::jsonb, \'{}\'::jsonb) || \'{"channel_source": {"provider": "telegram"}}\'::jsonb'
    return f"WITH marked AS (UPDATE threads_meta SET metadata_json = ({merged})::{column_type} WHERE thread_id = {literal(thread_id)} RETURNING thread_id) SELECT count(*) FROM marked"


# Comparing what the older release shows ----------------------------------------------------------------------------------


CONNECTION_SCHEMA = "backend/packages/harness/deerflow/persistence/migrations/versions/0060_connection_sign_in.py"
EXAMPLE_PACK_SOURCE = "deploy/compose/examples/product"


def release_pack(revision: str, repository: Path, target: Path):
    """Read the example pack from the selected revision, not the rehearsal checkout."""
    present = subprocess.check_output(["git", "ls-tree", "--name-only", revision, "--", CONNECTION_SCHEMA], cwd=repository)
    if not present:
        return None
    import io

    from deerflow.mcp.service_catalog import load_service_pack

    archive = subprocess.check_output(["git", "archive", f"{revision}:{EXAMPLE_PACK_SOURCE}"], cwd=repository)
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:") as files:
        files.extractall(target, filter="data")
    pack = load_service_pack(target)
    assert pack.report.state == "ready" and not pack.invalid_ids and pack.valid_entries(), "candidate example pack is missing, empty, or invalid"
    return pack


def default_catalogue_evidence(pack, image_digest, feature, operator, administrator, member, *, fresh):
    assert image_digest == pack.report.digest, "the Gateway loaded a different pack from the candidate revision"
    assert feature["verification"] is False and feature["reason"] in (None, "no-public-host"), feature
    assert administrator["administrator"] is True and member["administrator"] is False
    entries = pack.valid_entries()
    dates = {entry.id: entry.verified for entry in entries}
    assert len(entries) == len(dates), "the released catalogue repeats an identifier"
    verified = {identifier: date for identifier, date in dates.items() if date is not None}
    hidden = dates.keys() - verified.keys()
    rows = {row["service_id"]: row for row in operator["services"]}
    assert {identifier for identifier, row in rows.items() if row["in_catalogue"]} == dates.keys(), "operator inventory differs from the published catalogue"
    assert {identifier for identifier, row in rows.items() if row["status"] == "unverified"} == hidden, "operator verification states disagree with the published dates"
    for listing in (administrator, member):
        for row in listing["services"]:
            identifier = row["service_id"]
            assert identifier not in hidden, f"undated service {identifier} is visible to a customer"
            assert row["status"] == rows[identifier]["status"]
            if identifier not in dates:
                assert row["status"] == "no-longer-offered", "a removed service is offered to a customer"
    admin_ids = {row["service_id"] for row in administrator["services"]}
    assert admin_ids & dates.keys() == verified.keys(), "the administrator cannot see every verified service"
    member_ids = sorted(row["service_id"] for row in member["services"])
    if fresh:
        assert not member_ids and all(not row["enabled"] for row in rows.values()), "the upgrade enabled a new service by default"
        assert all(rows[identifier]["status"] == "off" for identifier in verified)
    return {"sha256": image_digest, "verification": False, "verified": verified, "hidden": sorted(hidden), "administrator": sorted(admin_ids), "member": member_ids}


def bundle_images(images_txt: str) -> dict[str, str]:
    """The backend and frontend digests a bundle pins, each named exactly once."""
    found = {}
    for component, pattern in IMAGE_PATTERNS.items():
        matches = [line.strip() for line in images_txt.splitlines() if pattern.fullmatch(line.strip())]
        if len(matches) != 1:
            raise ValueError(f"a bundle pins {len(matches)} {component} images; expected one")
        found[component] = matches[0]
    return found


def run_on_host(command: Sequence[str], *, check: bool = True, timeout: int = 900) -> subprocess.CompletedProcess:
    result = subprocess.run(list(command), capture_output=True, text=True, timeout=timeout)
    if check and result.returncode != 0:
        raise AssertionError(f"host command failed ({result.returncode}): {list(command)[:6]}\n{(result.stderr or result.stdout)[-4000:]}")
    return result


def mounts_below(targets: str, directory: Path) -> list[str]:
    """The mount points of a ``findmnt -rn -o TARGET`` listing that lie under *directory*."""
    prefix = directory.as_posix().rstrip("/") + "/"
    return [line.strip() for line in targets.splitlines() if line.strip().startswith(prefix)]


def quiesce_problems(document: Mapping, *, spaces: int) -> list[str]:
    problems = []
    if document.get("command") != "quiesce" or document.get("returncode") != 0:
        problems.append(f"quiesce did not succeed: command={document.get('command')!r} returncode={document.get('returncode')!r}")
    if len(document.get("unmounted") or []) != spaces:
        problems.append(f"quiesce unmounted {len(document.get('unmounted') or [])} Spaces; the inventory has {spaces}")
    if document.get("busy") or document.get("holders"):
        problems.append(f"quiesce left busy={document.get('busy')!r} holders={document.get('holders')!r}")
    return problems


class DataDisk:
    """The data disk: an ext4 image mounted shared at the data directory.

    A platform snapshot of the whole disk is the backup of record. The hosted
    stand-in is a copy of the unmounted image, taken after the Spaces are
    quiesced. Only the outer image is copied sparsely; the Space images inside
    it stay fully allocated, as the Space verification requires.
    """

    def __init__(self, image: Path, copy: Path, directory: Path = DATA_DIR, *, run: Callable[..., subprocess.CompletedProcess] = run_on_host):
        self.image, self.copy, self.directory, self.run = Path(image), Path(copy), Path(directory), run

    def mounted(self) -> bool:
        return self.run(["findmnt", "-rn", "--mountpoint", str(self.directory), "-o", "TARGET"], check=False).returncode == 0

    def mount(self) -> None:
        self.run(["sudo", "mount", "-o", "loop,noatime", str(self.image), str(self.directory)])
        self.run(["sudo", "mount", "--make-shared", str(self.directory)])
        facts = self.run(["findmnt", "-no", "FSTYPE,PROPAGATION", "--target", str(self.directory)]).stdout.split()
        assert facts == ["ext4", "shared"], f"the data disk must be shared ext4, found {facts}"

    def unmount(self) -> None:
        nested = mounts_below(self.run(["findmnt", "-rn", "-o", "TARGET"]).stdout, self.directory)
        assert not nested, f"quiesce the Spaces before the disk leaves: still mounted {nested}"
        self.run(["sync"])
        self.run(["sudo", "umount", str(self.directory)])

    def check_clean(self, image: Path) -> None:
        self.run(["sudo", "e2fsck", "-fn", str(image)])

    def _same_size(self, source: Path, target: Path) -> None:
        sizes = [self.run(["stat", "-c", "%s", str(path)]).stdout.strip() for path in (source, target)]
        assert sizes[0] == sizes[1], f"the disk copy has another size: {sizes}"

    def snapshot(self) -> None:
        """Copy the unmounted disk, then mount it again."""
        assert self.mounted(), "the data disk is not mounted"
        try:
            self.unmount()
            self.check_clean(self.image)
            self.run(["sudo", "cp", "--sparse=always", "--", str(self.image), str(self.copy)])
            self._same_size(self.image, self.copy)
        finally:
            if not self.mounted():
                self.mount()

    def restore(self) -> None:
        """Replace the disk with the copy taken by :meth:`snapshot`, then mount it."""
        self.run(["test", "-f", str(self.copy)])
        try:
            if self.mounted():
                self.unmount()
            self.run(["sudo", "cp", "--sparse=always", "--", str(self.copy), str(self.image)])
            self._same_size(self.copy, self.image)
            self.check_clean(self.image)
        finally:
            if not self.mounted():
                self.mount()


# Observed when `ai list` runs, not stored: a restored disk has no reason to bring them back.
RUNTIME_INSTANCE_FIELDS = ("workspace", "runs_in_flight", "execution", "execution_reason")
RUNTIME_SPACE_FIELDS = ("used_bytes",)
IDENTITY_FIELDS = {"agents": ("id", "name", "custody", "kind", "status", "created_at", "owner_id"), "synths": ("id", "name", "sharing", "status", "created_at", "owner_id", "previous_owner_id")}


def stored_agents(document: Mapping) -> list[dict]:
    """The agents of an ``ai list`` document without the runtime observations."""
    agents = []
    for instance in document["instances"]:
        agent = {key: value for key, value in instance.items() if key not in RUNTIME_INSTANCE_FIELDS}
        if isinstance(agent.get("space"), dict):
            agent["space"] = {key: value for key, value in agent["space"].items() if key not in RUNTIME_SPACE_FIELDS}
        agents.append(agent)
    return agents


def agent_identities(document: Mapping) -> list[dict]:
    """What an upgrade between two releases of one kind must not change: who the agent is, who has it, its Space."""
    identities = []
    for instance in document["instances"]:
        space = instance.get("space") or {}
        fields = IDENTITY_FIELDS["synths" if "sharing" in instance else "agents"]
        identity = {name: instance.get(name) for name in fields}
        if "supervisor" in instance:
            identity["supervisor"] = (instance["supervisor"] or {}).get("id")
        identities.append({**identity, "space_id": space.get("space_id"), "slot_id": space.get("slot_id")})
    return identities


RECEIPT_FIELDS = ("run_id", "path", "size", "modified", "available")


def receipts(files: Sequence[Mapping]) -> list[dict]:
    return sorted(({name: item[name] for name in RECEIPT_FIELDS} for item in files), key=lambda item: (item["run_id"], item["path"]))


def receipt_problems(saved: Sequence[Mapping], files: Sequence[Mapping], *, exact: bool) -> list[str]:
    """Each saved presented-file receipt must still be listed, unchanged and available.

    The scripted model writes the same bytes at the same path in every run, so
    the bytes cannot tell a rewritten file from an untouched one; the size and
    modification time of the stored file can. *exact* also refuses a receipt
    that was not saved, which a restored snapshot must not hold.
    """
    current = {(item["run_id"], item["path"]): item for item in receipts(files)}
    problems = []
    for item in saved:
        found = current.get((item["run_id"], item["path"]))
        if found is None:
            problems.append(f"run {item['run_id']} no longer lists {item['path']}")
        elif found != dict(item):
            problems.append(f"run {item['run_id']} {item['path']} changed: {dict(item)} -> {found}")
    if exact:
        extra = set(current) - {(item["run_id"], item["path"]) for item in saved}
        problems.extend(f"run {run_id} lists {path}, which the saved state never held" for run_id, path in sorted(extra))
    return problems


def message_digest(message: Mapping) -> str:
    return hashlib.sha256(json.dumps([message.get("type"), message.get("content")], sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def message_observation(messages: Sequence[Mapping]) -> dict:
    """Save each message digest and the positions of host-generated context messages."""
    return {
        "messages": [message_digest(message) for message in messages],
        "hidden_context": [index for index, message in enumerate(messages) if (message.get("additional_kwargs") or {}).get("dynamic_context_reminder")],
    }


def message_problems(saved: Sequence[str], current: Sequence[str], *, exact: bool) -> list[str]:
    """The saved conversation must be the start of the stored one, or all of it when *exact*."""
    if exact and list(current) != list(saved):
        return [f"the conversation holds {len(current)} messages; the saved state held {len(saved)}"]
    if list(current[: len(saved)]) != list(saved):
        return [f"the conversation no longer begins with its {len(saved)} saved messages (holds {len(current)})"]
    return []


HOME_FILES = ("uploads/input.txt", "outputs/acceptance.txt")


def observation_gaps(observed: Mapping) -> list[str]:
    """What an observation fails to show; an empty one must not pass for an unchanged one."""
    gaps = []
    if not observed["conversations"]:
        gaps.append("the observation holds no conversation")
    for label, conversation in observed["conversations"].items():
        if not conversation["messages"]:
            gaps.append(f"{label}: the conversation holds no message")
        if not conversation["artifacts"]:
            gaps.append(f"{label}: the thread state stores no link to a presented file")
        if not conversation["receipts"]:
            gaps.append(f"{label}: no presented file is listed")
        for item in conversation["receipts"]:
            if item["available"] is not True or not isinstance(item["size"], int) or item["size"] <= 0 or not isinstance(item["modified"], int | float) or item["modified"] <= 0:
                gaps.append(f"{label}: run {item['run_id']} presents {item['path']} without an available file, a size and a time")
            if item["path"] not in conversation["links"]:
                gaps.append(f"{label}: no link serves {item['path']}")
    for label, files in observed["homes"].items():
        gaps += [f"{label} Home: {path} is not stored" for path in HOME_FILES if not files.get(path)]
    return gaps


def observation_problems(saved: Mapping, observed: Mapping, *, exact: bool, hide_legacy_context: bool = False) -> list[str]:
    """Compare what the product shows now with an earlier observation of the same data.

    An observation holds, for every conversation, the digests of its messages,
    the stored links to presented files with the SHA-256 of what each link
    serves, and the presented-file receipts; and, for every agent read through
    the older release's Space routes, the SHA-256 of the files stored in its
    Home. Later runs only add to it, so with *exact* false the saved state must
    be contained in the observed one. The synth upgrade compares the complete
    public message sequence before any new run. Only the older API response
    exposed host context. The same-release restore compares the full sequence.
    """
    problems = []
    if set(saved["conversations"]) != set(observed["conversations"]) or set(saved["homes"]) != set(observed["homes"]):
        return ["the conversations or agents differ from the saved observation"]
    for label, before in saved["conversations"].items():
        now = observed["conversations"][label]
        messages = before["messages"]
        if hide_legacy_context:
            hidden = set(before["hidden_context"])
            messages = [message for index, message in enumerate(messages) if index not in hidden]
            if not messages:
                problems.append(f"{label}: the saved conversation holds no public message")
            if now["hidden_context"]:
                problems.append(f"{label}: the candidate response exposes host context")
        elif exact and before.get("hidden_context", []) != now.get("hidden_context", []):
            problems.append(f"{label}: the host context positions differ from the saved state")
        problems += [f"{label}: {problem}" for problem in message_problems(messages, now["messages"], exact=exact or hide_legacy_context)]
        problems += [f"{label}: {problem}" for problem in receipt_problems(before["receipts"], now["receipts"], exact=exact)]
        missing = [path for path in before["artifacts"] if path not in now["artifacts"]]
        problems += [f"{label}: the stored link {path} is gone from the conversation" for path in missing]
        problems += [f"{label}: {path} serves another file ({now['links'].get(path)} is not {digest})" for path, digest in before["links"].items() if now["links"].get(path) != digest]
    for label, before in saved["homes"].items():
        now = observed["homes"][label]
        problems += [f"{label} Home: {path} holds another file ({now.get(path)} is not {digest})" for path, digest in before.items() if now.get(path) != digest]
    return problems


def tree_problems(saved: Mapping, current: Mapping) -> list[str]:
    """A restored Home must hold exactly what it held before the upgrade."""
    problems = []
    for key in ("files", "dirs", "links"):
        if saved[key] != current[key]:
            before, after = saved[key], current[key]
            if isinstance(before, dict):
                changed = sorted(path for path in set(before) | set(after) if before.get(path) != after.get(path))
            else:
                changed = sorted(set(before) ^ set(after))
            problems.append(f"{key} differ at {changed[:20]}")
    if saved["record"] != current["record"]:
        problems.append(f"the move record is {current['record']!r}, before it was {saved['record']!r}")
    return problems


def fstab_block(text: str) -> str:
    """The lines the storage-init one-shot keeps in the host's fstab."""
    block, inside = [], False
    for line in text.splitlines():
        if line == "# hartmesh-storage begin":
            inside = True
        if inside:
            block.append(line)
        if line == "# hartmesh-storage end":
            break
    return "\n".join(block)


def log_lines(logs: str, fragment: str) -> list[str]:
    """The log lines holding *fragment*; a logger prefixes each message with its time, name and level."""
    return [line for line in logs.splitlines() if fragment in line]


# The checks and the evidence ----------------------------------------------------------------------------------------------

# Each check, the pairs and scenarios it concerns. A check of another pair or scenario is recorded not-applicable;
# one that should have run and did not is recorded not-run and fails the evidence.
ALL_PAIRS, UPGRADE, SAME = frozenset(SUPPORTED_PAIRS), frozenset({"agents-to-synths"}), frozenset({"synths-to-synths"})
AGENTS_ONLY, NO_AGENTS_ONLY, EVERY_SCENARIO = frozenset({"agents"}), frozenset({"no-agents"}), frozenset(SCENARIOS)


@dataclass(frozen=True)
class CheckSpec:
    pairs: frozenset
    scenarios: frozenset
    what: str
    way_backs: frozenset = frozenset(WAY_BACK_CHOICES)


CHECKS = {
    "older-release-is-what-its-bundle-says": CheckSpec(ALL_PAIRS, EVERY_SCENARIO, "the older release's agents and database have the shape its bundle prepares"),
    "start-without-storage-init": CheckSpec(UPGRADE, AGENTS_ONLY, "a first start with --scale storage-init=0 migrates, keeps the old slot kinds and moves the files"),
    "gateway-killed-during-file-move": CheckSpec(UPGRADE, AGENTS_ONLY, "a Gateway killed while a Home's files move, started again, finishes the move with the same result"),
    "database-head-log-line": CheckSpec(ALL_PAIRS, EVERY_SCENARIO, "the candidate logged the database head it upgraded to"),
    "storage-init-relabel-line": CheckSpec(UPGRADE, EVERY_SCENARIO, "storage preparation relabelled every agent slot, and said so"),
    "migration-line": CheckSpec(UPGRADE, EVERY_SCENARIO, "the migration logged its counts once"),
    "renderer-old-keys-warning": CheckSpec(UPGRADE, EVERY_SCENARIO, "the renderer named the old keys still in .env"),
    "synth-slots-prepared": CheckSpec(UPGRADE, NO_AGENTS_ONLY, "an installation without agents gets the default synth slots and agents=on"),
    "file-move-lines": CheckSpec(UPGRADE, AGENTS_ONLY, "one moved line for each synth that had files, with its count of entries, and a waiting line for each move built to wait"),
    "moved-files-keep-their-bytes": CheckSpec(UPGRADE, AGENTS_ONLY, "every file of each moved Home is under before-upgrade with its bytes, the new folders are empty, the record is complete"),
    "over-limit-lines": CheckSpec(UPGRADE, AGENTS_ONLY, "the lines for more synths than HARTMESH_SYNTHS and for surplus slots"),
    "owner-over-limit-line": CheckSpec(UPGRADE, AGENTS_ONLY, "the line for a person who owns more synths than HARTMESH_SYNTHS_PER_USER"),
    "ownerless-line": CheckSpec(UPGRADE, AGENTS_ONLY, "the line counting synths without an owner"),
    "ai-list-owner-and-sharing": CheckSpec(UPGRADE, AGENTS_ONLY, "ai list shows each synth's sharing, owner, previous owner and status"),
    "ai-list-upgrade-moved": CheckSpec(UPGRADE, AGENTS_ONLY, "ai list shows upgrade_moved for each synth"),
    "ai-status-counts": CheckSpec(UPGRADE, EVERY_SCENARIO, "ai status counts the synths by status and sharing"),
    "ai-status-moves-pending": CheckSpec(UPGRADE, EVERY_SCENARIO, "ai status counts the moves that wait, and 0 once they are settled"),
    "conversation-and-file-readers": CheckSpec(UPGRADE, AGENTS_ONLY, "who reads which conversation and which file, per person"),
    "waiting-moves-finish": CheckSpec(UPGRADE, AGENTS_ONLY, "ai settle and an offline resize let every waiting move finish"),
    "new-runs-work": CheckSpec(ALL_PAIRS, EVERY_SCENARIO, "new runs on the candidate present their file"),
    "agents-keep-their-identity": CheckSpec(SAME, EVERY_SCENARIO, "ai list names each synth, its owner and its Space as before"),
    "connection-data-through-upgrade": CheckSpec(SAME, EVERY_SCENARIO, "old connections work, encrypted rows survive, new tables start empty and the default Gateway only offers dated services"),
    "accounts-through-upgrade": CheckSpec(SAME, AGENTS_ONLY, "an account the older release turned off is off and comes back with its schedule, one it released is deleted for good, an access token works, the last administrator stays"),
    "stuck-schedule-runs-again": CheckSpec(SAME, AGENTS_ONLY, "a schedule left running without a lease in the upgraded database runs once, to its end, and gets its next date"),
    "assignments-through-upgrade": CheckSpec(SAME, AGENTS_ONLY, "everybody reads each assignment, its history, question and file as before or is refused as before, and Attention has only what still waits"),
    "assignments-go-on": CheckSpec(SAME, AGENTS_ONLY, "somebody without the synth finds none, only the person who gave an assignment accepts its result, and an answered question lets the work go on to its end"),
    "task-at-a-set-time": CheckSpec(SAME, AGENTS_ONLY, "a task given for a minute from now runs once, and its result waits in its giver's Attention alone"),
    "assignments-after-restore": CheckSpec(SAME, AGENTS_ONLY, "the restored older release has every row of the assignments and shows them as it did", frozenset({"snapshot"})),
    "first-page-through-upgrade": CheckSpec(
        SAME, EVERY_SCENARIO, "whoever had an answer is not greeted and gets none of the tenant's old-form rows, whoever had none gets them, an administrator has the company's row and page, settings are as before"
    ),
    "first-page-after-restore": CheckSpec(SAME, EVERY_SCENARIO, "the restored release has the same people, settings and new-chat rows", frozenset({"snapshot"})),
    "model-switches-and-chat-choices": CheckSpec(
        SAME, EVERY_SCENARIO, "a model an administrator switched off stays off, a chat goes on with its own model, one that had the switched-off model is answered by the default, and the choice is kept"
    ),
    "synths-and-jobs-through-upgrade": CheckSpec(SAME, AGENTS_ONLY, "each synth has its instructions and people, the old list of roles is read as jobs, and creating from one answers"),
    "rows-after-the-first-start": CheckSpec(SAME, EVERY_SCENARIO, "the candidate's start changed no row of synths, their people, switches, conversations or model choices"),
    "rows-after-restore": CheckSpec(SAME, EVERY_SCENARIO, "the restored release has those rows, preferences and new-chat rows as saved, and offers the same models", frozenset({"snapshot"})),
    "connection-data-after-restore": CheckSpec(SAME, EVERY_SCENARIO, "the restored older image has its exact saved connection data and no candidate-only changes", frozenset({"snapshot"})),
    "existing-data-unchanged": CheckSpec(ALL_PAIRS, EVERY_SCENARIO, "conversations and the files their runs presented open unchanged before any new run; Homes the upgrade does not move are unchanged"),
    "administrators-through-upgrade": CheckSpec(ALL_PAIRS, EVERY_SCENARIO, "every account has the role and the sessions it had, and each administrator one source without a person or a date"),
    "administrators-made-here": CheckSpec(ALL_PAIRS, EVERY_SCENARIO, "the page and the command give the role, the page ends it, an open session follows at once, and while one was made here the migration refuses to be undone"),
    "administrators-after-the-way-back": CheckSpec(ALL_PAIRS, EVERY_SCENARIO, "the restored release has the roles it saved; the older bundle has those the candidate left"),
    "search-key-through-upgrade": CheckSpec(ALL_PAIRS, EVERY_SCENARIO, "a saved web-search key is on the candidate with who added it, or the older release saves none"),
    "search-key-after-the-way-back": CheckSpec(ALL_PAIRS, EVERY_SCENARIO, "the older release holds its saved web-search key again as it saved it, or saves none"),
    "older-bundle-on-upgraded-data": CheckSpec(SAME, EVERY_SCENARIO, "the older bundle starts on the upgraded data", frozenset({"bundle"})),
    "restored-older-release": CheckSpec(ALL_PAIRS, EVERY_SCENARIO, "the restored disk with the older bundle: ai list, ai status, pending operations, files and Homes are what was saved", frozenset({"snapshot"})),
}
OUTCOMES = ("passed", "failed", "not-run", "not-applicable")
# The tenant folder's roles in the form a release before jobs takes: a plain list.
TENANT_ROLES_PATH = DATA_DIR / "operator/tenant/roles.json"
TENANT_ROLES = [{"id": "rehearsal-role", "name": "Rehearsal role", "description": "Writes the rehearsal note.", "soul": "Complete the assigned work using the offered tools."}]

# Models beside the workflow's own, which is the default: one that stays on, and one an administrator of the older
# release switches off. No model is marked ``starts_off``: only a versioned list is read for marks, and its rows go to
# model providers' own addresses, where the scripted model is not.
MODELS_PATH = DATA_DIR / "operator/models.yaml"
DEFAULT_MODEL, OFF_MODEL, KEPT_MODEL = "acceptance-model", "rehearsal-switched-off", "rehearsal-kept"


def with_more_models(document: Mapping) -> dict:
    (default, *_rest) = document["models"]
    added = [{**default, "name": name, "display_name": name, "model": name} for name in (OFF_MODEL, KEPT_MODEL)]
    return {**document, "models": [*document["models"], *added]}


# Rows the older release wrote that neither a start of the candidate nor the way back may change. Two more tables
# are written by the upgrade and by reading a page, so only the restored release is compared with them.
UNTOUCHED_TABLES = (
    "agent_instances",
    "agent_definition_revisions",
    "agent_instance_grants",
    "synth_connection_grants",
    "agent_instance_jobs",
    "agent_conversations",
    "agent_conversation_participants",
    "thread_model_choices",
    "model_row_switches",
    "model_default_choice",
)
RESTORED_TABLES = (*UNTOUCHED_TABLES, "user_preferences", "first_page_rows")


# Columns an upgrade adds to one of these tables and leaves empty in the rows that were there.
ADDED_EMPTY = {"agent_conversations": ("begun_alone",)}


def row_problems(saved: Mapping, current: Mapping, tables: Sequence[str], *, upgrading: bool = False) -> list[str]:
    def expected(table):
        if upgrading and table == "agent_conversation_participants":
            # Existing positions win on later upgrades. A restored snapshot has its original schema.
            defaults = {"participation_id": None, "seen_message_seq": 0, "colleague_version": 0}
            return [defaults | row for row in saved[table]]
        return saved[table]

    def as_saved(table):
        added = [column for column in ADDED_EMPTY.get(table, ()) if saved[table] and column not in saved[table][0]]
        return [{column: value for column, value in row.items() if column not in added or value is not None} for row in current[table]]

    return [f"the rows of {table} are not the saved ones" for table in tables if as_saved(table) != expected(table)]


# What only an upgrade from a release without it shows; what a release has, its API says in phase 1.
FIRST_PAGE_CHECKS = ("first-page-through-upgrade", "first-page-after-restore")
MODEL_CHECKS = ("model-switches-and-chat-choices",)
SYNTH_START_CHECKS = ("synths-and-jobs-through-upgrade",)
MAY_BE_THERE = (*FIRST_PAGE_CHECKS, *MODEL_CHECKS, *SYNTH_START_CHECKS)


def applicable(name: str, pair: str, scenario: str, way_back: str) -> bool:
    spec = CHECKS[name]
    return pair in spec.pairs and scenario in spec.scenarios and way_back in spec.way_backs


class Evidence:
    """The one JSON document of the rehearsal, written again after every step."""

    def __init__(self, path: Path, **facts):
        self.path = Path(path)
        self.document = {"schema": 2, "complete": False, "phases": {}, "checks": {}, **facts}

    def phase(self, number: int) -> dict:
        return self.document["phases"].setdefault(str(number), {"completed": False, "passed": False})

    def declare(self, pair: str, scenario: str, way_back: str) -> None:
        """Record every check: not-run until it runs, or not-applicable to this pair, scenario and way back."""
        self.document["pair"], self.document["scenario"], self.document["way_back"] = pair, scenario, way_back
        for name, spec in CHECKS.items():
            if applicable(name, pair, scenario, way_back):
                outcome = {"outcome": "not-run", "detail": "the rehearsal stopped before this check"}
            else:
                outcome = {"outcome": "not-applicable", "detail": f"concerns {sorted(spec.pairs)}, scenarios {sorted(spec.scenarios)} and way back {sorted(spec.way_backs)}"}
            self.document["checks"][name] = {**outcome, "what": spec.what}

    def already_in_older_release(self, names: Sequence[str], reason: str) -> None:
        """These checks have nothing to look at: record that they do not apply."""
        found = self.document.setdefault("already_in_older_release", [])
        for name in names:
            if self.document["checks"][name]["outcome"] != "not-applicable":
                found.append(name)
                self.document["checks"][name].update(outcome="not-applicable", detail=reason)
        self.save()

    def record(self, name: str, outcome: str, detail) -> None:
        if name not in CHECKS or outcome not in OUTCOMES:
            raise ValueError(f"unknown check or outcome: {name!r} {outcome!r}")
        current = self.document["checks"].get(name)
        if current is None or current["outcome"] == "not-applicable":
            raise ValueError(f"check {name!r} does not apply to this rehearsal")
        current.update(outcome=outcome, detail=detail)
        self.save()

    def save(self) -> None:
        temporary = self.path.with_name(self.path.name + ".tmp")
        temporary.write_text(json.dumps(self.document, indent=2, sort_keys=True, default=str), encoding="utf-8")
        os.replace(temporary, self.path)


class NotExercised(Exception):
    """The check ran but the situation it is about did not happen, so it proves nothing."""


class Checks:
    """Run each check to its end and record it; a phase fails afterwards for every check that failed in it."""

    def __init__(self, evidence: Evidence):
        self.evidence, self.failed = evidence, []

    def run(self, name: str, check: Callable[[], object]) -> bool:
        try:
            detail = check()
        except NotExercised as error:
            self.not_run(name, str(error))
            return False
        except AssertionError as error:
            self.evidence.record(name, "failed", str(error)[-6000:])
            self.failed.append(name)
            return False
        except Exception as error:  # A broken check must show as failed, never stop the others silently.
            self.evidence.record(name, "failed", f"{type(error).__name__}: {str(error)[-6000:]}")
            self.failed.append(name)
            return False
        self.evidence.record(name, "passed", detail if isinstance(detail, str | dict | list) else None)
        return True

    def not_run(self, name: str, reason: str) -> None:
        self.evidence.record(name, "not-run", reason)
        self.failed.append(name)

    def require_none_failed(self, since: int) -> None:
        names = self.failed[since:]
        assert not names, "checks that did not pass: " + ", ".join(f"{name} ({self.evidence.document['checks'][name]['detail']})" for name in names)


def junit_problems(xml_text: str) -> list[str]:
    tree_ = ET.fromstring(xml_text)
    names = [case.get("name") for case in tree_.iter("testcase")]
    problems = []
    if names != list(PHASE_TESTS):
        problems.append(f"the rehearsal ran {names}; expected {list(PHASE_TESTS)}")
    for outcome in ("skipped", "failure", "error"):
        if any(True for _ in tree_.iter(outcome)):
            problems.append(f"a rehearsal phase reported {outcome}")
    return problems


def document_problems(document: Mapping, *, way_back: str, scenario: str) -> list[str]:
    problems = []
    if document.get("schema") != 2 or document.get("complete") is not True:
        problems.append("the evidence document is not complete")
    if document.get("way_back") != way_back:
        problems.append(f"the evidence is for way_back={document.get('way_back')!r}, not {way_back!r}")
    if document.get("scenario") != scenario:
        problems.append(f"the evidence is for scenario {document.get('scenario')!r}, not {scenario!r}")
    phases = document.get("phases") or {}
    if sorted(phases) != ["1", "2", "3", "4"] or not all(phase.get("passed") is True for phase in phases.values()):
        problems.append("not every phase is recorded as passed")
    checks = document.get("checks") or {}
    pair = document.get("pair")
    if set(checks) != set(CHECKS):
        problems.append(f"the evidence records the checks {sorted(checks)}; expected {sorted(CHECKS)}")
    for name in sorted(set(checks) & set(CHECKS)):
        outcome = checks[name].get("outcome")
        passes = pair in SUPPORTED_PAIRS and applicable(name, pair, scenario, way_back)
        if name in MAY_BE_THERE and name in document.get("already_in_older_release", ()):
            passes = False
        wanted = "passed" if passes else "not-applicable"
        if outcome != wanted:
            problems.append(f"check {name} is {outcome}, expected {wanted}: {checks[name].get('detail')}")
    return problems


HOST_COMMANDS = {"tree": tree, "probe": probe, "fill": fill}


def main(argv: Sequence[str]) -> int:
    """``junit PATH``, ``document PATH WAY_BACK SCENARIO``, ``env SCENARIO``, or ``tree``, ``probe`` or ``fill VOLUME``."""
    if len(argv) == 2 and argv[0] == "junit":
        problems = junit_problems(Path(argv[1]).read_text(encoding="utf-8"))
    elif len(argv) == 4 and argv[0] == "document" and argv[2] in WAY_BACK_CHOICES and argv[3] in SCENARIOS:
        problems = document_problems(json.loads(Path(argv[1]).read_text(encoding="utf-8")), way_back=argv[2], scenario=argv[3])
    elif len(argv) == 2 and argv[0] == "env" and argv[1] in SCENARIOS:
        sys.stdout.write(render_env(scenario_env(argv[1])))
        return 0
    elif len(argv) == 2 and argv[0] in HOST_COMMANDS:
        print(json.dumps(HOST_COMMANDS[argv[0]](Path(argv[1])), sort_keys=True))
        return 0
    else:
        print("usage: _compose_upgrade_rehearsal junit PATH | document PATH bundle|snapshot SCENARIO | env SCENARIO | tree|probe|fill VOLUME", file=sys.stderr)
        return 2
    for problem in problems:
        print(problem, file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))


def close_sandboxes(r, bundle, ai):
    """Close the sandbox of every agent that ran; an agent that never ran has none.

    An agent left paused by a pending change may refuse the command; what is still held is
    refused by the quiesce that follows every stop, so the answers are kept, not judged here.
    """
    answers = {}
    for name in r.ran_agents():
        verb = "close-workspace" if bundle is r.older else "close-sandbox"
        closed = ai(bundle, verb, r.instances[name]["id"], accept=(0, 1))
        assert closed["command"] == verb
        answers[name] = closed.get("verdict") or closed.get("error")
        if closed["returncode"] == 0:
            assert closed["verdict"] in ("closed", "already_closed"), closed
    r.saved.setdefault("closed_workspaces", []).append(answers)
