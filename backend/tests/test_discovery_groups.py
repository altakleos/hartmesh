"""A grouped result uses the same admission as the ordinary search."""

import pytest
from _conversation_people_test_support import CAROL, people_case
from _storage_spaces_test_support import BOB
from test_agent_instances import instances as instances

from app.gateway.auth.config import AuthConfig
from app.gateway.routers import search

pytestmark = pytest.mark.asyncio


async def test_group_pages(instances, monkeypatch, tmp_path):
    from app.gateway import discover_tasks

    async def parent(*_):
        return None

    async def tasks(*_):
        if False:
            yield

    monkeypatch.setattr(discover_tasks, "parent", parent)
    monkeypatch.setattr(discover_tasks, "tasks", tasks)
    monkeypatch.setattr("app.gateway.auth.config._auth_config", AuthConfig(jwt_secret="x" * 48))
    case = await people_case(instances, monkeypatch)
    case.app.include_router(search.router)
    chats = [await case.conversation(BOB, title=f"Walnut.Straße {i}") for i in range(7)]
    await case.conversation(CAROL, title="Walnut.Straße confidential")
    url = "/api/search/groups"
    body = dict(group="chats", query="Stras_walnut", locale="en-US", time_zone="UTC", limit=4)
    async with case.client(BOB) as client:
        client._transport.raise_app_exceptions = True
        assert (await client.post(url, json={"query": "walnut"})).status_code == 422
        first = await client.post(url, json=body)
        assert first.status_code == 200, first.text
        page = first.json()["chats"]
        assert page["total"] == 7
        assert [item["thread_id"] for item in page["items"]] == chats[::-1][:4]
        cursor = page["cursor"]
        assert cursor
        assert (await client.post(url, json=body | dict(query="secret", cursor=cursor))).status_code == 409
        second = await client.post(url, json=body | dict(cursor=cursor))
        assert [item["thread_id"] for item in second.json()["chats"]["items"]] == chats[::-1][4:]
        assert second.json()["chats"]["cursor"] is None
        recent = await client.post(url, json=body | dict(group="recent", query="._"))
        assert [r["thread_id"] for r in recent.json()["recent"]["items"]] == chats[::-1][:4]
        import json

        from deerflow.config import discovery_limits

        data = json.loads(discovery_limits.PACK.read_text())
        pack = tmp_path / "pack.json"
        pack.write_text(json.dumps(data | dict(batch=2)))
        monkeypatch.setattr(discovery_limits, "PACK", pack)
        rows = []
        position = None
        for i in range(12):
            response = await client.post(url, json=body | dict(cursor=position))
            result = response.json()["chats"]
            if i == 0:
                assert result["coverage"] == "partial" and not result["items"] and result["more"]
            rows.extend(row["thread_id"] for row in result["items"])
            position = result["cursor"]
            if not position:
                break
        assert position is None
        assert rows == chats[::-1]
    async with case.client(CAROL) as client:
        assert (await client.post(url, json=body | dict(cursor=cursor))).status_code == 409


async def test_grouped_http_uses_current_task_and_chat_readers(instances, monkeypatch, tmp_path):
    from test_discover_tasks import schedule

    from app.gateway.auth import people
    from deerflow.persistence.scheduled_tasks.sql import ScheduledTaskRepository

    monkeypatch.setattr("app.gateway.auth.config._auth_config", AuthConfig(jwt_secret="x" * 48))
    from test_discover_people import BOB

    monkeypatch.setattr("_conversation_people_test_support.BOB", BOB)
    case = await people_case(instances, monkeypatch, shared_with=(BOB,))
    case.app.include_router(search.router)
    case.app.state.scheduled_task_repo = ScheduledTaskRepository(case.sf)

    from app.gateway.auth.repositories.sqlite import SQLiteUserRepository

    repo = SQLiteUserRepository(case.sf)
    monkeypatch.setattr(people, "get_user_repo", lambda: repo)
    task = schedule("visible")
    task.user_id = BOB.subject_id
    async with case.sf.begin() as session:
        session.add_all([task, schedule("hidden")])
    chat = await case.conversation(BOB, title="Friday notes")
    url = "/api/search/groups"
    import json

    from deerflow.config import discovery_limits

    data = json.loads(discovery_limits.PACK.read_text())
    data_limits = data
    assert data["group_page"] == 4
    async with case.client(BOB) as client:
        client._transport.raise_app_exceptions = True
        resp = await client.post(url, json=dict(query="Friday", locale="en-US", time_zone="UTC"))
        assert resp.status_code == 200, resp.text
        assert resp.headers["cache-control"] == "private, no-store"
        data = resp.json()
        assert set(data) == {"chats", "tasks", "files", "people"}
        assert [item["thread_id"] for item in data["chats"]["items"]] == [chat]
        assert [item["id"] for item in data["tasks"]["items"]] == ["visible"]
        assert "hidden" not in resp.text
        await case.conversation(BOB, title="Friday additional")
        pack = tmp_path / "limits.json"
        monkeypatch.setattr(discovery_limits, "PACK", pack)
        for count in (1, 2):
            pack.write_text(json.dumps(data_limits | dict(group_page=count)))
            page = await client.post(url, json=dict(query="Friday", group="chats", locale="en-US", time_zone="UTC"))
            assert len(page.json()["chats"]["items"]) == count


