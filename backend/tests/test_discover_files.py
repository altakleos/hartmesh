"""Discover only names which can still be read through their original source."""

import json
import os
from types import SimpleNamespace

import pytest
from _conversation_people_test_support import CAROL, people_case
from _storage_spaces_test_support import ALICE, BOB
from fastapi import Request
from sqlalchemy import select
from test_agent_instances import instances as instances
from test_agent_instances import set_access
from test_shared_router import THREAD, _client
from test_shared_router import paths as paths
from test_shared_router import repo as repo
from test_storage_feature_routes import feature_app as feature_app

from app.gateway import discover_files
from deerflow.persistence.agent_instances.model import AgentConversationRow, AgentDefinitionRevisionRow, AgentInstanceRow
from deerflow.persistence.agent_instances.work import AgentWorkRow
from deerflow.persistence.base import Base
from deerflow.persistence.models.run_event import RunEventRow
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.persistence.thread_meta.sql import ThreadMetaRepository
from deerflow.runtime.events.store.db import DbRunEventStore


async def delivery(sf, thread, user, path):
    async with sf.begin() as session:
        session.add(RunRow(run_id="first", thread_id=thread, user_id=user, status="success"))
        session.add(RunEventRow(thread_id=thread, run_id="first", user_id=user, event_type="run.delivery", seq=1, category="control", content=json.dumps({"presented_files": [path]}), event_metadata={"content_is_json": True}))


def install(app):
    @app.post("/api/test-search-files")
    async def search(request: Request, body: dict):
        return await discover_files.matches(request, tuple(body.get("terms", ["price", "list"])), after=body.get("after"), limit=body.get("limit", 4))


def put(root, name, modified):
    target = root / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"other")
    os.utime(target, (modified, modified))
    return target


def before_recheck(patch, change):
    original = discover_files._current

    async def delayed(*args):
        patch.setattr(discover_files, "_current", original)
        await change()
        return await original(*args)

    patch.setattr(discover_files, "_current", delayed)


@pytest.mark.anyio
async def test_collections(paths, repo, monkeypatch):
    monkeypatch.setattr("app.gateway.discover_file_entries.get_paths", lambda: paths)
    client, user = _client(repo)
    client.app.state.thread_store = ThreadMetaRepository(repo._sf)
    install(client.app)
    root = paths.ensure_user_files_dir(str(user.id))
    for i in range(510):
        (root / f"{i}.txt").touch()
    put(root, "zz-Price_List-2026.xlsx", 12)
    put(root, "price/list", 99)
    put(root, ".stage/Price-list.tmp", 98)
    put(root, "prices/List%*.txt", 11)
    other = put(paths.ensure_shared_dir(), "zz-Price_List-2026.xlsx", 10)
    (root / "price-list-link").symlink_to(other)

    def query(**kwargs):
        return client.post("/api/test-search-files", json=kwargs).json()

    first = query(limit=1)
    assert first["coverage"] == "complete" and first["total"] == 2
    assert first["items"][0]["source"] == "personal"
    assert query(after=first["after"])["items"][0]["source"] == "shared"
    assert query(terms=["%*"])["total"] == 1
    owner = str(user.id)
    async with repo._sf.begin() as session:
        session.add(ThreadMetaRow(thread_id=THREAD, user_id=owner))
    client.app.state.run_event_store = DbRunEventStore(repo._sf)
    await delivery(repo._sf, THREAD, owner, "/mnt/user-data/outputs/list.price")
    uploads = paths.sandbox_uploads_dir(THREAD, user_id=owner)
    put(uploads, ".upload-price-list.part", 22)
    put(uploads, "price-list", 21)
    outputs = paths.sandbox_outputs_dir(THREAD, user_id=owner)
    put(outputs, "list.price", 20)
    put(outputs, "list.price-private", 30)
    assert [i["source"] for i in query()["items"]] == ["upload", "presented", "personal", "shared"]
    from _router_auth_helpers import _STUB_PERMISSIONS

    from deerflow.persistence.projects.sql import ProjectRepository

    client.app.state.project_repo = ProjectRepository(repo._sf)
    project = await client.app.state.project_repo.create(name="Sample", user_id=owner)
    async with repo._sf.begin() as session:
        (await session.get(ThreadMetaRow, THREAD)).project_id = project["id"]
    assert query()["total"] == 4
    monkeypatch.setattr("_router_auth_helpers._STUB_PERMISSIONS", [*_STUB_PERMISSIONS, "projects:read"])
    assert query()["total"] == 5
    assert query()["items"][0]["source"] == "output"

    async def replace():
        put(outputs, "new", 30).replace(outputs / "list.price-private")

    before_recheck(monkeypatch, replace)
    assert query()["items"][0]["source"] == "upload"
    assert query()["items"][0]["source"] == "output"

    async def lose_thread():
        async with repo._sf.begin() as session:
            (await session.get(ThreadMetaRow, THREAD)).user_id = "another"

    before_recheck(monkeypatch, lose_thread)
    delayed = query()
    assert [item["source"] for item in delayed["items"]] == ["personal", "shared"]
    assert delayed["total"] is None
    assert query()["total"] == 2
    monkeypatch.setattr("deerflow.files.folders.MAX_FOLDER_SCAN", 100)
    limited = query()
    assert limited["coverage"] == "partial" and limited["total"] is None


