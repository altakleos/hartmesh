"""Actual HTTP routes and mandatory middleware use durable instance authority."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from _storage_spaces_test_support import ALICE, BOB, operation
from fastapi import FastAPI
from starlette.responses import StreamingResponse
from test_agent_conversations import conversations, join
from test_agent_instances import create, set_access
from test_agent_instances import instances as instances_fixture

from deerflow.persistence.agent_instances.model import AgentInstanceGrantRow
from deerflow.runtime.events.store.memory import MemoryRunEventStore
from deerflow.runtime.runs.manager import RunManager
from deerflow.runtime.runs.store.memory import MemoryRunStore
from deerflow.spaces import upgrade_record

instances = instances_fixture


def app_for(agents, authority, threads, monkeypatch, *, actor=BOB, permissions=None):
    from app.gateway import auth_middleware, deps
    from app.gateway.routers import agent_instances, artifacts, runs, thread_runs
    from app.gateway.routers import threads as thread_routes

    app = FastAPI()
    from app.gateway.refusals import SynthUnavailable, refusal_handler, unavailable_handler
    from deerflow.agent_instances.contract import Refusal
    from deerflow.config.app_config import AppConfig

    app.add_exception_handler(SynthUnavailable, unavailable_handler)
    app.add_exception_handler(Refusal, refusal_handler)

    config = AppConfig.model_validate({"sandbox": {"use": "deerflow.sandbox.local:LocalSandboxProvider"}})
    monkeypatch.setattr(deps, "get_config", lambda: config)
    app.state.agent_instances = agents
    app.state.agent_execution = SimpleNamespace(unverified=set())
    app.state.storage_spaces = agents.files if agents is not None else None
    app.state.agent_conversations = authority
    app.state.thread_store = threads
    app.state.run_store = MemoryRunStore()
    app.state.run_manager = RunManager(store=app.state.run_store)
    app.state.run_event_store = MemoryRunEventStore()
    user = SimpleNamespace(id=actor.subject_id, system_role="user")
    monkeypatch.setattr(deps, "get_current_user_from_request", AsyncMock(return_value=user))
    monkeypatch.setattr(auth_middleware, "is_auth_disabled", lambda: False)
    monkeypatch.setattr(auth_middleware, "is_valid_internal_auth_token", lambda token: False)
    monkeypatch.setattr(
        auth_middleware,
        "resolve_route_permissions",
        AsyncMock(return_value=permissions if permissions is not None else ["agents:read", "agents:write", "threads:read", "threads:write", "threads:delete", "runs:read", "runs:create", "runs:cancel"]),
    )
    monkeypatch.setattr(agent_instances, "get_agents_api_config", lambda: SimpleNamespace(enabled=True))
    app.add_middleware(auth_middleware.AuthMiddleware)
    app.include_router(agent_instances.router)
    app.include_router(thread_runs.router)
    app.include_router(runs.router)
    app.include_router(thread_routes.router)
    app.include_router(artifacts.router)
    return app


@pytest.mark.asyncio
async def test_http_server_mints_bound_chat_and_ceiling_cannot_be_widened(instances, monkeypatch):
    agents, authority, threads, sf = await conversations(instances)
    agent = await create(agents, custody="company", shared_with=BOB)
    app = app_for(agents, authority, threads, monkeypatch)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", cookies={"access_token": "fixture"}) as client:
        endpoint = f"/api/agent-instances/{agent.id}/conversations"
        forged = await client.post(endpoint, json={"creation_id": operation(), "thread_id": "old-private-history"})
        assert forged.status_code == 422
        key = operation()
        first = await client.post(endpoint, json={"creation_id": key})
        assert first.status_code == 201, first.text
        assert await authority.binding(first.json()["thread_id"]) == agent.id
        again = await client.post(endpoint, json={"creation_id": key})
        assert again.status_code == 201 and again.json()["thread_id"] == first.json()["thread_id"]
    limited = app_for(agents, authority, threads, monkeypatch, permissions=["agents:read"])
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=limited), base_url="http://test", cookies={"access_token": "fixture"}) as client:
        assert (await client.post(endpoint, json={"creation_id": operation()})).status_code == 403


@pytest.mark.asyncio
async def test_run_evidence_is_visible_to_the_people_in_the_conversation_and_one_outside_changes_nothing(instances, monkeypatch):
    agents, authority, threads, sf = await conversations(instances)
    agent = await create(agents, custody="company", shared_with=BOB)
    chat = await authority.create(actor=ALICE, instance_id=agent.id, creation_id=operation())
    app = app_for(agents, authority, threads, monkeypatch)
    record = await app.state.run_manager.create(chat["thread_id"], user_id="alice")
    endpoint = f"/api/threads/{chat['thread_id']}"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", cookies={"access_token": "fixture"}) as client:
        assert (await client.get(endpoint + "/runs/" + record.run_id)).status_code == 404
        for method, suffix in (("POST", "/runs/" + record.run_id + "/cancel"), ("DELETE", ""), ("PATCH", "")):
            assert (await client.request(method, endpoint + suffix, json={})).status_code == 404
        await join(sf, chat, BOB)
        response = await client.get(endpoint + "/runs/" + record.run_id)
        assert response.status_code == 200 and response.json()["run_id"] == record.run_id and record.user_id == "alice", response.text
        assert (await client.post(endpoint + "/runs/" + record.run_id + "/cancel", json={})).status_code == 202
        async with sf() as session, session.begin():
            await session.delete(await session.get(AgentInstanceGrantRow, (agent.id, "bob")))
        assert (await client.get(endpoint + "/runs/" + record.run_id)).status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize("lost", ["access", "conversation"])
async def test_stream_stops_before_a_frame_after_current_access_is_lost(instances, monkeypatch, lost):
    agents, authority, threads, sf = await conversations(instances)
    agent = await create(agents, custody="company", shared_with=BOB)
    chat = await authority.create(actor=BOB, instance_id=agent.id, creation_id=operation())
    app = app_for(agents, authority, threads, monkeypatch)
    opened, release = asyncio.Event(), asyncio.Event()

    @app.get("/api/threads/{thread_id}/qualification-stream")
    async def stream(thread_id: str):
        async def frames():
            yield b"data: first\n\n"
            opened.set()
            await release.wait()
            yield b"data: must-not-disclose-after-revocation\n\n"

        return StreamingResponse(frames(), media_type="text/event-stream")

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", cookies={"access_token": "fixture"}) as client:
        task = asyncio.create_task(client.get(f"/api/threads/{chat['thread_id']}/qualification-stream"))
        try:
            await asyncio.wait_for(opened.wait(), 3)
            if lost == "conversation":
                await join(sf, chat, BOB, left=True)
            else:
                async with sf() as session, session.begin():
                    await session.delete(await session.get(AgentInstanceGrantRow, (agent.id, "bob")))
            release.set()
            response = await asyncio.wait_for(task, 3)
            assert "must-not-disclose" not in response.text
        finally:
            release.set()
            await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("person", [ALICE, BOB])
async def test_a_person_outside_the_conversation_cannot_read_http_history_or_run_evidence(instances, monkeypatch, person):
    """Not even the synth's owner."""
    agents, authority, threads, sf = await conversations(instances)
    agent = await create(agents, custody="company", shared_with=BOB)
    starter = BOB if person == ALICE else ALICE
    chat = await authority.create(actor=starter, instance_id=agent.id, creation_id=operation())
    app = app_for(agents, authority, threads, monkeypatch, actor=person)
    record = await app.state.run_manager.create(chat["thread_id"], user_id=starter.subject_id)
    endpoint = f"/api/threads/{chat['thread_id']}"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", cookies={"access_token": "fixture"}) as client:
        for method, suffix in (("GET", ""), ("POST", "/history"), ("GET", "/runs/" + record.run_id)):
            response = await client.request(method, endpoint + suffix)
            assert response.status_code == 404, response.text


