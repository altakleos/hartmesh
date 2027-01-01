"""The upgrade rehearsal's expectations are what the migration does to the rehearsal's own data.

The hosted rehearsal creates its data through the older release and compares
the upgraded installation with the expectations written in
``_compose_upgrade_rehearsal.AGENTS``. Here the same data, in the rows the older
release writes for it, is migrated on SQLite by the real revision, so a wrong
expectation fails in the ordinary suite instead of after an hour of CI.
"""

import pytest
from _compose_upgrade_rehearsal import AGENTS, ALL, MIGRATION, PEOPLE, conversations, expected_status_counts, live, migration_line, participants, row_problems
from test_migration_0059_synths import EARLIER, LOCAL_ISSUER, PREVIOUS, TELEGRAM, Database, Seed, operator_lines

PHASES = {"complete": "complete", "abandoned": "abandoned", "kept": "pending"}


def status_before(agent):
    """What the older release shows for the agent when the upgrade starts."""
    if agent.lifecycle == "delete" or (agent.kind == "assistant" and PEOPLE[agent.creator] == "released"):
        return "deleted"
    if agent.pending is not None:
        return "suspended"
    return "archived" if agent.lifecycle == "archive" else "active"


def prior_status(agent):
    if status_before(agent) == "deleted":
        return "active"
    return "archived" if agent.lifecycle == "archive" else "active"


def request(agent):
    extra = {key: ("brief" if key == "definition_revision" else value) for key, value in agent.pending.request.items()}
    return {"action": agent.pending.action, **extra}


def seed_rehearsal_data(seed):
    seed.add("agent_definition_revisions", revision="brief", owner_id="admin", config={"name": "rehearsal-agent"}, soul="")
    for person, state in PEOPLE.items():
        seed.person(person, released=state == "released", off=(LOCAL_ISSUER, person) if state in ("off", "released") else None)
    for name, agent in AGENTS.items():
        home = "home-" + name
        status = status_before(agent)
        personal = agent.kind == "assistant"
        seed.add(
            "storage_spaces",
            id=home,
            backing_handle=home,
            name=home,
            mode="native",
            status="deleted" if status == "deleted" else "active",
            generation=4,
            custody_kind="personal" if personal else "company",
            custodian_kind="human" if personal else None,
            custodian_id=agent.creator if personal else None,
        )
        seed.add("storage_space_events", space_id=home, generation=4, action="create", actor_kind="human", actor_id=agent.creator, details={})
        for person in agent.grant_rows():
            seed.add("storage_space_grants", space_id=home, principal_kind="human", subject_id=person, permissions=31)
        seed.add(
            "agent_instances",
            id=name,
            principal_id="agent:" + name,
            name=name,
            custody="personal" if personal else "company",
            owner_id=agent.creator if personal else None,
            creator_id=agent.creator,
            supervisor_id=agent.owner_before,
            definition_revision="brief",
            home_id=home,
            status=status,
            generation=2,
            creation_id="create-" + name,
            creation_request={"name": name},
        )
        for person, level in agent.grant_rows().items():
            seed.add("agent_instance_grants", instance_id=name, user_id=person, permissions=level)
        if agent.pending is not None:
            seed.add(
                "agent_lifecycle_operations",
                instance_id=name,
                operation_id="pending-" + name,
                actor_id=agent.pending.actor,
                generation=1,
                home_generation=4,
                home_id=home,
                request=request(agent),
                attachment_ids=[],
                phase="pending",
                prior_status=prior_status(agent),
                resolved_by=None,
            )
        if agent.space_operation is not None:
            seed.add("storage_space_file_operations", space_id=home, operation_id="space-" + name, actor_kind="human", actor_id=agent.creator, generation=4, phase="pending", request={"action": agent.space_operation})
        for conversation in agent.conversations:
            seed.add("agent_conversations", thread_id=conversation.label, instance_id=name, requester_id=conversation.person, creation_id="create-" + conversation.label)
            seed.add("threads_meta", thread_id=conversation.label, user_id=conversation.person, status="idle", metadata_json=TELEGRAM if conversation.telegram else {}, created_at=EARLIER)
            if conversation.protected:
                seed.add("agent_protected_contexts", thread_id=conversation.label)
            if conversation.ran:
                seed.run(conversation.label, conversation.person)
    seed.flush()