async def fixtures(instances, monkeypatch):
    monkeypatch.setattr("app.gateway.auth.config._auth_config", AuthConfig(jwt_secret="x" * 48))
    case = await people_case(instances, monkeypatch)
    case.app.include_router(search.router)
    return case


async def grouped(case, **kwargs):
    async with case.client(BOB) as client:
        client._transport.raise_app_exceptions = True
        response = await client.post("/api/search/groups", json=dict(query="review", locale="en-US", time_zone="UTC", limit=4, **kwargs))
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize("wait", ["files", "directory"])
async def test_grant_revoked_during_another_group(instances, monkeypatch, wait):
    from test_agent_instances import set_access
    from test_discover_files import put

    from app.gateway import discover_files, discover_people

    case = await fixtures(instances, monkeypatch)
    await case.conversation(BOB, title="Review chat")
    await case.conversation(BOB, kind="assignment", title="Review task")
    home = next(volume.data_path for volume in instances[-1].verified.values() if (volume.data_path / "library").is_dir())
    put(home, "library/review.txt", 1)
    original = discover_files.matches
    revoke = False

    async def files(*args, **kwargs):
        result = await original(*args, **kwargs)
        if revoke and wait == "files":
            await set_access(case.sf, case.agent.id, BOB, None)
        return result

    async def directory(*args, **kwargs):
        if revoke and wait == "directory":
            await set_access(case.sf, case.agent.id, BOB, None)
        return dict(items=[], more=False, total=0, coverage="complete", after=None)

    monkeypatch.setattr(discover_files, "matches", files)
    monkeypatch.setattr(discover_people, "matches", directory)
    before = await grouped(case)
    for group in ("chats", "tasks", "files"):
        assert before[group]["items"], before
    revoke = True
    after = await grouped(case)
    for group in ("chats", "tasks", "files"):
        assert after[group]["items"] == [] and after[group]["total"] in (None, 0) and not after[group]["more"], after


async def test_sixth_match_loses_access_before_count(instances, monkeypatch):
    from app.gateway import discover_tasks

    case = await fixtures(instances, monkeypatch)
    chats = [await case.conversation(BOB, title=f"Review {n}") for n in range(6)]
    original = discover_tasks.tasks

    async def delayed(*args, **kwargs):
        async for task in original(*args, **kwargs):
            yield task
        assert (await case.leave(BOB, chats[0])).status_code == 204

    monkeypatch.setattr(discover_tasks, "tasks", delayed)
    result = (await grouped(case, group="chats"))["chats"]
    assert len(result["items"]) == 4 and result["more"]
    assert result["total"] == 5 or (result["total"] is None and result["coverage"] == "partial")


async def test_hidden_sidecar_never_spends_the_scan_budget(instances, monkeypatch):
    from types import SimpleNamespace

    from app.gateway import discovery_groups
    from deerflow.persistence.thread_meta.model import ThreadMetaRow

    case = await fixtures(instances, monkeypatch)
    chat = await case.conversation(BOB, title="Review")
    async with case.sf.begin() as session:
        session.add(ThreadMetaRow(thread_id="000", user_id=BOB.subject_id, display_name="Review", metadata_json={"deerflow_sidecar": True}))

    async def limits():
        return SimpleNamespace(seconds=900, batch=1)

    monkeypatch.setattr(discovery_groups, "limits", limits)
    result = (await grouped(case, group="chats"))["chats"]
    assert [item["thread_id"] for item in result["items"]] == [chat]
    assert result["total"] == 1 and not result["more"]


