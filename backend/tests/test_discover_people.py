"""The directory disclosure ceiling applies across the whole walk, including retries."""

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from fastapi import Request
from sqlalchemy import event
from test_agent_conversation_http import app_for
from test_agent_conversations import conversations
from test_agent_instances import create, set_access
from test_agent_instances import instances as instances

from app.gateway import discover_people
from app.gateway.auth import people
from app.gateway.auth.repositories.sqlite import SQLiteUserRepository
from app.gateway.routers import auth
from deerflow.config.app_config import AppConfig
from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER
from deerflow.persistence.user.access import DisabledIdentityRow
from deerflow.persistence.user.directory import normalize_display_name
from deerflow.persistence.user.model import UserRow
from deerflow.spaces.contract import PrincipalRef, ResolvedPrincipal

pytestmark = pytest.mark.asyncio
BOB = PrincipalRef("human", str(uuid4()))


def account(email, name, *, released=False):
    return UserRow(id=str(uuid4()), email=email, display_name=name, display_name_search=normalize_display_name(name), released_at=datetime.now(UTC) if released else None)


async def setup(instances, monkeypatch):
    from app.gateway.discover_people import matches

    agents, authority, threads, sf = await conversations(instances)
    # Use a persisted account so the live session check exercises the same
    # identity and grant lookup as a normal browser.
    original = agents.directory.human

    async def resolve(actor):
        return ResolvedPrincipal(actor, False) if actor == BOB else await original(actor)

    agents.directory.human = agents.files.registry._resolver._human = resolve
    async with sf.begin() as session:
        session.add(UserRow(id=BOB.subject_id, email="bob@example.com", token_version=0))
    repo = SQLiteUserRepository(sf)
    monkeypatch.setattr(people, "get_user_repo", lambda: repo)
    config = AppConfig.model_validate({"sandbox": {"use": "deerflow.sandbox.local:LocalSandboxProvider"}, "auth": {"local": {"enabled": True, "allow_registration": False}}})
    monkeypatch.setattr("deerflow.config.app_config.get_app_config", lambda: config)
    app = app_for(agents, authority, threads, monkeypatch, actor=BOB)
    monkeypatch.setattr("app.gateway.deps.get_current_user_from_request", AsyncMock(return_value=SimpleNamespace(id=BOB.subject_id, system_role="user", token_version=0)))
    app.include_router(auth.router)

    @app.post("/probe")
    async def grouped(request: Request, body: dict):
        return await matches(request, **body)

    return sf, agents, config, httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", cookies={"access_token": "fixture"})


async def page(client, q, after=None, limit=4):
    response = await client.post("/probe", json={"query": q, "after": after, "limit": limit})
    assert response.status_code == 200, response.text
    return response.json()


async def direct(client, q):
    response = await client.get("/api/v1/auth/users", params={"query": q, "limit": 50})
    assert response.status_code == 200, response.text
    return response.json()["users"]


async def test_rule_and_synth_visibility(instances, monkeypatch):
    sf, agents, config, client = await setup(instances, monkeypatch)
    visible = await create(agents, name="Zia-Pepper", shared_with=BOB)
    await create(agents, name="Zia Secret", sharing="private")
    mine = await create(agents, actor=BOB, name="ZIA_A", sharing="private")
    members = [account(f"zia.{i}@example.com", f"Zia Pepper {i}") for i in range(3)]
    off = account("zia.off@example.com", "Zia First")
    async with sf.begin() as session:
        session.add_all([*members, off, account("zia.gone@example.com", "Zia Gone", released=True), DisabledIdentityRow(subject=off.id, issuer=LOCAL_ACCOUNT_ISSUER, disabled_at=datetime.now(UTC))])
    async with client:
        for query in ["Zia", "pepper zia", "zia.1@example.com"]:
            ordinary = await direct(client, query)
            results = await page(client, query, limit=10)
            assert [item for item in results["items"] if item["kind"] == "person"] == [dict(kind="person", **item) for item in ordinary]
        assert len(await direct(client, "zia")) == 3
        assert [row["id"] for row in (await page(client, "pepper zia"))["items"]] == [visible.id]
        assert not (await page(client, "x" * 65))["items"]
        first = await page(client, "zia", limit=1)
        assert first["items"][0]["id"] == members[0].id
        config.auth.local.allow_registration = True
        assert await direct(client, "zia") == []
        second = await page(client, "zia", first["after"])
        assert [row["id"] for row in second["items"]] == [visible.id, mine.id]
        assert (await page(client, "zia.1@example.com"))["items"][0]["id"] == members[1].id
        assert not (await page(client, "zia.1"))["items"]
        assert [item["kind"] for item in (await page(client, "z"))["items"]] == ["synth", "synth"]
        assert not (await page(client, "z" * 321))["items"]


