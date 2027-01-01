"""A list keeps the order of its first page and checks the current reader each time."""

import asyncio
from datetime import UTC, datetime

import pytest
from _conversation_people_test_support import CAROL, people_case
from _storage_spaces_test_support import BOB
from sqlalchemy import update
from test_agent_instances import instances as instances

from deerflow.persistence.base import Base
from deerflow.persistence.conversation_pages import Place, Walk
from deerflow.persistence.thread_meta.model import ThreadMetaRow

pytestmark = pytest.mark.asyncio


async def setup(instances, monkeypatch):
    case = await people_case(instances, monkeypatch)
    async with case.sf.kw["bind"].begin() as db:
        await db.run_sync(Base.metadata.create_all, tables=[Walk.__table__, Place.__table__])
    return case


async def page(case, cursor=None, *, reader=BOB, status=200, limit=2):
    async with case.client(reader) as client:
        client._transport.raise_app_exceptions = True
        answer = await client.post(f"/api/agent-instances/{case.agent.id}/conversations/page", json={"limit": limit, "cursor": cursor})
    assert answer.status_code == status, answer.text
    return answer.json()


async def test_order_and_current_display(instances, monkeypatch):
    case = await setup(instances, monkeypatch)
    chats = sorted([await case.conversation(BOB) for _ in range(10)])
    async with case.sf.begin() as session:
        await session.execute(update(ThreadMetaRow).values(updated_at=datetime(2020, 1, 1, tzinfo=UTC)))
    first = await page(case)
    assert [r["thread_id"] for r in first["conversations"]] == chats[:2]
    token = first["cursor"]
    await page(case, token + "a", status=409)
    await page(case, token, reader=CAROL, status=409)
    await case.conversation(BOB)
    async with case.sf.begin() as session:
        await session.execute(update(ThreadMetaRow).where(ThreadMetaRow.thread_id == chats[-1]).values(display_name="New name"))
        await session.execute(update(ThreadMetaRow).where(ThreadMetaRow.thread_id == chats[3]).values(incarnation="replacement"))
    result = []
    while token:
        answer = await page(case, token)
        result.extend(answer["conversations"])
        token = answer["cursor"]
        assert len(result) <= 8
    assert [r["thread_id"] for r in result] == chats[2:3] + chats[4:]
    assert result[-1]["title"] == "New name"


async def test_membership_is_not_transferable(instances, monkeypatch):
    case = await setup(instances, monkeypatch)
    chats = [await case.conversation(BOB) for _ in range(6)]
    for chat in chats:
        assert (await case.add(BOB, chat, CAROL)).status_code == 201
    first = await page(case, reader=CAROL)
    rest = [c for c in chats if c not in {r["thread_id"] for r in first["conversations"]}]
    for chat in rest[:-1]:
        assert (await case.leave(CAROL, chat)).status_code == 204
        assert (await case.add(BOB, chat, CAROL)).status_code == 201
    answer = await page(case, first["cursor"], reader=CAROL)
    assert [r["thread_id"] for r in answer["conversations"]] == rest[-1:]
    assert answer["cursor"] is None


async def test_data_changes_page_preview_retention_and_capacity(instances, monkeypatch, tmp_path):
    import json

    from sqlalchemy import func, select

    from deerflow.config import discovery_limits
    from deerflow.persistence.user.model import UserRow

    case = await setup(instances, monkeypatch)
    for _ in range(4):
        chat = await case.conversation(BOB)
        await case.app.state.run_event_store.put(thread_id=chat, run_id="one-" + chat, category="message", event_type="llm.ai.response", content={"type": "ai", "id": "a", "content": "displayed words"})
    path = tmp_path / "list.json"
    monkeypatch.setattr(discovery_limits, "PACK", path)
    await page(case, status=503)
    path.write_text("{}", encoding="utf-8")
    await page(case, status=503)

    def configure(**changes):
        data = dict(preview=4, page=1, seconds=60, orders=1, positions=10, batch=4, group_page=4)
        path.write_text(json.dumps(data | changes), encoding="utf-8")

    configure()
    first = await page(case, limit=None)
    assert len(first["conversations"]) == 1
    assert first["conversations"][0]["preview"] == "disp"
    configure(preview=9, page=3)
    second = await page(case, limit=None)
    assert len(second["conversations"]) == 3
    assert second["conversations"][0]["preview"] == "displayed"
    await page(case, first["cursor"], status=409)
    async with case.sf.begin() as session:
        assert await session.scalar(select(func.count()).select_from(Walk)) == 1
        assert await session.scalar(select(func.count()).select_from(Place)) == 4
        await session.execute(update(Walk).values(expires=datetime(2020, 1, 1, tzinfo=UTC)))
    await page(case, second["cursor"], status=409)
    configure(positions=3)
    await page(case, status=503)
    configure()
    async with case.sf.begin() as session:
        (await session.get(UserRow, "bob")).token_version += 1
    await page(case, status=401)


@pytest.mark.parametrize("backend", ["memory", "jsonl"])
@pytest.mark.parametrize("withdraw", ["regenerate", "delete"])
async def test_preview_withdrawn_while_reading_another_chat(instances, monkeypatch, tmp_path, backend, withdraw):
    from app.gateway import conversation_pages
    from deerflow.runtime.events.store.jsonl import JsonlRunEventStore

    case = await setup(instances, monkeypatch)
    state = case.app.state
    if backend == "jsonl":
        state.run_event_store = JsonlRunEventStore(tmp_path / "events")
    chats = sorted([await case.conversation(BOB) for _ in range(2)])
    async with case.sf.begin() as session:
        await session.execute(update(ThreadMetaRow).values(updated_at=datetime(2020, 1, 1, tzinfo=UTC)))
    for chat in chats:
        await state.run_event_store.put(thread_id=chat, run_id="source", category="message", event_type="llm.ai.response", content={"type": "ai", "id": "a", "content": "old words"})

    read = conversation_pages.read_visible_message_page
    waiting, resume = asyncio.Event(), asyncio.Event()

    async def delayed(**kwargs):
        if kwargs["thread_id"] == chats[1]:
            waiting.set()
            await resume.wait()
        return await read(**kwargs)

    monkeypatch.setattr(conversation_pages, "read_visible_message_page", delayed)
    async with asyncio.timeout(30), asyncio.TaskGroup() as tasks:
        pending = tasks.create_task(page(case))
        await waiting.wait()
        if withdraw == "regenerate":
            await state.run_store.put("replacement", thread_id=chats[0], user_id="bob", status="success", metadata={"regenerate_from_run_id": "source"}, model_name="m")
        else:
            await state.run_event_store.delete_by_run(chats[0], "source", user_id=None)
        resume.set()
    assert [row["preview"] for row in pending.result()["conversations"]] == ["", "old words"]
