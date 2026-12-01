"""What every route that names an agent answers to somebody who may not use or manage it."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_asyncio
from _agent_access_recorded_answers import RECORDED_IN_STATES, RECORDED_WHILE_SHARING, RESOLVED
from _storage_spaces_test_support import ALICE, BOB, operation
from _telegram_repository_test_support import db as db
from fastapi.routing import APIRoute
from sqlalchemy import update
from test_agent_conversation_http import app_for
from test_agent_instance_memory import backend, setup_memory
from test_agent_instances import create, definition
from test_agent_instances import instances as instances
from test_agent_lifecycle import ContainedProvider
from test_telegram_policy import policy_api as policy_api
from test_telegram_router import api as api

from app.gateway.auth.config import AuthConfig
from deerflow.agent_instances.contract import DefinitionSnapshot, Refusal
from deerflow.agent_instances.work import AgentWork
from deerflow.agent_instances.work_contract import DelegateWork
from deerflow.persistence.agent_instances.model import AgentInstanceGrantRow, AgentInstanceRow, AgentLifecycleRow
from deerflow.persistence.base import Base
from deerflow.persistence.spaces.model import SpaceGrantRow, SpaceRow
from deerflow.spaces.attachments import SpaceAttachments
from deerflow.spaces.contract import SpaceConflict

PERMISSIONS = ["agents:read", "agents:write", "threads:read", "threads:write", "threads:delete", "runs:read", "runs:create", "runs:cancel", "memory:read", "memory:write"]
STALE, WORK, PROPOSAL, OPERATION, CREATION = 999, "w" * 32, "e" * 32, "0" * 32, "1" * 32

# Every caller is the same person. The level is the number their row holds
# today: 1 may chat, 2 may see all work, 4 may manage.
CALLERS = {"none": None, "chat": 1, "inspect": 2, "manage": 4, "chat-inspect": 3, "all": 7}
TARGETS = ("unknown", "deleted", "deleted-reader", "deleted-manager", *CALLERS)
FILE_RIGHTS = (0, 0, 17, 17, 0, 0, 27, 27)

# More targets: the caller's level, and what is different about the agent or the caller.
STATES = {
    "chat-manage": (5, "active"),
    "inspect-manage": (6, "active"),
    "paused": (7, "suspended"),
    "paused-reader": (3, "suspended"),
    "retired": (7, "archived"),
    "retired-reader": (3, "archived"),
    "account-off": (7, "account-off"),
    "account-off-reader": (3, "account-off"),
    "pending": (7, "pending"),
    "pending-reader": (3, "pending"),
}
# A sharing change of the caller that wrote its file half and has not completed: from, to.
SHARING = {"removed": (7, 0), "to-chat": (7, 1), "to-reader": (7, 3), "reader-removed": (3, 0), "to-manager": (3, 7), "chat-to-reader": (1, 3), "new-reader": (None, 3), "new-manager": (None, 7), "manage-only-to-all": (4, 7)}
SHARED = "3" * 32

AGENT = "/api/agent-instances/{instance_id}"
CONVERSATION = AGENT + "/conversations/{thread_id}/files"
BROWSER = "/api/file-browser/v1/agents/{instance_id}"
UPLOAD = {"files": {"file": ("note.txt", b"note")}, "params": {"operation_id": CREATION}}
BASIS = {"base_generation": STALE, "base_revision": "a" * 64, "candidate_digest": "b" * 64}

# The generation, revision or operation of a write is stale, so that a caller
# who may do it is told of a conflict and nothing changes for the next route.
ROUTES = {
    "read": ("GET", AGENT, {}),
    "read-deleted": ("GET", AGENT + "?include_deleted=true", {}),
    "conversations": ("GET", AGENT + "/conversations", {}),
    "definition": ("GET", AGENT + "/definition", {}),
    "connections": ("GET", AGENT + "/connections", {}),
    "grants": ("GET", AGENT + "/grants", {}),
    "lifecycle": ("GET", AGENT + "/lifecycle", {}),
    "memory": ("GET", AGENT + "/memory", {}),
    "memory-export": ("GET", AGENT + "/memory/export", {}),
    "proposals": ("GET", AGENT + "/proposals", {}),
    "proposal": ("GET", AGENT + f"/proposals/{PROPOSAL}", {}),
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
    "copy": ("POST", AGENT + "/company-copy", {"json": {"creation_id": OPERATION, "generation": STALE, "name": "Copy"}}),
    "give-connection": ("PUT", AGENT + "/connections/notices", {}),
    "remove-connection": ("DELETE", AGENT + "/connections/notices", {}),
    "rename": ("PATCH", AGENT, {"json": {"generation": STALE, "name": "Renamed"}}),
    "pause": ("POST", AGENT + "/lifecycle", {"json": {"operation_id": OPERATION, "generation": STALE, "action": "suspend"}}),
    "delete": ("POST", AGENT + "/lifecycle", {"json": {"operation_id": OPERATION, "generation": STALE, "action": "delete"}}),
    "restore": ("POST", AGENT + "/lifecycle", {"json": {"operation_id": OPERATION, "generation": STALE, "action": "restore"}}),
    "grant": ("POST", AGENT + "/lifecycle", {"json": {"operation_id": OPERATION, "generation": STALE, "action": "grant", "member_id": "carol", "permissions": 1}}),
    "abandon": ("POST", AGENT + "/lifecycle/abandon", {"json": {"operation_id": OPERATION, "generation": STALE}}),
    "clear-memory": ("DELETE", AGENT + "/memory", {}),
    "import-memory": ("POST", AGENT + "/memory/import", {"json": {"document": {}}}),
    "add-fact": ("POST", AGENT + "/memory/facts", {"json": {"content": "Fact"}}),
    "change-fact": ("PATCH", AGENT + "/memory/facts/missing", {"json": {"content": "Fact"}}),
    "delete-fact": ("DELETE", AGENT + "/memory/facts/missing", {}),
    "decline": ("POST", AGENT + f"/proposals/{PROPOSAL}/decline", {"json": {}}),
    "adopt": ("POST", AGENT + f"/proposals/{PROPOSAL}/adopt", {"json": BASIS}),
    "delegate": ("POST", AGENT + "/work", {"json": {"operation_id": CREATION, "objective": "Review", "success_criteria": "Reviewed"}}),
    "command": ("POST", AGENT + f"/work/{WORK}/commands", {"json": {"operation_id": OPERATION, "expected_revision": STALE, "expected_assignment_revision": STALE, "action": "cancel"}}),
    "input": (
        "POST",
        AGENT + f"/work/{WORK}/commands",
        {"json": {"operation_id": OPERATION, "expected_revision": STALE, "expected_assignment_revision": STALE, "action": "input", "note": "n", "blocker_id": "b" * 32, "blocker_revision": 1}},
    ),
    "activate": ("POST", AGENT + f"/work/{WORK}/activate", {"json": {"operation_id": OPERATION, "thread_id": "thread", "expected_revision": STALE, "expected_assignment_revision": STALE}}),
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
    # Routes of a conversation bound to the agent; the caller never started it.
    "conversation-agent": ("GET", "/api/agent-instances/conversations/{thread_id}/instance", {}),
    "thread": ("GET", "/api/threads/{thread_id}", {}),
    "thread-state": ("GET", "/api/threads/{thread_id}/state", {}),
    "thread-history": ("POST", "/api/threads/{thread_id}/history", {"json": {"limit": 1}}),
    "thread-rename": ("PATCH", "/api/threads/{thread_id}", {"json": {"metadata": {}}}),
    "thread-run": ("POST", "/api/threads/{thread_id}/runs", {"json": {"input": {"messages": []}}}),
    "thread-runs": ("GET", "/api/threads/{thread_id}/runs", {}),
    "thread-uploads": ("GET", "/api/threads/{thread_id}/uploads/list", {}),
    "artifact": ("GET", "/api/threads/{thread_id}/artifacts/mnt/user-data/outputs/note.txt", {}),
    "artifact-download": ("GET", "/api/threads/{thread_id}/artifacts/mnt/user-data/outputs/note.txt?download=true", {}),
    "thread-delete": ("DELETE", "/api/threads/{thread_id}", {}),
}

ANSWERS = {
    "gone": (404, {"detail": "Agent instance is unavailable"}),
    "session": (401, {"detail": {"code": "token_invalid", "message": "Token error: malformed"}}),
    "no-home": (404, {"detail": "Agent Home is unavailable"}),
    "no-file": (404, {"detail": "Resource or file is unavailable"}),
    "no-write": (403, {"detail": "You do not have permission to change these files."}),
    "set-up": (409, {"detail": "Only an AI assistant or AI employee whose setting up did not finish can be removed this way.", "reason": "not-removable"}),
    "no-conns": (409, {"detail": "Company connections are unavailable.", "reason": "not-available"}),
    "stale": (409, {"detail": "Stale generation or incomplete agent provisioning"}),
    "changed": (409, {"detail": "Agent lifecycle changed; resolve its current intent"}),
    "no-intent": (409, {"detail": "Pending lifecycle intent is unavailable"}),
    "no-facts": (400, {"detail": "memory_data.facts must be a list of facts with non-empty content"}),
    "no-fact": (404, {"detail": "Instance memory fact is unavailable"}),
    "inactive": (409, {"detail": "New Work requires an active AI employee with an enabled adopted Work policy", "reason": "agent-not-active"}),
    "work": (409, {"detail": "Work changed; reload before acting"}),
    "work-ask": (409, {"detail": "Work changed; reload before requesting input"}),
    "conflict": (409, {"detail": "This file request conflicts with the current state."}),
    "no-chat": (404, {"detail": "Agent conversation is unavailable"}),
    "no-source": (404, {"detail": "Conversation or file is unavailable"}),
    "admitted": (503, {"detail": "Checkpointer not available"}),
    "no-thread": (404, {"detail": "Thread {thread_id} not found"}),
    "streaming": (503, {"detail": "Stream bridge not available"}),
    "off": (401, {"detail": "A current host identity is required"}),
    "ask-inactive": (409, {"detail": "New requests require an active reconciled Work policy"}),
    "paused": (409, {"detail": "Analyst is paused or retired, so Analyst's files cannot be changed.", "reason": "agent-not-active"}),
    "not-granted": (403, {"detail": "Space operation is not granted"}),
    "home-only": (501, {"detail": "Use the agent's Home Space for instance resources"}),
}

# One column for each of TARGETS.
RECORDED = {
    "read": "gone gone gone gone gone 200 200 200 200 200",
    "read-deleted": "gone gone 200 200 gone 200 200 200 200 200",
    "conversations": "gone gone gone gone gone 200 200 gone 200 200",
    "definition": "gone gone gone gone gone gone 200 gone 200 200",
    "connections": "gone gone gone gone gone 200 200 200 200 200",
    "grants": "gone gone gone 200 gone gone gone 200 gone 200",
    "lifecycle": "gone gone 200 200 gone gone 200 200 200 200",
    "memory": "gone gone gone gone gone gone 200 gone 200 200",
    "memory-export": "gone gone gone gone gone gone 200 gone 200 200",
    "proposals": "gone gone gone gone gone gone gone gone gone session",
    "proposal": "gone gone gone gone gone gone gone gone gone session",
    "works": "gone gone 200 200 gone gone 200 gone 200 200",
    "work": "gone gone gone gone gone gone 200 gone 200 200",
    "work-history": "gone gone gone gone gone gone 200 gone 200 200",
    "attention": "200 200 200 200 200 200 200 200 200 200",
    "folder": "no-home no-home no-home no-home no-home no-home 200 no-home 200 200",
    "selection": "no-home no-home no-home no-home no-home no-home 200 no-home 200 200",
    "text": "no-home no-home no-home no-home no-home no-home 200 no-home 200 200",
    "content": "no-home no-home no-home no-home no-home no-home 200 no-home 200 200",
    "download": "no-home no-home no-home no-home no-home no-home 200 no-home 200 200",
    "home-operation": "no-file no-file no-file no-file no-file no-file no-write no-file no-write 200",
    "chat": "gone gone gone gone gone 201 gone gone 201 201",
    "remove-unfinished": "gone gone gone gone gone gone gone set-up gone set-up",
    "copy": "gone gone gone gone gone gone gone gone gone gone",
    "give-connection": "gone gone gone gone gone gone gone no-conns gone no-conns",
    "remove-connection": "gone gone gone gone gone gone gone no-conns gone no-conns",
    "rename": "gone gone gone gone gone gone gone stale gone stale",
    "pause": "gone gone gone no-file gone gone gone no-file gone changed",
    "delete": "gone gone gone no-file gone gone gone no-file gone changed",
    "restore": "gone gone gone no-file gone gone gone no-file gone changed",
    "grant": "gone gone gone no-file gone gone gone no-file gone changed",
    "abandon": "gone gone gone no-file gone gone gone no-file gone no-intent",
    "clear-memory": "gone gone gone gone gone gone gone gone gone 200",
    "import-memory": "gone gone gone gone gone gone gone gone gone no-facts",
    "add-fact": "gone gone gone gone gone gone gone gone gone 201",
    "change-fact": "gone gone gone gone gone gone gone gone gone no-fact",
    "delete-fact": "gone gone gone gone gone gone gone gone gone no-fact",
    "decline": "gone gone gone gone gone gone gone gone gone session",
    "adopt": "gone gone gone gone gone gone gone gone gone session",
    "delegate": "gone gone inactive inactive gone gone gone gone 201 201",
    "command": "gone gone gone gone gone gone gone gone gone work",
    "input": "gone gone gone gone gone gone gone gone work work",
    "activate": "gone gone gone gone gone gone gone gone gone gone",
    "ask": "gone gone gone gone gone gone gone gone gone work-ask",
    "save-file": "no-file no-file no-file no-file no-file no-file no-write no-file no-write 200",
    "save-scoped-file": "no-file no-file no-file no-file no-file no-file no-write no-file no-write 200",
    "change-files": "no-file no-file no-file no-file no-file no-file no-write no-file no-write conflict",
    "change-scoped-files": "no-file no-file no-file no-file no-file no-file no-write no-file no-write conflict",
    "attach": "no-chat no-chat no-chat no-chat no-chat no-chat no-chat no-chat 201 201",
    "attach-scoped": "no-chat no-chat no-chat no-chat no-chat no-chat no-chat no-chat 201 201",
    "attach-operation": "no-chat gone gone gone gone gone gone gone 200 200",
    "attach-copy": "no-chat no-chat no-chat no-chat no-chat no-chat no-chat no-chat no-source no-source",
    "conversation-agent": "gone gone gone gone gone gone 200 gone 200 200",
    "thread": "no-chat no-chat no-chat no-chat no-chat no-chat admitted no-chat admitted admitted",
    "thread-state": "no-chat no-chat no-chat no-chat no-chat no-chat admitted no-chat admitted admitted",
    "thread-history": "no-chat no-chat no-chat no-chat no-chat no-chat no-chat no-thread no-chat admitted",
    "thread-rename": "no-chat no-chat no-chat no-chat no-chat no-chat no-chat no-thread no-chat 200",
    "thread-run": "no-chat no-chat no-chat no-chat no-chat no-chat no-chat no-chat streaming streaming",
    "thread-runs": "no-chat no-chat no-chat no-chat no-chat no-chat 200 no-chat 200 200",
    "thread-uploads": "no-chat no-chat no-chat no-chat no-chat no-chat home-only no-chat home-only home-only",
    "artifact": "no-chat no-chat no-chat no-chat no-chat no-chat 200 no-chat 200 200",
    "artifact-download": "no-chat no-chat no-chat no-chat no-chat no-chat 200 no-chat 200 200",
    "thread-delete": "no-chat no-chat no-chat no-chat no-chat no-chat no-chat no-thread no-chat 200",
}

BOT_GONE = (404, {"detail": "That custom agent, AI assistant or AI employee is not available to you.", "reason": "agent-not-found"})
POLICY_GONE = (403, {"detail": "You must manage this AI employee and be able to see all its work.", "reason": "manage-required"})


def _application(agents, authority, threads, monkeypatch):
    from app.gateway.refusals import refusal_handler
    from app.gateway.routers import agent_home, agent_work, file_browser, human_input, uploads

    app = app_for(agents, authority, threads, monkeypatch, actor=BOB, permissions=PERMISSIONS)
    app.add_exception_handler(Refusal, refusal_handler)
    for module in (agent_home, agent_work, human_input, file_browser, uploads):
        app.include_router(module.router)
    return app


async def _tables(sf):
    from deerflow.persistence.agent_instances.human_input import HumanInputEventRow, HumanInputReadRow, HumanInputRequestRow, HumanInputResponseRow
    from deerflow.persistence.agent_instances.proposals import AgentProposalRow
    from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkEventRow, AgentWorkRow

    models = (AgentWorkRow, AgentWorkAttemptRow, AgentWorkEventRow, HumanInputRequestRow, HumanInputResponseRow, HumanInputEventRow, HumanInputReadRow, AgentProposalRow)
    async with sf.kw["bind"].begin() as connection:
        await connection.run_sync(lambda sync: Base.metadata.create_all(sync, tables=[model.__table__ for model in models]))


@pytest_asyncio.fixture
async def surface(instances, tmp_path, monkeypatch):
    """One agent, one deleted agent and one conversation; only the caller's rows vary."""
    from app.gateway.routers import agent_instances as routes
    from deerflow.agent_instances import proposal_tools

    # A conversation's file receipt is named with the deployment's signing key.
    monkeypatch.setattr("app.gateway.auth.config._auth_config", AuthConfig(jwt_secret="s" * 48))
    agents, authority, threads, sf, memory = await setup_memory(instances)
    await _tables(sf)
    agents.memory_service = memory
    agents.execution_probe = AsyncMock(return_value=SimpleNamespace(execution="ready", reason=None))
    SpaceAttachments(agents.files, ContainedProvider())
    monkeypatch.setattr(agents.files, "quota", AsyncMock(return_value={"available_bytes": 128 << 20, "available_inodes": 100}))
    monkeypatch.setattr(routes, "_get_host_memory_manager", lambda: backend(tmp_path))
    monkeypatch.setattr(proposal_tools, "installed_forms", lambda _extensions: True)
    monkeypatch.setattr("deerflow.config.app_config.agent_connections_enabled", lambda: False)
    snapshot = DefinitionSnapshot.capture(owner_id="alice", config={"name": "analyst", "work_policy": {"enabled": True}}, soul="Help.")
    agent = await create(agents, custody="company", snapshot=snapshot)
    removed = await create(agents, custody="company", snapshot=definition())
    home = await agents.files.registry.get(actor=ALICE, space_id=agent.home_id)
    for path in ("note.txt", "outputs/note.txt"):
        await agents.files.write(actor=ALICE, space_id=home.id, expected_generation=home.generation, operation_id=operation(), path=path, content=b"note", create=True)
    chat = await authority.create(actor=ALICE, instance_id=agent.id, creation_id=operation())
    removed_chat = await authority.create(actor=ALICE, instance_id=removed.id, creation_id=operation())
    work = await AgentWork(agents).delegate(actor=ALICE, instance_id=agent.id, request=DelegateWork(operation_id=operation(), objective="Review", success_criteria="Reviewed"))
    async with sf() as session, session.begin():
        (await session.get(AgentInstanceRow, removed.id)).status = "deleted"
        (await session.get(SpaceRow, removed.home_id)).status = "deleted"
    app = _application(agents, authority, threads, monkeypatch)
    return SimpleNamespace(agents=agents, authority=authority, sf=sf, agent=agent, removed=removed, chat=chat["thread_id"], removed_chat=removed_chat["thread_id"], work=work["id"], app=app)


