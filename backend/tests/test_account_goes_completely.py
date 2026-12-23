"""After an account is deleted nothing of its person is left, and nothing of anybody else is touched.

It goes through every table of a really migrated database and every folder of the
register. A table nobody filled or a folder nobody planted fails here, so whoever
adds one cannot forget the deletion. ``OPEN`` names what a deletion does not reach
yet; each of its cases fails on purpose and says so once it is closed.
"""

from __future__ import annotations

import asyncio
import json
import re
import shutil
import sqlite3
import threading
import time
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import sqlalchemy as sa
from langchain_core.messages import AIMessage, HumanMessage
from sqlalchemy.dialects import postgresql
from support.account_data import NOW, WORDS
from test_chat_goes_completely import copies as copies
from test_chat_goes_completely import gateway
from test_chat_goes_completely import lived_in_postgres as lived_in_postgres
from test_chat_goes_completely import lived_in_sqlite as lived_in_sqlite
from test_personal_data_register import ENTRIES, NOT_FILLED

from app.gateway import left_sessions
from app.gateway.account_data import chats, removal, selection
from app.gateway.account_data.chats import ChatRemains
from app.gateway.account_data.delete import delete_account
from app.gateway.account_data.register import CHAT, FOLDERS, GOES, LEFTOVER, PERSON, STAYS, Gone, Whose
from app.gateway.auth import account_work
from app.gateway.auth.account_acts import OPERATOR
from app.gateway.auth.repositories.sqlite import SQLiteUserRepository
from app.gateway.routers.threads import delete_thread_remains
from deerflow.agent_instances import conversation_people
from deerflow.agents.memory import backends, manager
from deerflow.agents.memory.backends.deermem.deer_mem import DeerMem
from deerflow.agents.memory.backends.deermem.deermem.core.storage import MemoryOwnerGone
from deerflow.agents.memory.backends.honcho.honcho_manager import HonchoMemoryManager
from deerflow.agents.memory.backends.mem0 import mem0_manager
from deerflow.agents.memory.backends.mem0.client import Mem0Client
from deerflow.agents.memory.backends.noop.noop_manager import NoopMemoryManager
from deerflow.agents.memory.backends.openviking.openviking_manager import OpenVikingMemoryManager
from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER
from deerflow.persistence import engine
from deerflow.persistence.base import Base
from deerflow.persistence.channel_connections import ChannelConnectionRepository
from deerflow.persistence.mcp_tasks import McpTaskRepository
from deerflow.persistence.scheduled_task_details.model import ScheduledTaskActRow, ScheduledTaskDetailsRow, ScheduledTaskPieceRow
from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow
from deerflow.persistence.scheduled_tasks import ScheduledTaskRepository
from deerflow.persistence.scheduled_tasks.model import SYNTH_CONTEXT_MODE, ScheduledTaskRow
from deerflow.persistence.subagent_batches import SubagentBatchItemRow, SubagentBatchRow
from deerflow.persistence.thread_meta import ThreadMetaRepository
from deerflow.persistence.user.access import DisabledIdentityRow
from deerflow.runtime import ThreadOperationKind

ADDRESS, NAME = "ann@example.com", "Ann Leaver-Smith"
OWN = "words only Ann wrote"
MEMORY = ".retrieval/memory-fts5.sqlite3"
# Planted in their own way, or, for the copies people asked for, ended by the process that holds them (``test_account_ends``).
OTHERWISE = {".retrieval", "queued-inputs/*.json", "channels/store.json", "channels/store.json.migrated", "exports"}

# What a deletion does not reach yet, and why. A case that passes has been closed: take it out here.
CONTENTS = "blobs"
OPEN = {
    CONTENTS: "pictures and long outputs of tools are stored by their content, and no list says which conversations share one",
    "openviking": "the name of a file is made from the person, the helper and the conversation, and nothing lists them",
}


def _own_folders() -> dict[str, str]:
    """One file in every place below the data folder of which something goes with a person."""
    planted = {}
    for folder in FOLDERS:
        if folder.decision is STAYS or folder.path in OTHERWISE:
            continue
        path = folder.path.format(person="ann", thread="t-ann").replace("*", "x")
        last = path.rsplit("/", 1)[-1]
        planted[folder.path] = path if "." in last.lstrip(".") or last.startswith(".memory") else path + "/inside.txt"
    return planted


def _plant(home, *, contents):
    for folder, path in _own_folders().items():
        if folder in OPEN and not contents:
            continue
        for person, words in (("ann", OWN), ("ben", "words of Ben")):
            theirs = home / (path if person == "ann" else path.replace("t-ann", "t-ben").replace("ann", "ben"))
            if person == "ben" and str(theirs) == str(home / path):
                continue
            theirs.parent.mkdir(parents=True, exist_ok=True)
            theirs.write_text(words)
    (home / "admin_initial_credentials.txt").write_text(f"email: {ADDRESS}\npassword: first\n")
    index = home / MEMORY
    index.parent.mkdir(parents=True)
    with sqlite3.connect(index) as memory:
        memory.execute("CREATE VIRTUAL TABLE memory_fts USING fts5(doc_id, content, scope_user, scope_agent)")
        memory.executemany("INSERT INTO memory_fts VALUES (?, ?, ?, 'helper')", [("1", OWN, '"ann"'), ("2", "words of Ben", '"ben"')])


class _Memory:
    """The memory in use: its writer waits a little, as the real one does."""

    def __init__(self, home):
        self.home, self.cleared = home, []

    def clear_memory(self, *, user_id, agent_name=None):
        self.cleared.append(user_id)


class Company:
    """The Gateway of the chats' tests, with the loop that finishes a deletion."""

    def __init__(self, made, monkeypatch, *, sandboxes=None):
        self.made, self.sf, self.home = made, made.sf, made.home
        self.users = SQLiteUserRepository(made.sf)
        self.memory = _Memory(made.home)
        monkeypatch.setattr(removal, "get_memory_manager", lambda: self.memory)
        state = made.app.state
        self.reach = account_work.Reach(
            sf=made.sf,
            users=self.users,
            runs=state.run_store,
            schedules=ScheduledTaskRepository(made.sf),
            batches=state.subagent_batch_repo,
            tasks=McpTaskRepository(made.sf),
            connections=ChannelConnectionRepository(made.sf),
            sandboxes=(lambda _start: sandboxes) if sandboxes else None,
        )
        self.restart()

    def restart(self):
        self.work = account_work.AccountWork(self.reach, removal=removal.Removal(self.made.app, self.sf))

    async def standing(self):
        async with self.sf() as session:
            row = (await session.execute(sa.text("SELECT kind, detail FROM account_work WHERE account_id = 'ann'"))).one_or_none()
        return row and (json.loads(row.detail) if isinstance(row.detail, str) else row.detail)

    async def look(self):
        """One look, long after the last one and after every process had its turn."""
        await self.made.write("UPDATE account_work SET lease_expires_at = 0, asked_at = 1 WHERE account_id = 'ann'")
        await self.work.look()

    async def finish(self, looks=8):
        for _ in range(looks):
            await self.look()
            if await self.standing() is None:
                return
        raise AssertionError(f"It never ends: {await self.standing()}")

    async def space_is_reclaimed(self):
        await self.made.write("DELETE FROM storage_space_backings WHERE space_id = 'p-ann'")


