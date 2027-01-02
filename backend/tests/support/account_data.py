"""A small company in a really migrated database, so that a deletion can really be carried out.

Ann leaves and Ben stays. Tables whose rows need sense are filled by hand; every
other table gets one row for each person, conversation, synth and Space it can
name, so a new table is part of the deletion without being added here.
"""

from __future__ import annotations

import datetime
import itertools
import json
import uuid
from collections import defaultdict
from dataclasses import dataclass

import sqlalchemy as sa

# Who uses what. t-old was deleted earlier and has no row in threads_meta any more.
# t-last was begun by Ben, who left it. t-job is an assignment of the shared synth.
CHATS = {"t-ann": {"ann"}, "t-own": {"ann"}, "t-last": {"ann"}, "t-old": {"ann"}, "t-both": {"ann", "ben"}, "t-job": {"ann", "ben"}, "t-ben": {"ben"}}
SYNTHS = {"s-ann": {"ann"}, "s-team": {"ann", "ben"}, "s-ben": {"ben"}}
# Under which instance id the memory of a deleted one was noted: a memory's name takes no other kind of id.
KEPT = {"s-ann": "a" * 32, "s-ben": "e" * 32}
# u-* are the people's own. The files of u-ann are proved gone; those of p-ann are not yet.
SPACES = {"p-ann": {"ann"}, "u-ann": {"ann"}, "p-team": {"ann", "ben"}, "p-company": {"ann", "ben"}, "p-ben": {"ben"}, "u-ben": {"ben"}}
PEOPLE = ("ann", "ben")
PERSON_COLUMNS = {"user_id", "owner_user_id", "owner_id", "requester_id", "actor_id", "creator_id", "recipient_id", "author_id", "custodian_id", "subject_id", "saved_by", "published_by", "connected_by"}
# Part of another table's row, though no foreign key says so.
PARTS = {"completed_run_snapshots": ("run_id", "runs", "run_id"), "run_model_answers": ("run_id", "runs", "run_id")}
WORDS = "private words"
NOW = datetime.datetime(2030, 1, 1, tzinfo=datetime.UTC)


@dataclass
class Made:
    """One row: what it holds, who may use it, and the person it names."""

    values: dict
    users: set
    person: str | None = None