async def _let(sf, agent, level):
    """Give the caller one level, with the file rights the sharing action writes for it."""
    rights = FILE_RIGHTS[level or 0]
    async with sf() as session, session.begin():
        for row in (await session.get(AgentInstanceGrantRow, (agent.id, "bob")), await session.get(SpaceGrantRow, (agent.home_id, "human", "bob"))):
            if row is not None:
                await session.delete(row)
        await session.flush()
        if level:
            session.add(AgentInstanceGrantRow(instance_id=agent.id, user_id="bob", permissions=level))
        if rights:
            session.add(SpaceGrantRow(space_id=agent.home_id, principal_kind="human", subject_id="bob", permissions=rights))


async def _target(surface, target):
    """The agent's id and the conversation the routes of this target use."""
    if target == "unknown":
        return "f" * 32, surface.chat
    if target.startswith("deleted"):
        await _let(surface.sf, surface.removed, {"deleted": None, "deleted-reader": 3, "deleted-manager": 7}[target])
        return surface.removed.id, surface.removed_chat
    if target in SHARING:
        await _share(surface, *SHARING[target])
        return surface.agent.id, surface.chat
    level, state = STATES[target] if target in STATES else (CALLERS[target], "active")
    await _let(surface.sf, surface.agent, level)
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
                        operation_id=SHARED,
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
            row.status = "suspended" if state == "pending" else state
    return surface.agent.id, surface.chat