@asynccontextmanager
async def company(database, home, monkeypatch, *, contents=False, **options):
    async with gateway(database, home, monkeypatch) as made:
        _plant(home, contents=contents)
        await made.write("UPDATE users SET email = :email, display_name = :name WHERE id = 'ann'", email=ADDRESS, name=NAME)
        # This lease says that something still works for her; it ends when that does.
        await made.write("DELETE FROM extension_execution_leases WHERE resource_id = 'live-ann'")
        # The made-up rows say nothing of the lease of work that goes on, and Ann's own Space is found by its link.
        await made.write("DELETE FROM account_work")
        await made.write("UPDATE agent_lifecycle_operations SET prior_status = 'active'")
        await made.write("UPDATE mcp_tasks SET status = 'completed'")
        await made.write("UPDATE telegram_bot_links SET agent_kind = 'custom_agent', origin = 'pasted', bind_mode = 'code', state = 'connected', health = 'ok'")
        await made.write("UPDATE telegram_bot_intents SET source = 'web', agent_kind = 'custom_agent'")
        # The host of the synths has ended the containers of hers.
        await made.write("UPDATE storage_space_attachments SET phase = 'fenced', actor_kind = 'human'")
        await made.write("UPDATE hm_storage_feature_links SET namespace = 'hm.user-space', key = 'human:ann' WHERE space_id = 'u-ann'")
        async with made.sf.begin() as session:
            session.add(DisabledIdentityRow(issuer=LOCAL_ACCOUNT_ISSUER, subject="ann", disabled_at=NOW))
        await _give_the_shared_synth_a_task(made.sf)
        yield Company(made, monkeypatch, **options)


# A task of the shared synth stays with it: the row, what stands beside it, its last time and what Ben did to it.
TEAM_TASK = {("scheduled_tasks", "of-team"), ("scheduled_task_details", "of-team"), ("scheduled_task_pieces", "of-team"), ("scheduled_task_acts", "s-team", "by-ben")}


async def _give_the_shared_synth_a_task(sf):
    """Ann owns it, and every column that can name a person names her."""
    async with sf.begin() as session:
        session.add(ScheduledTaskRow(id="of-team", user_id="ann", context_mode=SYNTH_CONTEXT_MODE, title="t", prompt=WORDS, schedule_type="cron", schedule_spec={"cron": "0 9 * * 1"}, timezone="UTC", next_run_at=NOW))
        await session.flush()
        session.add(ScheduledTaskRunRow(id="of-team", task_id="of-team", thread_id="t-job", scheduled_for=NOW, trigger="manual", status="success"))
        named = dict.fromkeys(("given_by", "previous_owner", "withdrawn_by", "opened_by"), "ann")
        session.add(ScheduledTaskDetailsRow(task_id="of-team", instance_id="s-team", own_name=True, given_at=NOW, results_from=NOW, opened_key="k", opened_at=NOW, **named))
        await session.flush()
        session.add(ScheduledTaskPieceRow(occurrence_id="of-team", task_id="of-team", repeats=True, due_at=NOW, pressed_by="ann"))
        for person in ("ann", "ben"):
            answer = {"id": "of-team", "previous": {"id": "ann"}, "people": ["ann", "ben"]}
            session.add(ScheduledTaskActRow(instance_id="s-team", operation_id="by-" + person, task_id="of-team", actor_id=person, action="resume", request={"from": "ann"}, result=answer))


def _the_team_keeps_its_task(rows, after):
    """It waits for the next owner of the synth, and nothing about it says whose it was."""
    task, details, piece, act = ("scheduled_tasks", "of-team"), ("scheduled_task_details", "of-team"), ("scheduled_task_pieces", "of-team"), ("scheduled_task_acts", "s-team", "by-ben")
    assert [json.loads(after[task][column]) for column in ("user_id", "status", "next_run_at", "prompt")] == ["synth:s-team", "paused", None, WORDS]
    assert {column for column, value in after[details].items() if value == "null"} >= {"given_by", "previous_owner", "withdrawn_by", "opened_by", "opened_key", "opened_at"}
    assert after[piece] == {**rows[piece], "pressed_by": "null"}
    assert (json.loads(after[act]["request"]), json.loads(after[act]["result"])) == ({"from": None}, {"id": "of-team", "previous": {"id": None}, "people": [None, "ben"]})
    assert ("scheduled_task_acts", "s-team", "by-ann") not in after


async def _delete(made):
    return await delete_account(made.users, "ann", actor=OPERATOR, allow_no_administrator=True)


def _holds(files, words) -> set[str]:
    return {path for path, content in files.items() if words.encode() in content}


def test_every_folder_of_a_person_has_a_file_to_look_for():
    acting = {folder.path for folder in FOLDERS if folder.decision is not STAYS}
    assert acting == set(_own_folders()) | OTHERWISE
    assert set(OPEN) <= acting


def test_nothing_of_the_person_is_left_and_nothing_of_the_others_is_touched(copies, tmp_path, monkeypatch):
    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch) as made:
            rows, files = await made.made.seen()
            assert _holds(files, OWN) >= {path for folder, path in _own_folders().items() if folder not in ("admin_initial_credentials.txt", *OPEN)}
            await _delete(made)
            # The files of a Space go only when it is reclaimed; until then the work says so and goes on.
            for _ in range(3):
                await made.look()
            assert await made.standing() == {"space": 1}
            await made.space_is_reclaimed()
            await made.finish()
            rows_after, files_after = await made.made.seen()
            _check(made.home, rows, files, rows_after, files_after)

    asyncio.run(body())


def _check(home, rows, files, rows_after, files_after):
    """Everything of hers is gone, and everything else is as it was."""
    filled = {key[0] for key in rows}
    dialect = "sqlite" if "writes" in filled else "postgresql"
    assert filled >= {name for name, entry in ENTRIES.items() if entry.only_on in (None, dialect)} - NOT_FILLED - {"account_work", "run_change_clock"}, "A table has no row to look for."
    for key, row in rows_after.items():
        said = json.dumps(row)
        assert ADDRESS not in said and NAME not in said, f"{key} still names the person"
    _the_team_keeps_its_task(rows, rows_after)
    left = {key for key in rows if key in rows_after and _is_hers(key, rows[key])} - TEAM_TASK
    assert left == set(), f"Left behind: {sorted(left)}"
    taken = {key for key in rows if key not in rows_after and not _may_go(key, rows[key], rows)}
    assert taken == set(), f"Taken from others: {sorted(taken)}"
    changed = {key for key in rows if key in rows_after and rows[key] != rows_after[key]}
    # The shared synth only loses its owner, and with that the change of it that she had begun.
    shared = {("agent_instances", "s-team"), ("agent_lifecycle_operations", "s-team", "adopt"), *TEAM_TASK}
    assert shared <= changed
    owner = {"owner_id", "previous_owner_id", "ownerless_since", "ownerless_reason", "status", "updated_at"}
    assert {column for column, value in rows["agent_instances", "s-team"].items() if rows_after["agent_instances", "s-team"][column] != value} <= owner
    assert {key[0] for key in changed - shared} == {name for name, entry in ENTRIES.items() if entry.removed}
    for key in changed - shared:
        assert WORDS not in json.dumps(rows_after[key]), key
    # Letting go of a chat app leaves the server's own mark of its Telegram connection, which names nobody.
    assert {key[0] for key in rows_after if key not in rows} <= {"account_acts", "agent_definition_revisions", "telegram_deployment"}

    # The index is read by its rows below: SQLite overwrites the pages of a deleted row only when it needs them.
    of_hers = _holds(files_after, OWN) - {MEMORY}
    assert of_hers == set(), f"Left in the data folder: {of_hers}"
    assert not (home / "users" / "ann" / "files").exists() and not (home / "admin_initial_credentials.txt").exists()
    # Ben had left t-last before her, so nobody is in it; and a message that Ann never sent is hers.
    others = {path for path in files if ("ben" in path or "t-both" in path) and "t-last" not in path and not path.startswith("users/ann/threads/t-both/.queued-uploads")}
    assert any("users/ann/threads/t-both" in path for path in others)
    assert {path for path in others if files_after.get(path) != files[path]} == set(), "Files of others were touched."
    with sqlite3.connect(home / MEMORY) as memory:
        assert memory.execute("SELECT scope_user FROM memory_fts").fetchall() == [('"ben"',)]