@pytest.mark.asyncio
async def test_the_last_persons_delete_removes_everybodys_evidence_and_retains_home(instances, monkeypatch):
    from app.gateway.routers import threads as routes
    from deerflow.runtime.runs.schemas import RunStatus

    agents, authority, threads, sf = await conversations(instances)
    agent = await create(agents, custody="company", shared_with=BOB)
    chat = await authority.create(actor=ALICE, instance_id=agent.id, creation_id=operation())
    await join(sf, chat, BOB)
    app = app_for(agents, authority, threads, monkeypatch)
    monkeypatch.setattr(routes, "_delete_thread_data", lambda *args, **kwargs: pytest.fail("An instance chat must never clean requester-owned directories"))
    one = await app.state.run_manager.create(chat["thread_id"], user_id="alice")
    await app.state.run_event_store.put(thread_id=chat["thread_id"], run_id=one.run_id, category="message", event_type="llm.ai.response", content={"type": "ai", "content": "shared"})
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", cookies={"access_token": "fixture"}) as client:
        endpoint = f"/api/threads/{chat['thread_id']}"
        assert (await client.delete(endpoint)).status_code == 409
        await app.state.run_manager.set_status(one.run_id, RunStatus.success)
        assert (await client.delete(endpoint)).json()["reason"] == "not-alone"
        await join(sf, chat, ALICE, left=True)
        response = await client.delete(endpoint)
        assert response.status_code == 200, response.text
        assert response.json()["success"] is True
        assert await threads.get(chat["thread_id"], user_id=None) is None
        assert await authority.binding(chat["thread_id"]) == agent.id
        assert await app.state.run_store.get(one.run_id, user_id=None) is None
        assert await app.state.run_event_store.list_messages(chat["thread_id"]) == []
        assert (await agents.get(actor=BOB, instance_id=agent.id)).home_id == agent.home_id