async def _share(surface, before, after):
    """Stop a sharing change of the caller between its file half and its completion."""
    from deerflow.agent_instances.lifecycle import InstanceLifecycle

    await _let(surface.sf, surface.agent, before)
    lifecycle = InstanceLifecycle(surface.agents)
    ready = lifecycle._grant_ready

    async def stop(session, *args):
        row = await session.get(SpaceGrantRow, (surface.agent.home_id, "human", "bob"))
        begun = await session.get(AgentLifecycleRow, (surface.agent.id, SHARED))
        if begun is not None and (row.permissions if row else 0) == FILE_RIGHTS[after]:
            raise SpaceConflict("held before completion")
        await ready(session, *args)

    lifecycle._grant_ready = stop
    held = await lifecycle.change(actor=ALICE, instance_id=surface.agent.id, expected_generation=surface.agent.generation, operation_id=SHARED, action="grant", member=BOB, permissions=after)
    assert held["complete"] is False
    async with surface.sf() as session:
        row = await session.get(AgentInstanceGrantRow, (surface.agent.id, "bob"))
        rights = await session.get(SpaceGrantRow, (surface.agent.home_id, "human", "bob"))
        assert ((row.permissions if row else None), (rights.permissions if rights else 0)) == (before, FILE_RIGHTS[after])
    return held["instance"].generation


