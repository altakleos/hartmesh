"""What every route that names an agent answers to somebody who may not use or manage it."""

import json
from datetime import UTC, datetime
from functools import partial
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_asyncio
from _agent_access_recorded_answers import RECORDED
from _storage_spaces_test_support import ALICE, BOB, operation
from _telegram_repository_test_support import db as db
from fastapi.routing import APIRoute
from sqlalchemy import update
from test_agent_conversation_http import app_for
from test_agent_conversations import join
from test_agent_instance_memory import backend, setup_memory
from test_agent_instances import create, definition, set_access
from test_agent_instances import instances as instances
from test_agent_lifecycle import ContainedProvider
from test_telegram_policy import policy_api as policy_api
from test_telegram_router import api as api

from app.gateway.auth.config import AuthConfig
from deerflow.agent_instances import timed_tasks
from deerflow.agent_instances.contract import DefinitionSnapshot, Refusal
from deerflow.agent_instances.work import AgentWork
from deerflow.agent_instances.work_contract import DelegateWork
from deerflow.config import synth_start
from deerflow.persistence.agent_instances.model import AgentInstanceGrantRow, AgentInstanceRow, AgentLifecycleRow
from deerflow.persistence.base import Base
from deerflow.persistence.spaces.model import SpaceRow
from deerflow.spaces.attachments import SpaceAttachments

PERMISSIONS = ["agents:read", "agents:write", "threads:read", "threads:write", "threads:delete", "runs:read", "runs:create", "runs:cancel", "memory:read", "memory:write"]
STALE, WORK, OPERATION, CREATION = 999, "w" * 32, "0" * 32, "1" * 32

# Every caller is the same person: what they hold, and whether they are in the conversation.
CALLERS = {"none": (None, False), "shared": ("shared", False), "shared-in": ("shared", True), "owner": ("owner", False), "owner-in": ("owner", True)}
# These answers may not differ from one another: nothing tells a person which of them it is.
GONE = ("unknown", "deleted", "deleted-shared", "deleted-owner", "none")
TARGETS = (*GONE[:4], *CALLERS)

# More targets: what the caller in the conversation holds, and what is different about the agent or the caller.
STATES = {
    "paused": ("owner", "suspended"),
    "paused-shared": ("shared", "suspended"),
    "ownerless": ("shared", "ownerless"),
    "account-off": ("owner", "account-off"),
    "account-off-shared": ("shared", "account-off"),
    "pending": ("owner", "pending"),
    "pending-shared": ("shared", "pending"),
}
PENDING = "3" * 32

AGENT = "/api/agent-instances/{instance_id}"
CONVERSATION = AGENT + "/conversations/{thread_id}/files"
BROWSER = "/api/file-browser/v1/agents/{instance_id}"
UPLOAD = {"files": {"file": ("note.txt", b"note")}, "params": {"operation_id": CREATION}}