def _is_hers(key, row) -> bool:
    """Whether the row should be gone, read from the register's own decision and the row's own words."""
    entry = ENTRIES[key[0]]
    if entry.decision is not GOES:
        return False
    theirs = [column for column, whose in entry.found.items() if str(whose) == "the account"]
    if key[0] == "extension_execution_leases":
        return row["user_id"] == '"ann"' and json.loads(row["expires_at"]) < 2
    if key[0] == "agent_definition_revisions":
        # The change of the shared synth she had begun is given up, so nothing refers to rev-next any more.
        return key[1] in ("rev-ann", "rev-old", "rev-next")
    if any(row.get(column) == '"ann"' for column in theirs):
        return True
    chats = [column for column, whose in entry.found.items() if whose is CHAT]
    return any(row.get(column) in ('"t-ann"', '"t-own"', '"t-last"') for column in chats)


def _may_go(key, row, rows) -> bool:
    """Hers, or part of a row that is hers."""
    if _is_hers(key, row):
        return True
    entry = ENTRIES[key[0]]
    if key[0] in ("runs", "run_events", "mcp_tasks", "subagent_batches", "channel_thread_bindings", "agent_conversation_participants"):
        return row["user_id"] == '"ann"' and row["thread_id"] in ('"t-old"', '"t-ann"', '"t-own"', '"t-last"')
    if key[0] == "hm_message_search_words" and row["thread_id"] == '"t-old"':
        return True  # It follows the event it was made from.
    for column, whose in entry.found.items():
        if row.get(column) in ('"s-ann"', '"p-ann"', '"u-ann"'):
            return True
        if "." in str(whose):
            parent, name = str(whose).split(".")
            if any(_may_go(other, found, rows) for other, found in rows.items() if other[0] == parent and found[name] == row[column]):
                return True
    return key == ("storage_space_backings", "h-p-ann")  # The case itself reclaimed that Space.


class _Died(BaseException):
    """The process ends here: nothing below this may catch it."""


@pytest.mark.parametrize("place", ["connections", "chat_apps", "chats", "memory", "files", "space", "rows", "one chat", "one folder"])
def test_a_process_that_ends_in_the_middle_is_followed_by_another_one(copies, tmp_path, monkeypatch, place):
    """Whatever was done when it ended, the next process comes to the same end."""
    died = []

    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch) as made:
            rows, files = await made.made.seen()
            await _delete(made)
            await made.space_is_reclaimed()

            with monkeypatch.context() as patch:

                def dies_after(where, name, times=1):
                    original, calls = getattr(where, name), []

                    def end():
                        calls.append(1)
                        if len(calls) >= times:
                            died.append(place)
                            raise _Died

                    async def later(*args):
                        await original(*args)
                        end()

                    def at_once(*args):
                        original(*args)
                        end()

                    patch.setattr(where, name, later if asyncio.iscoroutinefunction(original) else at_once)

                if place == "one chat":
                    dies_after(removal, "delete_chat", 2)
                elif place == "one folder":
                    dies_after(removal, "_remove", 3)
                else:
                    dies_after(removal.Removal, f"_{place}")
                made.restart()
                for _ in range(3):
                    try:
                        await made.look()
                    except _Died:
                        break
            assert died == [place]
            assert await made.standing() is not None, "Called done in the middle."
            made.restart()
            await made.finish()
            _check(made.home, rows, files, *await made.made.seen())

    asyncio.run(body())


def test_the_seat_is_free_while_a_large_job_may_still_write_and_the_rest_follows(copies, tmp_path, monkeypatch):
    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch) as made:
            rows, files = await made.made.seen()
            now = datetime.now(UTC)
            async with made.sf() as session, session.begin():
                part = await session.scalar(sa.select(SubagentBatchItemRow).join(SubagentBatchRow).where(SubagentBatchRow.user_id == "ann", SubagentBatchRow.thread_id == "t-ann").limit(1))
                part.status, part.started_at, part.cancel_requested_at = "cancelled", now, now
                part.stop_owner, part.stop_started_at, part.stop_due_at = "worker", now, now + timedelta(seconds=180)
            await _delete(made)
            await made.space_is_reclaimed()
            for _ in range(3):
                await made.look()
                made.restart()
            async with made.sf() as session:
                assert await session.scalar(sa.text("SELECT released_at FROM users WHERE id = 'ann'")) is not None
                assert await session.scalar(sa.text("SELECT count(*) FROM threads_meta WHERE thread_id = 't-ann'")) == 1
            assert await made.standing() == {"job_parts": 1}
            assert made.memory.cleared == [], "The part could still write there."
            assert _holds((await made.made.seen())[1], OWN) >= {"users/ann/threads/t-ann/inside.txt"}
            await made.reach.batches.confirm_item_stopped(part.id, stop_owner="worker", now=now)
            await made.finish()
            _check(made.home, rows, files, *await made.made.seen())

    asyncio.run(body())


def test_an_account_an_earlier_release_deleted_is_finished_when_the_operator_asks_again(copies, tmp_path, monkeypatch):
    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch) as made:
            rows, files = await made.made.seen()
            await _delete(made)
            await made.space_is_reclaimed()
            await made.made.write("DELETE FROM account_work")
            await delete_account(made.users, "ann", actor=OPERATOR, identity=(LOCAL_ACCOUNT_ISSUER, "ann"), again=True)
            await made.finish()
            _check(made.home, rows, files, *await made.made.seen())

    asyncio.run(body())


def test_a_browser_and_tools_of_hers_in_another_gateway_are_ended(copies, tmp_path, monkeypatch):
    ended = []

    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch) as made:
            await _delete(made)
            await made.look()

            async def close(thread_id, user_id=None):
                ended.append(thread_id)

            held = SimpleNamespace(idle_threads=lambda: {"t-ann", "t-both"}, close_session=close, close_thread_scope=close)
            monkeypatch.setattr(left_sessions, "_holders", lambda: (held, held))
            await left_sessions.end_left_sessions(made.sf)

    asyncio.run(body())
    assert ended == ["t-ann", "t-ann"]