@pytest.mark.parametrize("replacement", ["file", "reminder"])
async def test_group_ignores_replaced_or_host_only_words(instances, monkeypatch, replacement):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from deerflow_extension_api.search import SearchMessage, SearchPage

    from app.gateway import discover_chats
    from deerflow.agent_instances.hidden_context import REMINDER_KEY
    from deerflow.persistence.thread_meta.model import ThreadMetaRow

    case = await fixtures(instances, monkeypatch)
    chat = await case.conversation(BOB, title="Notes")
    async with case.sf() as session:
        incarnation = (await session.get(ThreadMetaRow, chat)).incarnation
    store = case.app.state.run_event_store

    async def post(text, extra):
        await store.put(thread_id=chat, run_id="r", event_type="llm.human.input", category="message", content={"type": "human", "id": "m", "content": text, "additional_kwargs": extra})

    await post("Review", {REMINDER_KEY: True} if replacement == "reminder" else {})
    hit = SearchMessage(chat, incarnation, "m", "r", 1, "user", "Review", "")
    provider = SimpleNamespace(search=AsyncMock(return_value=SearchPage((hit,))))
    monkeypatch.setattr(discover_chats, "available_message_search_provider", lambda request: provider)
    if replacement == "file":
        assert (await grouped(case, group="chats"))["chats"]["total"] == 1
        await post("", {"files": [{"name": "paper.pdf"}]})
    result = (await grouped(case, group="chats"))["chats"]
    assert result["items"] == [] and result["total"] == 0 and not result["more"]


@pytest.mark.parametrize("journal, change", [("local", "message"), ("sql", "message"), ("sql", "trace"), ("local", "live"), ("sql", "live")])
async def test_message_confirmation_checks_used_history(instances, monkeypatch, journal, change):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from deerflow_extension_api.search import SearchMessage, SearchPage

    from app.gateway import discover_chats, discovery_groups
    from deerflow.persistence.base import Base
    from deerflow.persistence.models.run_event import RunEventRow, RunEventThreadSeqRow
    from deerflow.persistence.thread_meta.model import ThreadMetaRow
    from deerflow.runtime.events.store.db import DbRunEventStore

    case = await fixtures(instances, monkeypatch)
    chat = await case.conversation(BOB, title="Notes")
    async with case.sf() as session:
        incarnation = (await session.get(ThreadMetaRow, chat)).incarnation
    if journal == "sql":
        async with case.sf.kw["bind"].begin() as db:
            await db.run_sync(Base.metadata.create_all, tables=[RunEventRow.__table__, RunEventThreadSeqRow.__table__])
        case.app.state.run_event_store = DbRunEventStore(case.sf)
    store = case.app.state.run_event_store

    async def append(category, text):
        await store.put(thread_id=chat, run_id="r", event_type="llm.human.input", category=category, content={"type": "human", "id": "m", "content": text})

    await append("message", "Review")
    if change == "live":
        from deerflow.runtime.runs.manager import RunStatus

        manager = case.app.state.run_manager
        replay = await manager.create(chat, user_id=CAROL.subject_id, metadata={"regenerate_from_run_id": "r"})
        await manager.set_status(replay.run_id, RunStatus.running, persist=False)
    hit = SearchMessage(chat, incarnation, "m", "r", 1, "user", "Review", "")
    provider = SimpleNamespace(search=AsyncMock(return_value=SearchPage((hit,))))
    monkeypatch.setattr(discover_chats, "available_message_search_provider", lambda request: provider)
    original = discovery_groups.restore

    async def edit(*args):
        await original(*args)
        if change == "live":
            await manager.set_status(replay.run_id, RunStatus.success, persist=False)
            assert await manager.list_successful_regenerate_sources(chat, user_id=None) == {"r"}
        else:
            await append(change, "Edited")

    monkeypatch.setattr(discovery_groups, "restore", edit)
    async with case.client(BOB) as client:
        client._transport.raise_app_exceptions = True
        response = await client.post("/api/search/groups", json=dict(group="chats", query="review", locale="en-US", time_zone="UTC"))
    if change != "trace":
        assert response.status_code == 409 and "Notes" not in response.text
    else:
        assert response.status_code == 200 and response.json()["chats"]["total"] == 1


