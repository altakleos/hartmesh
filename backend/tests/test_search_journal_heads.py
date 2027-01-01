from dataclasses import replace
from datetime import UTC, datetime

import pytest
from test_agent_instances import instances as instances

from app.gateway.search_corpus import GatewaySearchCorpus
from deerflow.persistence.engine import close_engine, get_session_factory, init_engine
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.run.sql import RunRepository
from deerflow.persistence.thread_meta.sql import ThreadMetaRepository
from deerflow.persistence.user.model import UserRow
from deerflow.runtime.events.store.db import DbRunEventStore
from deerflow.runtime.runs.manager import RunManager


@pytest.mark.asyncio
async def test_fixed_page_streams_edit_history_and_counts_file_only_activity(instances, monkeypatch):
    import hashlib
    import json
    from types import SimpleNamespace as NS
    from unittest.mock import AsyncMock

    from sqlalchemy import event
    from test_agent_conversations import conversations

    from app.gateway import discovery_groups as groups
    from deerflow.persistence.base import Base
    from deerflow.persistence.models.run_event import RunEventRow, RunEventThreadSeqRow
    from deerflow.runtime.user_context import reset_current_user, set_current_user

    *_, sf = await conversations(instances)
    async with sf.kw["bind"].begin() as db:
        await db.run_sync(Base.metadata.create_all, tables=[RunEventRow.__table__, RunEventThreadSeqRow.__table__])
    owner = "reader"
    token = set_current_user(NS(id=owner))
    try:
        threads = ThreadMetaRepository(sf)
        events = DbRunEventStore(sf)
        manager = RunManager(RunRepository(sf))
        corpus = GatewaySearchCorpus(threads, events, manager, owner)
        corpus.page_size = 4
        await threads.create("chat", user_id=owner)
        chat = await corpus.thread("chat")
        for day, text in [(1, "visible"), (2, "")]:
            await events.put(
                thread_id="chat",
                run_id="discussion",
                category="message",
                event_type="message",
                content={"id": "1", "type": "human", "content": text} if text else {"type": "human", "content": "", "additional_kwargs": {"files": ["note.txt"]}},
                created_at=datetime(2025, 1, day, tzinfo=UTC).isoformat(),
            )

        async def discussions():
            yield "chat"

        task = NS(kind="schedule", key="schedule:t", title="task", words=(), at=datetime(2024, 1, 1, tzinfo=UTC), completed_once=True, discussions=discussions, public=lambda: dict(id="t"))
        monkeypatch.setattr(groups.tasks, "parent", AsyncMock(return_value=task))
        batches = []

        @event.listens_for(sf.kw["bind"].sync_engine, "before_cursor_execute")
        def monitor(conn, cursor, sql, params, context, many):
            if "FROM runs " in sql and "ORDER BY runs.created_at, runs.run_id" in sql:
                batches.append(context.execution_options.get("yield_per"))

        lookup = AsyncMock(wraps=manager.candidate_replay_lookup)
        monkeypatch.setattr(manager, "candidate_replay_lookup", lookup)
        facts = []
        for count in (8, 512):
            async with sf.begin() as session:
                for n in range(len(facts), count):
                    key = f"edit-{n:04}"
                    session.add(RunRow(run_id=key, thread_id="chat", user_id=owner, status="success", created_at=datetime(2025, 1, 1, tzinfo=UTC), metadata_json={"regenerate_from_run_id": "source", "replay_kind": "edit"}))
                    facts.append([key, "source", "edit", "success"])
            expected = hashlib.sha256(json.dumps([chat.incarnation, None, owner, False, facts, []]).encode()).hexdigest()
            assert (await corpus.index_heads((chat,)))["chat"] == (expected, 2)
            assert (await corpus.latest_messages(chat, {"1"}))["1"].text == "visible"
        assert batches == [4, 4]
        assert lookup.await_count == 2
        corpus.request = NS(state=NS(auth=NS(has_permission=lambda *_: True)))
        monkeypatch.setattr(corpus, "_inspect", AsyncMock(return_value=True))
        monkeypatch.setattr(corpus, "_evidence_user", AsyncMock(return_value=owner))
        page = groups.Page(None, 1)
        await groups.work(corpus, NS(terms=(), date=lambda _: ()), {"chats": page}, task, 1)
        assert page.result()["items"][0]["at"].startswith("2025-01-02")
        assert lookup.await_count == 3
    finally:
        reset_current_user(token)