@pytest.mark.asyncio
async def test_home(instances, monkeypatch):
    case = await people_case(instances, monkeypatch)
    monkeypatch.setattr("app.gateway.routers.agent_instances.get_agents_api_config", lambda: SimpleNamespace(enabled=True))
    install(case.app)
    home = next(volume.data_path for volume in instances[-1].verified.values() if (volume.data_path / "library").is_dir())
    chat = await case.conversation(BOB)
    await case.conversation(BOB, kind="assignment")
    async with case.sf() as session:
        work = await session.scalar(select(AgentWorkRow.id))
    for i, folder in enumerate(("before-upgrade", "library", f"assignments/{work}", f"conversations/{chat}")):
        put(home, folder + "/nested/list.price", i + 1)

    async def found(reader):
        async with case.client(reader) as client:
            client._transport.raise_app_exceptions = True
            answer = await client.post("/api/test-search-files", json={})
            assert answer.status_code == 200, answer.text
            return [item["source"] for item in answer.json()["items"]]

    assert await found(BOB) == ["conversation", "assignment", "library"]
    assert await found(ALICE) == ["assignment", "library", "before-upgrade"]
    async with case.sf.begin() as session:
        (await session.get(AgentWorkRow, work)).open_to_everyone = False
    assert await found(ALICE) == ["library", "before-upgrade"]
    assert await found(CAROL) == ["library"]
    async with case.sf.kw["bind"].begin() as connection:
        await connection.run_sync(RunEventRow.__table__.create, checkfirst=True)
    case.app.state.run_event_store = DbRunEventStore(case.sf)
    put(home, f"assignments/{work}/private-price-list", 7)
    await delivery(case.sf, chat, "bob", f"/mnt/spaces/home/assignments/{work}/nested/list.price")
    assert (await case.add(BOB, chat, CAROL)).status_code == 201
    assert await found(CAROL) == ["conversation", "presented", "library"]
    assert await found(BOB) == ["assignment", "conversation", "presented", "library"]
    assert (await case.leave(CAROL, chat)).status_code == 204
    assert await found(CAROL) == ["library"]
    before_recheck(monkeypatch, lambda: set_access(case.sf, case.agent.id, BOB, None))
    assert await found(BOB) == []
    before_recheck(monkeypatch, lambda: set_access(case.sf, case.agent.id, ALICE, None))
    assert await found(ALICE) == []


