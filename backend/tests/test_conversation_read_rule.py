"""Every way to read a synth's conversation, or to learn of it, for every person who may not.

The first test walks the routes of the whole Gateway, so a route added later is
tested or listed here, with the reason, before it ships.
"""

import json
import re
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from _conversation_people_test_support import ADMIN, CAROL, DAVE, UNAVAILABLE, people_case
from _storage_spaces_test_support import ALICE, BOB, operation
from fastapi import HTTPException
from fastapi.routing import APIRoute
from starlette.routing import WebSocketRoute
from test_agent_conversations import join
from test_agent_instances import instances as instances
from test_agent_instances import set_access

from deerflow.persistence.agent_instances.model import AgentConversationParticipantRow
from deerflow.persistence.base import Base
from deerflow.persistence.run.model import RunChangeClockRow, RunRow
from deerflow.persistence.run.sql import RunRepository
from deerflow.persistence.subagent_batches import SubagentBatchItemRow, SubagentBatchRow
from deerflow.runtime.run_origin import DEERFLOW_ORIGIN_KEY, make_origin
from deerflow.runtime.runs.manager import RunManager

# What a person who may not read the conversation is to it.
OUTSIDERS = {
    "owner": ALICE,  # owns the synth, and was never in the conversation
    "shared": CAROL,  # the synth is shared with them, and they were never in it
    "no-access": DAVE,
    "administrator": ADMIN,
    "administrator-shared": ADMIN,  # an administrator the synth is shared with, never in the conversation
    "left": BOB,  # started it, wrote in it, and left
    "lost-access": BOB,  # is in it, and the synth is no longer shared with them
    "account-off": BOB,
    "deleted": BOB,  # was its last person, and deleted it
    "synth-deleted": BOB,
}


async def outside(case, thread_id, outsider):
    """Make the person what the test says they are; everyone else stays as they were."""
    if outsider == "left":
        await join(case.sf, {"thread_id": thread_id}, CAROL)
        await join(case.sf, {"thread_id": thread_id}, BOB, left=True)
    elif outsider == "administrator-shared":
        await set_access(case.sf, case.agent.id, ADMIN, "shared")
    elif outsider == "lost-access":
        await set_access(case.sf, case.agent.id, BOB, None)
    elif outsider == "account-off":
        case.turned_off.add(BOB)
    elif outsider == "deleted":
        assert (await case.leave(BOB, thread_id)).status_code == 204
    elif outsider == "synth-deleted":
        await case.change(status="deleted")
    return OUTSIDERS[outsider]


async def told(case, monkeypatch, *, kind="conversation"):
    """A conversation of Bob's with a reply in it, a run that a schedule started, and one running."""
    async with case.sf.kw["bind"].begin() as connection:
        await connection.run_sync(Base.metadata.create_all, tables=[RunRow.__table__, RunChangeClockRow.__table__])
    case.app.state.run_store = RunRepository(case.sf)
    case.app.state.run_manager = RunManager(store=case.app.state.run_store)
    monkeypatch.setattr("app.gateway.routers.console.get_session_factory", lambda: case.sf)
    chat = await case.conversation(BOB, kind=kind)
    metadata = {DEERFLOW_ORIGIN_KEY: make_origin("schedule"), "agent_instance_id": case.agent.id}
    await case.app.state.run_store.put("finished", thread_id=chat, user_id="bob", status="success", metadata=metadata, model_name="m")
    async with case.sf() as session, session.begin():
        (await session.get(RunRow, "finished")).total_tokens = 7
    await case.app.state.run_event_store.put(thread_id=chat, run_id="finished", category="message", event_type="llm.ai.response", content={"type": "ai", "id": "answer", "content": "Anna earns 90"})
    return chat, "finished"


async def record_console_batch_usage(case, thread_id):
    """One legacy unscoped batch attempt charged to Bob on this conversation."""
    async with case.sf.begin() as session:
        conn = await session.connection()
        await conn.run_sync(Base.metadata.create_all, tables=[SubagentBatchRow.__table__, SubagentBatchItemRow.__table__])
        session.add(
            SubagentBatchRow(
                id="batch",
                user_id=BOB.subject_id,
                thread_id=thread_id,
                submission_key="submission",
                title="Check",
                subagent_type="general-purpose",
                status="completed",
                total_items=1,
                max_live_items=1,
                max_running_items=1,
                max_attempts=1,
                execution_spec={},
            )
        )
        await session.flush()
        session.add(SubagentBatchItemRow(id="item", batch_id="batch", item_key="check", position=0, prompt="Check", status="succeeded", attempt=1, model_name="m", token_usage={"total_tokens": 3}))


class MessageScan:
    """A message search that reads every message of each conversation the host hands it."""

    async def search(self, corpus, *, query, threads, limit, cursor=None):
        from deerflow_extension_api.search import SearchPage

        found = []
        for thread in threads:
            found += [message for message in (await corpus.messages(thread, before_seq=None)).items if query.casefold() in message.text.casefold()]
        return SearchPage(items=tuple(found[:limit]))


# Routes that name a thread or a run and are not under /api/threads/{thread_id},
# which the middleware gates. Each names how it is kept, and has a test of its own.
#: What a page or client does with a new chat's id before the host keeps it: run creation, an upload, the workspace prewarm, the goal and the upload limits.
EXEMPT = {("POST", "runs"), ("POST", "uploads"), ("POST", "workspace"), ("PUT", "goal"), ("GET", "uploads")}
ELSEWHERE = {
    # Asked below, one by one.
    "/api/runs/{run_id}/messages": "read rule",
    "/api/runs/{run_id}/feedback": "read rule",
    "/api/agent-instances/conversations/{thread_id}/instance": "read rule",
    "/api/agent-instances/{instance_id}/conversations/{thread_id}/participants": "read rule",
    "/api/agent-instances/{instance_id}/conversations/{thread_id}/participants/leave": "read rule",
    "/api/agent-instances/{instance_id}/conversations/{thread_id}/files": "read rule",
    "/api/agent-instances/{instance_id}/conversations/{thread_id}/files/operations": "read rule",
    "/api/agent-instances/{instance_id}/conversations/{thread_id}/files/operations/{operation_id}": "read rule",
    "/api/agent-instances/{instance_id}/conversations/{thread_id}/files/from-conversation": "read rule",
    "/api/agent-instances/{instance_id}/conversations/{thread_id}/files/content": "read rule",
    "/api/agent-instances/{instance_id}/conversations/{thread_id}/files/remove": "read rule",
    "/api/agent-instances/{instance_id}/conversations/{thread_id}/files/from-library": "read rule",
    "/api/agent-instances/{instance_id}/conversations/{thread_id}/files/save-to-library": "read rule",
    # A project holds no conversation with a synth, and nothing moves one into it.
    "/api/projects/{project_id}/documents/{document_id}/attach-to-thread/{thread_id}": "no synth",
}


