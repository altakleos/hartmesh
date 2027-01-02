"""Every table, column and folder is decided before an account can be deleted.

The tables come from the models and from databases Alembic really migrated, with
the tables the checkpointer, the store and the message search make for
themselves. The folders come from a Gateway that really wrote them.
"""

from __future__ import annotations

import ast
import asyncio
import io
import os
import re
import uuid
import zipfile
from collections import Counter
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

import pytest
import sqlalchemy as sa
from _agent_e2e_helpers import build_single_tool_call_model
from alembic import command
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from support.account_data import CHATS, SPACES, SYNTHS, WORDS, Company
from support.postgres import asyncpg_test_url

import deerflow.persistence.models  # noqa: F401 -- fills Base.metadata
from app.gateway.account_data.register import ELSEWHERE, FOLDERS, SPACE_FOLDERS, TABLES, Decision, Folder, Gone, Whose
from app.gateway.account_data.selection import allowed, order, rows, statements
from deerflow.persistence import bootstrap
from deerflow.persistence.base import Base

BACKEND = Path(__file__).resolve().parents[1]
REGISTER = "app/gateway/account_data/register.py"
HOW = f"Decide in {REGISTER} what happens to it when the person's account is deleted; its docstring says how. In doubt it stays."

ENTRIES = {entry.name: entry for entry in TABLES}


# --- what there is ----------------------------------------------------------------


def _tables_of_the_models() -> dict[str, list[str]]:
    return {table.name: list(table.columns.keys()) for table in Base.metadata.tables.values()}


class Database:
    def __init__(self, dialect, url, langgraph_url):
        self.dialect, self.url, self.langgraph_url = dialect, url, langgraph_url
        self.engine = create_async_engine(url, poolclass=NullPool)

    def run(self, work):
        async def body():
            async with self.engine.begin() as connection:
                return await connection.run_sync(work)

        return asyncio.run(body())

    def try_out(self, work):
        """Run *work* with the rules between tables in force, and take everything back."""

        async def body():
            async with self.engine.connect() as connection:
                if self.dialect == "sqlite":
                    await connection.exec_driver_sql("PRAGMA foreign_keys=ON")
                try:
                    return await connection.run_sync(work)
                finally:
                    await connection.rollback()

        return asyncio.run(body())

    def fill(self):
        """Everything the product itself creates in its database, made the way it makes it."""

        def not_kept(connection, _record):
            # The file is thrown away, so nothing need wait for the disk.
            cursor = connection.cursor()
            cursor.execute("PRAGMA synchronous=OFF")
            cursor.close()

        if self.dialect == "sqlite":
            sa.event.listen(sa.pool.Pool, "connect", not_kept)
        try:
            command.upgrade(bootstrap._get_alembic_config(self.engine), "head")
        finally:
            if self.dialect == "sqlite":
                sa.event.remove(sa.pool.Pool, "connect", not_kept)

        async def others():
            from deerflow.config.checkpointer_config import CheckpointerConfig
            from deerflow.runtime.checkpointer.async_provider import _async_checkpointer
            from deerflow.runtime.store.async_provider import _async_store

            config = CheckpointerConfig(type=self.dialect.removesuffix("ql"), connection_string=self.langgraph_url)
            async with _async_checkpointer(config), _async_store(config):
                pass
            if self.dialect == "postgresql":
                from hartmesh_message_search.schema import prepare

                assert await prepare(async_sessionmaker(self.engine))

        asyncio.run(others())

    def tables(self) -> dict[str, list[str]]:
        def read(connection):
            inspector = sa.inspect(connection)
            return {table: [column["name"] for column in inspector.get_columns(table)] for table in inspector.get_table_names()}

        return self.run(read)


@pytest.fixture(scope="module", params=["sqlite", "postgresql"])
def database(request, tmp_path_factory):
    if request.param == "sqlite":
        path = tmp_path_factory.mktemp("register") / "all.db"
        made = Database("sqlite", f"sqlite+aiosqlite:///{path}", str(path))
        made.fill()
        yield made
        return
    with _postgres() as made:
        made.fill()
        yield made