async def test_limit_never_discloses_overflow_and_ranking_is_bounded(instances, monkeypatch):
    sf, agents, config, client = await setup(instances, monkeypatch)
    synth = await create(agents, name="Office", shared_with=BOB)
    best = account("zzzz@example.com", "A Office")
    async with sf.begin() as session:
        session.add_all([best, *[account(f"a{i:04}@example.com", f"Office {i:04}") for i in range(49)]])
    async with client:
        allowed = await direct(client, "office")
        assert len(allowed) == 50 and allowed[0]["id"] == best.id

        async def walk():
            rows = []
            states = []
            cursor = None
            while True:
                result = await page(client, "office", cursor, limit=17)
                rows.extend(result["items"])
                states.append((result["more"], result["total"], result["coverage"]))
                cursor = result["after"]
                if not result["more"]:
                    assert cursor is None
                    return rows, states
                assert cursor and len(states) < 5

        previous = await walk()
        assert [item["id"] for item in previous[0]] == [p["id"] for p in allowed] + [synth.id]
        async with sf.begin() as session:
            session.add(account("overflow@example.com", "Office Z"))
        assert await walk() == previous
        async with sf.begin() as session:
            session.add_all(account(f"b{i:04}@example.com", f"Office Y {i:04}") for i in range(500))
        batches = []
        candidates = SQLiteUserRepository.directory_candidates

        async def monitored(self, query, *, batch):
            async for users in candidates(self, query, batch=batch):
                batches.append(len(users))
                yield users

        monkeypatch.setattr(SQLiteUserRepository, "directory_candidates", monitored)
        statements = []

        def count(connection, cursor, statement, *args):
            if "FROM users" in statement or "FROM disabled_identities" in statement:
                statements.append(statement)

        engine = sf.kw["bind"].sync_engine
        event.listen(engine, "before_cursor_execute", count)
        try:
            assert await direct(client, "office") == allowed
        finally:
            event.remove(engine, "before_cursor_execute", count)
        assert len(statements) == 1
        assert batches == [50] * 11 + [1]


async def test_non_session_never_queries_people_or_synths():

    from app.gateway.auth_disabled import AUTH_SOURCE_AUTH_DISABLED, AUTH_SOURCE_INTERNAL, AUTH_SOURCE_PAT
    from app.gateway.discover_people import matches

    for source in (AUTH_SOURCE_PAT, AUTH_SOURCE_INTERNAL, AUTH_SOURCE_AUTH_DISABLED):
        request = SimpleNamespace(state=SimpleNamespace(auth_source=source))
        assert await matches(request, "known@example.com", after=None, limit=4) == dict(items=[], more=False, after=None, total=0, coverage="complete")


@pytest.mark.parametrize("change", ["disable", "release", "rename"])
async def test_person_changes_while_waiting_for_synths(instances, monkeypatch, change):
    sf, agents, _, client = await setup(instances, monkeypatch)
    member = account("member@example.com", "Zia")
    async with sf.begin() as session:
        session.add(member)
    visible = await create(agents, name="Zia Shared", shared_with=BOB)
    original = discover_people._synths
    waiting, resume = asyncio.Event(), asyncio.Event()

    async def delayed(*args, **kwargs):
        result = await original(*args, **kwargs)
        waiting.set()
        await resume.wait()
        return result

    monkeypatch.setattr(discover_people, "_synths", delayed)
    async with client, asyncio.timeout(30), asyncio.TaskGroup() as tasks:
        pending = tasks.create_task(page(client, "zia", limit=1))
        await waiting.wait()
        async with sf.begin() as session:
            if change == "disable":
                session.add(DisabledIdentityRow(subject=member.id, issuer=LOCAL_ACCOUNT_ISSUER, disabled_at=datetime.now(UTC)))
            else:
                row = await session.get(UserRow, member.id)
                if change == "release":
                    row.released_at = datetime.now(UTC)
                else:
                    row.display_name = "Other"
                    row.display_name_search = normalize_display_name(row.display_name)
        resume.set()
    assert pending.result() == dict(items=[dict(kind="synth", id=visible.id, name=visible.name)], total=1, after=None, more=False, coverage="complete")