# The generation, revision or operation of a write is stale, so that a caller
# who may do it is told of a conflict and nothing changes for the next route.
ROUTES = {
    "read": ("GET", AGENT, {}),
    "read-deleted": ("GET", AGENT + "?include_deleted=true", {}),
    "conversations": ("GET", AGENT + "/conversations", {}),
    "conversation-page": ("POST", AGENT + "/conversations/page", {"json": {"limit": 4}}),
    "definition": ("GET", AGENT + "/definition", {}),
    "connections": ("GET", AGENT + "/connections", {}),
    "my-connections": ("GET", AGENT + "/my-connections", {}),
    "needed-services": ("GET", AGENT + "/needed-services?service=sample-mail", {}),
    "choose-for-my-connection": ("PUT", AGENT + "/my-connections/sample-mail/choice", {"json": {"choice": "without"}}),
    "give-my-connection": ("PUT", AGENT + "/my-connections/sample-mail", {}),
    "remove-my-connection": ("DELETE", AGENT + "/my-connections/sample-mail", {}),
    "keep-first-conversation": ("PUT", AGENT + "/job/conversation", {"json": {"thread_id": "other"}}),
    "note-given-file": ("PUT", AGENT + "/job/files/0", {"json": {"name": "note.txt"}}),
    "forget-given-file": ("DELETE", AGENT + "/job/files/0", {}),
    "hide-card": ("PUT", AGENT + "/job/hidden", {}),
    "people": ("GET", AGENT + "/sharing", {}),
    "lifecycle": ("GET", AGENT + "/lifecycle", {}),
    "memory": ("GET", AGENT + "/memory", {}),
    "memory-export": ("GET", AGENT + "/memory/export", {}),
    "memory-items": ("GET", AGENT + "/memory/items", {}),
    "memory-item": ("GET", AGENT + "/memory/items/missing", {}),
    "works": ("GET", AGENT + "/work", {}),
    "work": ("GET", AGENT + f"/work/{WORK}", {}),
    "work-history": ("GET", AGENT + f"/work/{WORK}/history", {}),
    "attention": ("GET", "/api/human-input?instance_id={instance_id}", {}),
    "folder": ("GET", BROWSER + "/folder", {}),
    "selection": ("GET", BROWSER + "/selection?path=note.txt", {}),
    "text": ("GET", BROWSER + "/text?path=note.txt", {}),
    "content": ("GET", BROWSER + "/content?path=note.txt", {}),
    "download": ("GET", BROWSER + "/content?path=note.txt&download=true", {}),
    "home-operation": ("GET", AGENT + f"/home/operations/{OPERATION}", {}),
    "chat": ("POST", AGENT + "/conversations", {"json": {"creation_id": CREATION}}),
    "remove-unfinished": ("DELETE", AGENT, {}),
    "choose-for-connection": ("PUT", AGENT + "/connections/notices/choice", {"json": {"choice": "without"}}),
    "give-connection": ("PUT", AGENT + "/connections/notices", {}),
    "remove-connection": ("DELETE", AGENT + "/connections/notices", {}),
    "rename": ("PATCH", AGENT, {"json": {"generation": STALE, "name": "Renamed"}}),
    "pause": ("POST", AGENT + "/lifecycle", {"json": {"operation_id": OPERATION, "generation": STALE, "action": "suspend"}}),
    "delete": ("POST", AGENT + "/lifecycle", {"json": {"operation_id": OPERATION, "generation": STALE, "action": "delete"}}),
    "restore": ("POST", AGENT + "/lifecycle", {"json": {"operation_id": OPERATION, "generation": STALE, "action": "restore"}}),
    "share": ("PUT", AGENT + "/sharing/carol", {}),
    "unshare": ("DELETE", AGENT + "/sharing/carol", {}),
    "adopt-brief": ("POST", AGENT + "/lifecycle", {"json": {"operation_id": OPERATION, "generation": STALE, "action": "adopt", "brief": "Help.", "settings": {}}}),
    "hand-over": ("POST", AGENT + "/owner", {"json": {"operation_id": OPERATION, "owner_id": "carol"}}),
    "abandon": ("POST", AGENT + "/lifecycle/abandon", {"json": {"operation_id": OPERATION, "generation": STALE}}),
    "clear-memory": ("DELETE", AGENT + "/memory", {}),
    "import-memory": ("POST", AGENT + "/memory/import", {"json": {"document": {}}}),
    "add-fact": ("POST", AGENT + "/memory/facts", {"json": {"content": "Fact"}}),
    "change-fact": ("PATCH", AGENT + "/memory/facts/missing", {"json": {"content": "Fact"}}),
    "delete-fact": ("DELETE", AGENT + "/memory/facts/missing", {}),
    "delegate": ("POST", AGENT + "/work", {"json": {"operation_id": CREATION, "objective": "Review", "success_criteria": "Reviewed"}}),
    "tasks": ("GET", AGENT + "/tasks", {}),
    "make-and-start": ("POST", AGENT + "/work/start", {"json": {"operation_id": "9" * 32, "objective": "Review", "success_criteria": "Reviewed"}}),
    "others-tasks": ("GET", AGENT + "/others-tasks", {}),
    "stop-others-task": ("POST", AGENT + f"/others-tasks/{WORK}/stop", {"json": {"operation_id": OPERATION, "attempt": "a" * 32}}),
    "open-to-everyone": ("PUT", AGENT + f"/work/{WORK}/open-to-everyone", {"json": {"open": False}}),
    "opened": ("POST", AGENT + f"/work/{WORK}/opened", {"json": {"key": "k"}}),
    "command": ("POST", AGENT + f"/work/{WORK}/commands", {"json": {"operation_id": OPERATION, "expected_revision": STALE, "expected_assignment_revision": STALE, "action": "cancel"}}),
    "input": (
        "POST",
        AGENT + f"/work/{WORK}/commands",
        {"json": {"operation_id": OPERATION, "expected_revision": STALE, "expected_assignment_revision": STALE, "action": "input", "note": "n", "blocker_id": "b" * 32, "blocker_revision": 1}},
    ),
    "activate": ("POST", AGENT + f"/work/{WORK}/activate", {"json": {"operation_id": OPERATION, "expected_revision": STALE, "expected_assignment_revision": STALE}}),
    "ask": (
        "POST",
        AGENT + f"/work/{WORK}/requests",
        {"json": {"operation_id": OPERATION, "expected_work_revision": STALE, "expected_assignment_revision": STALE, "purpose": "review", "question": "Q", "reason": "R", "expected_response": "E"}},
    ),
    "save-file": ("PUT", AGENT + f"/home/content?path=new.txt&operation_id={OPERATION}", {"content": b"new"}),
    "save-scoped-file": ("PUT", AGENT + f"/home/operations/content?path=new.txt&operation_id={OPERATION}", {"content": b"new"}),
    "change-files": ("POST", AGENT + "/home/files", {"json": {"operation_id": OPERATION, "action": "remove", "path": "missing.txt"}}),
    "change-scoped-files": ("POST", AGENT + "/home/operations", {"json": {"operation_id": OPERATION, "action": "remove", "path": "missing.txt"}}),
    "attach": ("POST", CONVERSATION, UPLOAD),
    "attach-scoped": ("POST", CONVERSATION + "/operations", UPLOAD),
    "attach-operation": ("GET", CONVERSATION + f"/operations/{OPERATION}?filename=note.txt", {}),
    "attach-copy": ("POST", CONVERSATION + f"/from-conversation?operation_id={OPERATION}", {"json": {"source_thread_id": "other", "source_run_id": "run", "path": "/mnt/user-data/outputs/a.txt"}}),
    "attached-files": ("GET", CONVERSATION, {}),
    "attached-file": ("GET", CONVERSATION + "/content?path=uploads/missing.txt", {}),
    "attached-remove": ("POST", CONVERSATION + "/remove", {"json": {"operation_id": OPERATION, "path": "uploads/missing.txt"}}),
    "attached-from-library": ("POST", CONVERSATION + "/from-library", {"json": {"operation_id": CREATION, "path": "missing.txt"}}),
    "work-files": ("GET", AGENT + f"/work/{WORK}/files", {}),
    "work-file": ("GET", AGENT + f"/work/{WORK}/files/content?path=missing.txt", {}),
    "earlier-files": ("GET", AGENT + "/before-upgrade/files", {}),
    "earlier-file": ("GET", AGENT + "/before-upgrade/files/content?path=missing.txt", {}),
    "earlier-remove": ("POST", AGENT + "/before-upgrade/files/remove", {"json": {"operation_id": "5" * 32, "path": "missing.txt"}}),
    "take-back": ("POST", AGENT + "/library/remove-mine", {"json": {"operation_id": "4" * 32, "path": "missing.txt"}}),
    "attached-save": ("POST", CONVERSATION + "/save-to-library", {"json": {"operation_id": "6" * 32, "path": "uploads/missing.txt"}}),
    "work-save": ("POST", AGENT + f"/work/{WORK}/files/save-to-library", {"json": {"operation_id": "7" * 32, "path": "missing.txt"}}),
    "earlier-save": ("POST", AGENT + "/before-upgrade/files/save-to-library", {"json": {"operation_id": "8" * 32, "path": "missing.txt"}}),
    "keep": ("POST", AGENT + "/files/copy-to-my-files", {"json": {"source": {"kind": "synth_library", "instance_id": "{instance_id}", "path": "missing.txt"}}}),
    "recovery": ("GET", AGENT + "/files/recovery", {}),
    "accept": ("POST", AGENT + "/files/recovery", {"json": {"operation_id": CREATION, "generation": 1, "acknowledge_uncertain_outcome": True}}),
    # Routes of a conversation bound to the agent; the caller never started it.
    "conversation-agent": ("GET", "/api/agent-instances/conversations/{thread_id}/instance", {}),
    "thread": ("GET", "/api/threads/{thread_id}", {}),
    "thread-state": ("GET", "/api/threads/{thread_id}/state", {}),
    "thread-history": ("POST", "/api/threads/{thread_id}/history", {"json": {"limit": 1}}),
    "thread-rename": ("PATCH", "/api/threads/{thread_id}", {"json": {"metadata": {}}}),
    "thread-run": ("POST", "/api/threads/{thread_id}/runs", {"json": {"input": {"messages": []}}}),
    "thread-runs": ("GET", "/api/threads/{thread_id}/runs", {}),
    "thread-uploads": ("GET", "/api/threads/{thread_id}/uploads/list", {}),
    "artifact": ("GET", "/api/threads/{thread_id}/artifacts/mnt/spaces/home/library/note.txt", {}),
    "artifact-download": ("GET", "/api/threads/{thread_id}/artifacts/mnt/spaces/home/library/note.txt?download=true", {}),
    "participants": ("GET", AGENT + "/conversations/{thread_id}/participants", {}),
    "add-participant": ("POST", AGENT + "/conversations/{thread_id}/participants", {"json": {"user_id": "dave"}}),
    "thread-delete": ("DELETE", "/api/threads/{thread_id}", {}),
    "leave-conversation": ("POST", AGENT + "/conversations/{thread_id}/participants/leave", {"json": {}}),
}
# These exist only once synths have tasks at set times, which is so while one of them is asked.
WITH_SET_TIMES = {"tasks", "make-and-start", "others-tasks", "stop-others-task", "open-to-everyone", "opened"}