@pytest.mark.parametrize("shared,below", [(False, False), (True, True)])
async def test_files_rechecked_after_directory_wait(instances, monkeypatch, tmp_path, shared, below):
    from unittest.mock import AsyncMock

    from test_discover_files import put

    from app.gateway import auth_middleware, discover_people
    from deerflow.config.paths import Paths

    case = await fixtures(instances, monkeypatch)
    monkeypatch.setattr(auth_middleware, "resolve_route_permissions", AsyncMock(return_value=["threads:read"]))
    case.app.state.storage_spaces = None
    paths = Paths(tmp_path / "files")
    monkeypatch.setattr("app.gateway.discover_file_entries.get_paths", lambda: paths)
    root = paths.ensure_shared_dir() if shared else paths.ensure_user_files_dir(BOB.subject_id)
    target = put(root, "review.txt", 10)
    if below:
        for number in range(6):
            put(root, f"review-{number}.txt", 20 + number)

    async def matches(*args, **kwargs):
        return None

    changed = False

    async def confirm(*args):
        nonlocal changed
        if changed:
            if below:
                target.unlink()
            else:
                put(root, "other", 10).replace(target)
        return dict(items=[], more=False, after=None, total=0, coverage="complete")

    monkeypatch.setattr(discover_people, "matches", matches)
    monkeypatch.setattr(discover_people, "confirm", confirm)
    before = (await grouped(case))["files"]
    assert len(before["items"]) == (4 if below else 1)
    assert before["total"] == (7 if below else 1)
    changed = True
    async with case.client(BOB) as client:
        client._transport.raise_app_exceptions = True
        response = await client.post("/api/search/groups", json=dict(query="review", locale="en-US", time_zone="UTC"))
    assert response.status_code == 409 and "review.txt" not in response.text


async def test_revoke_during_final_file_inspection_discards_the_response(instances, monkeypatch):
    from test_agent_instances import set_access
    from test_discover_files import put

    from app.gateway import discover_files

    case = await fixtures(instances, monkeypatch)
    home = next(volume.data_path for volume in instances[-1].verified.values() if (volume.data_path / "library").is_dir())
    put(home, "library/review.txt", 1)
    original = discover_files._current
    changed = False

    async def inspect(*args):
        nonlocal changed
        result = await original(*args)
        if result[0]:
            changed = True
            await set_access(case.sf, case.agent.id, BOB, None)
        return result

    monkeypatch.setattr(discover_files, "_current", inspect)
    async with case.client(BOB) as client:
        response = await client.post("/api/search/groups", json=dict(group="files", query="review", locale="en-US", time_zone="UTC"))
    assert changed
    assert response.status_code == 409 and "review.txt" not in response.text


async def test_legacy_chat_uses_created_at_for_final_admission(instances, monkeypatch):
    from deerflow.persistence.thread_meta.model import ThreadMetaRow

    case = await fixtures(instances, monkeypatch)
    async with case.sf.begin() as session:
        session.add(ThreadMetaRow(thread_id="old", user_id=BOB.subject_id, display_name="Review"))
    result = (await grouped(case, group="chats"))["chats"]
    assert [row["thread_id"] for row in result["items"]] == ["old"]


@pytest.mark.parametrize("journal,runs", [("jsonl", False), ("jsonl", True), ("sql", False), ("sql", True)])
async def test_title_only_never_reads_journal(instances, monkeypatch, tmp_path, journal, runs):
    from unittest.mock import AsyncMock, Mock

    from sqlalchemy import event

    from app.gateway import auth_middleware
    from deerflow.runtime.events.store.db import DbRunEventStore
    from deerflow.runtime.events.store.jsonl import JsonlRunEventStore

    case = await fixtures(instances, monkeypatch)
    chat = await case.conversation(BOB, title="Review")
    if not runs:
        monkeypatch.setattr(auth_middleware, "resolve_route_permissions", AsyncMock(return_value=["threads:read", "agents:read"]))
    store = JsonlRunEventStore(tmp_path / "events") if journal == "jsonl" else DbRunEventStore(case.sf)
    case.app.state.run_event_store = store
    for name in ("list_messages", "count_messages"):
        monkeypatch.setattr(store, name, AsyncMock(side_effect=AssertionError("unexpected transcript request")))
    if journal == "jsonl":
        monkeypatch.setattr(store.history_changes, "watch", Mock(side_effect=AssertionError("unexpected journal check")))

    @event.listens_for(case.sf.kw["bind"].sync_engine, "before_cursor_execute")
    def capture(conn, cursor, sql, params, context, many):
        assert "FROM run_events" not in sql and "FROM runs " not in sql

    result = (await grouped(case, group="chats"))["chats"]
    assert [r["thread_id"] for r in result["items"]] == [chat]