@pytest.mark.asyncio
async def test_instance_artifact_legacy_writers_and_archives_never_resolve_requester_directories(instances, monkeypatch):
    from app.gateway.routers import artifacts, thread_runs

    agents, authority, threads, sf = await conversations(instances)
    agent = await create(agents, custody="company", shared_with=BOB)
    chat = await authority.create(actor=ALICE, instance_id=agent.id, creation_id=operation())
    await join(sf, chat, BOB)
    app = app_for(agents, authority, threads, monkeypatch)
    monkeypatch.setattr(artifacts, "resolve_outputs_confined_path", lambda *args, **kwargs: pytest.fail("Must use Home Space mutation"))
    monkeypatch.setattr(thread_runs, "get_paths", lambda: pytest.fail("Must use Home Space downloads"))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", cookies={"access_token": "fixture"}) as client:
        endpoint = f"/api/threads/{chat['thread_id']}"
        edit = await client.put(endpoint + "/artifacts/mnt/user-data/outputs/result.md", json={"content": "new", "expected_sha256": "a" * 64})
        assert edit.status_code == 501, edit.text
        archive = await client.post(endpoint + "/runs/fixture/artifacts/archive")
        assert archive.status_code == 501, archive.text


@pytest.mark.asyncio
async def test_a_reply_is_stopped_by_anyone_in_the_conversation_and_not_by_the_owner_outside_it(instances, monkeypatch):
    agents, authority, threads, sf = await conversations(instances)
    agent = await create(agents, custody="company", shared_with=BOB)
    chat = await authority.create(actor=BOB, instance_id=agent.id, creation_id=operation())
    outside = app_for(agents, authority, threads, monkeypatch, actor=ALICE)
    own = await outside.state.run_manager.create(chat["thread_id"], user_id="alice")
    endpoint = f"/api/threads/{chat['thread_id']}/runs/"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=outside), base_url="http://test", cookies={"access_token": "fixture"}) as client:
        assert (await client.post(endpoint + own.run_id + "/cancel")).status_code == 404
    app = app_for(agents, authority, threads, monkeypatch)
    app.state.run_manager, app.state.run_store = outside.state.run_manager, outside.state.run_store
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", cookies={"access_token": "fixture"}) as client:
        stopped = await client.post(endpoint + own.run_id + "/cancel")
        assert stopped.status_code in (202, 204), stopped.text


@pytest.mark.asyncio
@pytest.mark.parametrize("requester", [ALICE, BOB])
@pytest.mark.parametrize("peer", [False, True])
async def test_http_conversation_stop_records_authorized_actor_kind(instances, monkeypatch, requester, peer):
    from deerflow.config.run_ownership_config import RunOwnershipConfig
    from deerflow.persistence.base import Base
    from deerflow.persistence.run.model import RunChangeClockRow, RunRow
    from deerflow.persistence.run.sql import RunRepository
    from deerflow.runtime.stream_bridge.memory import MemoryStreamBridge

    agents, authority, threads, sf = await conversations(instances)
    async with sf.kw["bind"].begin() as connection:
        await connection.run_sync(Base.metadata.create_all, tables=[RunRow.__table__, RunChangeClockRow.__table__])
    employee = await create(agents, custody="company", shared_with=BOB)
    chat = await authority.create(actor=requester, instance_id=employee.id, creation_id=operation())
    await join(sf, chat, ALICE)
    app = app_for(agents, authority, threads, monkeypatch, actor=ALICE)
    app.state.stream_bridge = MemoryStreamBridge()
    app.state.run_store = RunRepository(sf)
    ownership = RunOwnershipConfig(heartbeat_enabled=peer)
    owner = RunManager(store=app.state.run_store, run_ownership_config=ownership)
    app.state.run_manager = RunManager(store=app.state.run_store, run_ownership_config=ownership) if peer else owner
    run = await owner.create(chat["thread_id"], user_id=requester.subject_id)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", cookies={"access_token": "fixture"}) as client:
        prefix = f"/api/threads/{chat['thread_id']}/runs/{run.run_id}"
        stopped = await client.post(prefix + "/cancel")
        for route in ("/stream", "/cancel"):
            retry = await client.post(prefix + route, params={"action": "rollback"})
            assert retry.status_code == (409 if requester == ALICE else 403), retry.text
    assert stopped.status_code in (202, 204), stopped.text
    async with sf() as session:
        row = await session.get(RunRow, run.run_id)
        assert (row.cancel_action, row.cancel_actor_kind) == ("interrupt", "requester" if requester == ALICE else "manager")