@contextmanager
def _postgres(template: Database | None = None):
    """An own database on the test server, empty or a copy of *template*."""
    uri = os.environ.get("TEST_POSTGRES_URI")
    if not uri:
        pytest.skip("requires TEST_POSTGRES_URI (the tables PostgreSQL alone has)")
    name = "register_" + uuid.uuid4().hex
    server = sa.engine.make_url(asyncpg_test_url(uri))

    def admin(statement):
        async def body():
            engine = create_async_engine(server, poolclass=NullPool, isolation_level="AUTOCOMMIT")
            async with engine.connect() as connection:
                await connection.execute(sa.text(statement))

        asyncio.run(body())

    admin(f'CREATE DATABASE "{name}"' + (f' TEMPLATE "{template.engine.url.database}"' if template else ""))
    with pytest.MonkeyPatch.context() as patched:
        patched.syspath_prepend(str(BACKEND / "extensions/sources/hartmesh-message-search"))
        try:
            here = server.set(database=name)
            # The second driver reads the address as the server gave it: it knows "sslmode", not "ssl".
            plain = sa.engine.make_url(uri).set(drivername="postgresql", database=name)
            yield Database("postgresql", here.render_as_string(hide_password=False), plain.render_as_string(hide_password=False))
        finally:
            admin(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


# --- every table and every column ---------------------------------------------------


def _check(found: dict[str, list[str]]) -> None:
    for table, columns in sorted(found.items()):
        assert table in ENTRIES, f"Nobody has decided about the table {table!r}. {HOW}"
        listed = {column for column, _decision in ENTRIES[table].columns()}
        missing = [column for column in columns if column not in listed]
        assert not missing, f"Nobody has decided about {', '.join(missing)} in the table {table!r}. List it there as people, removed, handed_over or plain. {HOW}"


def test_every_table_and_column_of_the_models_is_decided():
    _check(_tables_of_the_models())


def test_every_table_and_column_of_a_migrated_database_is_decided(database):
    _check(database.tables())


def test_the_register_lists_nothing_that_is_not_there(database):
    here = database.tables()
    expected = {entry.name for entry in TABLES if entry.only_on in (None, database.dialect)}
    assert expected == set(here), f"In {REGISTER} but not in the database, or for the wrong one: {sorted(expected ^ set(here))}"
    for entry in TABLES:
        if entry.name not in here:
            continue
        unknown = ({column for column, _decision in entry.columns()} | set(entry.found)) - set(here[entry.name])
        assert not unknown, f"{entry.name} has no column {', '.join(sorted(unknown))}. Take it out of {REGISTER}, or correct its name."


def test_every_table_and_column_is_decided_once():
    twice = [name for name, count in Counter(entry.name for entry in TABLES).items() if count > 1]
    assert not twice, f"Decided more than once in {REGISTER}: {', '.join(twice)}. Keep one."
    for entry in TABLES:
        twice = [column for column, count in Counter(column for column, _decision in entry.columns()).items() if count > 1]
        assert not twice, f"{entry.name} lists {', '.join(twice)} more than once in {REGISTER}. Keep one."


def test_a_decision_says_why_and_how_its_rows_are_found():
    for entry in TABLES:
        assert entry.why, f"{entry.name} has no reason in {REGISTER}. Say why."
        acts = entry.decision in (Decision.GOES, Decision.NAME_REMOVED)
        assert bool(entry.found) == acts, f"{entry.name}: a table that goes or loses names says in 'found' which rows are meant; one that stays has no 'found'."
        assert bool(entry.removed) == (entry.decision is Decision.NAME_REMOVED), f"{entry.name}: 'removed' belongs to '{Decision.NAME_REMOVED}', and that needs it."
        for whose in entry.found.values():
            if not isinstance(whose, Whose):
                parent, column = whose.split(".")
                assert ENTRIES[parent].found, f"{entry.name} is found through {parent}, but nothing says which rows of {parent} are meant."
                assert column in _tables_of_the_models()[parent]
    for folder in (*FOLDERS, *SPACE_FOLDERS, *ELSEWHERE):
        acts = folder.decision in (Decision.GOES, Decision.THEIR_PART)
        assert folder.why and (folder.whose is not None) == acts, f"{folder.path} needs a reason, and says whose it is when it or a part of it goes."


# What nothing in the files says; the reason in the register says how to find the part.
FOUND_IN_ANOTHER_WAY = {"blobs", "exports", "openviking"}


def test_a_place_several_people_share_says_how_the_owner_is_found():
    for folder in FOLDERS:
        if folder.whose and "{" not in folder.path and folder.path not in FOUND_IN_ANOTHER_WAY:
            assert folder.inside, f"{folder.path} can belong to anybody. Say in 'inside' what in the file names the owner, or a deletion takes everybody's."


def test_what_leads_to_other_files_goes_after_them():
    paths = {folder.path for folder in (*FOLDERS, *SPACE_FOLDERS)}
    for folder in FOLDERS:
        assert set(folder.after) <= paths, f"{folder.path} waits for a folder that is not in {REGISTER}."
    waiting = next(folder for folder in FOLDERS if folder.path == "queued-inputs/*.json")
    assert {path for path in paths if "queued-input-" in path} | {"users/{person}/threads/{thread}"} == set(waiting.after)


# Found by the person although the row also names a conversation: only this person
# uses the row, so it goes even from a conversation that stays.
THEIR_OWN_IN_ANY_CONVERSATION = {"feedback", "person_memory_marks", "thread_model_choices", "thread_read_markers", "tool_approvals", "service_questions", "scheduled_tasks", "scheduled_task_events", "channel_conversations"}


def test_what_belongs_to_a_conversation_is_not_found_by_the_person(database):
    for table, columns in database.tables().items():
        if "thread_id" in columns and Whose.PERSON in ENTRIES[table].found.values():
            assert table in THEIR_OWN_IN_ANY_CONVERSATION, (
                f"{table} has a conversation, and {REGISTER} finds its rows by the person. Others may be in that conversation. "
                "Find the rows by the conversation. If really nobody else uses them, add the table to THEIR_OWN_IN_ANY_CONVERSATION in this test."
            )


def test_nothing_that_stays_points_at_a_row_that_goes(database):
    def read(connection):
        inspector = sa.inspect(connection)
        return [(table, key) for table in inspector.get_table_names() for key in inspector.get_foreign_keys(table)]

    for table, key in database.run(read):
        parent = ENTRIES[key["referred_table"]]
        if parent.decision is Decision.GOES and key["options"].get("ondelete") not in ("CASCADE", "SET NULL"):
            led_elsewhere = set(key["constrained_columns"]) <= set(ENTRIES[table].removed)
            assert ENTRIES[table].decision is Decision.GOES or led_elsewhere, f"Rows of {table} stay but point at {parent.name}, which goes; the database will refuse. Decide both together in {REGISTER}."


# --- which rows are meant -------------------------------------------------------------

# A careless caller passes everything there is. Only what is Ann's alone may be meant.
GONE = Gone("ann", thread_ids=tuple(CHATS), synth_ids=tuple(SYNTHS), space_ids=tuple(SPACES))

# (table, a row, whether it is meant). Ann leaves, Ben stays. In t-both and with
# s-team, p-team and the company's Space others still work.
ROWS = (
    ("threads_meta", {"thread_id": "t-ann", "user_id": "ann"}, True),
    ("threads_meta", {"thread_id": "t-both", "user_id": "ann"}, False),
    ("threads_meta", {"thread_id": "t-ben", "user_id": "ben"}, False),
    ("runs", {"run_id": "r-old", "thread_id": "t-old", "user_id": "ann"}, True),
    ("runs", {"run_id": "r-old-ben", "thread_id": "t-old", "user_id": "ben"}, False),
    ("mcp_tasks", {"id": "2", "thread_id": "t-old", "user_id": "ann"}, True),
    ("subagent_batches", {"id": "b-old", "thread_id": "t-old", "user_id": "ann"}, True),
    ("subagent_batch_items", {"id": "i-old", "batch_id": "b-old"}, True),
    ("channel_thread_bindings", {"key": "b", "thread_id": "t-old", "user_id": "ann"}, True),
    ("extension_execution_leases", {"resource_id": "ended", "user_id": "ann", "expires_at": 1.0}, True),
    ("extension_execution_leases", {"resource_id": "live", "user_id": "ann", "expires_at": 9_999_999_999.0}, False),
    ("extension_execution_leases", {"resource_id": "ended", "user_id": "ben", "expires_at": 1.0}, False),
    ("agent_instance_grants", {"instance_id": "s-team", "user_id": "ben"}, False),
    ("runs", {"run_id": "r-ann", "thread_id": "t-ann", "user_id": "ann"}, True),
    ("runs", {"run_id": "r-both", "thread_id": "t-both", "user_id": "ann"}, False),
    ("run_events", {"thread_id": "t-ann", "user_id": "ann"}, True),
    ("run_events", {"thread_id": "t-both", "user_id": "ann"}, False),
    ("run_model_answers", {"id": "1", "run_id": "r-ann", "user_id": "ann"}, True),
    ("run_model_answers", {"id": "2", "run_id": "r-both", "user_id": "ann"}, False),
    ("completed_run_snapshots", {"snapshot_ref": "1", "run_id": "r-both"}, False),
    ("mcp_tasks", {"id": "1", "thread_id": "t-both", "user_id": "ann"}, False),
    ("subagent_batches", {"id": "b-ann", "thread_id": "t-ann", "user_id": "ann"}, True),
    ("subagent_batches", {"id": "b-both", "thread_id": "t-both", "user_id": "ann"}, False),
    ("subagent_batch_items", {"id": "i-ann", "batch_id": "b-ann"}, True),
    ("subagent_batch_items", {"id": "i-both", "batch_id": "b-both"}, False),
    ("subagent_batch_dependencies", {"item_id": "i-ann", "prerequisite_id": "i-ann"}, True),
    ("subagent_batch_dependencies", {"item_id": "i-both", "prerequisite_id": "i-both"}, False),
    ("checkpoints", {"thread_id": "t-ann"}, True),
    ("checkpoints", {"thread_id": "t-both"}, False),
    ("store", {"prefix": "threads", "key": "t-both"}, False),
    ("thread_shares", {"share_id": "l-both", "thread_id": "t-both", "owner_id": "ann"}, False),
    ("share_artifacts", {"share_id": "l-both", "path": "a"}, False),
    ("channel_thread_bindings", {"key": "a", "thread_id": "t-both", "user_id": "ann"}, False),
    ("agent_conversation_participants", {"thread_id": "t-both", "user_id": "ann"}, False),
    ("agent_conversation_participants", {"thread_id": "t-both", "user_id": "ben", "added_by": "ann"}, False),
    ("agent_conversations", {"thread_id": "t-ann", "requester_id": "ann"}, False),
    ("thread_model_choices", {"user_id": "ann", "thread_id": "t-both"}, True),
    ("thread_model_choices", {"user_id": "ben", "thread_id": "t-both"}, False),
    ("thread_read_markers", {"user_id": "ann", "thread_id": "t-both"}, True),
    ("thread_read_markers", {"user_id": "ben", "thread_id": "t-both"}, False),
    ("feedback", {"feedback_id": "1", "user_id": "ben", "thread_id": "t-both"}, False),
    ("service_questions", {"id": "1", "requester_id": "ben", "thread_id": "t-both"}, False),
    ("users", {"id": "ann"}, True),
    ("users", {"id": "ben"}, False),
    ("agent_instances", {"id": "s-ann", "owner_id": "ann", "creator_id": "ann", "sharing": "private", "home_id": "p-ann"}, True),
    ("agent_instances", {"id": "s-team", "owner_id": "ann", "creator_id": "ann", "sharing": "shared", "home_id": "p-team"}, False),
    ("agent_instances", {"id": "s-ben", "owner_id": "ben", "creator_id": "ann", "sharing": "private", "home_id": "p-ben"}, False),
    ("agent_instance_memory", {"instance_id": "s-ann"}, True),
    ("agent_instance_memory", {"instance_id": "s-team"}, False),
    ("memory_items", {"n": 1, "id": "1", "instance_id": "", "user_id": "ann"}, True),
    ("memory_items", {"n": 2, "id": "2", "instance_id": "", "user_id": "ben"}, False),
    ("memory_items", {"n": 3, "id": "3", "instance_id": "s-ann", "user_id": ""}, True),
    ("memory_items", {"n": 4, "id": "4", "instance_id": "s-team", "user_id": ""}, False),
    ("memory_items", {"n": 5, "id": "5", "instance_id": "s-team", "user_id": "ann"}, True),
    ("memory_items", {"n": 6, "id": "6", "instance_id": "s-team", "user_id": "ben"}, False),
    ("memory_item_vectors", {"n": 1}, True),
    ("memory_item_vectors", {"n": 2}, False),
    ("memory_item_vectors", {"n": 3}, True),
    ("memory_item_vectors", {"n": 4}, False),
    ("memory_item_vectors", {"n": 5}, True),
    ("memory_item_vectors", {"n": 6}, False),
    ("person_memory_marks", {"user_id": "ann", "thread_id": "t-both"}, True),
    ("person_memory_marks", {"user_id": "ben", "thread_id": "t-both"}, False),
    ("instance_memory_names_left", {"account_id": "ann", "instance_id": "s-ann"}, True),
    ("instance_memory_names_left", {"account_id": "ben", "instance_id": "s-ben"}, False),
    ("agent_instance_memory_marks", {"instance_id": "s-ann", "thread_id": "t-new"}, True),
    ("agent_instance_memory_marks", {"instance_id": "s-team", "thread_id": "t-ann"}, True),
    ("agent_instance_memory_marks", {"instance_id": "s-team", "thread_id": "t-both"}, False),
    ("agent_instance_grants", {"instance_id": "s-team", "user_id": "ann"}, True),
    ("agent_instance_grants", {"instance_id": "s-team", "user_id": "ben", "shared_by": "ann"}, False),
    ("agent_definition_revisions", {"revision": "2", "owner_id": "ben"}, False),
    ("agent_configuration_proposals", {"id": "1", "instance_id": "s-team", "author_id": "ann", "requester_id": "ann"}, False),
    ("agent_work", {"id": "w-ann", "instance_id": "s-ann", "creator_id": "ann"}, True),
    ("agent_work", {"id": "w-team", "instance_id": "s-team", "creator_id": "ann"}, False),
    ("agent_work_attempts", {"id": "a-ann", "work_id": "w-ann", "requester_id": "ann"}, True),
    ("agent_work_attempts", {"id": "a-team", "work_id": "w-team", "requester_id": "ann"}, False),
    ("agent_work_events", {"id": "1", "instance_id": "s-team", "work_id": "w-team", "actor_id": "ann"}, False),
    ("human_input_requests", {"id": "h-ann", "instance_id": "s-ann", "recipient_id": "ann"}, True),
    ("human_input_requests", {"id": "h-team", "instance_id": "s-team", "work_id": "w-team", "recipient_id": "ann"}, False),
    ("human_input_responses", {"id": "1", "request_id": "h-team", "actor_id": "ann"}, False),
    ("human_input_events", {"id": "1", "instance_id": "s-team", "request_id": "h-team", "actor_id": "ann"}, False),
    ("human_input_reads", {"request_id": "h-team", "actor_id": "ann"}, True),
    ("human_input_reads", {"request_id": "h-team", "actor_id": "ben"}, False),
    ("agent_instance_jobs", {"instance_id": "s-ann"}, True),
    ("agent_instance_jobs", {"instance_id": "s-team"}, False),
    ("synth_library_entries", {"instance_id": "s-team", "path": "a", "saved_by": "ann"}, False),
    ("service_connections", {"id": "c-ann", "owner_user_id": "ann", "connected_by": "ann"}, True),
    ("service_connections", {"id": "c-all", "owner_user_id": None, "connected_by": "ann"}, False),
    ("service_connections", {"id": "c-ben", "owner_user_id": "ben", "connected_by": "ben"}, False),
    ("synth_connection_grants", {"agent_instance_id": "s-team", "connection_id": "c-ann", "user_id": "ann"}, True),
    ("synth_connection_grants", {"agent_instance_id": "s-team", "connection_id": "c-ben", "user_id": "ben"}, False),
    ("storage_spaces", {"id": "p-ann", "custody_kind": "company", "status": "active", "mode": "native"}, True),
    ("storage_spaces", {"id": "u-ann", "custody_kind": "personal", "custodian_kind": "human", "custodian_id": "ann", "status": "deleted", "mode": "native"}, True),
    ("storage_spaces", {"id": "u-ben", "custody_kind": "personal", "custodian_kind": "human", "custodian_id": "ben", "status": "deleted", "mode": "native"}, False),
    ("storage_spaces", {"id": "p-team", "custody_kind": "company", "status": "active", "mode": "native"}, False),
    ("storage_spaces", {"id": "p-company", "custody_kind": "company", "status": "active", "mode": "native"}, False),
    ("storage_space_backings", {"backing_handle": "h-ann", "space_id": "p-ann"}, False),
    ("storage_space_grants", {"space_id": "p-team", "principal_kind": "human", "subject_id": "ann"}, True),
    ("storage_space_grants", {"space_id": "p-team", "principal_kind": "human", "subject_id": "ben"}, False),
    ("storage_space_file_operations", {"space_id": "p-company", "operation_id": "1", "actor_id": "ann"}, False),
    ("storage_space_events", {"space_id": "p-ann", "generation": 1, "actor_id": "ann", "action": "delete"}, False),
    ("storage_space_events", {"space_id": "p-ann", "generation": 2, "actor_id": "ann", "action": "rename"}, True),
    ("storage_space_events", {"space_id": "p-team", "generation": 2, "actor_id": "ann", "action": "rename"}, False),
    ("hm_storage_feature_links", {"namespace": "hm.my-files", "key": "human:ann", "space_id": "u-ann"}, True),
    ("hm_storage_feature_links", {"namespace": "hm.synth", "key": "s-ann", "space_id": "p-ann"}, False),
    ("hm_storage_feature_links", {"namespace": "hm.shared", "key": "company", "space_id": "p-company"}, False),
    ("shared_publications", {"publication_id": "1", "published_by": "ann", "from_thread_id": "t-ann"}, False),
    ("channel_connections", {"id": "k-ann", "owner_user_id": "ann"}, True),
    ("channel_connections", {"id": "k-ben", "owner_user_id": "ben"}, False),
    ("channel_credentials", {"connection_id": "k-ann"}, True),
    ("channel_credentials", {"connection_id": "k-ben"}, False),
    ("telegram_bot_links", {"id": "g-ann", "owner_user_id": "ann"}, True),
    ("telegram_bot_links", {"id": "g-ben", "owner_user_id": "ben"}, False),
    ("telegram_callbacks", {"id": "1", "link_id": "g-ann"}, True),
    ("telegram_callbacks", {"id": "2", "link_id": "g-ben"}, False),
    ("scheduled_tasks", {"id": "d-ann", "user_id": "ann"}, True),
    ("scheduled_tasks", {"id": "d-ben", "user_id": "ben"}, False),
    ("scheduled_task_runs", {"id": "1", "task_id": "d-ann"}, True),
    ("scheduled_task_runs", {"id": "2", "task_id": "d-ben"}, False),
    ("scheduled_task_details", {"task_id": "d-ann", "instance_id": "s-team"}, True),
    ("scheduled_task_details", {"task_id": "d-ben", "instance_id": "s-team", "given_by": "ann"}, False),
    ("scheduled_task_pieces", {"occurrence_id": "1", "task_id": "d-ann"}, True),
    ("scheduled_task_pieces", {"occurrence_id": "2", "task_id": "d-ben", "pressed_by": "ann"}, False),
    ("scheduled_task_acts", {"instance_id": "s-team", "operation_id": "1", "task_id": "d-ben", "actor_id": "ann"}, True),
    ("scheduled_task_acts", {"instance_id": "s-team", "operation_id": "2", "task_id": "d-ben", "actor_id": "ben"}, False),
    ("projects", {"id": "j-ann", "user_id": "ann"}, True),
    ("projects", {"id": "j-ben", "user_id": "ben"}, False),
    ("provider_keys", {"variable": "1", "changed_by": "ann"}, False),
    ("provider_key_events", {"event_id": "1", "actor_id": "ann"}, False),
    ("disabled_identities", {"issuer": "a", "subject": "ann"}, False),
    ("account_acts", {"id": "1", "account_id": "ann", "actor_id": "ben"}, False),
    ("account_acts", {"id": "2", "account_id": "ben", "actor_id": "ann"}, False),
    ("held_connection_grants", {"instance_id": "s-team", "connection_id": "c-ann", "account_id": "ann"}, True),
    ("held_connection_grants", {"instance_id": "s-team", "connection_id": "c-ben", "account_id": "ben"}, False),
    ("account_returned_work", {"act_id": "1", "account_id": "ann"}, True),
    ("account_returned_work", {"act_id": "2", "account_id": "ben"}, False),
    ("account_work", {"account_id": "ann"}, True),
    ("account_work", {"account_id": "ben"}, False),
    ("password_links", {"id": "1", "account_id": "ann", "made_by_id": "ben"}, True),
    ("password_links", {"id": "2", "account_id": "ben", "made_by_id": "ann"}, False),
    ("administrator_sources", {"account_id": "ann", "source": "here", "by_id": "ben"}, True),
    ("administrator_sources", {"account_id": "ben", "source": "here", "by_id": "ann"}, False),
    ("team_stays", {"team_id": "one", "user_id": "ann", "left_at": None}, True),
    ("team_stays", {"team_id": "one", "user_id": "ben", "left_at": None}, False),
    ("team_question_claims", {"id": "one", "user_id": "ann"}, True),
    ("team_question_claims", {"id": "two", "user_id": "ben"}, False),
    ("team_work_permissions", {"team_id": "one", "user_id": "ann"}, True),
    ("team_work_permissions", {"team_id": "one", "user_id": "ben"}, False),
    ("team_response_claims", {"id": "one", "user_id": "ann"}, True),
    ("team_response_claims", {"id": "two", "user_id": "ben"}, False),
    ("team_responses", {"question_id": "one", "responder": "ann"}, False),
    ("team_tasks", {"id": "one", "setter": "ann"}, False),
)


def test_only_the_rows_nobody_else_uses_are_meant(database):
    def ask(connection):
        # Copies without the rules between tables, so that a row needs only what is asked about.
        for table in ENTRIES:
            if ENTRIES[table].only_on in (None, database.dialect):
                connection.execute(sa.text(f'CREATE TEMPORARY TABLE "{table}" AS SELECT * FROM "{table}" WHERE 1=0' if database.dialect == "postgresql" else f'CREATE TEMPORARY TABLE "{table}" AS SELECT * FROM main."{table}" WHERE 1=0'))
        for table, values, _meant in ROWS:
            connection.execute(sa.table(table, *map(sa.column, values)).insert().values(**values))
        wrong = []
        for table, values, meant in ROWS:
            this = sa.table(table, *map(sa.column, values))
            entry = ENTRIES[table]
            query = sa.select(sa.func.count()).select_from(this).where(rows(entry, GONE) if entry.found else sa.false(), *(this.c[name] == value if value is not None else this.c[name].is_(None) for name, value in values.items()))
            if bool(connection.execute(query).scalar_one()) is not meant:
                wrong.append((table, values, "is meant but not found" if meant else "is found, but others use it or the company keeps it"))
        for table in ENTRIES:
            connection.execute(sa.text(f'DROP TABLE IF EXISTS {"pg_temp" if database.dialect == "postgresql" else "temp"}."{table}"'))
        return wrong

    assert database.run(ask) == []


# --- a deletion that is really carried out ----------------------------------------------

# Filled by the products they belong to, not by people.
NOT_FILLED = {"alembic_version", "checkpoint_migrations", "store_migrations", "team_policy"}


def _company(connection) -> Company:
    """The company of ``support.account_data``. Made-up values need not meet the CHECKs; whatever a deletion writes must."""
    company = Company(connection, not_filled=NOT_FILLED)
    if connection.dialect.name == "sqlite":
        connection.exec_driver_sql("PRAGMA ignore_check_constraints=ON")
        company.fill()
        connection.exec_driver_sql("PRAGMA ignore_check_constraints=OFF")
        return company
    checks = connection.exec_driver_sql("SELECT conrelid::regclass::text, conname, pg_get_constraintdef(oid) FROM pg_constraint WHERE contype = 'c' AND connamespace = 'public'::regnamespace").all()
    for table, name, _rule in checks:
        connection.exec_driver_sql(f'ALTER TABLE {table} DROP CONSTRAINT "{name}"')
    company.fill()
    for table, name, rule in checks:
        connection.exec_driver_sql(f'ALTER TABLE {table} ADD CONSTRAINT "{name}" {rule.removesuffix(" NOT VALID")} NOT VALID')
    return company


def _delete(connection, gone):
    for _table, statement in statements(gone, connection.dialect.name):
        connection.execute(statement)


def _goes(entry, row) -> bool:
    """What the row itself says, without asking the register how it finds its rows."""
    if entry.name == "extension_execution_leases":
        return row.person == "ann" and row.values["expires_at"] < 2
    if entry.name == "agent_definition_revisions":
        return row.values["revision"] in ("rev-ann", "rev-old")
    if entry.name == "hm_storage_feature_links":
        return row.values["space_id"] == "u-ann"
    if entry.name == "agent_conversation_participants":
        return row.person == "ann" and row.users == {"ann"}
    return entry.decision is Decision.GOES and (row.users == {"ann"} or (row.person == "ann" and Whose.PERSON in entry.found.values()))


def test_a_deletion_leaves_nothing_of_the_person_and_everything_of_the_others(database):
    def work(connection):
        company = _company(connection)
        before = company.read()
        _delete(connection, GONE)
        return company, before, company.read()

    company, before, after = database.try_out(work)
    made = {company.key(table, {**dict.fromkeys(company.tables.tables[table].columns.keys()), **row.values}): (ENTRIES[table], row) for table, listed in company.made.items() for row in listed}
    assert set(company.made) == set(database.tables()) - NOT_FILLED
    wanted = {key for key, (entry, row) in made.items() if _goes(entry, row)}
    # A personal item in a shared synth names its owner. The vector has
    # only the item's number, so it must follow that exact item's fate.
    for key in made:
        if key[0] == "memory_item_vectors":
            assert ("memory_items", key[1]) in made
            if ("memory_items", key[1]) in wanted:
                wanted.add(key)
    went = set(before) - set(after)
    assert went == wanted, f"Left behind: {sorted(wanted - went)}. Taken from others: {sorted(went - wanted)}"

    changed = {key for key in set(before) & set(after) if before[key] != after[key]}
    assert changed == (
        {("users", "ann"), ("agent_instances", "s-ann"), ("storage_spaces", "p-ann"), ("storage_spaces", "u-ann"), ("storage_space_file_operations", "u-ann", "put")}
        | {("agent_work", f"w-{state}-s-ann") for state in ("done", "told", "open")}
        | {("storage_space_events", space, "1") for space in ("p-ann", "u-ann")}
    )
    for key in changed:
        assert WORDS not in str(after[key]) and "@example.com" not in str(after[key]), f"{key} still holds the person's words: {after[key]}"
        assert before[key].keys() == after[key].keys()
    # What the emptied rows need to point at holds nothing.
    (added,) = set(after) - set(before)
    assert added[0] == "agent_definition_revisions" and WORDS not in str(after[added])


@pytest.mark.parametrize(
    "names",
    [
        ("synth_connection_grants", "held_connection_grants", "service_connections", "identity_holds"),
        ("service_connections", "scheduled_tasks", "telegram_bot_links", "channel_connections", "identity_holds"),
        ("service_connections", "scheduled_tasks", "channel_connections", "account_returned_work"),
        ("service_connections", "scheduled_tasks", "channel_connections", "identity_holds", "personal_access_tokens", "password_links", "administrator_sources"),
        ("account_returned_work", "password_links"),
        ("memory_clearings_pending", "memory_clearings", "agent_instance_memory", "memory_items"),
    ],
)
def test_what_an_account_that_is_off_waits_for_goes_in_the_order_everybody_keeps(names):
    """``persistence/user/AGENTS.md`` gives it. In another one a deletion and whoever keeps it could wait for each other."""
    going = [table.name for table in order()]
    assert [name for name in going if name in names] == list(names)
    assert going[-1] == "account_work"


def test_what_others_joined_in_the_meantime_stays(database):
    def work(connection):
        company = _company(connection)
        mine = {row[0] for row in connection.execute(allowed(Whose.CHAT, GONE))}
        company.add("agent_conversation_participants", {"ann", "ben"}, "ben", thread_id="t-own", user_id="ben")
        before = company.read()
        _delete(connection, GONE)
        after = company.read()
        lost = [key for key in before if "t-own" in key and key not in after]
        return mine, {row[0] for row in connection.execute(allowed(Whose.CHAT, GONE))}, lost

    mine, _now, lost = database.try_out(work)
    assert mine == {"t-ann", "t-own", "t-last", "t-old"}
    assert [key for key in lost if key[0] not in THEIR_OWN_IN_ANY_CONVERSATION] == []


# --- two connections at once: a deletion while others work (PostgreSQL) -------------------


@pytest.fixture(scope="module")
def lived_in():
    """The company, committed, so that two connections see it."""
    with _postgres() as made:
        made.fill()
        made.run(lambda connection: _company(connection) and None)
        yield made


@pytest.fixture
def busy(lived_in):
    with _postgres(template=lived_in) as copy:
        yield copy


HOLD_CHAT = sa.text("SELECT thread_id FROM threads_meta WHERE thread_id = 't-own' FOR UPDATE")
JOIN = sa.text("INSERT INTO agent_conversation_participants (thread_id, user_id, added_by, added_at, pinned, archived) VALUES ('t-own', 'ben', 'ann', now(), false, false)")
LEFT = sa.text("SELECT (SELECT count(*) FROM threads_meta WHERE thread_id = 't-own'), (SELECT count(*) FROM runs WHERE thread_id = 't-own'), (SELECT count(*) FROM run_events WHERE thread_id = 't-own')")


def _meet(busy, work):
    """Run *work* with the deletion's connection, the colleague's, and a way to wait until one of them has to wait."""

    async def body():
        async with busy.engine.connect() as deletion, busy.engine.connect() as colleague, busy.engine.connect() as watch:

            async def until_it_waits(task):
                query = sa.text("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND wait_event_type = 'Lock'")
                while not task.done() and not (await watch.execute(query)).scalar_one():
                    await watch.rollback()
                    await asyncio.sleep(0.02)
                await watch.rollback()
                return not task.done()

            async with asyncio.timeout(30):
                await work(deletion, colleague, until_it_waits)
            await deletion.rollback()
            await colleague.rollback()
            return tuple((await watch.execute(LEFT)).one())

    return asyncio.run(body())


def test_a_colleague_who_joined_before_the_deletion_keeps_the_whole_conversation(busy):
    before = busy.run(lambda connection: tuple(connection.execute(LEFT).one()))
    assert min(before) > 0

    async def work(deletion, colleague, until_it_waits):
        await colleague.execute(HOLD_CHAT)
        await colleague.execute(JOIN)
        task = asyncio.create_task(deletion.run_sync(_delete, GONE))
        waited = await until_it_waits(task)
        await colleague.commit()
        await task
        await deletion.commit()
        assert waited, "The deletion did not wait for the colleague who was joining."

    assert _meet(busy, work) == before


def test_a_colleague_who_comes_after_the_deletion_began_finds_no_conversation(busy):
    async def work(deletion, colleague, until_it_waits):
        steps = statements(GONE, "postgresql")
        for table, statement in steps:
            await deletion.execute(statement)
            if table == "run_events":
                break

        async def join():
            found = (await colleague.execute(HOLD_CHAT)).all()
            if found:
                await colleague.execute(JOIN)
            await colleague.commit()
            return found

        task = asyncio.create_task(join())
        waited = await until_it_waits(task)
        for _table, statement in steps:
            await deletion.execute(statement)
        await deletion.commit()
        assert (waited, await task) == (True, []), "The colleague joined a conversation that was half deleted."

    assert _meet(busy, work) == (0, 0, 0)


def test_a_deletion_and_a_turn_of_a_synth_do_not_block_each_other(busy):
    """A turn locks the Space, then the conversation, then the synth."""

    async def work(deletion, colleague, until_it_waits):
        await colleague.execute(sa.text("SELECT id FROM storage_spaces WHERE id = 'p-ann' FOR UPDATE"))
        task = asyncio.create_task(deletion.run_sync(_delete, GONE))
        assert await until_it_waits(task)
        await colleague.execute(HOLD_CHAT)
        await colleague.execute(sa.text("SELECT id FROM agent_instances WHERE id = 's-ann' FOR UPDATE"))
        await colleague.commit()
        await task
        await deletion.commit()

    assert _meet(busy, work) == (0, 0, 0)


@pytest.mark.parametrize("theirs", ["ann", "their synth"])
def test_a_deletion_and_whoever_changes_a_memory_do_not_block_each_other(busy, theirs):
    """Whoever changes a memory holds its row and takes its items as they come; whoever changes several takes the items by their number."""
    owner, name, row = ("", "ann", ("memory_clearings", "user_id = 'ann' AND agent_name = 'zz'")) if theirs == "ann" else ("s-ann", "", ("agent_instance_memory", "instance_id = 's-ann'"))

    def two_items(connection):
        tables = sa.MetaData()
        tables.reflect(connection, only=["memory_items", "memory_clearings"])
        connection.execute(sa.text("DELETE FROM memory_clearings WHERE user_id = 'ann'"))
        connection.execute(tables.tables["memory_clearings"].insert(), [{"user_id": "ann", "agent_name": agent} for agent in ("", "zz")])
        items, now = tables.tables["memory_items"], datetime.now(UTC)
        connection.execute(items.delete())
        same = {"instance_id": owner, "user_id": name, "agent_name": "", "text": "x", "same": "x", "category": "c", "confidence": 1, "revision": 1, "made_at": now, "used_at": now, "data": {}}
        connection.execute(items.insert(), [{**same, "n": number, "id": str(number)} for number in (901, 902)])

    def take(what):
        return sa.text(f"SELECT 1 FROM {what[0]} WHERE {what[1]} FOR UPDATE")

    first, second = ("memory_items", "n = 901"), ("memory_items", "n = 902")
    # The first is stored after the second from now on.
    busy.run(two_items)
    busy.run(lambda connection: connection.execute(sa.text("UPDATE memory_items SET text = 'y' WHERE n = 901")) and None)

    def works(taken):
        async def work(deletion, colleague, until_it_waits):
            await colleague.execute(take(taken[0]))
            task = asyncio.create_task(deletion.run_sync(_delete, GONE))
            assert await until_it_waits(task)
            for what in taken[1:]:
                await colleague.execute(take(what))
            await colleague.rollback()
            await task
            await deletion.rollback()

        return work

    _meet(busy, works([row, second, first]))
    _meet(busy, works([first, second]))


def test_only_what_nobody_else_uses_is_allowed(database):
    def work(connection):
        _company(connection)
        return {whose: {row[0] for row in connection.execute(allowed(whose, GONE))} for whose in (Whose.CHAT, Whose.SYNTH, Whose.SPACE)}

    assert database.try_out(work) == {Whose.CHAT: {"t-ann", "t-own", "t-last", "t-old"}, Whose.SYNTH: {"s-ann"}, Whose.SPACE: {"p-ann", "u-ann"}}


@pytest.mark.parametrize(("company_account", "released", "name"), [(False, None, None), (True, "ann@example.com", "Ann")])
def test_only_a_company_account_keeps_the_address_and_the_name_it_had(database, company_account, released, name):
    def work(connection):
        company = _company(connection)
        connection.execute(sa.text("UPDATE users SET display_name = 'Ann' WHERE id = 'ann'"))
        if company_account:
            connection.execute(sa.text("UPDATE users SET oauth_provider = 'company', oauth_id = '1' WHERE id = 'ann'"))
        else:
            connection.execute(sa.text("UPDATE users SET email_released_from = 'before@example.com' WHERE id = 'ann'"))
        _delete(connection, GONE)
        users = company.tables.tables["users"]
        return connection.execute(sa.select(users.c.email, users.c.email_released_from, users.c.released_name, users.c.display_name, users.c.password_hash, users.c.last_sign_in_at).where(users.c.id == "ann")).one()

    from app.gateway.auth.accounts import released_email_for

    assert tuple(database.try_out(work)) == (released_email_for("ann"), released, name, None, None, None)


# --- every folder -------------------------------------------------------------------

_CONFIG = """\
log_level: info
models:
  - name: fake-test-model
    display_name: Fake Test Model
    use: langchain_openai:ChatOpenAI
    model: gpt-4o-mini
    api_key: $OPENAI_API_KEY
    base_url: $OPENAI_API_BASE
sandbox:
  use: deerflow.sandbox.local:LocalSandboxProvider
agents_api:
  enabled: true
customer_administration:
  local_skill_management: true
skill_evolution:
  security_fail_closed: false
memory:
  enabled: true
database:
  backend: sqlite
"""

# Decided above but not written by the run below: what writes it instead.
NOT_IN_THE_RUN = {
    ".lark-cli.{person}.*.lock": "deerflow/integrations/lark_cli.py: on Windows only",
    "chat-runtime/{person}/{thread}": "deerflow/spaces/chat_paths.py: with Spaces on their own volumes only",
    "channels/discord_threads.json": "app/channels/discord.py: with a connected bot only",
    "channels/buzz_seen_events.json": "app/channels/service.py: with a connected bot only",
    "wechat": "app/channels/wechat.py state_dir: with a connected bot only",
    "openviking": "deerflow/agents/memory/backends/openviking/openviking_manager.py: with that memory service only",
    "integrations": "deerflow/integrations/lark_cli.py: once an administrator installs one",
    ".skill-mutations-gateway.lock": "deerflow/skills/mutations/topology.py: with an extension that changes skills",
    "agent-exports": "app/gateway/agent_operator_actions.py: an operator's own command",
    "agents": "deerflow/config/paths.py agents_dir: read only, from before accounts",
    "memory.json": "deerflow/config/paths.py memory_file: read only, from before accounts",
    ".memory*": "deerflow/agents/memory/backends/deermem/deermem/core/storage.py: from before accounts",
    "skills": "deerflow/config/skills_config.py: where the operator puts them",
    "SOUL.md": "deerflow/tools/builtins/setup_agent_tool.py: an administrator's own run",
    ".gateway-runtime": "app/gateway/gateway_observation.py: with Spaces on their own volumes only",
    ".thread-storage*": "deerflow/persistence/thread_meta/directory_upgrade.py: only while its marker is written",
    "data": "deerflow/config/database_config.py sqlite_dir: the run keeps its database in db",
    "config.effective.yaml": "app/gateway/provider_keys/service.py: once an administrator enters a key",
}


def _decided(path: str, folders=FOLDERS) -> list[Folder]:
    return [folder for folder in folders if folder.holds(path)]


def _leads_to_a_decision(path: str) -> bool:
    depth = path.count("/") + 1
    return any(folder.path.count("/") >= depth and replace(folder, path="/".join(folder.path.split("/")[:depth])).holds(path) for folder in FOLDERS)


def _undecided(paths) -> list[str]:
    """What is in no decision and leads to none: the shortest path of each."""
    found = {path for path in paths if not _decided(path) and not _leads_to_a_decision(path)}
    return sorted(path for path in found if path.rpartition("/")[0] not in found)


_SKILL = "---\nname: notes-helper\ndescription: Keeps notes short.\n---\n\nKeep notes short.\n"


def _skill() -> bytes:
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as made:
        made.writestr("notes-helper/SKILL.md", _SKILL)
    return archive.getvalue()


@pytest.fixture(scope="module")
def home(tmp_path_factory):
    """Each path in the data folder, with what is in it, after people and the product really used every part of it."""
    home = tmp_path_factory.mktemp("folders") / "home"
    home.mkdir()
    # Both lie in the data folder in the Compose installation too.
    (home / "config.yaml").write_text(_CONFIG, encoding="utf-8")
    (home / "extensions_config.json").write_text('{"mcpServers": {}, "skills": {}}', encoding="utf-8")
    with pytest.MonkeyPatch.context() as patched:
        patched.setenv("DEER_FLOW_HOME", str(home))
        patched.setenv("DEER_FLOW_CONFIG_PATH", str(home / "config.yaml"))
        patched.setenv("DEER_FLOW_EXTENSIONS_CONFIG_PATH", str(home / "extensions_config.json"))
        patched.setenv("OPENAI_API_KEY", "not-used")
        patched.delenv("DEER_FLOW_CREDENTIALS_KEY", raising=False)
        # An earlier test leaves the secret it made in the environment; then no file is written.
        patched.delenv("AUTH_JWT_SECRET", raising=False)
        patched.setenv("OPENAI_API_BASE", "http://127.0.0.1:9")
        from app.gateway.auth import config as auth_config
        from deerflow.agents.memory import manager as memory
        from deerflow.config import app_config, paths
        from deerflow.config.credentials_key import reset_credentials_cipher
        from deerflow.persistence import engine

        for module, name in (
            (auth_config, "_auth_config"),
            (app_config, "_app_config"),
            (app_config, "_app_config_path"),
            (app_config, "_app_config_mtime"),
            (paths, "_paths_singleton"),
            (engine, "_engine"),
            (engine, "_session_factory"),
            (memory, "_memory_manager"),
        ):
            patched.setattr(module, name, None, raising=False)
        app_config.get_app_config().database.sqlite_dir = str(home / "db")
        reset_credentials_cipher()
        try:
            yield _use_everything() | _walk(home)
        finally:
            reset_credentials_cipher()


def _walk(home: Path) -> dict[str, bytes]:
    return {path.relative_to(home).as_posix(): path.read_bytes() if path.is_file() else b"" for path in home.rglob("*")}


def _use_everything() -> dict[str, bytes]:
    from starlette.testclient import TestClient

    from app.gateway.app import create_app
    from deerflow.config.paths import get_paths

    model = build_single_tool_call_model(tool_name="setup_agent", tool_args={"soul": "Be kind.", "description": "helper"}, tool_call_id="call_1", final_text="Done.")
    with patch("deerflow.agents.lead_agent.agent.create_chat_model", new=lambda *_args, **_kwargs: model), TestClient(create_app()) as client:

        def send(method, path, status=(200, 201, 202), **options):
            answer = client.request(method, path, headers={"X-CSRF-Token": client.cookies.get("csrf_token") or ""}, **options)
            assert answer.status_code in status, f"{method} {path}: {answer.status_code} {answer.text}"
            return answer.json()

        person = send("POST", "/api/v1/auth/initialize", json={"email": "ann@example.com", "password": "very-strong-password-123"})["id"]
        thread = str(uuid.uuid4())
        send("POST", "/api/threads", json={"thread_id": thread, "metadata": {}})
        send("POST", f"/api/threads/{thread}/uploads", files={"files": ("notes.txt", b"notes", "text/plain")})
        run = {
            "assistant_id": "lead_agent",
            "input": {"messages": [{"role": "user", "content": "Make a helper."}]},
            "config": {"recursion_limit": 50},
            "context": {"agent_name": "helper", "is_bootstrap": True, "mode": "flash", "thinking_enabled": False, "is_plan_mode": False, "subagent_enabled": False},
            "stream_mode": ["values"],
        }
        answer = client.post(f"/api/threads/{thread}/runs/stream", json=run, headers={"X-CSRF-Token": client.cookies["csrf_token"]})
        assert answer.status_code == 200 and "event: end" in answer.text, answer.text[-800:]
        send("POST", f"/api/threads/{thread}/files", json={"path": "/mnt/user-data/uploads/notes.txt"})
        send("POST", "/api/shared/publish", json={"path": "/mnt/user-data/uploads/notes.txt", "thread_id": thread})
        send("PUT", "/api/user-profile", json={"content": "Likes tea."})
        send("POST", "/api/memory/facts", json={"content": "Likes tea."})
        send("POST", "/api/skills/install/upload", files={"archive": ("notes-helper.skill", _skill(), "application/zip")})
        send("PUT", "/api/skills/custom/notes-helper", json={"content": _SKILL + "\nUse lists.\n"})
        project = send("POST", "/api/projects", json={"name": "Garden"})["id"]
        send("POST", f"/api/projects/{project}/documents", files={"file": ("plan.txt", b"plan", "text/plain")})
        send("POST", "/api/mcp/personal/config/servers", json={"mcp_servers": {"example": {"type": "http", "url": "https://mcp.example.invalid/mcp", "enabled": False}}})
        send("POST", "/api/subagents", json={"name": "checker", "description": "checks", "system_prompt": "Check."})
        send("POST", "/api/account/export")
        _use_the_rest(person, thread)
        # An export is removed when the Gateway stops, so look before.
        return _walk(get_paths().base_dir)


def _use_the_rest(person, thread) -> None:
    """The product's own writers of folders that no request above reaches."""
    from app.channels.runtime_config_store import ChannelRuntimeConfigStore
    from app.channels.store import JsonChannelStore, _rename_migrated
    from app.gateway import run_input_files
    from app.gateway.auth.credential_file import write_initial_credentials
    from deerflow.agents.memory.backends.deermem.deer_mem import DeerMem
    from deerflow.community.aio_sandbox.quarantine import SandboxQuarantine
    from deerflow.community.aio_sandbox.sandbox_info import SandboxInfo
    from deerflow.config.credentials_key import load_credentials_cipher
    from deerflow.config.managed_models import ManagedModel, ManagedModelStore
    from deerflow.config.paths import get_paths
    from deerflow.integrations.lark_cli import ensure_lark_cli_credential_tree
    from deerflow.runtime.events.store.jsonl import JsonlRunEventStore
    from deerflow.storage.backends.local_fs.local_fs_store import LocalFsBlobStore
    from deerflow.storage.manager import _default_backend_config
    from deerflow.tools.builtins.invoke_acp_agent_tool import _get_work_dir

    paths = get_paths()
    # The Gateway writes facts into the database. An earlier installation can still have files.
    files = DeerMem.from_config({"storage_path": str(paths.base_dir), "host_llm": object()})
    files.create_fact("Likes tea.", user_id=person)
    asyncio.run(JsonChannelStore().set_thread_id("slack", "chat", thread, user_id=person))
    store = paths.base_dir / "channels/store.json"
    kept = store.read_bytes()
    assert _rename_migrated(store)
    store.write_bytes(kept)
    ChannelRuntimeConfigStore().set_provider_config("slack", {"bot_token": "not-a-token"})
    run_input_files._remember(uuid.uuid4().hex, {"thread_id": thread, "user_id": person})
    write_initial_credentials("ann@example.com", "not-a-password")
    SandboxQuarantine(paths.base_dir / "sandbox-quarantine", "scope").mark(SandboxInfo("box", "http://127.0.0.1:1", container_id="1"))
    ManagedModelStore().save(ManagedModel(name="own", model="own", base_url="http://127.0.0.1:9", api_key="not-a-key"), expected_revision=None)
    load_credentials_cipher()
    ensure_lark_cli_credential_tree(person)
    _get_work_dir(None)
    asyncio.run(JsonlRunEventStore(paths.base_dir).put(thread_id=thread, run_id="run", event_type="message", category="message"))
    LocalFsBlobStore(_default_backend_config()["root"]).put_bytes(b"picture", kind="image", content_type="image/png")


def test_every_folder_the_product_wrote_is_decided(home):
    undecided = _undecided(home)
    assert not undecided, f"Nobody has decided about {', '.join(undecided)} below the data folder. {HOW}"


def test_every_folder_is_decided_once(home):
    for path in sorted(home):
        several = _decided(path)
        assert len(several) < 2, f"{path} is decided more than once in {REGISTER}: {', '.join(folder.path for folder in several)}. Keep one."


def test_every_decided_folder_was_seen_or_says_what_writes_it(home):
    unseen = {folder.path for folder in FOLDERS if not any(folder.holds(path) for path in home)}
    assert unseen == set(NOT_IN_THE_RUN), f"Either the run above writes it, or NOT_IN_THE_RUN says what does; not both: {sorted(unseen ^ set(NOT_IN_THE_RUN))}"
    for path, writer in NOT_IN_THE_RUN.items():
        file = writer.split(":")[0].split(" ")[0]
        assert (BACKEND / file).is_file() or (BACKEND / "packages/harness" / file).is_file(), f"{path}: {file} no longer exists."


def test_folders_named_in_the_code_are_decided():
    """Catches a folder the run above does not reach."""
    named = {path: file for file in (*(BACKEND / "app").rglob("*.py"), *(BACKEND / "packages/harness/deerflow").rglob("*.py")) for path in _named_folders(file.read_text(encoding="utf-8"))}
    assert {"users/x/USER.md", "queued-inputs", "sandbox-quarantine"} <= set(named)
    undecided = {path: named[path].relative_to(BACKEND).as_posix() for path in _undecided(named)}
    assert not undecided, f"Nobody has decided about these folders below the data folder, named in these files: {undecided}. {HOW}"


@pytest.mark.parametrize(
    "source",
    [
        'paths.base_dir / "new"',
        'get_paths().base_dir / "new" / name',
        'def f(base_dir):\n    root = base_dir\n    return root / "new"',
        'def f():\n    root = Path(get_paths().base_dir).resolve()\n    return root / "new"',
        'class A:\n    def __init__(self, paths):\n        self._root = paths.base_dir\n    def f(self):\n        return self._root / "new"',
        'paths.base_dir.joinpath("new", name)',
        'os.path.join(paths.base_dir, "new")',
        'NEW = "new"\nruntime_home() / NEW',
        'home = runtime_home()\n(home / f"new{x}").mkdir()',
    ],
)
def test_each_way_of_naming_a_folder_is_noticed(source):
    assert {path.split("/")[0].removesuffix("x") for path in _undecided(_named_folders(source))} == {"new"}


def _named_folders(source: str) -> set[str]:
    """The paths below the data folder that one file puts together, also through a variable."""
    if "base_dir" not in source and "runtime_home" not in source and "user_dir" not in source:
        return set()
    tree = ast.parse(source)
    constants = {target.id: node.value.value for node in tree.body if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant) for target in node.targets if isinstance(target, ast.Name)}

    def name(node):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        if isinstance(node, ast.JoinedStr):
            return "".join(str(part.value) if isinstance(part, ast.Constant) else name(part.value) or "x" for part in node.values)
        return constants.get(node.id) if isinstance(node, ast.Name) else None

    def joined(before, parts, known):
        """The path so far with more names; a name the code does not show ends it, except below a known one."""
        before = below(before, known)
        for part in parts:
            after = name(part) or ("x" if before else None)
            before = None if before is None or after is None else f"{before}/{after}".strip("/")
        return before

    def below(node, known):
        """Where *node* lies below the data folder; "" is the data folder, None is anywhere else."""
        if isinstance(node, (ast.Name, ast.Attribute)) and ast.unparse(node) in known:
            return known[ast.unparse(node)]
        if isinstance(node, ast.Attribute):
            return "" if node.attr == "base_dir" else None
        if isinstance(node, ast.Name):
            return "" if node.id == "base_dir" else None
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            return joined(node.left, [node.right], known)
        if isinstance(node, ast.Call):
            called = getattr(node.func, "attr", getattr(node.func, "id", ""))
            if called in ("runtime_home", "user_dir"):
                return {"runtime_home": "", "user_dir": "users/x"}[called]
            if called == "joinpath":
                return joined(node.func.value, node.args, known)
            if ast.unparse(node.func) in ("os.path.join", "Path") and node.args:
                return joined(node.args[0], node.args[1:], known)
            if called in ("resolve", "expanduser", "absolute") and isinstance(node.func, ast.Attribute):
                return below(node.func.value, known)
        return None

    def assigned(part, known):
        """Variables of *part* that hold such a path."""
        known = dict(known)
        for _again in range(3):
            for node in ast.walk(part):
                if isinstance(node, ast.Assign) and (path := below(node.value, known)) is not None:
                    known |= {ast.unparse(target): path for target in node.targets if isinstance(target, (ast.Name, ast.Attribute))}
        return known

    functions = [node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]
    outside = ast.Module([node for node in tree.body if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))], [])
    # What one method keeps in ``self`` another one uses.
    kept = {variable: path for part in functions for variable, path in assigned(part, {}).items() if "." in variable}
    found = set()
    for part in (outside, *functions):
        known = assigned(part, kept)
        found |= {path for node in ast.walk(part) if isinstance(node, (ast.BinOp, ast.Call)) and (path := below(node, known))}
    return found - {"users", "users/x"}