@pytest.mark.asyncio
async def test_small_batches_resume_with_live_admission(instances, monkeypatch, tmp_path):
    from deerflow.config import discovery_limits

    case = await people_case(instances, monkeypatch)
    monkeypatch.setattr("app.gateway.routers.agent_instances.get_agents_api_config", lambda: SimpleNamespace(enabled=True))
    install(case.app)
    home = next(volume.data_path for volume in instances[-1].verified.values() if (volume.data_path / "library").is_dir())
    config = tmp_path / "small.json"
    config.write_text(json.dumps({**vars(discovery_limits.load()), "batch": 1}))
    monkeypatch.setattr(discovery_limits, "PACK", config)
    conversations = sorted([await case.conversation(BOB) for _ in range(3)])
    for thread in conversations:
        assert (await case.add(BOB, thread, CAROL)).status_code == 201
    put(home, f"conversations/{conversations[0]}/price-list", 30)
    put(home, f"conversations/{conversations[1]}/price-list", 29)
    target = put(home, f"conversations/{conversations[2]}/price-list", 28)
    put(home, "library/price-list", 27)

    async def page(after=None, limit=1):
        async with case.client(CAROL) as client:
            client._transport.raise_app_exceptions = True
            answer = await client.post("/api/test-search-files", json={"limit": limit, "after": after})
            return answer.json()

    first = await page()
    assert first["coverage"] == "partial" and first["more"] and not first["items"]
    assert (await case.leave(CAROL, conversations[0])).status_code == 204
    second = await page(first["after"])
    assert second["more"] and not second["items"]
    replacement = put(home, "replacement", 28)
    replacement.replace(target)
    result = []
    for _ in range(16):
        second = await page(second["after"])
        result.extend(second["items"])
        if not second["more"]:
            break
    assert [r["modified"] for r in result] == [29, 28, 27]
    assert not second["more"]
    for modified in (31, 32, 33):
        put(home, f"conversations/{conversations[1]}/price-list-{modified}", modified)
    result = []
    answer = await page()
    for _ in range(16):
        answer = await page(answer["after"], limit=4)
        result.extend(answer["items"])
        if not answer["more"]:
            break
    assert [r["modified"] for r in result] == [33, 32, 31, 29, 28, 27]


@pytest.mark.asyncio
async def test_managed_collections(feature_app, monkeypatch):
    client, app, _, catalog, paths, alice, bob, current = feature_app
    sf = app.state.project_repo._sf
    async with sf.kw["bind"].begin() as connection:
        await connection.run_sync(Base.metadata.create_all, tables=[m.__table__ for m in (AgentDefinitionRevisionRow, AgentInstanceRow, AgentWorkRow, AgentConversationRow, ThreadMetaRow, RunRow, RunEventRow)])
    app.state.thread_store = ThreadMetaRepository(sf)
    async with sf.begin() as session:
        session.add(ThreadMetaRow(thread_id=THREAD, user_id=str(alice.id)))
    install(app)
    put(paths.sandbox_outputs_dir(THREAD, user_id=str(alice.id)), "price-list", 99)
    saved = await client.post(f"/api/threads/{THREAD}/files", json={"path": "/mnt/user-data/outputs/price-list"})
    assert saved.status_code == 201, saved.text
    assert (await client.post("/api/shared/publish", json={"path": saved.json()["virtual_path"]})).status_code == 201

    async def names():
        answer = await client.post("/api/test-search-files", json={})
        assert answer.status_code == 200, answer.text
        return sorted(item["source"] for item in answer.json()["items"])

    assert await names() == ["personal", "shared"]
    current[0] = bob
    assert await names() == []
    current[0] = alice

    async def disabled():
        monkeypatch.setattr("app.gateway.storage_features.plugin_settings", lambda *args: {"enabled": False})

    before_recheck(monkeypatch, disabled)
    assert await names() == []
    assert (await client.get("/api/files/price-list")).status_code == 503
    assert (await client.get("/api/shared/price-list")).status_code == 503