def _path(template, values):
    return re.sub(r"\{([a-z_]+)(:[a-z]+)?\}", lambda match: values.get(match.group(1), "mnt/user-data/outputs/note.txt" if match.group(2) else "a" * 32), template)


@pytest.fixture(scope="module")
def gateway():
    from app.gateway.app import create_app

    return create_app()


def _named(app):
    for route in app.routes:
        if isinstance(route, APIRoute) and ("{thread_id}" in route.path or "{run_id}" in route.path):
            for method in sorted(route.methods):
                yield method, route.path
        elif isinstance(route, WebSocketRoute) and "{thread_id}" in route.path:
            yield "WEBSOCKET", route.path


def test_every_route_that_names_a_conversation_is_gated_or_listed_here(gateway):
    listed = {path for method, path in _named(gateway) if not path.startswith("/api/threads/{thread_id}")}
    # No middleware runs for a WebSocket. Its handler refuses a bound thread
    # (test_browser_socket_ownership_cannot_reopen_requester_sessions_for_bound_chats).
    sockets = {path for method, path in _named(gateway) if method == "WEBSOCKET"}
    assert sockets == {"/api/threads/{thread_id}/browser/stream"}
    assert listed == set(ELSEWHERE)


@pytest.mark.asyncio
@pytest.mark.parametrize("instances", ["sqlite"], indirect=True)
@pytest.mark.parametrize("outsider", [*OUTSIDERS, "unknown"])
async def test_every_route_of_a_thread_answers_a_person_outside_it_as_an_unknown_conversation(instances, monkeypatch, gateway, outsider):
    """Byte for byte, so that the answer does not tell whether there is such a conversation."""
    from app.gateway.agent_conversations import _may_be_new

    case = await people_case(instances, monkeypatch)
    chat, run_id = await told(case, monkeypatch)
    if outsider == "unknown":
        person, chat, run_id = CAROL, operation(), operation()
    else:
        person = await outside(case, chat, outsider)
    for name, value in case.app.state._state.items():
        monkeypatch.setattr(gateway.state, name, value, raising=False)
    case.app = gateway
    asked, exempt = 0, set(EXEMPT)
    async with case.client(person) as client:
        client.cookies.set("csrf_token", "token")
        for method, template in _named(gateway):
            if method == "WEBSOCKET" or not (template.startswith("/api/threads/{thread_id}") or ELSEWHERE.get(template) == "read rule"):
                continue
            url = _path(template, {"thread_id": chat, "run_id": run_id, "instance_id": case.agent.id})
            if outsider == "unknown" and _may_be_new(method, template.removeprefix("/api/threads/{thread_id}").strip("/").split("/")):
                # A page makes the id of a new chat, and uses it before the host has kept it.
                if method == "GET":
                    from deerflow.config.app_config import AppConfig

                    config = AppConfig.model_validate({"sandbox": {"use": "deerflow.sandbox.local:LocalSandboxProvider"}})
                    monkeypatch.setattr("app.gateway.deps.get_app_config", lambda: config)
                    limits = await client.get(url)
                    assert limits.status_code == 200, (template, limits.text)
                continue
            options = {"headers": {"X-CSRF-Token": "token"}}
            if template.startswith("/api/agent-instances/"):
                options |= {"params": {"operation_id": operation(), "filename": "note.txt"}}
                if template.endswith("/participants"):
                    options |= {"json": {"user_id": "carol"}} if method == "POST" else {}
                elif template.endswith("/leave"):
                    options |= {"json": {}}
                elif template.endswith("/from-conversation"):
                    options |= {"json": {"source_thread_id": "other", "source_run_id": "run", "path": "/mnt/user-data/outputs/a.txt"}}
                elif template.endswith(("/remove", "/from-library", "/save-to-library")):
                    options |= {"json": {"operation_id": operation(), "path": "uploads/note.txt"}}
                elif template.endswith("/files/content"):
                    options |= {"params": {"path": "uploads/note.txt"}}
                elif method == "POST":
                    options |= {"files": {"file": ("note.txt", b"note")}}
            answer = await client.request(method, url, **options)
            assert (answer.status_code, answer.content) == (404, b"" if method == "HEAD" else UNAVAILABLE), (method, template, answer.status_code, answer.text[:200])
            asked += 1
            suffix = template.removeprefix("/api/threads/{thread_id}").strip("/").split("/")
            if _may_be_new(method, suffix):
                exempt.discard((method, suffix[0]))
    assert asked > 70
    # What a new chat's id may do before the host keeps it, a synth's conversation refuses an outsider.
    assert outsider == "unknown" or exempt == set(), exempt


@pytest.mark.asyncio
async def test_a_route_that_takes_a_thread_in_its_body_does_not_tell_them_apart_either(instances, monkeypatch):
    from app.gateway.agent_conversations import reject_legacy_binding
    from app.gateway.routers import shared_conversations

    case = await people_case(instances, monkeypatch)
    case.app.include_router(shared_conversations.router)
    chat, unknown = await case.conversation(BOB), operation()
    async with case.client(CAROL) as client:
        for method, url, options in (
            ("GET", "/api/shared-conversations/draft?thread_id={}", {}),
            ("POST", "/api/shared-conversations", {"json": {"snapshot": "a" * 64}}),
        ):
            answers = []
            for thread_id in (chat, unknown):
                body = {"json": {**options["json"], "thread_id": thread_id}} if "json" in options else {}
                answers.append(await client.request(method, url.format(thread_id), **body))
            assert [(answer.status_code, answer.content) for answer in answers] == [(404, UNAVAILABLE)] * 2, url
    # A schedule that reuses a thread asks its own check next, which answers both alike.
    request = SimpleNamespace(app=case.app, state=SimpleNamespace(auth_source="session", user=SimpleNamespace(id="carol")), cookies={"access_token": "carol"})
    for thread_id in (chat, unknown):
        await reject_legacy_binding(request, thread_id, answers_unknown=True)
        assert not await case.threads.check_access(thread_id, "carol", require_existing=True)