class Company:
    def __init__(self, connection, *, not_filled=(), tables=None):
        self.connection = connection
        # Reading the tables takes a second, so whoever looks often passes them on.
        self.tables = tables or sa.MetaData()
        if tables is None:
            self.tables.reflect(connection)
        self.made: dict[str, list[Made]] = defaultdict(list)
        self._number = itertools.count(1)
        self._not_filled = set(not_filled)

    def add(self, table, users, person=None, **values):
        here = self.tables.tables[table]
        if table == "human_input_requests":
            # An assignment has one open question at a time.
            values["state"] = "closed"
        for column in here.columns:
            if column.name not in values and not column.nullable and column.computed is None:
                values[column.name] = self._value(column)
        self.connection.execute(here.insert().values(**values))
        self.made[table].append(Made(values, set(users), person))

    def _value(self, column):
        number, kind = next(self._number), column.type
        if isinstance(kind, sa.JSON):
            return {}
        if isinstance(kind, sa.Boolean):
            return False
        if isinstance(kind, (sa.DateTime, sa.Date)):
            return NOW
        if isinstance(kind, (sa.Integer, sa.Numeric, sa.Float)):
            return number
        if isinstance(kind, sa.Uuid):
            return uuid.UUID(int=number)
        if isinstance(kind, (sa.LargeBinary, sa.types.NullType)):
            return b"x%d" % number
        return f"x{number}"

    def fill(self):
        self._by_hand()
        for table in sorted(self.tables.sorted_tables, key=lambda table: table.name in PARTS):
            if table.name not in self.made and table.name not in self._not_filled:
                self._one_for_each(table)

    def _by_hand(self):
        add = self.add
        for person in PEOPLE:
            add("users", {person}, person, id=person, email=f"{person}@example.com", display_name=WORDS, display_name_search=WORDS, password_hash=WORDS, system_role="user", last_sign_in_at=NOW, token_version=0)
            for when, still in (("ended", 1.0), ("live", 9_999_999_999.0)):
                add("extension_execution_leases", {person}, person, namespace="n", resource_id=f"{when}-{person}", user_id=person, expires_at=still)
        add("teams", PEOPLE, id="operations", name="Operations")
        add("team_question_periods", PEOPLE, id="period", team_id="operations", is_current=True)
        for person in PEOPLE:
            add("team_questions", PEOPLE, id=person, period_id="period", words="Do we need another box?", deadline=NOW + datetime.timedelta(days=1))
            add("team_question_claims", {person}, person, user_id=person, question_id=person, retry_key="one")
            add("team_work_permissions", {person}, person, user_id=person, team_id="operations")
            add("team_response_claims", {person}, person, user_id=person, question_id=person)
            add("team_responses", PEOPLE, question_id=person, responder=person, reply="Ready")
            add("team_tasks", PEOPLE, team_id="operations", question_id=person, setter=person, run_at=NOW + datetime.timedelta(days=1))
            add("team_stays", {person}, person, team_id="operations", user_id=person, role="member", left_at=NOW)
            add("team_stays", {person}, person, team_id="operations", user_id=person, role="manager")
        # rev-old: used by nobody any more. rev-next: a change of the shared synth that is not finished.
        for revision, person in (("rev-ann", "ann"), ("rev-old", "ann"), ("rev-team", "ann"), ("rev-next", "ann"), ("rev-ben", "ben")):
            add("agent_definition_revisions", {person}, person, revision=revision, owner_id=person, config={"name": "x"}, soul=WORDS)
        for space, users in SPACES.items():
            own = space.startswith("u-")
            custody = {"custody_kind": "personal", "custodian_kind": "human", "custodian_id": space[2:]} if own else {"custody_kind": "company"}
            add("storage_spaces", users, id=space, backing_handle="h-" + space, name=WORDS, mode="native", status="deleted" if "ann" in space else "active", generation=1, **custody)
            if space != "u-ann":
                add("storage_space_backings", users, backing_handle="h-" + space, space_id=space, slot_id=space, filesystem_uuid=space)
            add("storage_space_file_operations", users, "ann", space_id=space, operation_id="put", actor_kind="human", actor_id="ann", generation=1, phase="complete", request={"action": "put", "path": WORDS}, result={"path": WORDS})
            add(
                "storage_space_file_operations",
                users,
                space_id=space,
                operation_id="release",
                actor_kind="nonhuman",
                actor_id="host:space-release",
                generation=1,
                phase="complete",
                request={"action": "host-release"},
                result={"outcome": "reclaimed"},
            )
            add("storage_space_events", users, "ann", space_id=space, generation=1, action="rename", actor_kind="human", actor_id="ann", details={"name": WORDS})
            add("storage_space_events", users, "ann", space_id=space, generation=2, action="delete", actor_kind="human", actor_id="ann", details={"retained_backups": False})
            add("hm_storage_feature_links", users, namespace="n", key=space, space_id=space)
            for person in users & {space[2:]} if own else ():
                add("storage_space_grants", users, person, space_id=space, principal_kind="human", subject_id=person, permissions=1)
        add("storage_space_grants", {"ann", "ben"}, "ann", space_id="p-company", principal_kind="human", subject_id="ann", permissions=1)
        add("storage_space_grants", {"ann", "ben"}, "ben", space_id="p-company", principal_kind="human", subject_id="ben", permissions=1)
        for synth, users in SYNTHS.items():
            own = synth[2:] if synth != "s-team" else "ann"
            revision = "rev-" + synth[2:]
            gone = synth == "s-ann"
            add(
                "agent_instances",
                users,
                id=synth,
                principal_id="agent:" + synth,
                name=WORDS,
                owner_id=own,
                creator_id=own,
                definition_revision=revision,
                home_id="p-" + synth[2:],
                status="deleted" if gone else "active",
                generation=1,
                creation_id=synth,
                creation_request={"brief": WORDS},
                sharing="shared" if synth == "s-team" else "private",
                owner_set_how="created",
            )
            # Noted for a private synth only, under the account that had it.
            if synth != "s-team":
                add("instance_memory_names_left", users, instance_id=KEPT[synth], epoch=2, account_id=own)
            work = {"instance_id": synth, "creator_id": own, "definition_revision": revision, "assignment_revision": 1, "revision": 1, "priority": "normal", "responsibility": WORDS, "sources": [WORDS]}
            texts = dict.fromkeys(("objective", "success_criteria", "progress", "next_action"), WORDS)
            done = {"outcome_id": "o", "outcome_assignment_revision": 1, "outcome": {"text": WORDS}}
            add("agent_work", users, own, id="w-done-" + synth, status="completed", review_required=True, review_state="accepted", review={"text": WORDS}, **work, **texts, **done)
            add("agent_work", users, own, id="w-told-" + synth, status="completed", review_required=False, review_state="reported", **work, **texts, **done)
            add("agent_work", users, own, id="w-open-" + synth, status="blocked", review_required=False, review_state="none", blocker={"text": WORDS}, **work, **texts)
        add("agent_instance_grants", {"ann", "ben"}, "ben", instance_id="s-team", user_id="ben", shared_by="ann")
        add("agent_lifecycle_operations", {"ann", "ben"}, instance_id="s-team", home_id="p-team", operation_id="adopt", phase="pending", request={"definition_revision": "rev-next"}, actor_id="ann")
        for chat, users in CHATS.items():
            for person in users:
                # Only the person sees their task, also one that writes to a conversation with others.
                name = f"{chat}-{person}"
                add("scheduled_tasks", {person}, person, id=name, user_id=person, thread_id=chat)
                add("scheduled_task_runs", {person}, id=name, task_id=name)
                add("scheduled_task_pieces", {person}, occurrence_id=name, task_id=name, pressed_by=person, detail={"file": WORDS})
            begun_by = "ben" if chat in ("t-ben", "t-last") else "ann"
            if chat != "t-old":
                add("threads_meta", users, begun_by, thread_id=chat, user_id=begun_by, display_name=WORDS)
            if chat == "t-ann":
                continue
            kind = "assignment" if chat == "t-job" else "conversation"
            synth = "s-ben" if chat == "t-ben" else "s-team"
            add("agent_conversations", users, begun_by, thread_id=chat, instance_id=synth, requester_id=begun_by, kind=kind, creation_id=chat, work_id="w-open-s-team" if kind == "assignment" else None)
            # A synth learns from its own conversations only.
            add("agent_instance_memory_marks", users, instance_id=synth, thread_id=chat)
            for person in {begun_by} if chat == "t-job" else users | {begun_by}:
                add("agent_conversation_participants", users, person, thread_id=chat, user_id=person, left_at=NOW if chat == "t-last" and person == "ben" else None)

    def _one_for_each(self, table):
        """One row for each person with each conversation, synth, Space and parent they share."""
        axes, columns = [], set(table.columns.keys())
        leads = {column.name: key.column for column in table.columns for key in column.foreign_keys if not column.nullable}
        for rule in table.foreign_key_constraints:
            if len(rule.elements) > 1:
                pairs = [(key.parent.name, key.column.name) for key in rule.elements]
                axes.append([({here: row.values[there] for here, there in pairs}, row.users) for row in self.made[rule.referred_table.name]])
                columns -= {here for here, _there in pairs}
        for column, named in leads.items():
            if column not in columns:
                continue
            if named.table.name == "agent_definition_revisions":
                axes.append([({column: "rev-" + synth[2:]}, users) for synth, users in SYNTHS.items()])
            elif column not in ("thread_id", "instance_id", "agent_instance_id", "space_id", *PERSON_COLUMNS):
                axes.append([({column: row.values[named.name]}, row.users) for row in self.made[named.table.name]])
        if table.name in PARTS:
            column, parent, key = PARTS[table.name]
            axes.append([({column: row.values[key]}, row.users) for row in self.made[parent]])
            columns.discard("thread_id")
        named = sorted(columns & PERSON_COLUMNS)
        if "thread_id" in columns:
            # A chat that was deleted leaves only rows that also name the person behind.
            left = named and "threads_meta" not in {key.table.name for key in leads.values()}
            axes.append([({"thread_id": chat}, users) for chat, users in CHATS.items() if left or chat != "t-old"])
        if table.name == "store":
            axes.append([({"key": chat}, users) for chat, users in CHATS.items() if chat != "t-old"])
        for column in columns & {"instance_id", "agent_instance_id"}:
            axes.append([({column: synth}, users) for synth, users in SYNTHS.items()])
        if "space_id" in columns:
            axes.append([({"space_id": space}, users) for space, users in SPACES.items()])
        for chosen in itertools.product(*axes):
            sets = [users for _values, users in chosen]
            if any(users != sets[0] for users in sets):
                continue
            values = {name: value for part, _users in chosen for name, value in part.items()}
            for person in PEOPLE if named else (None,):
                if person is None or not sets or person in sets[0]:
                    self.add(table.name, sets[0] if sets else {person} - {None}, person, **values, **dict.fromkeys(named, person))

    def read(self) -> dict[tuple, dict]:
        """Every row of every table, by its key."""
        found = {}
        for table in self.tables.sorted_tables:
            for row in self.connection.execute(sa.select(table)).mappings():
                found[self.key(table.name, row)] = {name: json.dumps(value, default=str, sort_keys=True) for name, value in row.items()}
        return found

    def key(self, table, row) -> tuple:
        columns = self.tables.tables[table].primary_key.columns.keys() or self.tables.tables[table].columns.keys()
        return (table, *(str(row[column]) for column in columns))