@pytest.mark.asyncio
async def test_checkpoint_branch_retains_instance_and_never_clones_requester_workspace(instances, monkeypatch):
    from langchain_core.messages import AIMessage, HumanMessage
    from langgraph.checkpoint.base import uuid6
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.store.memory import InMemoryStore
    from test_threads_router import _write_checkpoint

    from app.gateway import services
    from app.gateway.routers import threads as routes
    from deerflow.runtime.checkpoint_state import build_state_mutation_graph

    agents, authority, threads, sf = await conversations(instances)
    agent = await create(agents, custody="company", shared_with=BOB)
    chat = await authority.create(actor=ALICE, instance_id=agent.id, creation_id=operation())
    await join(sf, chat, BOB)
    app = app_for(agents, authority, threads, monkeypatch)
    app.state.checkpointer = InMemorySaver()
    app.state.store = InMemoryStore()
    app.state.checkpoint_channel_mode = "full"
    graph = build_state_mutation_graph("branch", "full")
    monkeypatch.setattr(services, "resolve_agent_factory", lambda *_: lambda **kwargs: graph)
    monkeypatch.setattr(routes, "_copy_branch_user_data", AsyncMock(side_effect=AssertionError("An instance branch reuses Home")))
    human, answer = HumanMessage(id="human", content="work"), AIMessage(id="answer", content="done")
    parent = await _write_checkpoint(app.state.checkpointer, chat["thread_id"], str(uuid6()), [human], step=1)
    await _write_checkpoint(app.state.checkpointer, chat["thread_id"], str(uuid6()), [human, answer], step=2, parent_config=parent)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", cookies={"access_token": "fixture"}) as client:
        response = await client.post(f"/api/threads/{chat['thread_id']}/branches", json={"message_id": "answer", "title": "New branch"})
        assert response.status_code == 200, response.text
        new_id = response.json()["thread_id"]
        assert await authority.binding(new_id) == agent.id
        assert response.json()["workspace_clone_mode"] == "synth_working_folder"
        assert (await threads.get(new_id, user_id="bob"))["display_name"] == "New branch"
        assert (await authority.execution(actor=BOB, thread_id=new_id)).instance.home_id == agent.home_id
        assert (await app.state.run_event_store.list_messages(new_id))[0]["content"]["content"] == "work"


@pytest.mark.asyncio
async def test_browser_socket_ownership_cannot_reopen_requester_sessions_for_bound_chats(instances):
    from app.gateway.stream_auth import thread_owned_by

    agents, authority, threads, sf = await conversations(instances)
    agent = await create(agents)
    chat = await authority.create(actor=ALICE, instance_id=agent.id, creation_id=operation())
    assert not await thread_owned_by(threads, chat["thread_id"], "alice")


