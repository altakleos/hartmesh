"""Two participants and independent browser views, on both SQL stores."""

from types import SimpleNamespace

import pytest
import pytest_asyncio
from _conversation_people_test_support import CAROL, people_case
from _storage_spaces_test_support import BOB
from test_agent_instances import instances as instances
from test_agent_instances import set_access
from test_conversation_read_rule import told

from app.gateway.auth.config import AuthConfig
from deerflow.persistence.base import Base
from deerflow.persistence.conversation_pages import Place, Walk
from deerflow.persistence.models.run_event import RunEventRow, RunEventThreadSeqRow
from deerflow.persistence.thread_reads.model import ThreadReadMarkerRow, ThreadReadVersionRow
from deerflow.persistence.thread_reads.sql import ThreadReadRepository
from deerflow.runtime.events.store.db import DbRunEventStore

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def chat(instances, monkeypatch):
    monkeypatch.setattr("app.gateway.auth.config._auth_config", AuthConfig(jwt_secret="x" * 48))
    case = await people_case(instances, monkeypatch)
    async with case.sf.kw["bind"].begin() as conn:
        await conn.run_sync(Base.metadata.create_all, tables=[m.__table__ for m in (RunEventRow, RunEventThreadSeqRow, ThreadReadMarkerRow, ThreadReadVersionRow, Walk, Place)])
    state = case.app.state
    state.run_event_store = DbRunEventStore(case.sf)
    state.thread_read_repo = ThreadReadRepository(case.sf)
    thread, _ = await told(case, monkeypatch)
    case.thread = thread
    case.url_base = f"/api/threads/{thread}/messages"
    assert (await case.add(BOB, thread, CAROL)).status_code == 201
    return case


async def post(case, key, *, sender="carol", extra=None, metadata=None, text=""):
    state = case.app.state
    await state.run_store.put(key, thread_id=case.thread, user_id=sender, status="success", metadata=metadata or {}, model_name="m")
    message = {"type": "human", "content": text, "id": key, "additional_kwargs": {"sender_id": sender, "files": [{"name": "sheet.csv"}], **(extra or {})}}
    await state.run_event_store.put_batch([dict(thread_id=case.thread, user_id=sender, run_id=key, category="message", event_type="llm.human.input", content=message)])


async def unread(case):
    from app.gateway.colleague_reads import unread

    return await unread(SimpleNamespace(app=case.app), case.thread, "bob")


async def view(case, client):
    response = await client.get(case.url_base + "/view", params={"limit": 1})
    assert response.status_code == 200, response.text
    return response.json()["position"]


async def reasons(case, client):
    page = await client.post(f"/api/agent-instances/{case.agent.id}/conversations/page", json={})
    assert page.status_code == 200, page.text
    (row,) = page.json()["conversations"]
    return row["work_unread"], row["colleague_unread"]


async def test_read_only_what_was_seen(chat):
    state = chat.app.state
    async with chat.client(BOB) as client:
        first = await view(chat, client)
        assert (await client.get(chat.url_base + "/view?before_seq=2")).status_code == 422
        assert "position" not in (await client.get(chat.url_base + "/page?before_seq=2")).json()
        assert await unread(chat) is False
        await post(chat, "first")
        assert await unread(chat)
        older = await view(chat, client)
        await post(chat, "second")
        await state.run_store.put("next", thread_id=chat.thread, user_id="bob", status="success", metadata={"deerflow_origin": {"kind": "schedule"}}, model_name="m")
        url = chat.url_base + "/acknowledge"
        accepted = await client.post(url, json={"position": older})
        assert accepted.status_code == 200
        assert accepted.json() == {"read_version": 1, "colleague_version": 1}
        assert await unread(chat)
        assert await state.thread_read_repo.unread_thread_ids(user_id="bob", thread_ids=[chat.thread]) == {chat.thread}
        assert (await client.post(url, json={"position": first})).status_code == 200
        assert (await client.post(url, json={"position": first + "x"})).status_code == 400
        assert (await client.post(f"/api/threads/{chat.thread}/read")).status_code == 200
        assert await unread(chat)
        latest = await view(chat, client)
        async with chat.client(BOB) as second:
            assert await reasons(chat, second) == (False, True)
        await chat.change(status="suspended")
        for position in [latest, older, latest]:
            accepted = await client.post(url, json={"position": position})
            assert accepted.status_code == 200
            assert accepted.json() == {"read_version": 2, "colleague_version": 2}
            assert not await unread(chat)
        assert await state.thread_read_repo.read_version(user_id="bob") == 2
        async with chat.client(BOB) as second:
            assert await reasons(chat, second) == (False, False)


