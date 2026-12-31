"""Different readers of the same interleaved histories, including a damaged binding."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from zipfile import ZipFile

import pytest
from _conversation_people_test_support import CAROL, people_case
from _storage_spaces_test_support import ALICE, BOB, operation
from sqlalchemy import select
from test_agent_conversations import join
from test_agent_instances import create
from test_agent_instances import instances as instances
from test_conversation_read_rule import record_console_batch_usage
from test_stream_frame_check import statements

from app.gateway import account_export, transcript
from app.gateway.account_export import AccountExportService, ExportJob
from app.gateway.routers import console, search
from deerflow.config.account_export_config import AccountExportConfig
from deerflow.config.paths import Paths
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow


async def histories(case):
    """Newest first. The former participant still owns the run and the thread row."""
    ids = {
        "hidden outside": await case.conversation(ALICE),
        "first": await case.conversation(BOB),
        "hidden left": await case.conversation(BOB),
        "own": (await case.threads.create(operation(), user_id="bob"))["thread_id"],
        "hidden ordinary": (await case.threads.create(operation(), user_id="alice"))["thread_id"],
        "task": await case.conversation(BOB, kind="assignment"),
        "joined": await case.conversation(ALICE),
        "last": await case.conversation(BOB),
    }
    await join(case.sf, {"thread_id": ids["hidden left"]}, CAROL)
    await join(case.sf, {"thread_id": ids["hidden left"]}, BOB, left=True)
    await join(case.sf, {"thread_id": ids["joined"]}, BOB)
    async with case.sf() as session, session.begin():
        for index, (name, key) in enumerate(ids.items()):
            row = await session.get(ThreadMetaRow, key)
            row.display_name = "Budget " + name
            row.updated_at = datetime(2025, 6, 12, tzinfo=UTC) - timedelta(days=index)
            requester = "alice" if name in {"hidden outside", "hidden ordinary"} else "bob"
            session.add(RunRow(run_id=operation(), thread_id=key, user_id=requester, status="success", created_at=row.updated_at, updated_at=row.updated_at, total_tokens=2**index))
    return ids


def answer(response):
    assert response.status_code == 200, response.text
    assert "Budget hidden" not in response.text
    return response.json()


def titles(ids, names):
    return [(ids[name], "Budget " + name) for name in names]


@pytest.mark.asyncio
async def test_synth_list_filters_before_the_page_and_counts_the_whole_installation(instances, monkeypatch):
    case = await people_case(instances, monkeypatch)
    await create(case.agents, name="Budget hidden private", sharing="private")
    other = await create(case.agents, name="Second", shared_with=BOB)
    await create(case.agents, name="Budget hidden unshared")
    expected = [(case.agent.id, 2), (other.id, 1)]
    async with case.client(BOB) as client:
        for offset, limit in [(0, 1), (1, 1), (2, 1), (0, 10)]:
            async with statements(case) as seen:
                result = answer(await client.get("/api/agent-instances", params={"limit": limit, "offset": offset}))
            assert [(row["id"], row["shared_count"]) for row in result["instances"]] == expected[offset : offset + limit]
            assert (result["synths"]["mine"], result["synths"]["in_use"]) == (0, 4)
            assert len(seen) == 7


@pytest.mark.asyncio
async def test_pages_and_counts_follow_each_readers_selection(instances, monkeypatch, tmp_path):
    case = await people_case(instances, monkeypatch)
    ids = await histories(case)
    await record_console_batch_usage(case, ids["hidden left"])
    case.app.include_router(console.router)
    case.app.include_router(search.router)
    monkeypatch.setattr(console, "get_session_factory", lambda: case.sf)
    monkeypatch.setattr(console, "list_custom_agents", lambda: [])
    listed = ["first", "own", "joined", "last"]
    matching = ["first", "own", "task", "joined", "last"]
    bound = ["first", "joined", "last"]
    synth = f"/api/agent-instances/{case.agent.id}"
    async with case.client(BOB) as client:
        for offset, limit in [(0, 1), (0, 2), (2, 2), (4, 2), (6, 2), (0, 20)]:
            page = {"limit": limit, "offset": offset}
            take = slice(offset, offset + limit)
            for query, expected in [({}, listed), ({"query": "bUDGeT"}, matching)]:
                async with statements(case) as seen:
                    rows = answer(await client.post("/api/threads/search", json=page | query))
                assert [(row["thread_id"], row["values"]["title"]) for row in rows] == titles(ids, expected[take])
                assert len(seen) == (2 if rows else 1)
            async with statements(case) as seen:
                runs = answer(await client.get("/api/console/runs", params=page))
            assert [(run["thread_id"], run["thread_title"]) for run in runs["runs"]] == titles(ids, matching[take])
            assert runs["has_more"] is (offset + limit < len(matching))
            assert len(seen) == 1
            async with statements(case) as seen:
                chats = answer(await client.get(synth + "/conversations", params=page))["conversations"]
            assert [(row["thread_id"], row["title"]) for row in chats] == titles(ids, bound[take])
            assert len(seen) == (3 if chats else 2)

        stats = answer(await client.get("/api/console/stats"))
        # The joined thread belongs to its starter. The reader requested its run.
        # Powers of two distinguish every contributing row.
        assert (stats["total_runs"], stats["total_threads"], stats["total_tokens"]) == (5, 4, 2 + 8 + 32 + 64 + 128)
        assert answer(await client.get(synth))["activity"]["open_conversations"] == 3
        assert answer(await client.post("/api/threads/search", json={"query": "Budget hidden"})) == []
        hidden = answer(await client.post("/api/search", json={"query": "Budget hidden", "types": ["thread"]}))
        assert hidden["items"] == [] and hidden["cursor"] is None

        cursor = None
        for start in (0, 2, 4):
            result = answer(await client.post("/api/search", json={"query": "Budget", "types": ["thread"], "limit": 2, "cursor": cursor}))
            assert [(row["thread_id"], row["title"]) for row in result["items"]] == titles(ids, matching[start : start + 2])
            cursor = result["cursor"]
            assert bool(cursor) is (start < 4)

        # Workspace search rechecks candidates and its lookahead before returning a title.
        for limit, count in [(1, 21), (20, 57)]:
            async with statements(case) as seen:
                result = answer(await client.post("/api/search", json={"query": "Budget", "types": ["thread"], "limit": limit}))
            assert [(row["thread_id"], row["title"]) for row in result["items"]] == titles(ids, matching[:limit])
            assert len(seen) == count

    export = AccountExportService(case.app, paths=Paths(tmp_path / "home"), config=AccountExportConfig)
    async with statements(case) as seen:
        rows = await export._conversations("bob")
    assert [(row["thread_id"], row["display_name"]) for row in rows] == titles(ids, listed)
    assert len(seen) == 1

    job = ExportJob("bob", tmp_path, datetime.now(UTC), synth_threads=frozenset(ids[name] for name in bound))
    async with statements(case) as seen:
        await export._validate_synth_access(job)
    assert len(seen) == 2
    await join(case.sf, {"thread_id": ids["joined"]}, BOB, left=True)
    with pytest.raises(account_export.ExportAccessChanged):
        await export._validate_synth_access(job)


@pytest.mark.asyncio
async def test_a_damaged_synth_name_at_each_conversation_gate(instances, monkeypatch, tmp_path):
    case = await people_case(instances, monkeypatch)
    chat = await case.conversation(BOB, title="Budget plan")
    hidden = await case.conversation(ALICE, title="Budget hidden")
    async with case.sf() as session, session.begin():
        for key in (chat, hidden):
            session.add(RunRow(run_id=operation(), thread_id=key, user_id="bob", status="success"))
    export = AccountExportService(case.app, paths=Paths(tmp_path / "home"), config=AccountExportConfig)
    case.app.include_router(search.router)
    authority = case.authority
    snapshot = SimpleNamespace(config={"configurable": {"checkpoint_id": "saved"}}, values={"messages": [{"type": "human", "content": "Draft forecast"}]})
    monkeypatch.setattr(transcript, "build_checkpoint_state_accessor", lambda *args, **kwargs: (SimpleNamespace(aget=AsyncMock(return_value=snapshot)), {}))
    job = ExportJob("bob", tmp_path, datetime.now(UTC), synth_threads=frozenset({chat}))
    for sound in (True, False):
        if not sound:
            await case.change(name="")
        assert await authority.allowed(actor=BOB, thread_id=chat) is sound
        assert await case.threads.check_access(chat, "bob", require_existing=True) is sound
        assert await authority.open_threads("bob", [chat, hidden]) == {chat}
        async with case.sf() as session:
            assert await authority.locked_permission(session, chat, "bob") is sound
            assert (await authority.synth_read_by(session, chat, "bob") is not None) is sound
            assert await authority.readable(session, [chat, hidden], "bob") == {chat}
            assert set(await session.scalars(select(ThreadMetaRow.thread_id).where(authority.usable_by("bob")))) == {chat}
            assert set(await session.scalars(select(RunRow.thread_id).where(await authority.open_to("bob", RunRow.thread_id)))) == {chat}
        assert (await case.threads.get(chat, user_id="bob"))["display_name"] == "Budget plan"
        [record] = await export._conversations("bob")
        assert record["thread_id"] == chat
        async with statements(case) as seen:
            await export._validate_synth_access(job)
        assert len(seen) == 2
        parts = account_export._Parts(tmp_path, 100_000)
        written, skipped = [], []
        try:
            entry = await export._conversation(job, parts, record, job.started_at, written, skipped)
        finally:
            parts.close()
        assert (entry["id"], entry["title"]) == (chat, "Budget plan")
        if sound:
            assert entry["message_count"] == 1 and not skipped
            with ZipFile(parts.paths[0]) as archive:
                assert b"Draft forecast" in archive.read(entry["transcripts"][1])
        else:
            assert skipped == [{"path": f"conversations/{chat}/transcript", "reason": "unreadable"}]
            assert not written and not entry["transcripts"] and not parts.paths
        async with case.client(BOB) as client:
            rows = answer(await client.post("/api/threads/search", json={"query": "Budget"}))
            assert [(row["thread_id"], row["agent_instance"]["name"]) for row in rows] == [(chat, case.agent.name if sound else "")]
            found = answer(await client.post("/api/search", json={"query": "Budget", "types": ["thread"]}))
            assert [row["thread_id"] for row in found["items"]] == ([chat] if sound else [])
            response = await client.get(f"/api/threads/{chat}/runs")
            assert response.status_code == (200 if sound else 404), response.text