@pytest.fixture(scope="module")
def upgraded(tmp_path_factory):
    database = Database("sqlite", f"sqlite+aiosqlite:///{tmp_path_factory.mktemp('rehearsal') / 'rehearsal.db'}")
    database.upgrade(PREVIOUS)
    seed_rehearsal_data(Seed(database))
    assert database.execute("PRAGMA foreign_key_check") == []
    with operator_lines() as lines:
        database.upgrade(MIGRATION)
    return database, lines


def test_each_agent_becomes_the_synth_the_rehearsal_expects(upgraded):
    database, _lines = upgraded
    rows = database.rows("agent_instances", key="id")
    found = {name: (row["sharing"], row["owner_id"], row["previous_owner_id"], row["ownerless_reason"], row["status"]) for name, row in rows.items()}
    wanted = {name: (agent.expect.sharing, agent.expect.owner, agent.expect.previous, agent.expect.reason, agent.expect.status) for name, agent in AGENTS.items()}
    assert found == wanted


def test_the_people_each_synth_is_shared_with_are_those_the_rehearsal_expects(upgraded):
    database, _lines = upgraded
    grants = database.rows("agent_instance_grants")
    found = {name: {row["user_id"] for row in grants if row["instance_id"] == name} for name in live()}
    assert found == {name: set(agent.expect.people) for name, agent in live().items()}


def test_each_pending_change_ends_as_the_rehearsal_expects(upgraded):
    database, _lines = upgraded
    phases = {row["instance_id"]: row["phase"] for row in database.rows("agent_lifecycle_operations")}
    assert phases == {name: PHASES[agent.expect.pending] for name, agent in AGENTS.items() if agent.pending is not None}


def test_participants_are_those_the_rehearsal_expects(upgraded):
    database, _lines = upgraded
    found = {}
    for row in database.rows("agent_conversation_participants"):
        found.setdefault(row["thread_id"], set()).add(row["user_id"])
    wanted = {label: set(participants(conversation)) for label, (_name, conversation) in conversations().items() if participants(conversation)}
    assert found == wanted


def test_the_migration_logs_the_line_the_rehearsal_expects(upgraded):
    _database, lines = upgraded
    assert [line for line in lines if line.startswith("agents: upgrade to synths applied")] == [migration_line()]


def test_an_installation_without_agents_logs_the_line_of_no_synths(tmp_path):
    database = Database("sqlite", f"sqlite+aiosqlite:///{tmp_path / 'empty.db'}")
    database.upgrade(PREVIOUS)
    with operator_lines() as lines:
        database.upgrade(MIGRATION)
    assert [line for line in lines if line.startswith("agents: upgrade to synths applied")] == [migration_line({})]


def test_status_counts_follow_the_expected_synths():
    counts = expected_status_counts()
    assert sum(counts[status] for status in ("provisioning", "active", "suspended", "deleted")) == len(AGENTS)
    assert counts["private"] + counts["shared"] == len(live())
    assert all(level <= ALL for agent in AGENTS.values() for level in agent.grant_rows().values())


OLDER = {"thread_id": "t", "kind": "conversation"}


@pytest.mark.parametrize(
    ("before", "after", "problem"),
    [
        (OLDER, {**OLDER, "begun_alone": None}, False),
        (OLDER, {**OLDER, "begun_alone": True}, True),
        (OLDER, {**OLDER, "something_else": None}, True),
        # An older release that has the column already: it is compared like every other.
        ({**OLDER, "begun_alone": None}, {**OLDER, "begun_alone": None}, False),
    ],
)
def test_a_column_the_upgrade_adds_empty_does_not_change_a_saved_row(before, after, problem):
    saved, current = {"agent_conversations": [before]}, {"agent_conversations": [after]}
    assert bool(row_problems(saved, current, ["agent_conversations"])) is problem


def test_upgrade_requires_exact_initial_positions_and_preserves_existing_participants():
    table = "agent_conversation_participants"
    old = {"thread_id": "chat", "user_id": "reader"}
    first = dict(old, participation_id=None, seen_message_seq=0, colleague_version=0)

    def compare(before, after, *, upgrading=True):
        return row_problems({table: [before]}, {table: [after]}, [table], upgrading=upgrading)

    assert not compare(old, first)
    assert not compare(old, old, upgrading=False)
    assert compare(old, first, upgrading=False)
    assert compare(old, old)
    for key, value in (("user_id", "other"), ("participation_id", "new"), ("seen_message_seq", 1), ("colleague_version", 1), ("unexpected", None)):
        changed = first | {key: value}
        assert compare(old, changed)
        assert compare(changed, first)
        assert not compare(changed, changed)