async def test_reentry_and_revocation(chat):
    async with chat.client(BOB) as client, chat.client(CAROL) as colleague:
        token = {"position": await view(chat, client)}
        url = chat.url_base + "/acknowledge"
        assert (await colleague.post(url, json=token)).status_code == 400
        await set_access(chat.sf, chat.agent.id, BOB, None)
        await post(chat, "lapse")
        assert (await client.post(url, json=token)).status_code == 404
        await set_access(chat.sf, chat.agent.id, BOB, "shared")
        assert (await client.post(url, json=token)).status_code == 200
        assert await unread(chat)
        assert (await chat.leave(BOB, chat.thread)).status_code == 204
        assert (await chat.add(CAROL, chat.thread, BOB)).status_code == 201
        assert not await unread(chat)
        assert (await client.post(url, json=token)).status_code == 400


async def test_edits_keep_the_original_position(chat):
    async with chat.client(BOB) as client:
        await post(chat, "host", extra={"sender_kind": "host"})
        await post(chat, "forged", extra={"sender_id": "alice"})
        await post(chat, "own", sender="bob")
        await post(chat, "hidden", extra={"hide_from_ui": True})
        assert not await unread(chat)
        await post(chat, "original")
        token = await view(chat, client)
        for old, new in [("original", "edited"), ("edited", "again")]:
            await post(chat, new, metadata={"regenerate_from_run_id": old, "edit_from_message_id": old, "edit_message_id": new, "replay_kind": "edit"})
            if old == "original":
                assert await unread(chat)
                assert (await client.post(chat.url_base + "/acknowledge", json={"position": token})).status_code == 200
            assert not await unread(chat)


async def test_stale_session_incarnation_and_removed_message(chat):
    from sqlalchemy import delete

    from deerflow.persistence.thread_meta.model import ThreadMetaRow
    from deerflow.persistence.user.model import UserRow

    async with chat.client(BOB) as client:
        await post(chat, "removed")
        url = chat.url_base + "/acknowledge"
        token = {"position": await view(chat, client)}
        assert await unread(chat)
        async with chat.sf.begin() as session:
            await session.execute(delete(RunEventRow).where(RunEventRow.run_id == "removed"))
            (await session.get(UserRow, "bob")).token_version += 1
        assert not await unread(chat)
        assert (await client.post(url, json=token)).status_code == 401
        async with chat.sf.begin() as session:
            (await session.get(UserRow, "bob")).token_version = 0
            (await session.get(ThreadMetaRow, chat.thread)).incarnation = "f" * 32
        assert (await client.post(url, json=token)).status_code == 400


async def listing(chat):
    async with chat.client(BOB) as client:
        client._transport.raise_app_exceptions = True
        page = await client.post(f"/api/agent-instances/{chat.agent.id}/conversations/page", json={})
        assert page.status_code == 200, page.text
        return {row["thread_id"]: row for row in page.json()["conversations"]}


@pytest.mark.parametrize("hidden", ["flag", "reminder", "loop_warning", "todo_reminder", "todo_completion_reminder", "summary"])
async def test_hidden_tail_does_not_replace_visible_words_or_mark_a_colleague(chat, hidden):
    from deerflow.agent_instances.hidden_context import REMINDER_KEY

    extra = {"sender_id": "carol"}
    if hidden in {"flag", "reminder"}:
        extra[REMINDER_KEY if hidden == "reminder" else "hide_from_ui"] = True
    state = chat.app.state
    await state.run_store.put("tail", thread_id=chat.thread, user_id="carol", status="success", model_name="m")
    message = {"type": "human", "content": "not displayed", "id": "tail", "name": hidden, "additional_kwargs": extra}
    await state.run_event_store.put_batch([dict(thread_id=chat.thread, user_id="carol", run_id="tail", category="message", event_type="llm.human.input", content=message)])
    row = (await listing(chat))[chat.thread]
    assert (row["preview"], row["colleague_unread"]) == ("Anna earns 90", False)
    await post(chat, "attachment")
    row = (await listing(chat))[chat.thread]
    assert (row["preview"], row["colleague_unread"]) == ("", True)