def test_every_folder_inside_a_space_is_decided():
    from deerflow.agent_instances import areas
    from deerflow.spaces.provision import LAYOUT

    made = {f"{kind}/{part}/{name}/x" for kind, (data, control) in LAYOUT.items() for part, names in (("data", data), ("control", control)) for name in names}
    # Places a synth's files have besides those every new Space begins with.
    places = {value for name, value in vars(areas).items() if name.isupper() and isinstance(value, str) and not value.startswith("/")}
    assert "before-upgrade" in places
    made |= {f"synth/data/{areas.root_of(kind, 'x')}" for kind in places}
    # What waits to be sent, unfinished changes and copies of a Space lie in its control folder.
    everywhere, in_chats = ("stage-x", "backup-x.tar", "restore-x"), ("queued-input-x", "chat-upload-x")
    control = {"user": (*everywhere, *in_chats, "chat-branch-x", "chat-delete-x"), "synth": (*everywhere, *in_chats), "company": everywhere}
    made |= {f"{kind}/control/{name}" for kind, names in control.items() for name in names}
    for path in sorted(made):
        decided = [folder.path for folder in SPACE_FOLDERS if folder.holds(path)]
        assert len(decided) == 1, f"{path} inside a Space is decided {len(decided)} times ({', '.join(decided)}) in SPACE_FOLDERS; it must be once. {HOW}"
    unknown = [folder.path for folder in SPACE_FOLDERS if not any(folder.holds(path) for path in made)]
    assert not unknown, f"No Space has {', '.join(unknown)}. Take it out of {REGISTER}, or correct its name."