@pytest.mark.parametrize("why", ["contents", "sandbox"])
def test_what_can_not_be_removed_here_is_said_and_asked_less_and_less_often(copies, tmp_path, monkeypatch, caplog, why):
    """The seat is free all the same, and nothing is called done."""

    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch, contents=why == "contents") as made:
            if why == "sandbox":
                from deerflow.sandbox import sandbox_provider

                monkeypatch.setattr(sandbox_provider, "get_sandbox_provider", lambda: SimpleNamespace())
            await _delete(made)
            await made.space_is_reclaimed()
            pauses = []
            for asked in (60, 3600, 86400, 10 * 86400):
                now = time.time()
                await made.made.write("UPDATE account_work SET lease_expires_at = 0, asked_at = :asked, deadline_at = :end WHERE account_id = 'ann'", asked=now - asked, end=now - asked + 30)
                await made.work.look()
                async with made.sf() as session:
                    pauses.append(await session.scalar(sa.text("SELECT lease_expires_at FROM account_work WHERE account_id = 'ann'")) - now)
                    said = await account_work.removing(session)
                    assert await session.scalar(sa.text("SELECT released_at FROM users WHERE id = 'ann'")) is not None
            return pauses, said["ann"]

    pauses, said = asyncio.run(body())
    assert [round(pause, -1) for pause in pauses] == sorted(round(pause, -1) for pause in pauses) and pauses[0] < pauses[-1] / 5
    assert said["left"]["chats"] == 4, said
    assert set(said["because"]) == {"contents": {"stored contents", removal._BY_CONTENT, removal._PROGRESS}, "sandbox": {"sandbox"}}[why], said
    assert "not removed yet" in caplog.text
    assert ADDRESS not in caplog.text and NAME not in caplog.text and WORDS not in caplog.text


async def _hers(made, table):
    """Her rows of a table, whoever's conversation they are in."""
    async with made.sf() as session:
        return await session.scalar(sa.text(f"SELECT count(*) FROM {table} WHERE user_id = 'ann'"))


@pytest.mark.parametrize("still_writes", [False, True], ids=["ended", "may still write"])
def test_jobs_and_long_tasks_of_a_chat_she_deleted_herself_go_too(copies, tmp_path, monkeypatch, still_writes):
    """Deleting a chat leaves these rows, and nothing else says any more whose chat it was."""

    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch) as made:
            for table in ("subagent_batches", "mcp_tasks"):
                await made.made.write(f"UPDATE {table} SET thread_id = 't-deleted' WHERE user_id = 'ann' AND thread_id = 't-ann'")
            async with made.sf() as session:
                jobs = set(await session.scalars(sa.text("SELECT id FROM subagent_batches WHERE thread_id = 't-deleted'")))
                assert jobs and await session.scalar(sa.text("SELECT count(*) FROM mcp_tasks WHERE thread_id = 't-deleted'"))
            if still_writes:
                now = datetime.now(UTC)
                async with made.sf() as session, session.begin():
                    parts = (await session.scalars(sa.select(SubagentBatchItemRow).where(SubagentBatchItemRow.batch_id.in_(jobs)))).all()
                    assert parts
                    for part in parts:
                        part.status, part.started_at, part.cancel_requested_at = "cancelled", now, now
                        part.stop_owner, part.stop_started_at, part.stop_due_at = "worker", now, now + timedelta(seconds=180)
            await _delete(made)
            await made.space_is_reclaimed()
            if still_writes:
                for _ in range(3):
                    await made.look()
                assert await made.standing() is not None
                async with made.sf() as session:
                    assert await session.scalar(sa.text("SELECT count(*) FROM subagent_batches WHERE thread_id = 't-deleted'")) == len(jobs)
                for part in parts:
                    await made.reach.batches.confirm_item_stopped(part.id, stop_owner="worker", now=now)
            await made.finish()
            async with made.sf() as session:
                for table in ("subagent_batches", "mcp_tasks"):
                    assert await session.scalar(sa.text(f"SELECT count(*) FROM {table} WHERE thread_id = 't-deleted'")) == 0

    asyncio.run(body())


def test_one_chat_that_can_not_go_holds_back_only_what_leads_to_it(copies, tmp_path, monkeypatch):
    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch) as made:
            delete_chat = removal.delete_chat

            async def fails(app, account_id, thread_id):
                if thread_id == "t-ann":
                    raise ChatRemains({"sandbox": RuntimeError()})
                return await delete_chat(app, account_id, thread_id)

            monkeypatch.setattr(removal, "delete_chat", fails)
            assert await _hers(made, "scheduled_tasks") and await _hers(made, "user_preferences")
            await _delete(made)
            await made.space_is_reclaimed()
            for _ in range(3):
                await made.look()
            async with made.sf() as session:
                assert (await account_work.removing(session))["ann"] | {"since": None} == {"since": None, "left": {"chats": 1}, "because": {"sandbox": 1}, "conversations": {"sandbox": {"ids": ["t-ann"], "more": 0}}}
                assert await session.scalar(sa.text("SELECT count(*) FROM threads_meta WHERE thread_id = 't-ann'")) == 1
                assert await session.scalar(sa.text("SELECT count(*) FROM runs WHERE thread_id = 't-ann'"))
            for table in ("scheduled_tasks", "user_preferences", "channel_connections", "projects", "telegram_bot_links"):
                assert await session_count(made, table) == 0, table
            assert not (made.home / "users/ann/skills").exists() and (made.home / "users/ann/threads/t-ann").exists()
            monkeypatch.setattr(removal, "delete_chat", delete_chat)
            await made.finish()

    async def session_count(made, table):
        column = "owner_user_id" if table in ("channel_connections", "telegram_bot_links") else "user_id"
        async with made.sf() as session:
            return await session.scalar(sa.text(f"SELECT count(*) FROM {table} WHERE {column} = 'ann'"))

    asyncio.run(body())


CONTENTS_LEFT = "SELECT count(*) FROM checkpoints WHERE thread_id = 't-half'"


async def _copied(made, name, **other):
    """One of Ann's rows once more, with something else in it."""
    table = Base.metadata.tables[name]
    async with made.sf() as session, session.begin():
        hers = dict((await session.execute(sa.select(table).where(table.c.user_id == "ann").limit(1))).mappings().one())
        if name == "run_events":
            # The next one after all that are planted, however many tables come to be filled.
            hers["id"] = await session.scalar(sa.select(sa.func.max(table.c.id))) + 1
        await session.execute(sa.insert(table).values(hers | other))


async def _checkpoint(made, chat):
    columns = "checkpoint_ns, checkpoint_id, parent_checkpoint_id, type, checkpoint, metadata"
    await made.write(f"INSERT INTO checkpoints (thread_id, {columns}) SELECT '{chat}', {columns} FROM checkpoints WHERE thread_id = 't-ann'")


def _file(folder):
    folder.mkdir(parents=True)
    (folder / "report.txt").write_text(OWN)