def _recorded(response):
    """A refusal is recorded whole; of an answer that admits the caller, the status."""
    if response.status_code < 400:
        return response.status_code
    return response.status_code, response.json()


async def answers(surface, target):
    identifier, thread = await _target(surface, target)
    found = {}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=surface.app, raise_app_exceptions=False), base_url="http://test", cookies={"access_token": "fixture"}) as client:
        for name, (method, path, options) in ROUTES.items():
            url = path.replace("{instance_id}", identifier).replace("{thread_id}", thread).replace(WORK, surface.work)
            found[name] = _recorded(await client.request(method, url, **options))
    return found


def _expected(name, target, thread):
    targets, table = next((columns, rows) for columns, rows in ((TARGETS, RECORDED), (tuple(STATES), RECORDED_IN_STATES), (tuple(SHARING), RECORDED_WHILE_SHARING)) if target in columns)
    answer = table[name].split()[targets.index(target)]
    if answer.isdigit():
        return int(answer)
    status, body = ANSWERS[answer]
    return status, {key: value.replace("{thread_id}", thread) if isinstance(value, str) else value for key, value in body.items()}


@pytest.mark.asyncio
@pytest.mark.parametrize("target", [*TARGETS, *STATES, *SHARING])
async def test_each_agent_route_gives_its_recorded_answer(surface, target):
    found = await answers(surface, target)
    thread = surface.removed_chat if target.startswith("deleted") else surface.chat
    assert found == {name: _expected(name, target, thread) for name in ROUTES}