@pytest.mark.asyncio
async def test_a_chat_the_host_has_anything_of_is_known_and_an_ordinary_one_answers_as_before(instances, monkeypatch):
    """A new chat's run is admitted before its row is written. An old chat with only its checkpoint is nobody's, but its id is taken."""
    from langgraph.checkpoint.memory import InMemorySaver
    from test_threads_router import _write_checkpoint

    case = await people_case(instances, monkeypatch)
    case.app.state.checkpointer = InMemorySaver()
    starting, old = operation(), operation()
    await case.app.state.run_manager.create(starting, user_id="carol")
    await _write_checkpoint(case.app.state.checkpointer, old, operation(), [], step=1)
    own = (await case.threads.create(operation(), user_id="carol"))["thread_id"]
    others = (await case.threads.create(operation(), user_id="bob"))["thread_id"]
    async with case.client(CAROL) as client:
        for thread_id in (starting, old, own):
            assert (await client.get(f"/api/threads/{thread_id}/runs")).status_code == (404 if thread_id == old else 200)
            told = await client.get(f"/api/agent-instances/conversations/{thread_id}/instance")
            assert told.content == UNAVAILABLE if thread_id == old else told.json() == {"instance": None}
        for thread_id in (old, others):
            assert (await client.get(f"/api/threads/{thread_id}/runs")).json() == {"detail": f"Thread {thread_id} not found"}
        assert (await client.get(f"/api/agent-instances/conversations/{others}/instance")).content == UNAVAILABLE
        assert (await client.get(f"/api/threads/{operation()}/runs")).content == UNAVAILABLE
    # A run still creates the thread it names, as an ordinary chat's always has.
    from app.gateway.agent_conversations import _may_be_new

    assert all(_may_be_new("POST", ["runs", *rest]) for rest in ([], ["stream"], ["wait"])) and not _may_be_new("GET", ["runs"])


@pytest.mark.asyncio
async def test_a_token_learns_of_a_conversation_only_from_its_person_who_reads_it(instances, monkeypatch):
    from app.gateway import agent_conversations
    from app.gateway.auth_disabled import AUTH_SOURCE_PAT
    from app.gateway.refusals import SynthUnavailable

    case = await people_case(instances, monkeypatch)
    chat = await case.conversation(BOB)

    def token(person):
        return SimpleNamespace(app=case.app, scope={"app": case.app}, state=SimpleNamespace(auth_source=AUTH_SOURCE_PAT, user=SimpleNamespace(id=person.subject_id)))

    with pytest.raises(SynthUnavailable):
        await agent_conversations.require_conversation(token(CAROL), chat)
    with pytest.raises(HTTPException) as refused:
        await agent_conversations.require_conversation(token(BOB), chat)
    assert refused.value.status_code == 403


@pytest.mark.asyncio
async def test_token_search_excludes_synth_threads_before_selecting_ordinary_results(instances, monkeypatch):
    from app.gateway.auth import pat

    case = await people_case(instances, monkeypatch)
    ordinary = await case.threads.create(operation(), user_id=BOB.subject_id, display_name="Salaries")
    bound = await case.conversation(BOB, title="Salaries")
    async with case.client(BOB) as client:
        body = {"query": "Salaries", "limit": 1}
        response = await client.post("/api/threads/search", json=body)
        assert [row["thread_id"] for row in response.json()] == [bound]

        async def authenticate(_app, _header):
            return SimpleNamespace(id=BOB.subject_id, system_role="user"), {"threads:read", "runs:read"}

        monkeypatch.setattr(pat, "authenticate_pat", authenticate)
        client.headers["Authorization"] = "Bearer fixture"
        response = await client.post("/api/threads/search", json=body)
        assert response.status_code == 200, response.text
        assert [(row["thread_id"], row["agent_instance"]) for row in response.json()] == [(ordinary["thread_id"], None)]


@pytest.mark.asyncio
@pytest.mark.parametrize("outsider", OUTSIDERS)
async def test_no_list_search_count_or_number_shows_it_to_a_person_outside_it(instances, monkeypatch, outsider):
    from app.gateway.routers import console, search, thread_activity
    from deerflow.persistence.thread_reads import ThreadReadMarkerRow, ThreadReadRepository, ThreadReadVersionRow

    case = await people_case(instances, monkeypatch)
    async with case.sf.kw["bind"].begin() as connection:
        await connection.run_sync(Base.metadata.create_all, tables=[ThreadReadMarkerRow.__table__, ThreadReadVersionRow.__table__])
    case.app.state.thread_read_repo = ThreadReadRepository(case.sf)
    for module in (console, search, thread_activity):
        case.app.include_router(module.router)
    case.app.state.extensions = SimpleNamespace(workspace_search_providers=(("test", MessageScan()),))
    chat, _run = await told(case, monkeypatch)
    await record_console_batch_usage(case, chat)
    person = await outside(case, chat, outsider)
    async with case.client(person) as client:
        for body in ({}, {"query": "Salar"}, {"status": "idle"}, {"metadata": {}}, {"archived": False}):
            assert (await client.post("/api/threads/search", json=body)).json() == [], body
        # Its title, and the text of a reply in it.
        for query in ("Salaries", "Anna earns"):
            for types in (["thread"], ["thread", "message"], ["message"]):
                found = (await client.post("/api/search", json={"query": query, "types": types})).json()
                assert found["items"] == [] and found["messages_available"] is True, (query, types)
        conversations = await client.get(f"/api/agent-instances/{case.agent.id}/conversations")
        detail = await client.get(f"/api/agent-instances/{case.agent.id}")
        if outsider in ("no-access", "administrator", "lost-access", "account-off", "synth-deleted"):
            assert conversations.content == detail.content == UNAVAILABLE
        else:
            assert conversations.json()["conversations"] == []
            assert detail.json()["activity"] == {"assignments": [], "last_active_at": None, "open_conversations": 0}
        runs = (await client.get("/api/console/runs")).json()
        assert (runs["runs"], runs["has_more"]) == ([], False)
        stats = (await client.get("/api/console/stats")).json()
        assert [stats[name] for name in ("total_runs", "active_runs", "failed_runs", "total_threads", "total_tokens")] == [0, 0, 0, 0, 0]
        usage = (await client.get("/api/console/usage")).json()
        assert (usage["total_tokens"], usage["total_runs"], usage["total_batch_items"], usage["by_model"]) == (0, 0, 0, {})
        for params in ({}, {"cursor": "0:", "limit": 1}):
            assert (await client.get("/api/thread-activity", params=params)).json() == {"cursor": "0:", "threads": [], "truncated": False, "read_version": 0}