# These are there only behind the gate; every other route is asked as released.
ONCE_OPEN = {"needed-services", "choose-for-my-connection", "choose-for-connection", "keep-first-conversation", "note-given-file", "forget-given-file", "hide-card"}

ANSWERS = {
    "gone": (404, {"detail": "This synth is not available.", "reason": "unavailable"}),
    "not-owner": (403, {"detail": "Only alice, who owns Analyst, can do this.", "reason": "not-owner", "owner_id": "alice"}),
    "not-giver": (403, {"detail": "Only whoever gave the task decides who sees it.", "reason": "not-giver"}),
    "not-in-hand": (403, {"detail": "Only whoever gave the task can do this.", "reason": "not-giver"}),
    "ownerless": (409, {"detail": "Analyst has no owner right now, so this cannot be changed. An administrator can assign an owner.", "reason": "ownerless"}),
    "pending": (409, {"detail": "Something else is being done to Analyst right now. Try again when it has finished.", "reason": "lifecycle-pending", "operation_id": PENDING}),
    "no-person": (409, {"detail": "carol cannot be chosen, because their account is turned off or no longer exists.", "reason": "person-unavailable", "user_id": "carol"}),
    "no-file": (404, {"detail": "Resource or file is unavailable"}),
    "no-write": (403, {"detail": "You do not have permission to change these files."}),
    "not-found": (404, {"detail": "That file or folder is no longer there.", "reason": "not-found"}),
    "set-up": (409, {"detail": "Only a synth whose setting up did not finish can be removed this way.", "reason": "not-removable"}),
    "not-connected": (404, {"detail": "There is no such connection.", "reason": "not-connected"}),
    "no-conns": (409, {"detail": "Connections for synths are switched off for this installation.", "reason": "not-available"}),
    "stale": (409, {"detail": "Stale generation or incomplete agent provisioning"}),
    "changed": (409, {"detail": "Agent lifecycle changed; resolve its current intent"}),
    "no-intent": (409, {"detail": "Pending lifecycle intent is unavailable"}),
    "no-facts": (400, {"detail": "memory_data.facts must be a list of facts with non-empty content"}),
    "no-fact": (404, {"detail": "Instance memory fact is unavailable"}),
    "inactive": (409, {"detail": "Analyst is paused, so its tasks cannot start or change until bob resumes it.", "reason": "agent-not-active"}),
    "inactive-shared": (409, {"detail": "Analyst is paused, so its tasks cannot start or change until alice resumes it.", "reason": "agent-not-active"}),
    "work": (409, {"detail": "Work changed; reload before acting", "reason": "work-changed"}),
    "conflict": (409, {"detail": "This file request conflicts with the current state."}),
    "no-chat": (404, {"detail": "Agent conversation is unavailable"}),
    "no-source": (404, {"detail": "Conversation or file is unavailable"}),
    "admitted": (503, {"detail": "Checkpointer not available"}),
    "no-thread": (404, {"detail": "Thread {thread_id} not found"}),
    "streaming": (503, {"detail": "Stream bridge not available"}),
    "off": (401, {"detail": "A current host identity is required"}),
    "paused": (409, {"detail": "Analyst is paused, so nobody can send messages, start work or change its files until bob resumes it.", "reason": "synth-paused"}),
    "paused-a": (409, {"detail": "Analyst is paused, so nobody can send messages, start work or change its files until alice resumes it.", "reason": "synth-paused"}),
    "not-alone": (409, {"detail": "Other people are in this conversation, so it cannot be deleted. Remove it from your list instead.", "reason": "not-alone", "participant_count": 2}),
    "no-access": (409, {"detail": "Analyst is not shared with that person. Ask its owner to share it with them first.", "reason": "no-access", "user_id": "dave"}),
    "no-access-own": (409, {"detail": "Analyst is not shared with that person. Share Analyst with that person first.", "reason": "no-access", "user_id": "dave"}),
    "no-access-none": (409, {"detail": "Analyst is not shared with that person, and nobody can share Analyst until an administrator assigns an owner.", "reason": "no-access", "user_id": "dave"}),
    "not-granted": (403, {"detail": "Space operation is not granted"}),
    "home-only": (501, {"detail": "Use the agent's Home Space for instance resources"}),
}