@pytest.mark.asyncio
async def test_registered_instance_outputs_recheck_access_and_the_conversation(instances, monkeypatch):
    from app.gateway.routers import artifacts, spaces
    from deerflow.tools.builtins.present_file_tool import present_file_tool

    agents, authority, threads, _ = await conversations(instances)
    agent = await create(agents, custody="company", shared_with=BOB)
    files = agents.files
    home = await files.registry.get(actor=agent.principal, space_id=agent.home_id)
    # What a run presented before the upgrade lies in the folder of earlier files now.
    for folder in ("before-upgrade", "before-upgrade/outputs"):
        await files.mkdir(actor=agent.principal, space_id=home.id, expected_generation=home.generation, operation_id=operation(), path=folder)
    for path, content in (("before-upgrade/outputs/result.txt", b"result"), ("before-upgrade/outputs/page.html", b"<html>active</html>")):
        await files.write(actor=agent.principal, space_id=home.id, expected_generation=home.generation, operation_id=operation(), path=path, content=content, create=True)
    chat = await authority.create(actor=ALICE, instance_id=agent.id, creation_id=operation())
    files.moved_homes[home.id] = upgrade_record.complete() | {"entries": ["outputs"], "landed": upgrade_record.landed(["outputs"])}
    events = MemoryRunEventStore()
    presented = ["/mnt/user-data/outputs/result.txt", "/mnt/user-data/outputs/page.html", "/mnt/user-data/outputs/missing.txt"]
    await events.put(thread_id=chat["thread_id"], run_id="earlier", event_type="run.delivery", category="outputs", content={"presented_files": presented})
    execution = await authority.execution(actor=ALICE, thread_id=chat["thread_id"])
    from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY

    runtime = SimpleNamespace(context={"thread_id": chat["thread_id"], AGENT_EXECUTION_CONTEXT_KEY: execution}, state={"thread_data": execution.thread_paths})
    reference = "/mnt/user-data/outputs/result.txt"
    # Registration is valid even when the path is missing; retrieval has its own result.
    registered = present_file_tool.func(runtime=runtime, filepaths=[reference, "/mnt/user-data/outputs/missing.txt"], tool_call_id="present")
    # A run now stores the real path of its own folder; the old form stays for what was presented before.
    folder = f"/mnt/spaces/home/conversations/{chat['thread_id']}/outputs/"
    assert registered.update["artifacts"] == [folder + "result.txt", folder + "missing.txt"]
    app = app_for(agents, authority, threads, monkeypatch)
    app.state.storage_spaces, app.state.run_event_store = files, events
    monkeypatch.setattr(spaces, "get_current_user_from_request", AsyncMock(return_value=SimpleNamespace(id=BOB.subject_id)))
    monkeypatch.setattr(artifacts, "get_paths", lambda: pytest.fail("No requester path fallback"), raising=False)
    await join(agents._sf, chat, BOB)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", cookies={"access_token": "fixture"}) as client:
        endpoint = f"/api/threads/{chat['thread_id']}/artifacts/mnt/user-data/outputs/"
        read = await client.get(endpoint + "result.txt")
        assert read.status_code == 200 and read.content == b"result"
        assert (await client.get(endpoint + "missing.txt")).status_code == 404
        safe = await client.get(endpoint + "page.html")
        assert safe.status_code == 200 and safe.headers["content-disposition"].startswith("attachment")
        # A person in the conversation downloads what it presented without any
        # right on the Home, and loses both with their access to the synth.
        exported = await client.get(endpoint + "result.txt", params={"download": "true"})
        assert exported.status_code == 200 and exported.content == b"result"
        assert (await client.get(endpoint + "result.txt")).content == b"result"
        async with agents._sf() as session, session.begin():
            await session.delete(await session.get(AgentInstanceGrantRow, (agent.id, "bob")))
        assert (await client.get(endpoint + "result.txt")).status_code == 404
        assert (await client.get(endpoint + "result.txt", params={"download": "true"})).status_code == 404
        assert registered.update["artifacts"][0] == folder + "result.txt"


@pytest.mark.asyncio
async def test_title_search_finds_another_requesters_conversation_while_the_person_is_in_it(instances, monkeypatch):
    from app.gateway.routers import search

    agents, authority, threads, sf = await conversations(instances)
    employee = await create(agents, custody="company", shared_with=BOB)
    chat = await authority.create(actor=ALICE, instance_id=employee.id, thread_id=operation())
    await threads.update_display_name(chat["thread_id"], "Quarterly plan", user_id=ALICE.subject_id)
    await threads.create("private", display_name="Quarterly plan", user_id=ALICE.subject_id)
    app = app_for(agents, authority, threads, monkeypatch)
    app.include_router(search.router)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", cookies={"access_token": "fixture"}) as client:
        query = {"query": "quarterly", "types": ["thread"]}
        assert (await client.post("/api/search", json=query)).json()["items"] == []
        await join(sf, chat, BOB)
        response = await client.post("/api/search", json=query)
        assert response.status_code == 200, response.text
        assert [row["thread_id"] for row in response.json()["items"]] == [chat["thread_id"]]
        async with sf() as session, session.begin():
            await session.delete(await session.get(AgentInstanceGrantRow, (employee.id, BOB.subject_id)))
        response = await client.post("/api/search", json=query)
        assert response.status_code == 200
        assert response.json()["items"] == []