@pytest.mark.parametrize("fails", [None, "checkpoints", "files", "store"])
@pytest.mark.parametrize("named_by", ["runs", "run_events"])
def test_what_an_earlier_deletion_left_of_a_chat_goes_before_what_names_it(copies, tmp_path, monkeypatch, named_by, fails):
    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch) as made:
            await _checkpoint(made.made, "t-half")
            _file(made.home / "users/ann/threads/t-half")
            await _copied(made.made, named_by, thread_id="t-half", **({"run_id": "r-half", "status": "success"} if named_by == "runs" else {}))
            async with made.sf() as session:
                assert await session.scalar(sa.text(CONTENTS_LEFT))
            await _delete(made)
            await made.space_is_reclaimed()
            if fails:
                with monkeypatch.context() as patch:

                    async def broken(chat):
                        raise OSError("not now")

                    patch.setitem(chats._OUTSIDE, fails, broken)
                    patch.setattr(chats, f"_{fails}", broken)
                    for _ in range(3):
                        await made.look()
                        made.restart()
                    assert (await made.standing())["chats"], "Called done while something of the chat is left."
                    assert (made.home / "users/ann/threads/t-half").exists()
            await made.finish()
            async with made.sf() as session:
                assert await session.scalar(sa.text(CONTENTS_LEFT)) == 0
            assert not (made.home / "users/ann/threads/t-half").exists()

    asyncio.run(body())


GOES_TOO, KEPT_OPEN, NOT_OURS = "goes", "stays and keeps the work open", "is somebody else's matter"
# A chat no row gives an owner: whether its own row is there without one, what is in it, and what becomes of it.
OWNERLESS = {
    "her replies": (False, {"runs": ["ann"], "checkpoints": True, "folder": ["ann"]}, GOES_TOO),
    "her messages": (False, {"run_events": ["ann"], "checkpoints": True}, GOES_TOO),
    "only her folder": (False, {"folder": ["ann"]}, GOES_TOO),
    "only her schedule": (False, {"scheduled_tasks": ["ann"]}, GOES_TOO),
    "her replies beside empty folders": (False, {"runs": ["ann"], "empty": ["threads", "users/ben/threads"]}, GOES_TOO),
    "her upload to an old chat": (False, {"folder": ["ann"], "runs": [None], "run_events": [None], "checkpoints": True, "threads": True}, KEPT_OPEN),
    "her upload beside a file of nobody": (False, {"folder": ["ann"], "threads": True}, KEPT_OPEN),
    "her upload beside contents": (False, {"folder": ["ann"], "checkpoints": True}, KEPT_OPEN),
    "her schedule beside contents": (False, {"scheduled_tasks": ["ann"], "checkpoints": True}, KEPT_OPEN),
    "her replies and a file of nobody": (False, {"runs": ["ann"], "threads": True}, KEPT_OPEN),
    "her replies and one of nobody": (False, {"runs": ["ann", None]}, KEPT_OPEN),
    "her replies and a message of nobody": (False, {"runs": ["ann"], "run_events": [None]}, KEPT_OPEN),
    "her replies and one of Ben": (False, {"runs": ["ann", "ben"]}, KEPT_OPEN),
    "her replies and a schedule of Ben": (False, {"runs": ["ann"], "scheduled_tasks": ["ben"]}, KEPT_OPEN),
    "her replies and a file of Ben": (False, {"runs": ["ann"], "folder": ["ben"]}, KEPT_OPEN),
    "no owner, her replies": (True, {"runs": ["ann", None], "checkpoints": True}, KEPT_OPEN),
    "no owner, her messages": (True, {"run_events": ["ann"]}, KEPT_OPEN),
    "no owner, her long task": (True, {"mcp_tasks": ["ann"]}, KEPT_OPEN),
    "no owner, her folder": (True, {"folder": ["ann"]}, KEPT_OPEN),
    "no owner, what she read": (True, {"runs": [None], "checkpoints": True, "thread_read_markers": ["ann"]}, NOT_OURS),
    "no owner, an empty folder of hers": (True, {"runs": [None], "empty": ["users/ann/threads"]}, NOT_OURS),
    "nobody is named": (False, {"runs": [None], "checkpoints": True, "threads": True}, NOT_OURS),
    "Ben is named": (False, {"runs": ["ben"], "checkpoints": True, "folder": ["ben"]}, NOT_OURS),
}
_KEYS = {"runs": "run_id", "scheduled_tasks": "id", "mcp_tasks": "id"}


async def _ownerless(made, chat, own_row, holds, number):
    if own_row:
        await _copied(made, "threads_meta", thread_id=chat, user_id=None)
    for place, whose in holds.items():
        if place == "empty":
            continue
        for person in whose if isinstance(whose, list) else ():
            number += 1
            if place == "folder":
                _file(made.home / f"users/{person}/threads/{chat}")
                continue
            column = "last_thread_id" if place == "scheduled_tasks" else "thread_id"
            key = {_KEYS[place]: f"made-{number}"} if place in _KEYS else {}
            more = {"runs": {"status": "success"}, "run_events": {"seq": number}, "mcp_tasks": {"remote_task_id": f"made-{number}"}}.get(place, {})
            await _copied(made, place, **key, **more, **{column: chat, "user_id": person})
    if "checkpoints" in holds:
        await _checkpoint(made, chat)
    if "threads" in holds:
        _file(made.home / "threads" / chat)
    for parent in holds.get("empty", ()):
        (made.home / parent / chat / "user-data/uploads").mkdir(parents=True)


@pytest.mark.parametrize("becomes", [GOES_TOO, KEPT_OPEN, NOT_OURS])
def test_a_chat_without_an_owner_goes_only_where_it_is_proved_to_be_hers(copies, tmp_path, monkeypatch, becomes):
    """In doubt it stays, whole, and the deletion says so instead of being finished."""
    cases = {f"t-case-{number}": (name, *rest[:2]) for number, (name, rest) in enumerate(OWNERLESS.items()) if rest[2] == becomes}

    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch) as made:
            for number, (chat, (_name, own_row, holds)) in enumerate(cases.items(), 1):
                await _ownerless(made.made, chat, own_row, holds, number * 1000)

            async def of(chat):
                rows, files = await made.made.seen()
                # Which step a schedule is held or paused at is its own matter; that it still names the chat is not.
                return {key for key, row in rows.items() if f'"{chat}"' in row.values()} | {path for path in files if chat in path}

            before = {chat: await of(chat) for chat in cases}
            assert all(before.values())
            await _delete(made)
            await made.space_is_reclaimed()
            if becomes != KEPT_OPEN:
                await made.finish()
            else:
                for _ in range(3):
                    await made.look()
                    made.restart()
                async with made.sf() as session:
                    said = (await account_work.removing(session))["ann"]
                assert said["left"] == {"chats": len(cases)} and said["because"] == {chats.UNPROVED: len(cases)}
                assert said["conversations"] == {chats.UNPROVED: {"ids": sorted(cases), "more": 0}}
            hers = {key for keys in before.values() for key in keys if key[0] == "thread_read_markers"}
            wanted = {cases[chat][0]: set() if becomes == GOES_TOO else keys - hers for chat, keys in before.items()}
            assert {cases[chat][0]: await of(chat) for chat in cases} == wanted
            if becomes == GOES_TOO:
                assert not [path for chat in cases for path in made.home.rglob(chat)]

    asyncio.run(body())


def test_a_reservation_that_outlived_its_process_goes_too(copies, tmp_path, monkeypatch):
    """The chat was gone already, and only the row that kept others out of it was not taken back."""

    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch) as made:
            outlived = []

            async def never(run_id, **_options):
                outlived.append(run_id)

            monkeypatch.setattr(made.made.app.state.run_store, "delete_thread_operation", never)
            await _delete(made)
            await made.space_is_reclaimed()
            await made.finish()
            assert outlived
            async with made.sf() as session:
                assert await session.scalar(sa.text("SELECT count(*) FROM runs WHERE operation_kind = 'delete'")) == 0

    asyncio.run(body())