FILE_ACTIONS = (
    *("folder", "selection", "text", "content", "download", "artifact", "artifact-download", "home-operation", "save-file", "save-scoped-file", "change-files", "change-scoped-files"),
    *("memory", "memory-export", "clear-memory", "import-memory", "add-fact", "change-fact", "delete-fact"),
    *("pause", "delete", "restore", "grant", "abandon"),
)


@pytest.mark.asyncio
@pytest.mark.parametrize("name", FILE_ACTIONS)
@pytest.mark.parametrize("target", SHARING)
async def test_an_unfinished_sharing_change_binds_the_person_as_far_as_it_is_written(surface, target, name):
    identifier, thread = await _target(surface, target)
    method, path, options = ROUTES[name]
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=surface.app, raise_app_exceptions=False), base_url="http://test", cookies={"access_token": "fixture"}) as client:
        answer = await client.request(method, path.replace("{instance_id}", identifier).replace("{thread_id}", thread).replace(WORK, surface.work), **options)
    assert _recorded(answer) == _expected(name, target, thread)


@pytest.mark.asyncio
@pytest.mark.parametrize("call", RESOLVED)
@pytest.mark.parametrize("target", SHARING)
async def test_nobody_undoes_the_unfinished_change_that_takes_their_own_rights(surface, target, call):
    before, after = SHARING[target]
    generation = await _share(surface, before, after)
    if call == "abandon":
        path, body = "/lifecycle/abandon", {"operation_id": SHARED, "generation": generation}
    else:
        path, body = "/lifecycle", {"operation_id": SHARED, "generation": surface.agent.generation, "action": "grant", "member_id": "bob", "permissions": after}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=surface.app), base_url="http://test", cookies={"access_token": "fixture"}) as client:
        answer = _recorded(await client.post(f"/api/agent-instances/{surface.agent.id}{path}", json=body))
    expected = RESOLVED[call].split()[list(SHARING).index(target)]
    assert answer == (int(expected) if expected.isdigit() else ANSWERS[expected])
    if answer != 200:
        async with surface.sf() as session:
            row = await session.get(AgentLifecycleRow, (surface.agent.id, SHARED))
            rights = await session.get(SpaceGrantRow, (surface.agent.home_id, "human", "bob"))
            assert (row.phase, row.resolved_by) == ("pending", None)
            # A person whose rights rose may take that half back, and no more.
            assert (rights.permissions if rights else 0) == (FILE_RIGHTS[before] if (target, call) == ("manage-only-to-all", "abandon") else FILE_RIGHTS[after])