@pytest.mark.asyncio
async def test_unreadable_runs_do_not_consume_a_page_of_thread_activity(instances, monkeypatch):
    from app.gateway.routers import thread_activity
    from deerflow.persistence.thread_reads import ThreadReadMarkerRow, ThreadReadRepository, ThreadReadVersionRow

    case = await people_case(instances, monkeypatch)
    async with case.sf.kw["bind"].begin() as connection:
        await connection.run_sync(Base.metadata.create_all, tables=[ThreadReadMarkerRow.__table__, ThreadReadVersionRow.__table__])
    case.app.state.thread_read_repo = ThreadReadRepository(case.sf)
    case.app.include_router(thread_activity.router)
    chat, _run = await told(case, monkeypatch)
    await outside(case, chat, "left")
    ordinary = await case.threads.create(operation(), user_id="bob")
    origin = {DEERFLOW_ORIGIN_KEY: make_origin("schedule")}
    store = case.app.state.run_store
    await store.put("ordinary-run", thread_id=ordinary["thread_id"], user_id="bob", status="success", metadata=origin)
    await store.put("hidden-latest", thread_id=chat, user_id="bob", status="success", metadata=origin)

    async with case.client(BOB) as client:
        seed = (await client.get("/api/thread-activity")).json()
        page = (await client.get("/api/thread-activity", params={"cursor": "0:", "limit": 1})).json()
    assert seed["cursor"] == page["cursor"] and seed["cursor"].endswith(":ordinary-run")
    assert page["threads"] == [{"thread_id": ordinary["thread_id"], "origin_kind": "schedule", "status": "success"}]
    assert page["truncated"] is False


@pytest.mark.asyncio
async def test_the_person_in_it_finds_it_in_every_one_of_those_places(instances, monkeypatch):
    """So that the test above is not satisfied by routes that show nobody anything."""
    from app.gateway.routers import console, search, thread_activity
    from deerflow.persistence.thread_reads import ThreadReadMarkerRow, ThreadReadRepository, ThreadReadVersionRow

    case = await people_case(instances, monkeypatch)
    async with case.sf.kw["bind"].begin() as connection:
        await connection.run_sync(Base.metadata.create_all, tables=[ThreadReadMarkerRow.__table__, ThreadReadVersionRow.__table__])
    case.app.state.thread_read_repo = ThreadReadRepository(case.sf)
    for module in (console, search, thread_activity):
        case.app.include_router(module.router)
    case.app.state.extensions = SimpleNamespace(workspace_search_providers=(("test", MessageScan()),))
    chat, run_id = await told(case, monkeypatch)
    await record_console_batch_usage(case, chat)
    async with case.client(BOB) as client:
        assert [row["thread_id"] for row in (await client.post("/api/threads/search", json={"query": "Salar"})).json()] == [chat]
        assert [row["thread_id"] for row in (await client.post("/api/search", json={"query": "Salaries", "types": ["thread"]})).json()["items"]] == [chat]
        messages = (await client.post("/api/search", json={"query": "Anna earns", "types": ["message"]})).json()["items"]
        assert [(row["type"], row["thread_id"], row["message_id"]) for row in messages] == [("message", chat, "answer")]
        assert (await client.get(f"/api/agent-instances/{case.agent.id}")).json()["activity"]["open_conversations"] == 1
        assert [(row["run_id"], row["thread_title"]) for row in (await client.get("/api/console/runs")).json()["runs"]] == [(run_id, "Salaries")]
        stats = (await client.get("/api/console/stats")).json()
        assert (stats["total_runs"], stats["total_threads"], stats["total_tokens"]) == (1, 1, 10)
        usage = (await client.get("/api/console/usage")).json()
        assert (usage["total_runs"], usage["total_batch_items"], usage["total_tokens"]) == (1, 1, 10)
        assert [item["thread_id"] for item in (await client.get("/api/thread-activity", params={"cursor": "0:"})).json()["threads"]] == [chat]
    # Added later, Carol reads all of it, also the replies that answered Bob.
    await case.add(BOB, chat, CAROL)
    async with case.client(CAROL) as client:
        for url in (f"/api/threads/{chat}/messages", f"/api/threads/{chat}/runs/{run_id}/messages", f"/api/runs/{run_id}/messages"):
            found = (await client.get(url)).json()
            assert "Anna earns 90" in json.dumps(found), url
        assert [row["run_id"] for row in (await client.get(f"/api/threads/{chat}/runs")).json()] == [run_id]
        usage = (await client.get("/api/console/usage")).json()
        assert (usage["total_runs"], usage["total_batch_items"], usage["total_tokens"]) == (0, 0, 0)


@pytest.mark.asyncio
async def test_membership_revoked_during_run_lookup_blocks_details(instances, monkeypatch):
    case = await people_case(instances, monkeypatch)
    chat, run_id = await told(case, monkeypatch)
    await case.add(BOB, chat, CAROL)
    manager = case.app.state.run_manager
    read = manager.get

    async def revoke_during_read(*args, **kwargs):
        result = await read(*args, **kwargs)
        await join(case.sf, {"thread_id": chat}, CAROL, left=True)
        return result

    try:
        async with case.client(CAROL) as client:
            path = f"/api/threads/{chat}/runs/{run_id}"
            assert (await client.get(path)).status_code == 200
            monkeypatch.setattr(manager, "get", revoke_during_read)
            response = await client.get(path)
            assert response.status_code == 404
            assert "agent_instance_id" not in response.text
    finally:
        await manager.shutdown()


@pytest.mark.asyncio
async def test_conversation_participant_may_recover_another_participants_stream_until_revoked(instances, monkeypatch):
    from deerflow.runtime import MemoryStreamBridge

    case = await people_case(instances, monkeypatch)
    chat, run_id = await told(case, monkeypatch)
    await case.add(BOB, chat, CAROL)
    bridge = case.app.state.stream_bridge = MemoryStreamBridge()
    path = f"/api/threads/{chat}/runs/{run_id}/join"
    try:
        async with case.client(CAROL) as client:
            recovered = await client.get(path, headers={"Last-Event-ID": "1-0"})
            assert recovered.status_code == 200 and recovered.text.startswith("event: gap\n")

            async def revoke_after_scope_check(_run_id):
                await join(case.sf, {"thread_id": chat}, CAROL, left=True)
                return False

            monkeypatch.setattr(bridge, "stream_exists", revoke_after_scope_check)
            revoked = await client.get(path, headers={"Last-Event-ID": "1-0"})
            assert revoked.status_code == 200 and not revoked.content
            assert (await client.get(path)).status_code == 404
    finally:
        await bridge.close()
        await case.app.state.run_manager.shutdown()