def _application(agents, authority, threads, monkeypatch):
    from app.gateway.refusals import refusal_handler
    from app.gateway.routers import agent_home, agent_work, file_browser, human_input, synth_files, synth_tasks, uploads

    app = app_for(agents, authority, threads, monkeypatch, actor=BOB, permissions=PERMISSIONS)
    app.add_exception_handler(Refusal, refusal_handler)
    for module in (agent_home, agent_work, human_input, file_browser, synth_files, uploads):
        app.include_router(module.router)
    app.include_router(synth_tasks.lists)
    return app


async def _tables(sf):
    from deerflow.persistence.agent_instances.human_input import HumanInputEventRow, HumanInputReadRow, HumanInputRequestRow, HumanInputResponseRow
    from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkEventRow, AgentWorkRow
    from deerflow.persistence.conversation_pages import Place, Walk

    models = (AgentWorkRow, AgentWorkAttemptRow, AgentWorkEventRow, HumanInputRequestRow, HumanInputResponseRow, HumanInputEventRow, HumanInputReadRow, Walk, Place)
    async with sf.kw["bind"].begin() as connection:
        await connection.run_sync(lambda sync: Base.metadata.create_all(sync, tables=[model.__table__ for model in models]))


@pytest_asyncio.fixture
async def surface(instances, tmp_path, monkeypatch):
    """One agent, one deleted agent and one conversation; only the caller's rows vary."""

    # A conversation's file receipt is named with the deployment's signing key.
    monkeypatch.setattr("app.gateway.auth.config._auth_config", AuthConfig(jwt_secret="s" * 48))
    agents, authority, threads, sf, memory = await setup_memory(instances)
    await _tables(sf)
    agents.memory_service = memory
    agents.execution_probe = AsyncMock(return_value=SimpleNamespace(execution="ready", reason=None))
    SpaceAttachments(agents.files, ContainedProvider())
    monkeypatch.setattr(agents.files, "quota", AsyncMock(return_value={"available_bytes": 128 << 20, "available_inodes": 100}))
    monkeypatch.setattr("deerflow.agents.memory.manager._get_host_memory_manager", lambda: backend(tmp_path))
    monkeypatch.setattr("deerflow.config.app_config.agent_connections_enabled", lambda: False)
    snapshot = DefinitionSnapshot.capture(owner_id="alice", config={"name": "analyst", "work_policy": {"enabled": True}}, soul="Help.")
    agent = await create(agents, custody="company", snapshot=snapshot)
    removed = await create(agents, custody="company", snapshot=definition())
    home = await agents.files.registry.get(actor=agent.principal, space_id=agent.home_id)
    for path in ("library/note.txt",):
        await agents.files.write(actor=agent.principal, space_id=home.id, expected_generation=home.generation, operation_id=operation(), path=path, content=b"note", create=True)
    chat = await authority.create(actor=ALICE, instance_id=agent.id, creation_id=operation())
    removed_chat = await authority.create(actor=ALICE, instance_id=removed.id, creation_id=operation())
    given = DelegateWork(operation_id=operation(), objective="Review", success_criteria="Reviewed")
    work = await AgentWork(agents).delegate(actor=ALICE, instance_id=agent.id, request=given, open_to_everyone=True)
    async with sf() as session, session.begin():
        (await session.get(AgentInstanceRow, removed.id)).status = "deleted"
        (await session.get(SpaceRow, removed.home_id)).status = "deleted"
    app = _application(agents, authority, threads, monkeypatch)
    from app.gateway import deps
    from deerflow.persistence.user.model import UserRow

    deps.get_current_user_from_request.return_value.token_version = 0
    async with sf.begin() as session:
        session.add(UserRow(id="bob", email="bob", system_role="user", password_hash="stand-in"))
    gate = partial(monkeypatch.setattr, synth_start, "SYNTH_START_READY")
    return SimpleNamespace(gate=gate, agents=agents, authority=authority, sf=sf, agent=agent, removed=removed, chat=chat["thread_id"], removed_chat=removed_chat["thread_id"], work=work["id"], app=app)