async def test_recheck_after_another_conversation_waits(chat, monkeypatch):
    from datetime import UTC, datetime

    from sqlalchemy import delete

    from deerflow.persistence.thread_meta.model import ThreadMetaRow

    other = await chat.conversation(BOB)
    await post(chat, "removed")
    async with chat.sf.begin() as session:
        (await session.get(ThreadMetaRow, other)).updated_at = datetime(2000, 1, 1, tzinfo=UTC)
    manager = chat.app.state.run_manager
    original = manager.has_inflight

    async def wait(thread):
        if thread == other:
            async with chat.sf.begin() as session:
                await session.execute(delete(RunEventRow).where(RunEventRow.run_id == "removed"))
        return await original(thread)

    monkeypatch.setattr(manager, "has_inflight", wait)
    rows = await listing(chat)
    assert list(rows) == [chat.thread, other]
    assert (rows[chat.thread]["preview"], rows[chat.thread]["colleague_unread"]) == ("Anna earns 90", False)


async def test_newest_view_skips_a_private_reminder_before_paging(chat):
    from deerflow.agent_instances.hidden_context import REMINDER_KEY

    await chat.app.state.run_event_store.put(
        thread_id=chat.thread,
        run_id="finished",
        category="message",
        event_type="llm.human.input",
        content={"type": "human", "id": "reminder", "content": "hidden words", "additional_kwargs": {REMINDER_KEY: True}},
    )
    async with chat.client(BOB) as client:
        result = await client.get(chat.url_base + "/view", params={"limit": 1})
        assert result.status_code == 200
        assert [row["content"]["content"] for row in result.json()["data"]] == ["Anna earns 90"]
        assert not result.json()["has_more"]


async def test_edit_during_visibility_check_is_read_again_without_losing_the_page(chat, monkeypatch):
    from app.gateway import conversation_pages

    await post(chat, "first", text="before")
    original = conversation_pages.history_visibility
    changed = False

    async def replay(*args, **kwargs):
        nonlocal changed
        hidden = await original(*args, **kwargs)
        if not changed:
            changed = True
            await post(chat, "replacement", text="after", metadata={"regenerate_from_run_id": "first", "edit_from_message_id": "first", "edit_message_id": "replacement", "replay_kind": "edit"})
        return hidden

    monkeypatch.setattr(conversation_pages, "history_visibility", replay)
    row = (await listing(chat))[chat.thread]
    assert changed and (row["preview"], row["colleague_unread"]) == ("after", True)


@pytest.mark.parametrize("change", ["edit", "hide", "remove", "append"])
async def test_newest_view_rechecks_the_messages_after_enrichment(chat, monkeypatch, change):
    import asyncio

    from sqlalchemy import delete

    from app.gateway.routers import thread_runs

    await post(chat, "original", text="withdrawn words")
    enriched, resume = asyncio.Event(), asyncio.Event()
    original = thread_runs._enrich_thread_message_page

    async def delayed(*args, **kwargs):
        result = await original(*args, **kwargs)
        enriched.set()
        await resume.wait()
        return result

    monkeypatch.setattr(thread_runs, "_enrich_thread_message_page", delayed)
    async with chat.client(BOB) as client, asyncio.timeout(20), asyncio.TaskGroup() as tasks:
        opening = tasks.create_task(client.get(chat.url_base + "/view"))
        await enriched.wait()
        if change == "append":
            await post(chat, "later", text="new contribution")
        elif change == "remove":
            async with chat.sf.begin() as session:
                await session.execute(delete(RunEventRow).where(RunEventRow.thread_id == chat.thread, RunEventRow.run_id == "original"))
        elif change == "hide":
            # A successful regeneration hides its source, even before any new message arrives.
            await chat.app.state.run_store.put("redone", thread_id=chat.thread, user_id="carol", status="success", metadata={"regenerate_from_run_id": "original"}, model_name="m")
        else:
            await post(chat, "edit", text="new words", metadata={"regenerate_from_run_id": "original", "replay_kind": "edit", "edit_from_message_id": "original", "edit_message_id": "edit"})
        resume.set()

    stale = opening.result()
    if change == "append":
        assert stale.status_code == 200 and "new contribution" not in stale.text
        async with chat.client(BOB) as client:
            assert (await client.post(chat.url_base + "/acknowledge", json={"position": stale.json()["position"]})).status_code == 200
        assert await unread(chat)
        return
    assert stale.status_code == 409
    assert "withdrawn words" not in stale.text and "position" not in stale.json()
    async with chat.client(BOB) as client:
        fresh = await client.get(chat.url_base + "/view")
    assert fresh.status_code == 200 and fresh.json()["position"]
    assert "withdrawn words" not in fresh.text
    assert ("new words" in fresh.text) == (change == "edit")