@pytest.mark.asyncio
async def test_a_person_taken_out_of_it_reads_no_further_chunk_of_a_stream(instances, monkeypatch):
    """Also of a run whose thread only the request's body names."""
    import asyncio

    from starlette.responses import StreamingResponse
    from support.run_start import reporting_reuse

    from app.gateway.routers import runs

    case = await people_case(instances, monkeypatch)
    chat = await case.conversation(BOB)
    await case.add(BOB, chat, CAROL)
    opened, go = asyncio.Event(), asyncio.Event()

    async def frames(*_args, **_options):
        yield b"data: first\n\n"
        opened.set()
        await go.wait()
        yield b"data: not after they left\n\n"

    async def started(*_args, **_options):
        return SimpleNamespace(run_id="r")

    monkeypatch.setattr(runs, "start_run_reporting_reuse", reporting_reuse(started))
    monkeypatch.setattr(runs, "sse_consumer", frames)
    monkeypatch.setattr(runs, "get_stream_bridge", lambda request: None)

    @case.app.get("/api/threads/{thread_id}/lines")
    async def lines(thread_id: str):
        return StreamingResponse(frames(), media_type="application/x-ndjson")

    for call in (lambda client: client.post("/api/runs/stream", json={"config": {"configurable": {"thread_id": chat}}}), lambda client: client.get(f"/api/threads/{chat}/lines")):
        await join(case.sf, {"thread_id": chat}, BOB)
        opened.clear(), go.clear()
        async with case.client(BOB) as client:
            reading = asyncio.create_task(call(client))
            await asyncio.wait_for(opened.wait(), 60)
            await join(case.sf, {"thread_id": chat}, BOB, left=True)
            go.set()
            assert "not after" not in (await asyncio.wait_for(reading, 60)).text


@pytest.mark.asyncio
async def test_an_extension_route_reads_the_runs_of_a_conversation_only_for_a_person_in_it(instances, monkeypatch):
    from deerflow_extension_api import ExtensionPrincipal

    from deerflow.extensions.run_evidence import StoreRunEvidenceReaderFactory

    case = await people_case(instances, monkeypatch)
    chat, run_id = await told(case, monkeypatch)
    factory = StoreRunEvidenceReaderFactory(case.app.state.run_store, case.app.state.run_event_store, conversations=lambda: case.authority)
    reader = factory.for_principal(ExtensionPrincipal(user_id="bob"))
    assert [item.run_id for item in (await reader.list_changed_runs(cursor=None, limit=10)).items] == [run_id]
    assert await reader.get_run_status(thread_id=chat, run_id=run_id) is not None
    await outside(case, chat, "left")
    page = await reader.list_changed_runs(cursor=None, limit=10)
    assert page.items == () and page.next_cursor is not None
    assert await reader.get_run_status(thread_id=chat, run_id=run_id) is None
    assert (await reader.list_run_events(thread_id=chat, run_id=run_id, after_seq=None, limit=10)).items == ()


@pytest.mark.asyncio
async def test_an_assignments_conversation_is_found_by_search_and_is_on_no_list(instances, monkeypatch):
    case = await people_case(instances, monkeypatch)
    record = await case.conversation(BOB, kind="assignment", title="Quarterly review")
    for person in (ALICE, CAROL):
        async with case.client(person) as client:
            assert (await client.post("/api/threads/search", json={})).json() == []
            assert [row["thread_id"] for row in (await client.post("/api/threads/search", json={"query": "review"})).json()] == [record]
            assert (await client.get(f"/api/agent-instances/{case.agent.id}/conversations")).json()["conversations"] == []
            activity = (await client.get(f"/api/agent-instances/{case.agent.id}")).json()["activity"]
            assert activity["open_conversations"] == 0 and activity["last_active_at"] is not None
            people = (await client.get(case.url(record))).json()
            assert (people["participants"], people["kind"]) == ([], "assignment")
    async with case.client(DAVE) as client:
        assert (await client.get(f"/api/threads/{record}/runs")).content == UNAVAILABLE


@pytest.mark.asyncio
async def test_nobody_types_into_renames_removes_or_branches_an_assignments_conversation(instances, monkeypatch):
    case = await people_case(instances, monkeypatch)
    record = await case.conversation(BOB, kind="assignment")
    for person in (ALICE, BOB):
        async with case.client(person) as client:
            for method, suffix, body in (
                ("POST", "/runs", {"input": {"messages": []}}),
                ("POST", "/runs/stream", {"input": {"messages": []}}),
                ("POST", "/runs/regenerate/prepare", {"message_id": "m"}),
                ("POST", "/runs/edit-regenerate/prepare", {"human_message_id": "m", "replacement_text": "t"}),
                ("POST", "/state", {"values": {"title": "Mine"}}),
                ("PUT", "/goal", {"objective": "Done"}),
                ("POST", "/compact", {}),
                ("POST", "/branches", {"message_id": "m"}),
                ("PATCH", "", {"metadata": {}}),
                ("DELETE", "", None),
            ):
                answer = await client.request(method, f"/api/threads/{record}{suffix}", **({} if body is None else {"json": body}))
                assert (answer.status_code, answer.json()["reason"]) == (409, "assignment-conversation"), (method, suffix, answer.text)
                assert answer.json()["work_id"]
            for answer in (await case.leave(person, record), await case.add(person, record, CAROL), await client.post("/api/runs/wait", json={"config": {"configurable": {"thread_id": record}}})):
                assert (answer.status_code, answer.json()["reason"]) == (409, "assignment-conversation")


@pytest.mark.asyncio
async def test_a_reply_in_an_assignments_conversation_is_stopped_by_whoever_started_it_or_the_owner(instances, monkeypatch):
    case = await people_case(instances, monkeypatch)
    record = await case.conversation(BOB, kind="assignment")
    manager = case.app.state.run_manager
    for person, expected in ((CAROL, 403), (ALICE, 202), (BOB, 202)):
        run = await manager.create(record, user_id="bob")
        async with case.client(person) as client:
            answer = await client.post(f"/api/threads/{record}/runs/{run.run_id}/cancel")
        assert answer.status_code == expected, answer.text
        if expected == 403:
            assert answer.json() == {"detail": "Only alice@example.com, who owns Analyst, can do this.", "reason": "not-owner", "owner_id": "alice"}
            await manager.cancel(run.run_id)
        await manager.discard_thread_runs(record)


