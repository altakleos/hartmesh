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
    original = conversation_pages.default_history_hidden_run_ids
    changed = False

    async def replay(*args, **kwargs):
        nonlocal changed
        hidden = await original(*args, **kwargs)
        if not changed:
            changed = True
            await post(chat, "replacement", text="after", metadata={"regenerate_from_run_id": "first", "edit_from_message_id": "first", "edit_message_id": "replacement", "replay_kind": "edit"})
        return hidden

    monkeypatch.setattr(conversation_pages, "default_history_hidden_run_ids", replay)
    row = (await listing(chat))[chat.thread]
    assert changed and (row["preview"], row["colleague_unread"]) == ("after", True)