@pytest.mark.asyncio
async def test_a_shared_requester_can_only_cancel_a_bound_job_and_only_while_they_have_access(instances, monkeypatch):
    from app.gateway.routers import subagent_batches

    agents, authority, threads, sf = await conversations(instances)
    agent = await create(agents, custody="company", shared_with=BOB)
    chat = await authority.create(actor=BOB, instance_id=agent.id, creation_id=operation())
    thread_id = chat["thread_id"]
    row = {"id": "mine", "thread_id": thread_id, "read_only": True, "controls": ["cancel"], "continuation_status": "dispatched"}

    async def owned(batch_id, *, user_id):
        return row if (batch_id, user_id) == ("mine", "bob") else None

    for ceiling in (True, False):
        permissions = ["threads:read", "threads:write", "agents:read"] + (["runs:cancel"] if ceiling else [])
        app = app_for(agents, authority, threads, monkeypatch, permissions=permissions)
        app.include_router(subagent_batches.router)
        app.state.subagent_batches_available = True
        app.state.subagent_batch_repo = SimpleNamespace(get_batch=owned)
        app.state.subagent_batch_service = SimpleNamespace(cancel_batch=AsyncMock(return_value=row))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", cookies={"access_token": "fixture"}) as client:
            prefix = f"/api/threads/{thread_id}/subagent-batches"
            detail = await client.get(f"{prefix}/mine")
            assert detail.status_code == 200 and detail.json()["controls"] == (["cancel"] if ceiling else [])
            assert (await client.post(f"{prefix}/other/cancel")).status_code == 404
            assert (await client.post(f"{prefix}/mine/pause")).status_code == 409
            assert (await client.post(f"{prefix}/mine/cancel")).status_code == (200 if ceiling else 403)
            assert app.state.subagent_batch_service.cancel_batch.await_count == int(ceiling)
    # The job is still theirs and can still be cancelled, but the conversation is not theirs to open.
    await set_access(sf, agent.id, BOB, None)
    app = app_for(agents, authority, threads, monkeypatch, permissions=["threads:read", "threads:write", "agents:read", "runs:cancel"])
    app.include_router(subagent_batches.router)
    app.state.subagent_batches_available = True
    app.state.subagent_batch_repo = SimpleNamespace(get_batch=owned)
    app.state.subagent_batch_service = SimpleNamespace(cancel_batch=AsyncMock(return_value=row))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", cookies={"access_token": "fixture"}) as client:
        prefix = f"/api/threads/{thread_id}/subagent-batches"
        assert {(await client.get(f"{prefix}/mine")).status_code, (await client.post(f"{prefix}/mine/cancel")).status_code} == {404}
        assert app.state.subagent_batch_service.cancel_batch.await_count == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("route", ["cancel", "stream"])
async def test_revoked_conversation_member_cannot_stop_a_peer_run_after_its_lookup(instances, monkeypatch, route):
    from deerflow.config.run_ownership_config import RunOwnershipConfig
    from deerflow.runtime.stream_bridge.memory import MemoryStreamBridge

    agents, authority, threads, sf = await conversations(instances)
    agent = await create(agents, custody="company", shared_with=BOB)
    chat = await authority.create(actor=ALICE, instance_id=agent.id, creation_id=operation())
    await join(sf, chat, BOB)
    app = app_for(agents, authority, threads, monkeypatch)
    app.state.stream_bridge = MemoryStreamBridge()
    ownership = RunOwnershipConfig(heartbeat_enabled=True)
    owner = RunManager(store=app.state.run_store, run_ownership_config=ownership)
    app.state.run_manager = peer = RunManager(store=app.state.run_store, run_ownership_config=ownership)
    run = await owner.create(chat["thread_id"], user_id=ALICE.subject_id)
    get = peer.get
    observed = False

    async def revoke_after_read(*args, **kwargs):
        nonlocal observed
        selected = await get(*args, **kwargs)
        assert selected.run_id == run.run_id and selected.store_only
        observed = True
        await join(sf, chat, BOB, left=True)
        return selected

    monkeypatch.setattr(peer, "get", revoke_after_read)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", cookies={"access_token": "fixture"}) as client:
        response = await client.post(f"/api/threads/{chat['thread_id']}/runs/{run.run_id}/{route}?action=interrupt")
    assert observed
    assert response.status_code == 404, response.text
    assert (await app.state.run_store.get(run.run_id))["cancel_action"] is None
