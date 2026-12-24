"""One synth with files, the people around it, and an application they each ask."""

from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
from _storage_spaces_test_support import ALICE, BOB, operation
from sqlalchemy import select
from test_agent_conversation_http import app_for
from test_agent_conversations import conversations, join
from test_agent_instances import create, set_access
from test_storage_spaces_attachments import ContainedProvider

from deerflow.agent_instances.contract import Refusal
from deerflow.persistence.agent_instances.model import AgentInstanceRow, SynthLibraryEntryRow
from deerflow.persistence.agent_instances.work import AgentWorkRow
from deerflow.persistence.spaces.files import SpaceBackingRow, SpaceFileOperationRow
from deerflow.persistence.spaces.model import SpaceRow
from deerflow.persistence.user.model import UserRow
from deerflow.runtime.user_context import bind_authenticated_user
from deerflow.spaces.attachments import SpaceAttachments
from deerflow.spaces.contract import PrincipalRef, ResolvedPrincipal

CAROL, DAVE = PrincipalRef("human", "carol"), PrincipalRef("human", "dave")
UNAVAILABLE = {"detail": "This synth is not available.", "reason": "unavailable"}
API = "/api/agent-instances/"


def introduce(agents, *people):
    """Let more people resolve than the storage fixture knows."""
    resolver = agents.files.registry._resolver
    known = resolver._human

    async def lookup(reference):
        return ResolvedPrincipal(reference) if reference in people else await known(reference)

    agents.directory.human = resolver._human = lookup


class Surface:
    """A synth owned by Alice and shared with Bob and Carol; Dave has no access to it."""

    def __init__(self, app, agents, authority, sf, catalog, agent, user):
        self.app, self.agents, self.authority, self.sf, self.catalog, self.agent, self._user = app, agents, authority, sf, catalog, agent, user
        self.api = API + agent.id

    @asynccontextmanager
    async def as_(self, person):
        self._user.id = person.subject_id
        with bind_authenticated_user(person.subject_id):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://test", cookies={"access_token": "fixture"}) as client:
                yield client

    async def call(self, person, method, path, /, **options):
        async with self.as_(person) as client:
            return await client.request(method, path if path.startswith("/api") else self.api + path, **options)

    async def get(self, person, path, /, **params):
        return await self.call(person, "GET", path, params=params)

    async def post(self, person, path, /, **body):
        return await self.call(person, "POST", path, json=body)

    async def remove(self, person, path, name, /, **changes):
        return await self.post(person, path, **({"operation_id": operation(), "path": name} | changes))

    async def upload(self, person, name, content=b"content", *, path="/home/operations/content", **params):
        return await self.call(person, "PUT", path, params={"path": name, "operation_id": operation(), **params}, content=content)

    async def attach(self, person, thread, name="given.txt", content=b"given"):
        return await self.call(person, "POST", f"/conversations/{thread}/files/operations", params={"operation_id": operation()}, files={"file": (name, content)})

    async def chat(self, person, *others):
        thread = await self.authority.create(actor=person, instance_id=self.agent.id, creation_id=operation())
        for other in others:
            await join(self.sf, thread, other)
        return thread["thread_id"]

    async def assignment(self, *, by=ALICE, open_to_everyone=True):
        work = operation()
        async with self.sf() as session, session.begin():
            session.add(
                AgentWorkRow(
                    id=work,
                    instance_id=self.agent.id,
                    creator_id=by.subject_id,
                    open_to_everyone=open_to_everyone,
                    objective="Review",
                    success_criteria="Reviewed",
                    priority="normal",
                    definition_revision=self.agent.definition_revision,
                    assignment_revision=1,
                    revision=1,
                    status="open",
                    review_required=False,
                    review_state="none",
                )
            )
        return work

    async def volume(self):
        async with self.sf() as session:
            slot = await session.scalar(select(SpaceBackingRow.slot_id).where(SpaceBackingRow.space_id == self.agent.home_id))
        return self.catalog.verified[slot]

    async def root(self):
        return (await self.volume()).data_path

    async def put(self, path, content=b"content"):
        """What the synth itself wrote into its Home."""
        target = (await self.root()) / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        return target

    async def set(self, **values):
        async with self.sf() as session, session.begin():
            row = await session.get(AgentInstanceRow, self.agent.id)
            for name, value in values.items():
                setattr(row, name, value)

    async def ownerless(self):
        await self.set(owner_id=None, previous_owner_id="alice", ownerless_since=datetime.now(UTC), ownerless_reason="account-off", sharing="shared")

    async def share(self, person, held="shared"):
        await set_access(self.sf, self.agent.id, person, held)

    async def entries(self):
        async with self.sf() as session:
            rows = await session.scalars(select(SynthLibraryEntryRow).where(SynthLibraryEntryRow.instance_id == self.agent.id))
            return {row.path: (row.saved_by, row.source_kind, row.source_id) for row in rows}

    async def entry(self, path, saved_by, source_kind="conversation", source_id="chat"):
        async with self.sf() as session, session.begin():
            session.add(SynthLibraryEntryRow(instance_id=self.agent.id, path=path, saved_by=saved_by, source_kind=source_kind, source_id=source_id if source_kind in ("conversation", "assignment") else None))

    async def pending(self, request, *, generation=None, key=None):
        """A change whose outcome nobody confirmed."""
        key = key or operation()
        async with self.sf() as session, session.begin():
            home = await session.get(SpaceRow, self.agent.home_id)
            session.add(
                SpaceFileOperationRow(space_id=home.id, operation_id=key, actor_kind="nonhuman", actor_id=self.agent.principal.subject_id, generation=home.generation if generation is None else generation, phase="pending", request=request)
            )
        return key

    async def operation(self, key):
        async with self.sf() as session:
            return await session.get(SpaceFileOperationRow, (self.agent.home_id, key))

    async def presented(self, thread, path, *, person=ALICE):
        """A finished answer of this conversation that presented this file."""
        run = operation()
        await self.app.state.run_store.put(run, thread_id=thread, user_id=person.subject_id, status="success", created_at="2026-01-02T00:00:00+00:00")
        with bind_authenticated_user(person.subject_id):
            await self.app.state.run_event_store.put(thread_id=thread, run_id=run, event_type="run.delivery", category="outputs", content={"presented_files": [path]})
        return run