def test_folders_others_still_use_stay():
    everywhere = (*FOLDERS, *SPACE_FOLDERS)
    stays = {folder.path for folder in everywhere if folder.decision is Decision.STAYS}
    assert {"shared", "integrations", "managed-subagents", "company/data/shared", "company/data/projects", "config.yaml", "extensions_config.json"} <= stays
    # The files of a conversation follow the conversation, wherever they lie: the
    # person's own chat with a shared synth has them in the Space of that synth.
    for path in ("users/{person}/threads", "threads", "user/data/conversations", "synth/data/conversations"):
        (folder,) = (folder for folder in everywhere if folder.path.startswith(path + "/") or folder.path == path)
        assert (folder.path, folder.whose) == (path + "/{thread}", Whose.CHAT)
    # Nothing that several people or conversations share goes as a whole.
    for path in ("blobs", ".retrieval", "openviking", "exports", "channels/store.json", "channels/store.json.migrated"):
        (folder,) = _decided(path)
        assert folder.decision is Decision.THEIR_PART


def test_what_nobody_can_assign_stays_and_is_named_for_the_operator():
    named = [*TABLES, *FOLDERS, *ELSEWHERE]
    told = {getattr(place, "path", None) or place.name: place.decision for place in named if place.operator}
    assert told == dict.fromkeys(("webhook_deliveries", "acp-workspace", "wechat", "agent-exports", "The memory service (OpenViking)", "Backups"), Decision.STAYS)


def test_what_names_the_owner_inside_a_file_is_really_there(home):
    for folder in FOLDERS:
        if folder.inside:
            files = [path for path in home if folder.holds(path)]
            assert any(folder.inside.encode() in home[path] for path in files), f"{folder.path}: {folder.inside!r} is not in what the product wrote. Say in {REGISTER} what names the owner now."


def test_every_place_outside_the_database_and_the_data_folder_is_decided():
    """A new use of Redis has to be decided too."""
    users = {file.relative_to(BACKEND).as_posix() for part in ("app", "packages/harness/deerflow") for file in (BACKEND / part).rglob("*.py") if re.search(r"\b(redis_async|Redis|RedisCluster)\.from_url\(", file.read_text(encoding="utf-8"))}
    listed = {place.written_by for place in ELSEWHERE if place.written_by}
    # The capacity counter shares the client of the ownership records.
    assert users <= listed, f"Nobody has decided about what {sorted(users - listed)} keeps in Redis. Add it to ELSEWHERE. {HOW}"
    for file in listed:
        assert (BACKEND / file).is_file(), f"{file} no longer exists."