@pytest.mark.asyncio
async def test_an_unfinished_sharing_change_binds_nobody_before_its_file_half_is_written(surface):
    """The person being removed keeps their rights while the change has only withdrawn the agent."""
    await _let(surface.sf, surface.agent, 7)
    async with surface.sf() as session, session.begin():
        row = await session.get(AgentInstanceRow, surface.agent.id)
        home = await session.get(SpaceRow, row.home_id)
        session.add(
            AgentLifecycleRow(
                instance_id=row.id,
                operation_id=SHARED,
                actor_id="alice",
                generation=row.generation,
                home_generation=home.generation,
                home_id=row.home_id,
                request={"action": "grant", "member_id": "bob", "permissions": 0},
                attachment_ids=[],
                phase="pending",
                prior_status="active",
            )
        )
        row.status, row.generation = "suspended", row.generation + 1
        generation = row.generation
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=surface.app), base_url="http://test", cookies={"access_token": "fixture"}) as client:
        assert (await client.get(f"/api/file-browser/v1/agents/{surface.agent.id}/folder")).status_code == 200
        answer = await client.post(f"/api/agent-instances/{surface.agent.id}/lifecycle/abandon", json={"operation_id": SHARED, "generation": generation})
    assert answer.status_code == 200 and answer.json()["abandoned"], answer.text


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["folder", "selection", "text", "content", "download"])
@pytest.mark.parametrize("change,answer", [("shared", "no-file"), ("level", (403, {"detail": "A grant on the agent's files requires Inspect on the agent"}))])
async def test_a_person_removed_between_opening_the_files_and_reading_them_is_answered_as_before(surface, monkeypatch, name, change, answer):
    from app.gateway.routers import file_browser
    from deerflow.agent_instances.lifecycle import InstanceLifecycle

    await _let(surface.sf, surface.agent, 3)
    opened = file_browser._agent_home

    async def removed(request, instance_id):
        result = await opened(request, instance_id)
        if change == "shared":
            done = await InstanceLifecycle(surface.agents).change(actor=ALICE, instance_id=surface.agent.id, expected_generation=surface.agent.generation, operation_id=SHARED, action="grant", member=BOB, permissions=0)
            assert done["complete"]
        else:
            async with surface.sf() as session, session.begin():
                (await session.get(AgentInstanceGrantRow, (surface.agent.id, "bob"))).permissions = 1
        return result

    monkeypatch.setattr(file_browser, "_agent_home", removed)
    method, path, options = ROUTES[name]
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=surface.app, raise_app_exceptions=False), base_url="http://test", cookies={"access_token": "fixture"}) as client:
        found = await client.request(method, path.replace("{instance_id}", surface.agent.id), **options)
    assert _recorded(found) == (ANSWERS[answer] if isinstance(answer, str) else answer)