@pytest.mark.asyncio
async def test_while_the_synth_is_paused_its_people_read_and_nobody_writes(instances, monkeypatch):
    case = await people_case(instances, monkeypatch)
    chat = await case.conversation(BOB)
    await case.add(BOB, chat, CAROL)
    run = await case.app.state.run_manager.create(chat, user_id="bob")
    await case.change(status="suspended")
    sentence = "Analyst is paused, so nobody can send messages, start work or change its files until alice@example.com resumes it."
    for person in (BOB, CAROL):
        async with case.client(person) as client:
            for url in (f"/api/threads/{chat}/runs", f"/api/threads/{chat}/messages", case.url(chat)):
                assert (await client.get(url)).status_code == 200
            for method, suffix, body in (
                ("POST", "/runs", {"input": {"messages": []}}),
                ("POST", "/runs/stream", {"input": {"messages": []}}),
                ("POST", "/runs/wait", {"input": {"messages": []}}),
                ("POST", "/runs/regenerate/prepare", {"message_id": "m"}),
                ("POST", "/runs/edit-regenerate/prepare", {"human_message_id": "m", "replacement_text": "t"}),
                ("POST", f"/runs/{run.run_id}/inputs", {"request_id": "1", "text": "t", "mode": "steer"}),
                ("PUT", "/goal", {"objective": "Done"}),
                ("DELETE", "/goal", None),
                ("POST", "/compact", {}),
                ("POST", "/branches", {"message_id": "m"}),
            ):
                answer = await client.request(method, f"/api/threads/{chat}{suffix}", **({} if body is None else {"json": body}))
                assert (answer.status_code, answer.json()) == (409, {"detail": sentence, "reason": "synth-paused"}), (method, suffix, answer.text)
            started = await client.post(f"/api/agent-instances/{case.agent.id}/conversations", json={"creation_id": operation()})
            assert (started.status_code, started.json()["reason"]) == (409, "synth-paused")
            assert (await client.patch(f"/api/threads/{chat}", json={"metadata": {"deerflow_pinned": True}})).status_code == 200
    async with case.client(BOB) as client:
        assert (await client.post(f"/api/threads/{chat}/runs/{run.run_id}/cancel")).status_code in (202, 204)
    await case.ownerless()
    async with case.client(BOB) as client:
        answer = await client.post(f"/api/threads/{chat}/runs", json={"input": {"messages": []}})
    assert answer.json() == {"detail": "Analyst is paused and has no owner, so nobody can send messages, start work or change its files until an administrator assigns an owner who resumes it.", "reason": "synth-paused"}


@pytest.mark.asyncio
async def test_the_paths_a_synths_conversation_never_had_keep_their_answer(instances, monkeypatch):
    case = await people_case(instances, monkeypatch)
    chat = await case.conversation(BOB)
    for status in ("active", "suspended"):
        await case.change(status=status)
        async with case.client(BOB) as client:
            for method, suffix in (("GET", "/uploads/list"), ("POST", "/uploads"), ("GET", "/files"), ("POST", "/browser/navigate"), ("PUT", "/artifacts/a.txt"), ("POST", "/runs/r/artifacts/archive")):
                assert (await client.request(method, f"/api/threads/{chat}{suffix}")).status_code == 501, (method, suffix)


@pytest.mark.asyncio
async def test_a_run_whose_person_leaves_stops_at_its_next_step_and_is_recorded_as_ended(instances, monkeypatch):
    from deerflow.agent_instances.contract import AgentDenied, LeftConversation, Refusal

    case = await people_case(instances, monkeypatch)
    chat = await case.conversation(BOB)
    await case.add(BOB, chat, CAROL)
    execution = await case.authority.execution(actor=BOB, thread_id=chat)
    carols = await case.authority.execution(actor=CAROL, thread_id=chat)
    await case.authority.update_run_metadata(execution, status="running")
    assert (await case.leave(BOB, chat)).status_code == 204
    with pytest.raises(LeftConversation) as stopped:
        await execution.validate()
    assert isinstance(stopped.value, AgentDenied) and isinstance(stopped.value, Refusal)
    assert (stopped.value.reason, stopped.value.status, stopped.value.detail) == ("not-participant", 409, "You are no longer in this conversation, so this reply was stopped.")
    with pytest.raises(AgentDenied):
        await case.authority.update_run_metadata(execution, display_name="renamed by a run of a person outside it")
    # Another person's reply goes on, and the conversation does not stay running for them.
    await carols.validate()
    await case.authority.update_run_metadata(execution, status="error", ended=True)
    assert (await case.threads.get(chat, user_id="carol"))["status"] == "error"
    with pytest.raises(ValueError):
        await case.authority.update_run_metadata(execution, display_name="x", ended=True)
    await set_access(case.sf, case.agent.id, CAROL, None)
    with pytest.raises(AgentDenied) as lost:
        await carols.validate()
    assert not isinstance(lost.value, LeftConversation)