async def test_first_synth_revoked_while_waiting_for_later_batch(instances, monkeypatch):
    sf, agents, _, client = await setup(instances, monkeypatch)
    await create(agents, name="Zia A", shared_with=BOB)
    await create(agents, name="Zia B", shared_with=BOB)
    monkeypatch.setattr(discover_people, "limits", AsyncMock(return_value=SimpleNamespace(batch=1)))
    original = agents.list
    waiting, resume = asyncio.Event(), asyncio.Event()
    seen = []

    async def delayed(**kwargs):
        rows = await original(**kwargs)
        if rows and len(seen) < 2:
            seen.extend(rows)
            if len(seen) == 2:
                waiting.set()
                await resume.wait()
        return rows

    monkeypatch.setattr(agents, "list", delayed)
    async with client, asyncio.timeout(30), asyncio.TaskGroup() as tasks:
        pending = tasks.create_task(page(client, "zia", limit=1))
        await waiting.wait()
        await set_access(sf, seen[0].id, BOB, None)
        resume.set()
    assert pending.result() == dict(items=[dict(kind="synth", id=seen[1].id, name=seen[1].name)], total=1, after=None, more=False, coverage="complete")


async def test_synth_revoked_while_waiting_for_directory(instances, monkeypatch):
    sf, agents, _, client = await setup(instances, monkeypatch)
    shared = await create(agents, name="Zia A", shared_with=BOB)
    member = account("member@example.com", "Zia")
    async with sf.begin() as session:
        session.add(member)
    original = discover_people._directory
    waiting, resume = asyncio.Event(), asyncio.Event()

    async def delayed(*args, **kwargs):
        result = await original(*args, **kwargs)
        waiting.set()
        await resume.wait()
        return result

    monkeypatch.setattr(discover_people, "_directory", delayed)
    async with client, asyncio.timeout(30), asyncio.TaskGroup() as tasks:
        pending = tasks.create_task(page(client, "zia", limit=1))
        await waiting.wait()
        await set_access(sf, shared.id, BOB, None)
        resume.set()
        allowed = await direct(client, "zia")
    assert pending.result() == dict(items=[dict(kind="person", **allowed[0])], total=1, after=None, more=False, coverage="complete")


async def test_continually_changing_grants_require_restart(instances, monkeypatch):
    sf, agents, _, client = await setup(instances, monkeypatch)
    shared = await create(agents, name="Zia A", shared_with=BOB)
    original = discover_people._synths
    reads = []

    async def changing(*args, **kwargs):
        ranked, count = await original(*args, **kwargs)
        reads.append(count)
        await set_access(sf, shared.id, BOB, None if count else "shared")
        return ranked, count

    monkeypatch.setattr(discover_people, "_synths", changing)
    async with client:
        response = await client.post("/probe", json={"query": "zia", "after": None, "limit": 1})
    assert reads == [1, 0, 1]
    assert response.status_code == 409
    assert response.json() == {"detail": "Search results changed. Start the search again."}


@pytest.mark.parametrize("change", ["revoke", "end_sessions", "disable", "release"])
async def test_authority_changes_during_second_directory_read(instances, monkeypatch, change):
    sf, agents, _, client = await setup(instances, monkeypatch)
    shared = await create(agents, name="Zia Shared", shared_with=BOB)
    original = discover_people._directory
    reads = 0
    waiting, resume = asyncio.Event(), asyncio.Event()

    async def delayed(*args, **kwargs):
        nonlocal reads
        rows = await original(*args, **kwargs)
        reads += 1
        if reads == 2:
            waiting.set()
            await resume.wait()
        return rows

    monkeypatch.setattr(discover_people, "_directory", delayed)
    async with client, asyncio.timeout(30), asyncio.TaskGroup() as tasks:
        pending = tasks.create_task(client.post("/probe", json={"query": "zia", "after": None, "limit": 1}))
        await waiting.wait()
        if change == "revoke":
            await set_access(sf, shared.id, BOB, None)
        else:
            async with sf.begin() as session:
                user = await session.get(UserRow, BOB.subject_id)
                if change == "disable":
                    session.add(DisabledIdentityRow(subject=user.id, issuer=LOCAL_ACCOUNT_ISSUER, disabled_at=datetime.now(UTC)))
                elif change == "release":
                    user.released_at = datetime.now(UTC)
                else:
                    user.token_version += 1
        resume.set()
    response = pending.result()
    if change == "revoke":
        assert response.status_code == 200
        assert response.json() == dict(items=[], total=0, after=None, more=False, coverage="complete")
    else:
        assert response.status_code == 401
    assert shared.id not in response.text and shared.name not in response.text
