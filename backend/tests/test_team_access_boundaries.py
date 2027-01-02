"""Exercise the recorded resource answers with real team transitions in the same database."""

import httpx
import pytest
from _telegram_repository_test_support import db as db
from _telegram_work_test_support import work_environment
from sqlalchemy import select
from test_agent_access_answers import _asked, _expected, _recorded, _target
from test_agent_access_answers import surface as surface
from test_agent_instances import instances as instances

from app.gateway import deps
from app.gateway.auth import account_rules
from app.gateway.teams import Teams
from deerflow.config.agents_api_config import company_synth_limit, per_person_synth_limit
from deerflow.persistence.agent_instances.model import AgentConversationParticipantRow, AgentInstanceGrantRow, AgentInstanceRow
from deerflow.persistence.base import Base
from deerflow.persistence.projects.model import ProjectRow
from deerflow.persistence.spaces.files import SpaceBackingRow
from deerflow.persistence.spaces.model import SpaceGrantRow, SpaceRow
from deerflow.persistence.teams import TeamPolicyRow, TeamRow, TeamStayRow
from deerflow.persistence.user.access import RoleLimitRow
from deerflow.persistence.user.model import UserRow


async def _resources(sf):
    rows = {}
    async with sf() as session:
        for model in (AgentInstanceRow, AgentInstanceGrantRow, AgentConversationParticipantRow, SpaceRow, SpaceGrantRow, SpaceBackingRow, ProjectRow):
            table = model.__table__
            rows[table.name] = (await session.execute(select(table).order_by(*table.primary_key))).all()
    return rows, company_synth_limit(), per_person_synth_limit()


@pytest.mark.asyncio
@pytest.mark.parametrize(("target", "role"), [("none", "user"), ("shared", "admin"), ("owner-in", "user")])
async def test_team_changes_keep_resource_answers(surface, monkeypatch, target, role):
    sf = surface.sf
    monkeypatch.setattr(account_rules, "sign_in_ways", lambda: account_rules.SignInWays())
    monkeypatch.setattr(deps.get_current_user_from_request.return_value, "system_role", role)
    async with sf.kw["bind"].begin() as conn:
        await conn.run_sync(Base.metadata.create_all, tables=[m.__table__ for m in (RoleLimitRow, TeamPolicyRow, TeamRow, TeamStayRow, ProjectRow)])
    async with sf.begin() as session:
        for person, system_role in (("alice", "admin"), ("bob", role)):
            await session.merge(UserRow(id=person, display_name=person, email=f"{person}@example.test", system_role=system_role, password_hash="stand-in"))
        session.add(ProjectRow(id="private", user_id="alice", name="Estimates"))

    # Set up grants and conversation participation once. Repeating setup between
    # requests would conceal a team operation that changed them.
    agent, thread = await _target(surface, target)
    teams = Teams(sf)
    assert ("bob" in (await teams.roster(None)).acting_managers) == (role == "admin")
    resources = await _resources(sf)
    # For admitted callers, avoid creating work or changing files between comparisons.
    names = ("read", "people", "rename", "conversations", "attached-files", "artifact-download", "memory", "memory-export", "work", "command", "work-files", "others-tasks", "download", "earlier-files")
    names += (
        "definition",
        "connections",
        "my-connections",
        "needed-services",
        "memory-items",
        "works",
        "work-history",
        "attention",
        "folder",
        "tasks",
        "open-to-everyone",
        "thread",
        "thread-state",
        "thread-history",
        "thread-run",
        "participants",
        "thread-runs",
        "thread-uploads",
    )
    expected = {name: _expected(name, target, thread) for name in names}
    if target == "shared":
        # The original fixture has no account row for the owner. With a real
        # account the earlier-files refusal names the same owner by email.
        status, body = expected["earlier-files"]
        expected["earlier-files"] = status, {**body, "detail": "Only alice@example.test, who owns Analyst, can do this."}

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=surface.app), base_url="http://test", cookies={"access_token": "fixture"}) as client:

        async def check():
            assert await _resources(sf) == resources
            assert await surface.app.state.thread_store.check_access(thread, "bob", require_existing=True) == (target == "owner-in")
            answers = {name: _recorded(await _asked(client, surface, name, agent, thread)) for name in names}
            assert answers == expected

        await check()
        parent = await teams.create("alice", "Office")
        team = await teams.create("alice", "Estimates")
        await check()
        await teams.add("alice", team, "bob")
        await check()
        import json

        from app.gateway.teams import Deployment
        from deerflow.access.team_policy import default_policy

        deploy = Deployment(sf)
        rules = json.loads(default_policy().text)
        for action in ("rename", "change_note", "remove_note"):
            rules["actions"][action]["member"] = True
        raw = json.dumps(rules)
        await deploy.apply(await deploy.preview(raw), raw)
        await teams.rename("bob", team, "Trips")
        await check()
        await teams.promote("alice", team, "bob")
        await check()
        await teams.move("alice", team, parent)
        await check()
        await teams.leave("bob", team)
        await check()


@pytest.mark.asyncio
async def test_delivery_keeps_its_original_reader(db, monkeypatch):
    from types import SimpleNamespace

    from app.telegram_bots.attention_authority import prepare_attention
    from deerflow.persistence.user.access import DisabledIdentityRow

    e = await work_environment(db, monkeypatch)
    async with db.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all, tables=[m.__table__ for m in (DisabledIdentityRow, RoleLimitRow, TeamPolicyRow, TeamRow, TeamStayRow)])
    monkeypatch.setattr(account_rules, "sign_in_ways", lambda: account_rules.SignInWays())
    actor = e.actor.subject_id
    async with db.sessions.begin() as session:
        session.add(UserRow(id="chief", email="chief@example.test", system_role="admin", password_hash="stand-in"))
        if not await session.get(UserRow, actor):
            session.add(UserRow(id=actor, email="reader@example.test", system_role="user", password_hash="stand-in"))
    host = SimpleNamespace(work=e.human.work, links=e.db.links, authority=e.live.authority)
    current = await prepare_attention(host, e.link)
    teams = Teams(db.sessions)
    parent = await teams.create("chief", "Office")
    team = await teams.create("chief", "Design")

    async def check():
        await current()
        assert await e.live.authority.instance_send_policy(e.link, require_use=True) == "allowed"

    await check()
    await teams.add("chief", team, actor)
    await check()
    await teams.promote("chief", team, actor)
    await check()
    await teams.move("chief", team, parent)
    await check()
    await teams.remove("chief", team, actor)
    await check()


def test_team_operations_stay_internal():
    from app.gateway.app import create_app

    paths = {route.path for route in create_app().routes}
    assert not {path for path in paths if {"team", "teams", "{team_id}"}.intersection(path.split("/"))}