@pytest.mark.asyncio
async def test_anyone_in_it_renames_it_and_the_screens_rename_is_the_only_state_write(instances, monkeypatch):
    from unittest.mock import AsyncMock

    from app.gateway.routers import threads as routes

    case = await people_case(instances, monkeypatch)
    chat = await case.conversation(BOB)
    await case.add(BOB, chat, CAROL)
    snapshot = SimpleNamespace(values={"title": "Pay"}, config={"configurable": {"checkpoint_id": "c"}}, parent_config=None, metadata={}, created_at=None, tasks=(), next=())
    accessor = SimpleNamespace(graph=None, aget_metadata=AsyncMock(return_value={}), aupdate=AsyncMock(return_value={}), aget=AsyncMock(return_value=snapshot))
    monkeypatch.setattr(routes, "build_thread_checkpoint_state_mutation_accessor", AsyncMock(return_value=(accessor, {})))
    async with case.client(CAROL) as client:
        for body in (
            {"values": {"title": "Pay"}},
            {"values": {"messages": []}},
            {"values": {"title": "Pay", "messages": []}},
            {"values": {"title": "Pay"}, "checkpoint_id": "c"},
            {"values": {"title": "Pay"}, "checkpoint": {"checkpoint_id": "c"}},
            {"values": {"title": "Pay"}, "as_node": "agent"},
            {"values": {"title": " "}},
            {"values": {"title": ["Pay"]}},
            {"values": {}},
            {},
        ):
            assert (await client.post(f"/api/threads/{chat}/state", json=body)).status_code == 501, body
        accessor.aupdate.assert_not_awaited()
        await case.change(status="suspended")
        refused = await client.post(f"/api/threads/{chat}/state", json={"values": {"title": "Pay"}})
        assert refused.status_code == 409 and refused.json()["reason"] == "synth-paused"
        assert (await client.patch(f"/api/threads/{chat}", json={"title": "x" * 257})).status_code == 422
        accessor.aupdate.assert_not_awaited()
        last_activity = (await case.threads.get(chat, user_id="bob"))["updated_at"]
        renamed = await client.patch(f"/api/threads/{chat}", json={"title": "Pay", "metadata": {"topic": "payroll", "deerflow_pinned": True}})
        assert renamed.status_code == 200, renamed.text
        accessor.aupdate.assert_awaited_once()
    record = await case.threads.get(chat, user_id="bob")
    assert record["updated_at"] == last_activity
    assert record["display_name"] == "Pay" and record["metadata"]["topic"] == "payroll"
    assert not record["metadata"].get("deerflow_pinned")
    assert (await case.threads.get(chat, user_id="carol"))["metadata"]["deerflow_pinned"]
    ordinary = await case.threads.create(operation(), user_id="carol")
    async with case.client(CAROL) as client:
        assert (await client.post(f"/api/threads/{ordinary['thread_id']}/state", json={"values": {"messages": []}})).status_code == 200


@pytest.mark.asyncio
async def test_what_the_synth_is_doing_names_nobody_and_nothing_but_an_assignment(instances, monkeypatch):
    import asyncio

    case = await people_case(instances, monkeypatch)
    manager = case.app.state.run_manager
    chat, record = await case.conversation(BOB), await case.conversation(BOB, kind="assignment")
    release = asyncio.Event()
    case.agents.residents = SimpleNamespace(run_manager=manager, in_flight=lambda identity: tuple(run_id for run_id, row in manager.task_runs("agent_instance_id").items() if row["value"] == identity))
    async with case.client(CAROL) as client:
        assert [item["working"] for item in (await client.get("/api/agent-instances")).json()["instances"]] == [False]
    reply = await manager.create(chat, user_id="bob", metadata={"agent_instance_id": case.agent.id, "requester_id": "bob"})
    reply.task = asyncio.create_task(release.wait())
    try:
        for person in (ALICE, CAROL, BOB):
            async with case.client(person) as client:
                listed = (await client.get("/api/agent-instances")).json()["instances"]
                detail = (await client.get(f"/api/agent-instances/{case.agent.id}")).json()
            assert [item["working"] for item in listed] == [True] and detail["working"] is True
            assert detail["activity"]["assignments"] == [] and set(detail["activity"]) == {"assignments", "last_active_at", "open_conversations"}
            assert detail["activity"]["open_conversations"] == (1 if person == BOB else 0)
            assert reply.run_id not in json.dumps([listed, detail])
            if person != BOB:
                assert chat not in json.dumps([listed, detail])
        from deerflow.persistence.agent_instances.model import AgentConversationRow

        async with case.sf() as session:
            work_id = (await session.get(AgentConversationRow, record)).work_id
        attempt = await manager.create(record, user_id="bob", metadata={"agent_instance_id": case.agent.id, "requester_id": "bob", "agent_work_id": work_id})
        attempt.task = asyncio.create_task(release.wait())
        async with case.client(CAROL) as client:
            detail = (await client.get(f"/api/agent-instances/{case.agent.id}")).json()
        assert detail["activity"]["assignments"] == [{"work_id": work_id, "objective": "Review", "requester_id": "bob", "started_at": attempt.created_at}]
    finally:
        release.set()
        await asyncio.gather(reply.task)


@pytest.mark.asyncio
async def test_a_reply_shows_each_person_their_own_rating_of_it(instances, monkeypatch):
    """What another person said of a reply is theirs."""
    from app.gateway.routers import thread_runs
    from deerflow.persistence.feedback import FeedbackRepository
    from deerflow.persistence.feedback.model import FeedbackRow

    case = await people_case(instances, monkeypatch)
    chat, run_id = await told(case, monkeypatch)
    await case.add(BOB, chat, CAROL)
    async with case.sf.kw["bind"].begin() as connection:
        await connection.run_sync(Base.metadata.create_all, tables=[FeedbackRow.__table__])
    feedback = FeedbackRepository(case.sf)
    monkeypatch.setattr(thread_runs, "get_feedback_repo", lambda request: feedback)
    await feedback.upsert(run_id=run_id, thread_id=chat, rating=-1, user_id="bob", comment="Bob's own words")
    for person, expected in ((BOB, "Bob's own words"), (CAROL, None)):
        async with case.client(person) as client:
            for url in (f"/api/threads/{chat}/messages", f"/api/threads/{chat}/messages/page"):
                found = (await client.get(url)).json()
                [message] = found if isinstance(found, list) else found["data"]
                assert (message["feedback"] or {}).get("comment") == expected, url


@pytest.mark.asyncio
async def test_starting_or_requesting_decides_nothing_where_a_row_still_names_the_person(instances, monkeypatch):
    """The rows of a person who left stay, and none of them reads anything."""
    case = await people_case(instances, monkeypatch)
    chat, _run = await told(case, monkeypatch)
    await outside(case, chat, "left")
    async with case.sf() as session:
        person = await session.get(AgentConversationParticipantRow, (chat, "bob"))
        assert person.left_at is not None and person.added_at <= (datetime.now(UTC) if person.added_at.tzinfo else datetime.now())
    record = await case.threads.get(chat, user_id=None)
    assert record["user_id"] == "bob"
    assert await case.threads.get(chat, user_id="bob") is None and not await case.threads.check_access(chat, "bob")
    assert await case.authority.open_threads("bob", [chat, "ordinary"]) == {"ordinary"}
    before = dict(record)
    await case.threads.update_display_name(chat, "mine", user_id="bob")
    await case.threads.update_metadata(chat, {"deerflow_pinned": True}, user_id="bob")
    await case.threads.update_status(chat, "error", user_id="bob")
    await case.threads.delete(chat, user_id="bob")
    assert await case.threads.get(chat, user_id=None) == before