@pytest.mark.parametrize("operation", ["list", "view"])
async def test_one_row_does_not_load_historical_edit_payloads(chat, operation):
    from sqlalchemy import event, insert

    from deerflow.persistence.run.model import RunRow

    await post(chat, "current", text="current words")
    payloads = []

    def loaded(row, context):
        if row.run_id.startswith("historical-"):
            payloads.append(row.run_id)

    for start, end in [(0, 4), (4, 260)]:
        async with chat.sf.begin() as session:
            await session.execute(
                insert(RunRow),
                [
                    dict(
                        thread_id=chat.thread,
                        run_id=f"historical-{n}",
                        status="success",
                        user_id="carol",
                        metadata_json={"replay_kind": "edit", "regenerate_from_run_id": f"previous-{n}", "edit_text": "x" * 1024},
                        run_inputs_json={"input": "y" * 1024},
                    )
                    for n in range(start, end)
                ],
            )
        event.listen(RunRow, "load", loaded)
        try:
            if operation == "list":
                assert (await listing(chat))[chat.thread]["preview"] == "current words"
            else:
                async with chat.client(BOB) as client:
                    response = await client.get(chat.url_base + "/view", params={"limit": 1})
                    assert response.status_code == 200
                    assert response.json()["data"][0]["content"]["content"] == "current words"
        finally:
            event.remove(RunRow, "load", loaded)
    assert len(payloads) == 0


async def test_candidate_visibility_matches_history_with_live_overrides(chat):
    from app.gateway.conversation_reader import default_history_hidden_run_ids, history_visibility
    from deerflow.runtime.runs.schemas import RunStatus

    state = chat.app.state
    manager = state.run_manager
    attempts = [
        ("retry", "old", "success", "edit"),
        ("failed", "other", "error", "edit"),
        ("pending", "early", "running", "edit"),
        ("regen", "answer", "success", "regenerate"),
        ("older", "same", "timeout", "edit"),
        ("newer", "same", "interrupted", "edit"),
    ]
    for key, source, status, kind in attempts:
        await state.run_store.put(key, thread_id=chat.thread, user_id="carol", status=status, metadata={"regenerate_from_run_id": source, "replay_kind": kind}, model_name="m")

    async def verify():
        expected = await default_history_hidden_run_ids(manager, chat.thread, user_id=None)
        hidden = await history_visibility(manager, chat.thread, user_id=None)
        for key, source, _, _ in attempts:
            for candidate in (source, key):
                assert await hidden([candidate]) == expected.intersection([candidate])
        return expected

    assert await verify() == {"old", "failed", "early", "answer", "older", "newer"}
    for key, status in (("retry", RunStatus.error), ("failed", RunStatus.success), ("regen", RunStatus.error)):
        record = manager._record_from_store(await state.run_store.get(key, user_id=None))
        record.status = status
        async with manager._lock:
            manager._runs[key] = record
            manager._index_run_locked(record)
    assert await verify() == {"retry", "other", "early", "older", "newer"}


async def test_one_source_with_many_retries_returns_only_current_evidence(chat, monkeypatch):
    from sqlalchemy import insert
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.gateway.conversation_reader import history_visibility
    from deerflow.persistence.run.model import RunRow

    async with chat.sf.begin() as session:
        await session.execute(insert(RunRow), [dict(thread_id=chat.thread, run_id=f"retry-{n}", status="error", user_id="carol", metadata_json={"replay_kind": "edit", "regenerate_from_run_id": "same"}) for n in range(260)])
    visibility = await history_visibility(chat.app.state.run_manager, chat.thread, user_id=None)
    streamed = []
    original = AsyncSession.stream

    async def measure(self, *args, **kwargs):
        rows = await original(self, *args, **kwargs)

        class Measured:
            async def __aiter__(self):
                async for row in rows:
                    streamed.append(row)
                    yield row

            async def close(self):
                await rows.close()

        return Measured()

    monkeypatch.setattr(AsyncSession, "stream", measure)
    assert await visibility(["same", "retry-0"]) == {"retry-0"}
    assert 1 <= len(streamed) <= 2