@pytest.mark.anyio
async def test_journal_append_replay_and_seat_release_update_search_admission(tmp_path):
    await init_engine("sqlite", url=f"sqlite+aiosqlite:///{tmp_path / 'heads.db'}", sqlite_dir=str(tmp_path))
    try:
        sf = get_session_factory()
        threads = ThreadMetaRepository(sf)
        events = DbRunEventStore(sf)
        manager = RunManager(RunRepository(sf))
        owner = "e203cabc-4fd4-43ea-bc6c-e0bed11ad912"
        corpus = GatewaySearchCorpus(threads, events, manager, owner)
        async with sf.begin() as session:
            session.add(UserRow(id=owner, email="owner@example.org"))
        await threads.create("chat", user_id=owner)
        await threads.create("foreign", user_id="other")
        chat = await corpus.thread("chat")
        foreign = replace(chat, thread_id="foreign")
        old = await corpus.index_heads((chat, foreign))
        assert set(old) == {"chat"}
        from types import SimpleNamespace

        from app.gateway.auth_disabled import AUTH_SOURCE_PAT, AUTH_SOURCE_SESSION

        state = SimpleNamespace(user=SimpleNamespace(system_role="admin"), auth_source=AUTH_SOURCE_SESSION)
        corpus.request = SimpleNamespace(state=state)
        privileged = await corpus.index_heads((chat,))
        assert privileged["chat"][0] != old["chat"][0]
        state.auth_source = AUTH_SOURCE_PAT
        assert await corpus.index_heads((chat,)) == old
        corpus.request = None
        await events.put(thread_id="chat", run_id="source", category="message", event_type="message", content={"id": "m", "type": "ai", "content": "reply"})
        changed = await corpus.index_heads((chat,))
        assert changed["chat"] == (old["chat"][0], 1)
        async with sf.begin() as session:
            session.add(RunRow(run_id="edit", thread_id="chat", user_id=owner, status="success", metadata_json={"regenerate_from_run_id": "source"}))
        after_edit = await corpus.index_heads((chat,))
        assert after_edit["chat"][0] != changed["chat"][0]
        async with sf.begin() as session:
            assert await corpus.admit_index_write(session, chat)
            assert not await corpus.admit_index_write(session, replace(chat, incarnation="old"))
            assert not await corpus.admit_index_write(session, foreign)
            (await session.get(UserRow, owner)).released_at = datetime.now(UTC)
        async with sf.begin() as session:
            assert not await corpus.admit_index_write(session, chat)
    finally:
        await close_engine()


@pytest.mark.anyio
async def test_sql_title_enumeration_shares_the_scoped_row_projection(tmp_path, monkeypatch):
    from unittest.mock import AsyncMock

    from deerflow.runtime.events.store.memory import MemoryRunEventStore

    await init_engine("sqlite", url=f"sqlite+aiosqlite:///{tmp_path / 'listed.db'}", sqlite_dir=str(tmp_path))
    try:
        store = ThreadMetaRepository(get_session_factory())
        corpus = GatewaySearchCorpus(store, MemoryRunEventStore(), RunManager(), "reader")
        for tid, owner, meta in (("public-to-reader", "reader", {}), ("sidecar", "reader", {"deerflow_sidecar": True}), ("other", "other", {})):
            await store.create(tid, user_id=owner, display_name=tid, metadata=meta)
        wanted = corpus.project_thread(await store.get("public-to-reader", user_id="reader"))
        monkeypatch.setattr(store, "search", AsyncMock(side_effect=AssertionError("do not sort and page all SQL metadata for title selection")))
        assert [item async for item in corpus.listed_threads()] == [wanted]
        assert await corpus.threads() == (wanted,)
    finally:
        await close_engine()