@pytest.mark.parametrize("off", [False, True], ids=["on", "off"])
@pytest.mark.parametrize("row", [True, False], ids=["whole", "without its row"])
def test_a_chat_a_colleague_is_in_stays_whole_also_while_the_colleague_is_off(copies, tmp_path, monkeypatch, row, off):
    """Turned off is not gone. And a chat whose own row was lost is still theirs together."""

    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch) as made:
            if not row:
                await made.made.write("DELETE FROM threads_meta WHERE thread_id = 't-both'")
            if off:
                async with made.sf.begin() as session:
                    session.add(DisabledIdentityRow(issuer=LOCAL_ACCOUNT_ISSUER, subject="ben", disabled_at=NOW))
            rows, files = await made.made.seen()
            await _delete(made)
            await made.space_is_reclaimed()
            await made.finish()
            rows_after, files_after = await made.made.seen()
            # What is only Ann's own goes: what she read, rated, was asked or scheduled there.
            own = {name for name, entry in ENTRIES.items() if PERSON in entry.found.values()}
            shared = {key for key, content in rows.items() if content.get("thread_id") == '"t-both"' and key[0] not in own}
            assert {key[0] for key in shared} >= {"runs", "run_events", "agent_conversation_participants", "checkpoints"}
            assert {key for key in shared if rows_after.get(key) != rows[key]} == set()
            theirs = {path for path in files if "t-both" in path and ".queued-uploads" not in path}
            assert theirs and {path for path in theirs if files_after.get(path) != files[path]} == set()

    asyncio.run(body())


async def _nobody_waits(made):
    """Look until no account has anything left to do, long after every process had its turn."""
    for _ in range(10):
        await made.made.write("UPDATE account_work SET lease_expires_at = 0, asked_at = 1")
        await made.work.look()
        async with made.sf() as session:
            waits = (await session.execute(sa.text("SELECT account_id, detail FROM account_work"))).all()
        if not waits:
            return
    raise AssertionError(f"It never ends: {waits}")


async def _chat_is_deleted(made, *, died=False):
    """What "Delete chat" does for Ben, the only one left in it."""
    async with made.made.app.state.run_manager.reserve_thread_operation("t-both", kind=ThreadOperationKind.delete, user_id=None):
        await ThreadMetaRepository(made.sf).delete("t-both", user_id=None, admission=lambda session: conversation_people.ends(session, "t-both"))
        if not died:
            await delete_thread_remains(SimpleNamespace(app=made.made.app), "t-both")


@pytest.mark.parametrize("ends", ["the other account goes too", "the other one deletes it", "that process dies"])
def test_what_kept_a_shared_chat_together_goes_when_its_last_person_ends_it(copies, tmp_path, monkeypatch, ends):
    """A row that stayed for the sake of somebody else has to go once nobody else is there, however the chat ends."""

    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch) as made:
            await _delete(made)
            await made.made.write("DELETE FROM storage_space_backings")
            await made.finish()

            async def hers():
                rows, files = await made.made.seen()
                # A shared synth stays, and with it what is found by the synth.
                named = {key[0] for key, row in rows.items() if '"t-both"' in row.values() and '"ann"' in row.values() and selection._in_chats(ENTRIES[key[0]])}
                return named, {path for path in files if "t-both" in path and "/ann/" in f"/{path}"}

            waits_for_others = {name for name, entry in ENTRIES.items() if LEFTOVER in entry.found.values()}
            named, files = await hers()
            assert named >= waits_for_others and files
            if ends == "the other account goes too":
                # Nothing works for him any more, nothing links the Space of his own here, and the made-up history of the other one has the numbers that come next.
                await made.made.write("UPDATE storage_spaces SET status = 'deleted' WHERE id = 'u-ben'")
                await made.made.write("DELETE FROM extension_execution_leases")
                await made.made.write("UPDATE storage_space_events SET generation = generation + 1000 WHERE space_id = 'p-ben'")
                async with made.sf.begin() as session:
                    session.add(DisabledIdentityRow(issuer=LOCAL_ACCOUNT_ISSUER, subject="ben", disabled_at=NOW))
                await delete_account(made.users, "ben", actor=OPERATOR, allow_no_administrator=True)
                await made.made.write("DELETE FROM storage_space_backings")
            else:
                await _chat_is_deleted(made, died=ends == "that process dies")
            made.restart()
            await made.work.begin_again()
            await _nobody_waits(made)
            assert await hers() == (set(), set())
            assert not (made.home / "users/ann").exists() and not (made.home / "chat-runtime/ann").exists()
            async with made.sf() as session:
                assert not await session.scalar(sa.text("SELECT count(*) FROM checkpoints WHERE thread_id = 't-both'"))

    asyncio.run(body())


def test_no_question_reads_a_whole_list_again_for_each_row():
    """PostgreSQL does that for NOT IN with a query once the list is long, and the look for what is left never ends."""
    gone = Gone("ann", thread_ids=("t",), synth_ids=("s",), space_ids=("p",), rowless=("r",))
    asked = [query for _name, query in (*selection.left_behind(), *selection.statements(gone, "postgresql"), *selection.left(gone, "postgresql"), *selection.names_of_chats(gone), *selection.in_chats_of_nobody("ann"))]
    asked += [statement for _name, _found_by, statement in selection.chat_statements(gone)] + [selection.allowed(whose, gone) for whose in (Whose.CHAT, Whose.SYNTH, Whose.SPACE, Whose.RECLAIMED)]
    said = [str(query.compile(dialect=postgresql.dialect())) for query in asked]
    assert len(said) > 100 and "NOT (EXISTS" in said[0]
    assert [text for text in said if re.search(r"NOT IN\s*\(\s*SELECT", text)] == []


def test_a_null_neither_hides_what_is_absent_nor_counts_as_absent():
    with sa.create_engine("sqlite://").begin() as database:
        for name, values in (("wanted", "(1), (2), (NULL)"), ("listed", "(1), (NULL)")):
            database.execute(sa.text(f"CREATE TABLE {name} (id INTEGER)"))
            database.execute(sa.text(f"INSERT INTO {name} VALUES {values}"))
        listed = sa.table("listed", sa.column("id"))
        # The same name in both, as with the ids of conversations.
        absent = sa.select(sa.column("id")).select_from(sa.table("wanted")).where(selection._absent(sa.column("id"), sa.select(listed.c.id)))
        assert database.scalars(absent).all() == [2]


@pytest.mark.parametrize("restarted", [False, True], ids=["the same process", "after a restart"])
@pytest.mark.parametrize("place", removal._OF_CHATS)
def test_files_alone_in_a_shared_chat_go_when_its_last_person_ends_it(copies, tmp_path, monkeypatch, place, restarted):
    """She only added a file, so no row of hers names the chat."""

    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch) as made:
            for name, entry in ENTRIES.items():
                for column in (column for column, whose in entry.found.items() if whose is LEFTOVER):
                    await made.made.write(f"DELETE FROM {name} WHERE thread_id = 't-both' AND {column} = 'ann'")
            for other in removal._OF_CHATS:
                shutil.rmtree(made.home / other.format(person="ann") / "t-both", ignore_errors=True)
            file = made.home / place.format(person="ann") / "t-both" / "hers.txt"
            file.parent.mkdir(parents=True)
            file.write_text(OWN)
            await _delete(made)
            await made.made.write("DELETE FROM storage_space_backings")
            await made.finish()
            await made.work.begin_again()
            assert await made.standing() is None and file.exists(), "Ben is still in it."
            await _chat_is_deleted(made)
            if restarted:
                made.restart()
            await made.work.begin_again()
            assert await made.standing() is not None, "Nothing says that her files are still there."
            await _nobody_waits(made)
            assert not file.exists() and not (made.home / "users/ann").exists() and not (made.home / "chat-runtime/ann").exists()
            await made.work.begin_again()
            assert await made.standing() is None

    asyncio.run(body())