async def make_surface(instances, monkeypatch):
    from app.gateway import deps
    from app.gateway.auth.config import AuthConfig
    from app.gateway.refusals import refusal_handler
    from app.gateway.routers import agent_home, conversation_files, file_browser, files, spaces, synth_files

    monkeypatch.setattr("app.gateway.auth.config._auth_config", AuthConfig(jwt_secret="s" * 48))
    agents, authority, threads, sf = await conversations(instances)
    introduce(agents, CAROL, DAVE)
    agents.execution_probe = AsyncMock(return_value=SimpleNamespace(execution="ready", reason=None))
    SpaceAttachments(agents.files, ContainedProvider())
    monkeypatch.setattr(agents.files, "quota", AsyncMock(return_value={"available_bytes": 128 << 20, "available_inodes": 1000}))
    agent = await create(agents, shared_with=BOB)
    async with sf() as session, session.begin():
        session.add_all(UserRow(id=person.subject_id, email=f"{person.subject_id}@example.com", system_role="user") for person in (ALICE, BOB, CAROL, DAVE))
    permissions = ["agents:read", "agents:write", "threads:read", "threads:write", "threads:delete", "runs:read", "runs:create", "runs:cancel"]
    app = app_for(agents, authority, threads, monkeypatch, permissions=permissions)
    user = SimpleNamespace(id=ALICE.subject_id, system_role="user")
    monkeypatch.setattr(deps, "get_current_user_from_request", AsyncMock(return_value=user))
    app.add_exception_handler(Refusal, refusal_handler)
    for module in (agent_home, synth_files, file_browser, spaces, conversation_files, files):
        app.include_router(module.router)
    surface = Surface(app, agents, authority, sf, instances[3], agent, user)
    await surface.share(CAROL)
    return surface