@pytest.mark.asyncio
@pytest.mark.parametrize("outsider", ["left", "lost-access"])
async def test_completed_run_evidence_granted_on_a_person_follows_the_read_rule(instances, monkeypatch, outsider):
    """A plugin that reads a person's finished runs reads them only while that person reads the conversation."""
    from deerflow_extension_api.host_capabilities import HostCapabilityError

    from deerflow.extensions.completed_run_evidence import HostCompletedRunEvidenceReader
    from deerflow.persistence.models.run_event import RunEventRow, RunEventThreadSeqRow
    from deerflow.persistence.run.model import CompletedRunSnapshotRow
    from deerflow.runtime.events.store.db import DbRunEventStore

    case = await people_case(instances, monkeypatch)
    async with case.sf.kw["bind"].begin() as connection:
        await connection.run_sync(Base.metadata.create_all, tables=[RunEventRow.__table__, RunEventThreadSeqRow.__table__, CompletedRunSnapshotRow.__table__])
    case.app.state.run_event_store = DbRunEventStore(case.sf)
    chat, run_id = await told(case, monkeypatch)
    reader = HostCompletedRunEvidenceReader(case.app.state.run_store, case.app.state.run_event_store, plugin_id="plugin", owner_ids=["bob"], conversations=lambda: case.authority)
    assert [item.run_id for item in (await reader.list_changed_runs()).items] == [run_id]
    await outside(case, chat, outsider)
    assert (await reader.list_changed_runs()).items == ()
    with pytest.raises(HostCapabilityError) as refused:
        await reader.get_snapshot(thread_id=chat, run_id=run_id)
    assert refused.value.code == "NOT_FOUND"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("route", "leave_when"),
    [
        ("thread", "wait"),
        ("stateless", "wait"),
        ("thread", "checkpoint"),
        ("stateless", "checkpoint"),
        ("thread", "empty-checkpoint"),
        ("stateless", "empty-checkpoint"),
        ("thread", "failed-checkpoint"),
        ("stateless", "failed-checkpoint"),
        ("thread", "durable-status"),
        ("thread", "lost-binding"),
        ("stateless", "lost-binding"),
        ("thread", "inspection-denied"),
        ("stateless", "inspection-denied"),
        ("thread", "access-denied"),
        ("stateless", "access-denied"),
        ("thread", "still-authorized"),
        ("stateless", "still-authorized"),
        ("thread", "joined-durable-status"),
    ],
)
async def test_a_reply_waited_for_is_not_given_to_a_person_who_left_while_it_ran(instances, monkeypatch, route, leave_when):
    from unittest.mock import AsyncMock

    from app.gateway import services
    from app.gateway.refusals import SynthUnavailable
    from app.gateway.routers import runs, thread_runs
    from app.gateway.services import RunStart
    from deerflow.agent_instances.contract import AgentDenied
    from deerflow.agent_instances.hidden_context import REMINDER_KEY
    from deerflow.runtime import RunStatus

    case = await people_case(instances, monkeypatch)
    chat = await case.conversation(BOB)
    reused = leave_when in {"durable-status", "joined-durable-status"}
    joined = leave_when == "joined-durable-status"
    checks = []
    manager = RunManager()

    async def leave():
        await join(case.sf, {"thread_id": chat}, BOB, left=True)

    async def started(body, thread_id, request, **_):
        assert thread_id == chat
        checks.append("admission")
        if reused:
            record = SimpleNamespace(run_id="reply", task=None, status=RunStatus.success, error=None, store_only=True)
        else:
            record = await manager.create(chat)
            record.final_checkpoint_id = "answer"
            await manager.set_status(record.run_id, RunStatus.success)
            if leave_when == "wait":
                record.task = object()
        return RunStart(record, created=not reused, reused=reused)

    async def wait(bridge, record, request, manager, *, apply_on_disconnect):
        assert apply_on_disconnect is (not reused)
        checks.append("wait")
        if leave_when == "wait":
            await leave()
        return True

    async def stored(run_id):
        assert run_id == "reply"
        checks.append("durable-status")
        await leave()
        return {"status": "error", "error": "private run error"}

    async def checkpoint(_config):
        checks.append("checkpoint")
        if leave_when == "lost-binding":
            monkeypatch.setattr(case.authority, "binding", AsyncMock(return_value=None))
        elif leave_when == "access-denied":
            raise SynthUnavailable()
        elif leave_when != "still-authorized":
            await leave()
        if leave_when == "failed-checkpoint":
            raise OSError("checkpoint unavailable")
        config = {} if leave_when == "empty-checkpoint" else _config
        messages = [{"type": "human", "content": "private reminder", "additional_kwargs": {REMINDER_KEY: True}}, {"type": "ai", "content": "reply"}]
        return SimpleNamespace(config=config, metadata={"step": 1}, values={"messages": messages})

    async def state(*_args, **kwargs):
        if leave_when == "inspection-denied":
            checks.append("checkpoint")
            raise AgentDenied()
        return SimpleNamespace(aget=checkpoint), {"configurable": {"thread_id": chat, "checkpoint_ns": "", "checkpoint_id": kwargs["checkpoint_id"]}}

    case.app.state.run_manager = SimpleNamespace(_store=SimpleNamespace(get=stored)) if reused else manager
    case.app.state.stream_bridge = SimpleNamespace(supports_cross_process=joined)
    module = thread_runs if route == "thread" else runs
    monkeypatch.setattr(module, "start_run_reporting_reuse", started)
    monkeypatch.setattr(module, "wait_for_run_completion", wait)
    monkeypatch.setattr(services, "abuild_checkpoint_state_accessor", state)
    body = {"input": {"messages": [{"role": "user", "content": "hi"}]}}
    if route == "stateless":
        body["config"] = {"configurable": {"thread_id": chat}}
    async with case.client(BOB) as client:
        client.cookies.set("csrf_token", "token")
        answer = await client.post(f"/api/threads/{chat}/runs/wait" if route == "thread" else "/api/runs/wait", json=body, headers={"X-CSRF-Token": "token"})

    if reused:
        assert checks == (["admission", "wait", "durable-status"] if joined else ["admission", "durable-status"])
    else:
        assert checks == ["admission", "wait" if leave_when == "wait" else "checkpoint"]
    if leave_when == "still-authorized":
        assert answer.status_code == 200
        assert [message["content"] for message in answer.json()["messages"]] == ["reply"]
    else:
        assert (answer.status_code, answer.content) == (404, UNAVAILABLE)