@pytest.mark.asyncio
@pytest.mark.parametrize("target", ["none", "chat", "deleted", "deleted-manager"])
async def test_lists_hold_only_the_agents_and_conversations_of_the_caller(surface, target):
    identifier, _thread = await _target(surface, target)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=surface.app), base_url="http://test", cookies={"access_token": "fixture"}) as client:
        listed = [row["id"] for row in (await client.get("/api/agent-instances")).json()["instances"]]
        with_deleted = [row["id"] for row in (await client.get("/api/agent-instances", params={"include_deleted": True})).json()["instances"]]
        attention = (await client.get("/api/human-input", params={"instance_id": identifier, "view": "all"})).json()
        threads = (await client.post("/api/threads/search", json={})).json()
    assert listed == ([identifier] if target == "chat" else [])
    assert with_deleted == ([identifier] if target in {"chat", "deleted-manager"} else [])
    assert attention["requests"] == [] and threads == []


OWN_CONVERSATION = {name: RECORDED[name].split()[TARGETS.index("chat-inspect")] for name in ("conversation-agent", "thread", "thread-state", "thread-history", "thread-rename", "thread-run", "thread-runs", "thread-uploads", "thread-delete")}


@pytest.mark.asyncio
async def test_a_person_who_can_only_chat_reads_their_own_conversation_and_manages_nothing_in_it(surface):
    await _target(surface, "chat")
    own = await surface.authority.create(actor=BOB, instance_id=surface.agent.id, creation_id=operation())
    found = {}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=surface.app), base_url="http://test", cookies={"access_token": "fixture"}) as client:
        for name in OWN_CONVERSATION:
            method, path, options = ROUTES[name]
            found[name] = _recorded(await client.request(method, path.replace("{thread_id}", own["thread_id"]), **options))
    assert found == {name: int(answer) if answer.isdigit() else ANSWERS[answer] for name, answer in OWN_CONVERSATION.items()}