def test_of_many_conversations_that_wait_the_list_names_some_and_counts_the_others(copies, tmp_path, monkeypatch):
    waiting = {f"t-{number:02}" for number in range(account_work.NAMED + 3)}

    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch) as made:
            await _delete(made)
            claim = await account_work.claim(made.sf, "ann")
            await account_work.report(made.sf, claim, [account_work.Open("chats", 23), account_work.Open(f"chats{account_work.BECAUSE}why", 23, which=frozenset(waiting)), account_work.Open("space", 1)])
            async with made.sf() as session:
                said = (await account_work.removing(session))["ann"]
            assert said | {"since": None} == {
                "since": None,
                "left": {"chats": 23, "space": 1},
                "because": {"why": 23},
                "conversations": {"why": {"ids": sorted(waiting)[:20], "more": 3}},
            }

    asyncio.run(body())


def test_of_an_account_a_release_before_let_go_nothing_is_begun_when_a_shared_chat_ends(copies, tmp_path, monkeypatch):
    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch) as made:
            await made.made.write("UPDATE users SET released_at = created_at WHERE id = 'ann'")
            await _chat_is_deleted(made)
            await made.work.begin_again()
            async with made.sf() as session:
                assert not await session.scalar(sa.text("SELECT count(*) FROM account_work"))

    asyncio.run(body())


def test_files_in_a_chat_that_nobody_began_keep_the_work_open(copies, tmp_path, monkeypatch):
    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch) as made:
            await made.made.write("UPDATE threads_meta SET user_id = NULL WHERE thread_id = 't-ann'")
            await _delete(made)
            await made.space_is_reclaimed()
            for _ in range(3):
                await made.look()
            async with made.sf() as session:
                said = (await account_work.removing(session))["ann"]
            assert said["left"] == {"chats": 1} and list(said["because"]) == [chats.UNPROVED]
            assert (made.home / "users/ann/threads/t-ann").exists()
            await made.made.write("UPDATE threads_meta SET user_id = 'ann' WHERE thread_id = 't-ann'")
            await made.finish()
            assert not (made.home / "users/ann").exists() or not (made.home / "users/ann/threads/t-ann").exists()

    asyncio.run(body())


@pytest.mark.parametrize("place", ["users/ann/threads", "chat-runtime/ann"])
def test_what_a_colleague_adds_to_a_shared_chat_while_her_files_go_stays(copies, tmp_path, monkeypatch, place):
    """The folder of a chat she began lies among hers, and the others in it go on writing there."""
    remove_folders = removal._remove_folders

    def meanwhile(*args):
        added = tmp_path / "home" / place / "t-both"
        added.mkdir(parents=True)
        (added / "new.txt").write_text("words of Ben")
        monkeypatch.setattr(removal, "_remove_folders", remove_folders)
        return remove_folders(*args)

    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch) as made:
            shutil.rmtree(made.home / place / "t-both", ignore_errors=True)
            monkeypatch.setattr(removal, "_remove_folders", meanwhile)
            await _delete(made)
            await made.space_is_reclaimed()
            await made.finish()
            assert (made.home / place / "t-both" / "new.txt").read_text() == "words of Ben"

    asyncio.run(body())


def _mem0(_made, monkeypatch):
    monkeypatch.setenv("MEM0_API_KEY", "synthetic-key")
    refuses = httpx.MockTransport(lambda _request: httpx.Response(503))
    monkeypatch.setattr(mem0_manager, "Mem0Client", lambda **options: Mem0Client(**options, transport=refuses))
    # A failed write is only noted by default; a deletion is none.
    return mem0_manager.Mem0Manager.from_config({"startup_policy": "tolerate"})


def _locked_index(made, _monkeypatch):
    """The files can go, but somebody else is writing in the index."""
    made.writer = sqlite3.connect(made.home / MEMORY, isolation_level=None)
    made.writer.execute("BEGIN IMMEDIATE")
    return made.memory


CANT, REFUSED = "the memory service can't delete", "the memory service refused to delete"
# Every memory service there is, refusing or without a way to delete; one that keeps nothing has nothing to refuse.
REFUSALS = {
    "mem0": (_mem0, REFUSED),
    "deermem": (_locked_index, REFUSED),
    "honcho": (lambda _made, _patch: HonchoMemoryManager.__new__(HonchoMemoryManager), CANT),
    "openviking": (lambda _made, _patch: OpenVikingMemoryManager.__new__(OpenVikingMemoryManager), CANT),
    "noop": (lambda _made, _patch: NoopMemoryManager(), None),
}


def test_every_memory_service_is_among_those_that_refuse():
    assert {folder.name for folder in Path(backends.__file__).parent.iterdir() if (folder / "__init__.py").exists()} == set(REFUSALS)


@pytest.mark.parametrize("service", list(REFUSALS))
def test_a_memory_service_that_does_not_delete_is_not_called_done(copies, tmp_path, monkeypatch, service):
    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch) as made:
            make, reason = REFUSALS[service]
            in_use = make(made, monkeypatch)
            monkeypatch.setattr(removal, "get_memory_manager", lambda: in_use)
            await _delete(made)
            await made.space_is_reclaimed()
            if reason is None:
                return await made.finish()
            for _ in range(3):
                await made.look()
                made.restart()
            async with made.sf() as session:
                said = (await account_work.removing(session))["ann"]
            assert said["left"] == {"memory": 1} and list(said["because"]) == [reason]

    asyncio.run(body())


def test_what_the_file_memory_indexed_goes_whatever_memory_is_in_use_now(copies, tmp_path, monkeypatch):
    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch) as made:
            monkeypatch.setattr(removal, "get_memory_manager", lambda: NoopMemoryManager())
            await _delete(made)
            await made.space_is_reclaimed()
            await made.finish()
            with sqlite3.connect(made.home / MEMORY) as index:
                assert index.execute("SELECT scope_user FROM memory_fts").fetchall() == [('"ben"',)]

    asyncio.run(body())


def test_a_memory_is_asked_for_again_under_its_lock(tmp_path):
    """The account may be deleted while the writer waits for the lock."""
    asked = []
    memory = DeerMem.from_config({"storage_path": str(tmp_path)}, may_write=lambda user_id: asked.append(user_id) or len(asked) == 1)
    with pytest.raises(MemoryOwnerGone):
        memory.create_fact("Likes tea.", user_id="ann", agent_name="helper")
    assert asked == ["ann", "ann"] and not list(tmp_path.rglob("memory.json")) and not list(tmp_path.rglob("*.md"))


# --- not reached yet: each of these fails on purpose ------------------------------------------