async def _let(sf, agent, thread_id, held, *, joined):
    """Give the caller what they hold, and put them in the conversation or not."""
    await set_access(sf, agent.id, BOB, held)
    if joined:
        await join(sf, {"thread_id": thread_id}, BOB)


async def _target(surface, target):
    """The agent's id and the conversation the routes of this target use."""
    if target == "unknown":
        return "f" * 32, surface.chat
    if target.startswith("deleted"):
        held = {"deleted": None, "deleted-shared": "shared", "deleted-owner": "owner"}[target]
        await _let(surface.sf, surface.removed, surface.removed_chat, held, joined=held is not None)
        return surface.removed.id, surface.removed_chat
    (held, joined), state = CALLERS.get(target) or (STATES[target][0], True), STATES.get(target, (None, "active"))[1]
    await _let(surface.sf, surface.agent, surface.chat, held, joined=joined)
    if state == "account-off":
        directory, resolver = surface.agents.directory, surface.agents.files.registry._resolver
        lookup = directory.human

        async def current(reference):
            return None if reference == BOB else await lookup(reference)

        directory.human = resolver._human = current
    elif state != "active":
        async with surface.sf() as session, session.begin():
            row = await session.get(AgentInstanceRow, surface.agent.id)
            if state == "pending":
                session.add(
                    AgentLifecycleRow(
                        instance_id=row.id,
                        operation_id=PENDING,
                        actor_id="alice",
                        generation=row.generation,
                        home_generation=1,
                        home_id=row.home_id,
                        request={"action": "suspend"},
                        attachment_ids=[],
                        phase="pending",
                        prior_status="active",
                    )
                )
                row.generation += 1
            if state == "ownerless":
                row.owner_id, row.previous_owner_id, row.ownerless_reason, row.ownerless_since = None, "alice", "account-off", datetime.now(UTC)
            else:
                row.status = "suspended"
    return surface.agent.id, surface.chat


