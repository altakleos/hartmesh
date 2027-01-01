"""One synth, its people and a conversation, with the product routes and a client for each person."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
from _storage_spaces_test_support import ALICE, BOB, operation
from test_agent_conversation_http import app_for
from test_agent_conversations import conversations
from test_agent_instances import create, share

from deerflow.persistence.agent_instances.model import AgentConversationParticipantRow, AgentConversationRow, AgentInstanceRow
from deerflow.persistence.agent_instances.work import AgentWorkRow
from deerflow.persistence.user.model import UserRow
from deerflow.spaces.contract import PrincipalRef, ResolvedPrincipal

CAROL, DAVE = PrincipalRef("human", "carol"), PrincipalRef("human", "dave")
ADMIN = PrincipalRef("human", "administrator")
UNAVAILABLE = b'{"detail":"This synth is not available.","reason":"unavailable"}'
PERMISSIONS = ["agents:read", "agents:write", "threads:read", "threads:write", "threads:delete", "runs:read", "runs:create", "runs:cancel", "memory:read", "memory:write"]


class People:
    def __init__(self, agents, authority, threads, sf, app, agent, turned_off):
        self.agents, self.authority, self.threads, self.sf, self.app, self.agent, self.turned_off = agents, authority, threads, sf, app, agent, turned_off

    def client(self, person):
        """The routes as this person's signed-in browser calls them."""
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app, raise_app_exceptions=False), base_url="http://test", cookies={"access_token": person.subject_id})

    async def conversation(self, person, *, kind="conversation", title="Salaries"):
        chat = await self.authority.create(actor=person, instance_id=self.agent.id, kind="conversation" if kind == "assignment" else kind, display_name=title)
        if kind == "assignment":
            async with self.sf() as session, session.begin():
                work = AgentWorkRow(
                    id=operation(),
                    instance_id=self.agent.id,
                    creator_id=person.subject_id,
                    open_to_everyone=True,
                    objective="Review",
                    success_criteria="Reviewed",
                    priority="normal",
                    definition_revision=self.agent.definition_revision,
                    assignment_revision=1,
                    revision=1,
                    status="open",
                    review_required=True,
                    review_state="none",
                )
                session.add(work)
                await session.flush()
                row = await session.get(AgentConversationRow, chat["thread_id"])
                row.kind, row.work_id = kind, work.id
                await session.delete(await session.get(AgentConversationParticipantRow, (chat["thread_id"], person.subject_id)))
        return chat["thread_id"]

    def url(self, thread_id, suffix=""):
        return f"/api/agent-instances/{self.agent.id}/conversations/{thread_id}/participants{suffix}"

    async def add(self, adder, thread_id, person):
        async with self.client(adder) as client:
            return await client.post(self.url(thread_id), json={"user_id": person.subject_id})

    async def leave(self, person, thread_id):
        async with self.client(person) as client:
            return await client.post(self.url(thread_id, "/leave"), json={})

    async def listed(self, person):
        async with self.client(person) as client:
            found = await client.post("/api/threads/search", json={})
            return [row["thread_id"] for row in found.json()]

    async def release(self, *people):
        """As the release of a seat leaves the account."""
        async with self.sf() as session, session.begin():
            for person in people:
                row = await session.get(UserRow, person.subject_id)
                row.released_at = datetime.now(UTC)

    async def change(self, **values):
        async with self.sf() as session, session.begin():
            row = await session.get(AgentInstanceRow, self.agent.id)
            for name, value in values.items():
                setattr(row, name, value)

    async def ownerless(self):
        await self.change(owner_id=None, previous_owner_id="alice", ownerless_reason="account-off", ownerless_since=datetime.now(UTC))


async def people_case(instances, monkeypatch, *, shared_with=(BOB, CAROL), sharing="shared", extra=None):
    """Alice owns the synth; it is shared with Bob and Carol, and not with Dave."""
    from app.gateway import deps
    from app.gateway.refusals import refusal_handler
    from deerflow.agent_instances.contract import Refusal

    agents, authority, threads, sf = await conversations(instances)
    turned_off = set()
    everyone = {person: ResolvedPrincipal(person, person in (ALICE, ADMIN)) for person in (ALICE, BOB, CAROL, DAVE, ADMIN)}

    async def lookup(reference):
        return None if reference in turned_off else everyone.get(reference)

    agents.directory.human = agents.files.registry._resolver._human = lookup
    async with sf() as session, session.begin():
        session.add_all([UserRow(id=person.subject_id, email=f"{person.subject_id}@example.com") for person in everyone])
    agent = await create(agents, custody="company")
    await share(agents, agent, *shared_with)
    if sharing == "private":
        async with sf() as session, session.begin():
            (await session.get(AgentInstanceRow, agent.id)).sharing = "private"
    app = app_for(agents, authority, threads, monkeypatch, actor=ALICE, permissions=PERMISSIONS)
    app.add_exception_handler(Refusal, refusal_handler)

    async def signed_in(request):
        person = request.cookies["access_token"]
        return SimpleNamespace(id=person, email=f"{person}@example.com", system_role="admin" if person == ADMIN.subject_id else "user", token_version=0)

    async def directory(*, query, ids, limit, session=None):
        return [{"id": user_id, "email": f"{user_id}@example.com", "name": None, "active": True} for user_id in ids or () if user_id in {person.subject_id for person in everyone}]

    monkeypatch.setattr(deps, "get_current_user_from_request", signed_in)
    monkeypatch.setattr("app.gateway.routers.spaces.get_current_user_from_request", signed_in)
    monkeypatch.setattr("app.gateway.auth.people.lookup_people", directory)
    app.state.feedback_repo = SimpleNamespace(list_by_thread_grouped=AsyncMock(return_value={}), list_by_run_ids=AsyncMock(return_value={}), list_by_run=AsyncMock(return_value=[]), delete_by_thread=AsyncMock())
    agents.execution_probe = AsyncMock(return_value=SimpleNamespace(execution="ready", reason=None))
    return People(agents, authority, threads, sf, app, agent, turned_off)