def test_every_route_that_names_an_agent_is_recorded(surface):
    recorded = {
        (method, path.partition("?")[0].replace(WORK, "{work_id}").replace(PROPOSAL, "{proposal_id}").replace(OPERATION, "{operation_id}").replace("/notices", "/{connection_id}").replace("/facts/missing", "/facts/{fact_id}"))
        for method, path, _ in ROUTES.values()
    }
    named = {(method, route.path) for route in surface.app.routes if isinstance(route, APIRoute) and "{instance_id}" in route.path for method in route.methods}
    assert named <= recorded


TELEGRAM_CASES = {"unknown": (None, None), "deleted": ("deleted", 7), "none": ("active", None), "chat": ("active", 1), "inspect": ("active", 2), "manage": ("active", 4)}


async def _telegram(api, case):
    from app.gateway.storage_spaces import ExecutionState

    api.app.state.agent_instances.execution_probe = AsyncMock(return_value=ExecutionState(True, "ready"))
    status, level = TELEGRAM_CASES[case]
    async with api.db.sessions.begin() as session:
        if level is None:
            await session.delete(await session.get(AgentInstanceGrantRow, (api.instance_id, api.state.owner)))
        else:
            await session.execute(update(AgentInstanceGrantRow).values(permissions=level))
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
    assert read == write == POLICY_GONE
    if case == "chat":
        # Chatting is what a bot needs, so this refusal is about the token.
        assert setup[1]["reason"] != "agent-not-found"
    else:
        assert setup == BOT_GONE