def _recorded(response):
    """A refusal is recorded whole; of an answer that admits the caller, the status."""
    if response.status_code < 400:
        return response.status_code
    return response.status_code, response.json()


async def _asked(client, surface, name, identifier, thread):
    method, path, options = ROUTES[name]
    surface.gate(name in ONCE_OPEN)
    with pytest.MonkeyPatch.context() as patch:
        if name in WITH_SET_TIMES:
            patch.setattr(timed_tasks, "SYNTH_TASKS_READY", True)
        return await client.request(method, path.replace("{instance_id}", identifier).replace("{thread_id}", thread).replace(WORK, surface.work), **_options(options, identifier))


async def answers(surface, target):
    identifier, thread = await _target(surface, target)
    found = {}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=surface.app, raise_app_exceptions=False), base_url="http://test", cookies={"access_token": "fixture"}) as client:
        for name in ROUTES:
            found[name] = _recorded(await _asked(client, surface, name, identifier, thread))
    return found


def _options(options, identifier):
    """A body that names the synth of the path names this one."""
    return {key: json.loads(json.dumps(value).replace("{instance_id}", identifier)) if key == "json" else value for key, value in options.items()}


def _expected(name, target, thread):
    answer = RECORDED[name].split()[(*TARGETS, *STATES).index(target)]
    if answer.isdigit():
        return int(answer)
    status, body = ANSWERS[answer]
    return status, {key: value.replace("{thread_id}", thread) if isinstance(value, str) else value for key, value in body.items()}


@pytest.mark.asyncio
@pytest.mark.parametrize("target", [*TARGETS, *STATES])
async def test_each_agent_route_gives_its_recorded_answer(surface, target):
    found = await answers(surface, target)
    thread = surface.removed_chat if target.startswith("deleted") else surface.chat
    assert found == {name: _expected(name, target, thread) for name in ROUTES}


@pytest.mark.asyncio
@pytest.mark.parametrize("target", [*TARGETS, *STATES])
async def test_only_who_may_read_the_memory_learns_whether_a_fact_is_there(surface, target):
    async def status(value):
        async with surface.sf() as session, session.begin():
            (await session.get(AgentInstanceRow, surface.removed.id)).status = value
            (await session.get(SpaceRow, surface.removed.home_id)).status = value

    agent = surface.removed if target.startswith("deleted") else surface.agent
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=surface.app, raise_app_exceptions=False), base_url="http://test", cookies={"access_token": "fixture"}) as client:
        await status("active")
        await set_access(surface.sf, agent.id, BOB, "owner")
        there = (await client.post(f"/api/agent-instances/{agent.id}/memory/facts", json={"content": "Fact"})).json()["fact_id"]
        await status("deleted")
        identifier, _thread = await _target(surface, target)

        async def asked(fact):
            path = f"/api/agent-instances/{identifier}/memory/facts/{fact}"
            given = await client.patch(path, json={"content": "Another"}), await client.delete(path)
            return [(answer.status_code, answer.content) for answer in given]

        missing, found = await asked("missing"), await asked(there)
    gone, no_fact = ((ANSWERS[name][0], json.dumps(ANSWERS[name][1], separators=(",", ":")).encode()) for name in ("gone", "no-fact"))
    if target in ("owner", "owner-in"):
        assert missing == [no_fact] * 2 and [status for status, _content in found] == [200, 200]
    elif target in ("paused", "pending"):
        # Its owner reads this memory and cannot change it.
        assert (missing, found) == ([no_fact] * 2, [gone] * 2)
    else:
        assert missing == found and no_fact not in found