@pytest.mark.parametrize("change", ["leave", "rename"])
async def test_participant_hit_rechecked_after_other_chat(instances, monkeypatch, change):
    from datetime import UTC, datetime
    from uuid import uuid4

    from test_agent_conversations import join
    from test_discover_people import BOB as reader

    from app.gateway import discover_chats
    from app.gateway.auth import people
    from app.gateway.auth.repositories.sqlite import SQLiteUserRepository
    from deerflow.persistence.agent_instances.model import AgentConversationParticipantRow
    from deerflow.persistence.user.model import UserRow
    from deerflow.spaces.contract import PrincipalRef

    lookup = people.lookup_people
    colleague = PrincipalRef("human", str(uuid4()))
    monkeypatch.setattr("_conversation_people_test_support.BOB", reader)
    monkeypatch.setattr("_conversation_people_test_support.CAROL", colleague)
    monkeypatch.setattr("app.gateway.auth.config._auth_config", AuthConfig(jwt_secret="x" * 48))
    case = await people_case(instances, monkeypatch, shared_with=(reader, colleague))
    case.app.include_router(search.router)
    monkeypatch.setattr(people, "lookup_people", lookup)
    monkeypatch.setattr(people, "get_user_repo", lambda: SQLiteUserRepository(case.sf))
    chats = sorted([await case.conversation(reader, title="Notes") for _ in range(2)])
    for chat in chats:
        await join(case.sf, {"thread_id": chat}, colleague)
    async with case.sf.begin() as session:
        (await session.get(UserRow, colleague.subject_id)).display_name = "Reviewer"
    async with case.client(reader) as client:
        client._transport.raise_app_exceptions = True
        valid = (await client.post("/api/search/groups", json=dict(group="chats", query="review", locale="en-US", time_zone="UTC"))).json()["chats"]
    assert valid["total"] == 2
    original = discover_chats.check
    visits = 0

    async def inspect(corpus, view, chat, **kwargs):
        nonlocal visits
        if chat.thread_id == chats[-1]:
            visits += 1
            if visits == 2:
                async with case.sf.begin() as session:
                    if change == "leave":
                        (await session.get(AgentConversationParticipantRow, (chats[0], colleague.subject_id))).left_at = datetime.now(UTC)
                    else:
                        (await session.get(UserRow, colleague.subject_id)).display_name = "Edited"
        return await original(corpus, view, chat, **kwargs)

    monkeypatch.setattr(discover_chats, "check", inspect)
    async with case.client(reader) as client:
        client._transport.raise_app_exceptions = True
        response = await client.post("/api/search/groups", json=dict(group="chats", query="review", locale="en-US", time_zone="UTC"))
    assert visits == 2
    assert response.status_code == 409 and "Notes" not in response.text


async def test_rename_during_confirmation_invalidates_count(instances, monkeypatch):
    from app.gateway import discover_chats
    from deerflow.persistence.thread_meta.model import ThreadMetaRow

    case = await fixtures(instances, monkeypatch)
    chats = sorted([await case.conversation(BOB, title="Review") for _ in range(2)])
    original = discover_chats.check
    visits = 0

    async def inspect(corpus, view, chat, **kwargs):
        nonlocal visits
        if chat.thread_id == chats[-1]:
            visits += 1
            if visits == 2:
                async with case.sf.begin() as session:
                    (await session.get(ThreadMetaRow, chats[0])).display_name = "Edited"
        return await original(corpus, view, chat, **kwargs)

    monkeypatch.setattr(discover_chats, "check", inspect)
    async with case.client(BOB) as client:
        response = await client.post("/api/search/groups", json=dict(group="chats", query="review", locale="en-US", time_zone="UTC"))
    assert visits == 2
    assert response.status_code == 409 and "Review" not in response.text


async def test_instruction_edit_during_confirmation_invalidates_result(instances, monkeypatch):
    from app.gateway import discovery_groups
    from deerflow.persistence.agent_instances.model import AgentConversationRow
    from deerflow.persistence.agent_instances.work import AgentWorkRow

    case = await fixtures(instances, monkeypatch)
    key = await case.conversation(BOB, kind="assignment", title="Friday")
    original = discovery_groups.restore

    async def edit(*args):
        await original(*args)
        async with case.sf.begin() as session:
            assignment = (await session.get(AgentConversationRow, key)).work_id
            row = await session.get(AgentWorkRow, assignment)
            row.objective, row.success_criteria = "Edited", "Done"

    monkeypatch.setattr(discovery_groups, "restore", edit)
    async with case.client(BOB) as client:
        response = await client.post("/api/search/groups", json=dict(group="tasks", query="review", locale="en-US", time_zone="UTC"))
    assert response.status_code == 409 and "Review" not in response.text