@pytest.mark.parametrize("folder", list(OPEN))
def test_open_what_says_of_nobody_whose_it_is_keeps_the_work_open(copies, tmp_path, monkeypatch, folder):
    """Nothing removes it yet, so nobody is told that the person is gone, also when no chat of theirs is left."""

    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch) as made:
            await _delete(made)
            for _ in range(3):
                await made.look()
            assert await made.standing() == {"space": 1}
            await made.space_is_reclaimed()
            planted = made.home / _own_folders()[folder]
            planted.parent.mkdir(parents=True, exist_ok=True)
            planted.write_text(OWN)
            for _ in range(4):
                await made.look()
            async with made.sf() as session:
                said = (await account_work.removing(session))["ann"]
            assert said["left"] == {"contents": 1} and len(said["because"]) == 1 and planted.exists()
            planted.unlink()
            await made.finish()

    asyncio.run(body())


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="without the native storage nothing says that a sandbox has stopped, so the work never ends")
def test_open_sandboxes_without_the_native_storage_are_ended(copies, tmp_path, monkeypatch):
    unknown = SimpleNamespace(stop_for_user=lambda _user: None)

    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch, sandboxes=unknown) as made:
            await _delete(made)
            await made.space_is_reclaimed()
            await made.finish()

    asyncio.run(body())


# --- memory that is written late ---------------------------------------------------------------


SAID = json.dumps({"user": {}, "history": {}, "newFacts": [{"content": "Likes tea.", "category": "preference", "confidence": 0.95, "scope": "user", "durability": "durable", "authority": "descriptive"}], "factsToRemove": []})


class _Model:
    """What makes facts of a conversation; ``meanwhile`` happens while it thinks."""

    def __init__(self, meanwhile=None):
        self.asked, self.meanwhile = 0, meanwhile

    def invoke(self, *_args, **_options):
        self.asked += 1
        if self.meanwhile:
            self.meanwhile()
        return SimpleNamespace(content=SAID, text=SAID, usage_metadata=None, response_metadata={})


def _another_gateway(made, monkeypatch, meanwhile=None):
    """The memory of a process that nobody tells about the deletion, with its own queue."""
    monkeypatch.setattr(engine, "_session_factory", made.sf)
    monkeypatch.setattr(engine, "_engine_loop", asyncio.get_running_loop())
    model = _Model(meanwhile)
    hooks = {"may_write": manager._collect_host_hooks()["may_write"], "host_llm_factory": lambda: model}
    return DeerMem.from_config({"storage_path": str(made.home), "debounce_seconds": 300}, **hooks), model


def _folder(made) -> set[str]:
    """What is in the person's folder; the files of a chat with somebody else stay there."""
    return {str(path.relative_to(made.home)) for path in (made.home / "users/ann").rglob("*")}


def _queued(memory, user_id="ann"):
    memory.add("t-new", [HumanMessage("I like tea."), AIMessage("Good to know.")], user_id=user_id)
    assert memory._queue.pending_count == 1


def test_a_memory_update_that_waited_elsewhere_writes_nothing_afterwards(copies, tmp_path, monkeypatch):
    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch) as made:
            memory, model = _another_gateway(made, monkeypatch)
            _queued(memory)
            await _delete(made)
            await made.space_is_reclaimed()
            await made.finish()
            left = _folder(made)
            assert await asyncio.to_thread(memory._queue.flush_sync, 20)
            assert model.asked == 0 and _folder(made) == left
            # For everybody else it goes on.
            shutil.rmtree(made.home / "users/ben")
            _queued(memory, "ben")
            assert await asyncio.to_thread(memory._queue.flush_sync, 20)
            assert model.asked == 1 and [fact["content"] for fact in (await asyncio.to_thread(memory.get_memory, user_id="ben"))["facts"]] == ["Likes tea."]

    asyncio.run(body())


def test_a_memory_update_that_was_being_made_writes_nothing_afterwards(copies, tmp_path, monkeypatch):
    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch) as made:
            thinks, goes_on = threading.Event(), threading.Event()
            memory, model = _another_gateway(made, monkeypatch, lambda: thinks.set() or goes_on.wait(100))
            _queued(memory)
            update = asyncio.create_task(asyncio.to_thread(memory._queue.flush))
            assert await asyncio.to_thread(thinks.wait, 20)
            await _delete(made)
            await made.space_is_reclaimed()
            await made.finish()
            left = _folder(made)
            goes_on.set()
            await update
            assert model.asked == 1 and _folder(made) == left

    asyncio.run(body())


WRITERS = {
    "a fact by hand": lambda memory: memory.create_fact("Likes tea.", user_id="ann"),
    "an import": lambda memory: memory.import_memory({"facts": [{"id": "f", "content": "Likes tea."}]}, user_id="ann"),
    "a change of a fact": lambda memory: memory.update_fact("f", "Likes tea.", user_id="ann"),
    "that a fact was used": lambda memory: memory._storage.record_fact_accesses(["f"], agent_name="helper", user_id="ann"),
    "how far it read": lambda memory: memory._storage.set_extraction_watermark("t-ann", ["x"], agent_name="helper", user_id="ann"),
}


@pytest.mark.parametrize("writer", WRITERS)
def test_no_writer_of_memory_makes_the_folder_again(copies, tmp_path, monkeypatch, writer):
    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch) as made:
            memory, _model = _another_gateway(made, monkeypatch)
            await _delete(made)
            await made.space_is_reclaimed()
            await made.finish()
            left = _folder(made)
            with pytest.raises(MemoryOwnerGone):
                await asyncio.to_thread(WRITERS[writer], memory)
            assert _folder(made) == left

    asyncio.run(body())


def test_the_removal_waits_for_a_write_that_was_let_in_before(copies, tmp_path, monkeypatch):
    """The write has its answer and the lock; the removal clears only after it, so nothing comes later."""

    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch) as made:
            memory, _model = _another_gateway(made, monkeypatch)
            ours, _ = _another_gateway(made, monkeypatch)
            shutil.rmtree(made.home / "users/ann")
            made.memory = ours
            writes, goes_on, commit = threading.Event(), threading.Event(), memory._storage._commit_changes_locked

            def slowly(*args, **options):
                writes.set()
                goes_on.wait(100)
                return commit(*args, **options)

            monkeypatch.setattr(memory._storage, "_commit_changes_locked", slowly)
            late = asyncio.create_task(asyncio.to_thread(memory.create_fact, "Likes tea.", user_id="ann"))
            assert await asyncio.to_thread(writes.wait, 20)
            await _delete(made)
            await made.space_is_reclaimed()
            removal_ = asyncio.create_task(made.look())
            await asyncio.sleep(3)
            assert not (removal_.done() or late.done())
            goes_on.set()
            await asyncio.gather(late, removal_)
            await made.finish()
            assert not (made.home / "users/ann").exists()

    asyncio.run(body())


def test_a_folder_of_a_chat_nobody_names_goes_from_where_it_ran_too(copies, tmp_path, monkeypatch):
    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch) as made:
            for name in ("lost", "loose.txt"):
                (made.home / "chat-runtime/ann" / name).mkdir(parents=True)
            await _delete(made)
            await made.space_is_reclaimed()
            await made.finish()
            assert {path.name for path in (made.home / "chat-runtime/ann").iterdir()} == {"t-both"}
            assert (made.home / "chat-runtime/ben").exists()

    asyncio.run(body())