async def _whole(surface, target, names=tuple(ROUTES)):
    """Everything a browser receives for this target: status, body and headers."""
    identifier, thread = await _target(surface, target)
    found = {}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=surface.app, raise_app_exceptions=False), base_url="http://test", cookies={"access_token": "fixture"}) as client:
        for name in names:
            answer = await _asked(client, surface, name, identifier, thread)
            found[name] = answer.status_code, answer.content, sorted(answer.headers.items())
    return found


@pytest.mark.asyncio
@pytest.mark.parametrize("target", GONE)
async def test_an_unknown_synth_a_deleted_one_and_one_the_caller_may_not_see_answer_byte_for_byte_alike(surface, target):
    """Also while nothing can run there: whether it has a space is told only to a person with access."""

    async def probe(instance_id=None):
        if instance_id is None:
            return SimpleNamespace(execution="ready", reason=None)
        return SimpleNamespace(execution="unavailable", reason="space-unverified")

    surface.agents.execution_probe = probe
    unknown = await _whole(surface, "unknown")
    expected = json.dumps({"detail": "This synth is not available.", "reason": "unavailable"}, separators=(",", ":")).encode()
    assert {name: answer[:2] for name, answer in unknown.items() if name != "attention"} == {name: (404, expected) for name in ROUTES if name != "attention"}
    assert json.loads(unknown["attention"][1])["requests"] == []
    assert await _whole(surface, target) == unknown


@pytest.mark.asyncio
@pytest.mark.parametrize("target", GONE)
async def test_a_synth_that_is_gone_answers_alike_when_its_storage_is_not_verified(surface, target):
    identifier, _thread = await _target(surface, target)

    async def probe(instance_id=None):
        unverified = instance_id == identifier and target != "unknown"
        return SimpleNamespace(execution="unavailable" if unverified else "ready", reason="space-unverified" if unverified else None)

    surface.agents.execution_probe = probe
    names = ("pause", "delete", "restore", "adopt-brief", "abandon", "hand-over", "rename", "chat", "works")
    assert await _whole(surface, target, names) == await _whole(surface, "unknown", names)


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["folder", "selection", "text", "content", "download"])
@pytest.mark.parametrize("change", ["unshare", "row"])
async def test_a_person_removed_between_opening_the_files_and_reading_them_reads_nothing(surface, monkeypatch, name, change):
    from app.gateway.routers import file_browser
    from deerflow.agent_instances.sharing import change_person

    await _let(surface.sf, surface.agent, surface.chat, "shared", joined=False)
    opened = file_browser.open_area

    async def removed(request, instance_id, kind):
        result = await opened(request, instance_id, kind)
        if change == "unshare":
            assert await change_person(surface.agents, actor=ALICE, instance_id=surface.agent.id, user_id="bob", share=False) == "done"
        else:
            await set_access(surface.sf, surface.agent.id, BOB, None)
        return result

    monkeypatch.setattr(file_browser, "open_area", removed)
    method, path, options = ROUTES[name]
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=surface.app, raise_app_exceptions=False), base_url="http://test", cookies={"access_token": "fixture"}) as client:
        found = await client.request(method, path.replace("{instance_id}", surface.agent.id), **options)
    assert _recorded(found) == ANSWERS["gone"]


@pytest.mark.asyncio
@pytest.mark.parametrize("target", ["none", "shared", "owner", "deleted", "deleted-owner"])
async def test_lists_hold_only_the_agents_and_conversations_of_the_caller(surface, target):
    identifier, _thread = await _target(surface, target)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=surface.app), base_url="http://test", cookies={"access_token": "fixture"}) as client:
        listed = [row["id"] for row in (await client.get("/api/agent-instances")).json()["instances"]]
        with_deleted = [row["id"] for row in (await client.get("/api/agent-instances", params={"include_deleted": True})).json()["instances"]]
        attention = (await client.get("/api/human-input", params={"instance_id": identifier, "view": "all"})).json()
        threads = (await client.post("/api/threads/search", json={})).json()
    assert listed == with_deleted == ([identifier] if target in {"shared", "owner"} else [])
    assert attention["requests"] == [] and threads == []


@pytest.mark.asyncio
@pytest.mark.parametrize("held", ["shared", "owner"])
async def test_a_person_reads_and_writes_their_own_conversation_whatever_they_hold(surface, held):
    await _let(surface.sf, surface.agent, surface.chat, held, joined=False)
    own = await surface.authority.create(actor=BOB, instance_id=surface.agent.id, creation_id=operation())
    names = ("conversation-agent", "thread", "thread-state", "thread-history", "thread-rename", "thread-run", "thread-runs", "thread-uploads", "participants")
    found = {}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=surface.app), base_url="http://test", cookies={"access_token": "fixture"}) as client:
        for name in names:
            method, path, options = ROUTES[name]
            found[name] = _recorded(await client.request(method, path.replace("{instance_id}", surface.agent.id).replace("{thread_id}", own["thread_id"]), **options))
        assert (await client.delete("/api/threads/" + own["thread_id"])).status_code == 200
    assert found == {name: _expected(name, held + "-in", own["thread_id"]) for name in names}


def _recorded_routes():
    return {
        (
            method,
            path.partition("?")[0]
            .replace(WORK, "{work_id}")
            .replace(OPERATION, "{operation_id}")
            .replace("/notices", "/{connection_id}")
            .replace("/sample-mail", "/{service_id}")
            .replace("/job/files/0", "/job/files/{number}")
            .replace("/facts/missing", "/facts/{fact_id}")
            .replace("/items/missing", "/items/{fact_id}")
            .replace("/sharing/carol", "/sharing/{user_id}"),
        )
        for method, path, _ in ROUTES.values()
    }


def test_every_route_that_names_an_agent_is_recorded(surface):
    recorded = _recorded_routes()
    named = {(method, route.path) for route in surface.app.routes if isinstance(route, APIRoute) and "{instance_id}" in route.path for method in route.methods}
    assert named <= recorded


def test_every_route_of_the_gateway_that_names_a_synth_is_recorded():
    """The whole Gateway, so that a route added to a router this file does not mount fails here too."""
    from app.gateway.app import create_app

    recorded = _recorded_routes()
    # Asked by test_each_telegram_agent_route_gives_its_recorded_answer, on the Telegram router's own fixture.
    telegram = {(method, "/api/telegram-bots/instances/{instance_id}/policy") for method in ("GET", "PUT")}
    named = {(method, route.path) for route in create_app().routes if isinstance(route, APIRoute) and "{instance_id}" in route.path for method in route.methods}
    assert named - recorded == telegram


TELEGRAM_CASES = {"unknown": (None, None), "deleted": ("deleted", "owner"), "none": ("active", None), "shared": ("active", "shared")}


async def _telegram(api, case):
    from app.gateway.storage_spaces import ExecutionState

    api.app.state.agent_instances.execution_probe = AsyncMock(return_value=ExecutionState(True, "ready"))
    status, held = TELEGRAM_CASES[case]
    async with api.db.sessions.begin() as session:
        if held != "owner":
            await session.execute(update(AgentInstanceRow).values(owner_id="another-person"))
        if held == "shared":
            session.add(AgentInstanceGrantRow(instance_id=api.instance_id, user_id=api.state.owner))
        if status is not None:
            await session.execute(update(AgentInstanceRow).values(status=status))
    if status is None:
        api.instance_id = "f" * 32
    path = f"/api/telegram-bots/instances/{api.instance_id}/policy"
    body = {"agent_kind": "instance", "agent_ref": api.instance_id, "token": "not a token", "timezone": "America/New_York", "locale": "en-US"}
    return [(response.status_code, response.json()) for response in (await api.client.get(path), await api.client.put(path, json={"policy": "off"}), await api.client.post("/api/telegram-bots", json=body))]


@pytest.mark.asyncio
@pytest.mark.parametrize("case", TELEGRAM_CASES)
async def test_each_telegram_agent_route_gives_its_recorded_answer(policy_api, case):
    read, write, setup = await _telegram(policy_api, case)
    if case == "shared":
        # A person it is shared with reads the setting and only its owner changes it.
        assert read == (200, {"policy": read[1]["policy"]})
        assert (write[0], write[1]["reason"]) == (403, "not-owner")
        # Being shared with is what a bot needs, so this refusal is about the token.
        assert setup[1]["reason"] != "unavailable"
    else:
        assert read == write == setup == ANSWERS["gone"]
