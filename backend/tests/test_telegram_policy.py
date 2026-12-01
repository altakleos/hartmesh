"""Employee Telegram settings over the real instance grants and SQL repositories."""

from types import SimpleNamespace
from uuid import uuid4

import pytest
import pytest_asyncio
from _telegram_repository_test_support import code_of
from _telegram_repository_test_support import db as db
from sqlalchemy import select, update
from test_telegram_router import api as api

from deerflow.agent_instances.directory import InstanceDirectory
from deerflow.agent_instances.service import AgentInstances
from deerflow.persistence.agent_instances.model import AgentDefinitionRevisionRow, AgentInstanceGrantRow, AgentInstanceRow
from deerflow.persistence.base import Base
from deerflow.persistence.spaces.model import SpaceRow
from deerflow.persistence.telegram_bots.model import TelegramInstancePolicyRow
from deerflow.spaces.contract import ResolvedPrincipal

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def policy_api(api, monkeypatch):
    from app.telegram_bots import authority

    async def get_user(identity):
        return SimpleNamespace(email="colleague@example.com") if identity == "colleague" else None

    monkeypatch.setattr(authority, "get_local_provider", lambda: SimpleNamespace(get_user=get_user))
    tables = [SpaceRow.__table__, AgentDefinitionRevisionRow.__table__, AgentInstanceRow.__table__, AgentInstanceGrantRow.__table__]
    async with api.db.engine.begin() as connection:
        await connection.run_sync(lambda sync: Base.metadata.create_all(sync, tables=tables))

    async def human(reference):
        return ResolvedPrincipal(reference) if reference.subject_id in {api.state.owner, "colleague"} else None

    async def in_session(reference, session):
        assert session.in_transaction() and session.get_bind() is api.db.engine.sync_engine
        return await human(reference)

    human.in_session = in_session
    api.app.state.agent_instances = AgentInstances(None, InstanceDirectory(api.db.sessions, human=human))
    await api.db.settings.ensure(api.state.owner, timezone="UTC", locale="en-US")
    api.instance_id, home = uuid4().hex, uuid4().hex
    api.path = f"/api/telegram-bots/instances/{api.instance_id}/policy"
    async with api.db.sessions.begin() as session:
        session.add(SpaceRow(id=home, backing_handle=uuid4().hex, name="Fixture Home", custody_kind="company", custodian_kind=None, custodian_id=None, mode="native", status="active", generation=1))
        session.add(AgentDefinitionRevisionRow(revision="b" * 64, owner_id=api.state.owner, config={}, soul=""))
        await session.flush()
        session.add(
            AgentInstanceRow(
                id=api.instance_id,
                principal_id="agent:" + api.instance_id,
                name="Fixture employee",
                owner_id=api.state.owner,
                creator_id=api.state.owner,
                sharing="shared",
                owner_set_how="created",
                definition_revision="b" * 64,
                home_id=home,
                status="active",
                generation=1,
                creation_id=uuid4().hex,
                creation_request={},
            )
        )
    return api


async def test_default_and_durable_policy_counts_use_grants_and_connected_links(policy_api):
    api = policy_api
    assert (await api.client.get(api.path)).json() == {"policy": "allowed", "people": 1, "connected": 0}
    async with api.db.sessions.begin() as session:
        session.add(AgentInstanceGrantRow(instance_id=api.instance_id, user_id="colleague"))
    link = await api.db.links.add(owner_user_id=api.state.owner, agent_kind="instance", agent_ref=api.instance_id, bot_id=9_000_000_001, bot_username="policy_fixture_bot", encrypted_token="wrapped-fixture", actor_id=api.state.owner)
    await api.db.links.bind(
        link,
        telegram_user_id=7_000_000_001,
        chat_id=7_000_000_001,
        first_name="Fixture",
        username=None,
        code=code_of(await api.db.links.mint_code(link)),
        start_identity={"update_id": 201, "message_id": 101, "chat_id": 7_000_000_001},
        hello_parts=[{"source_ref": {"key": "hello.synth", "values": {"name": "Fixture employee", "email": "fixture@example.test"}}}, {"source_ref": {"key": "hello.privacy", "values": {}}}],
    )
    response = await api.client.put(api.path, json={"policy": "protected"})
    assert response.status_code == 200 and response.json() == {"policy": "protected", "people": 2, "connected": 1}
    assert (await api.client.get(api.path)).json() == response.json()
    async with api.db.sessions() as session:
        row = await session.get(TelegramInstancePolicyRow, api.instance_id)
        assert row.updated_by == api.state.owner


@pytest.mark.parametrize("sharing", ["private", "shared"])
async def test_every_synth_has_the_setting_and_its_owner_reads_it_whole(policy_api, sharing):
    api = policy_api
    async with api.db.sessions.begin() as session:
        await session.execute(update(AgentInstanceRow).values(sharing=sharing))
    assert (await api.client.get(api.path)).json() == {"policy": "allowed", "people": 1, "connected": 0}
    response = await api.client.put(api.path, json={"policy": "off"})
    assert response.status_code == 200 and response.json() == {"policy": "off", "people": 1, "connected": 0}


@pytest.mark.parametrize("owner", ["colleague", "unknown-person", None])
async def test_a_person_it_is_shared_with_reads_the_setting_alone_and_cannot_change_it(policy_api, owner):
    api = policy_api
    assert (await api.client.put(api.path, json={"policy": "protected"})).status_code == 200
    async with api.db.sessions.begin() as session:
        await api.db.hold(session, api.instance_id, api.state.owner, "shared", **({"next_owner": owner} if owner else {}))
    response = await api.client.get(api.path)
    assert response.status_code == 200 and response.json() == {"policy": "protected"}
    response = await api.client.put(api.path, json={"policy": "off"})
    expected = {
        "colleague": (403, {"detail": "Only colleague@example.com, who owns Fixture employee, can do this.", "reason": "not-owner", "owner_id": "colleague"}),
        "unknown-person": (403, {"detail": "Only the person who owns Fixture employee can do this.", "reason": "not-owner", "owner_id": "unknown-person"}),
        None: (409, {"detail": "Fixture employee has no owner right now, so this cannot be changed. An administrator can assign an owner.", "reason": "ownerless"}),
    }
    assert (response.status_code, response.json()) == expected[owner]
    # A synth without an owner keeps what its last owner set.
    assert (await api.client.get(api.path)).json() == {"policy": "protected"}
    async with api.db.sessions() as session:
        assert (await session.get(TelegramInstancePolicyRow, api.instance_id)).policy == "protected"


async def test_a_person_without_access_reads_no_setting_and_is_told_nothing_of_the_synth(policy_api):
    api = policy_api
    async with api.db.sessions.begin() as session:
        await api.db.hold(session, api.instance_id, api.state.owner, None)
    unknown = api.path.replace(api.instance_id, uuid4().hex)
    for path in (api.path, unknown):
        for response in [await api.client.get(path), await api.client.put(path, json={"policy": "off"})]:
            assert (response.status_code, response.json()) == (404, {"detail": "This synth is not available.", "reason": "unavailable"})
    async with api.db.sessions() as session:
        assert await session.scalar(select(TelegramInstancePolicyRow)) is None


async def test_session_and_route_ceilings_are_checked_before_policy(policy_api):
    api = policy_api
    api.state.source = "internal"
    for response in [await api.client.get(api.path), await api.client.put(api.path, json={"policy": "off"})]:
        assert response.status_code == 403 and response.json()["reason"] == "session-required"
    from app.gateway.auth_disabled import AUTH_SOURCE_SESSION

    api.state.source, api.state.allowed = AUTH_SOURCE_SESSION, False
    for response in [await api.client.get(api.path), await api.client.put(api.path, json={"policy": "off"})]:
        assert response.status_code == 403 and response.json()["reason"] == "ceiling"


@pytest.mark.parametrize("body", [{"policy": "unknown"}, {"policy": True}, {"policy": "off", "extra": 1}])
async def test_invalid_policy_leaves_no_row(policy_api, body):
    api = policy_api
    response = await api.client.put(api.path, json=body)
    assert response.status_code == 400 and response.json()["reason"] == "invalid-request"
    assert (await api.client.get(api.path)).json()["policy"] == "allowed"


async def test_list_policy_and_privacy_include_visible_instances_without_bots(policy_api):
    api = policy_api
    await api.client.put(api.path, json={"policy": "protected"})
    body = (await api.client.get("/api/telegram-bots")).json()
    assert body["bots"] == []
    assert body["policies"] == [{"instance_id": api.instance_id, "policy": "protected"}]
    assert body["read_by_others"] == []
    async with api.db.sessions.begin() as session:
        session.add(AgentInstanceGrantRow(instance_id=api.instance_id, user_id="colleague"))
    # Nobody reads a conversation they are not in, whoever the synth is shared with.
    assert (await api.client.get("/api/telegram-bots")).json()["read_by_others"] == []
    async with api.db.sessions.begin() as session:
        await api.db.hold(session, api.instance_id, api.state.owner, None)
    body = (await api.client.get("/api/telegram-bots")).json()
    assert body["policies"] == body["read_by_others"] == []


async def test_instance_bot_label_and_policy_require_current_access(policy_api):
    api = policy_api
    await api.db.links.add(owner_user_id=api.state.owner, agent_kind="instance", agent_ref=api.instance_id, bot_id=9_000_000_001, bot_username="policy_fixture_bot", encrypted_token="wrapped-fixture", actor_id=api.state.owner)
    await api.client.put(api.path, json={"policy": "off"})
    bot = (await api.client.get("/api/telegram-bots")).json()["bots"][0]
    assert bot["agent_name"] == "Fixture employee" and bot["policy"] == "off"
    async with api.db.sessions.begin() as session:
        await api.db.hold(session, api.instance_id, api.state.owner, None)
    bot = (await api.client.get("/api/telegram-bots")).json()["bots"][0]
    assert bot["agent_name"] is bot["policy"] is None


@pytest.mark.parametrize("change", ["shared", "none", "deleted"])
async def test_policy_writer_rechecks_authority_after_preliminary_view(policy_api, monkeypatch, change):
    from app.telegram_bots.policy import InstancePolicy

    api = policy_api
    assert (await api.client.put(api.path, json={"policy": "protected"})).status_code == 200
    original = InstancePolicy.set

    async def changed(self, instance_id, policy, **kwargs):
        async with api.db.sessions.begin() as session:
            if change == "deleted":
                await session.execute(update(AgentInstanceRow).values(status="deleted"))
            else:
                await api.db.hold(session, api.instance_id, api.state.owner, "shared" if change == "shared" else None)
        return await original(self, instance_id, policy, **kwargs)

    monkeypatch.setattr(InstancePolicy, "set", changed)
    response = await api.client.put(api.path, json={"policy": "allowed"})
    assert (response.status_code, response.json()["reason"]) == ((409, "ownerless") if change == "shared" else (404, "unavailable"))
    async with api.db.sessions() as session:
        assert (await session.get(TelegramInstancePolicyRow, api.instance_id)).policy == "protected"


async def test_policy_write_requires_current_human_in_its_borrowed_session(policy_api):
    api = policy_api
    calls = []

    async def disabled(reference, session):
        calls.append(session.get_bind())
        return None

    api.app.state.agent_instances.directory.human.in_session = disabled
    response = await api.client.put(api.path, json={"policy": "off"})
    assert response.status_code == 404 and response.json()["reason"] == "unavailable"
    assert calls == [api.db.engine.sync_engine]
    async with api.db.sessions() as session:
        assert await session.get(TelegramInstancePolicyRow, api.instance_id) is None


async def test_policy_writer_refuses_authority_from_another_database(policy_api, tmp_path):
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    api = policy_api
    foreign = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'foreign-policy.sqlite'}")
    try:
        api.app.state.agent_instances.directory.session_factory = async_sessionmaker(foreign)
        response = await api.client.put(api.path, json={"policy": "off"})
        assert response.status_code == 404 and response.json()["reason"] == "unavailable"
        async with api.db.sessions() as session:
            assert await session.get(TelegramInstancePolicyRow, api.instance_id) is None
    finally:
        await foreign.dispose()


async def test_current_human_is_checked_after_the_writer_acquires_the_synths_lock(policy_api):
    from sqlalchemy import event

    api = policy_api
    disabled = False

    def acquired(connection, cursor, statement, parameters, context, executemany):
        nonlocal disabled
        if statement.startswith("BEGIN IMMEDIATE") or ("FROM agent_instances" in statement and "FOR UPDATE" in statement):
            disabled = True

    async def human(reference, session):
        return None if disabled else ResolvedPrincipal(reference)

    api.app.state.agent_instances.directory.human.in_session = human
    event.listen(api.db.engine.sync_engine, "after_cursor_execute", acquired)
    try:
        response = await api.client.put(api.path, json={"policy": "off"})
    finally:
        event.remove(api.db.engine.sync_engine, "after_cursor_execute", acquired)
    assert disabled and response.status_code == 404
    async with api.db.sessions() as session:
        assert await session.get(TelegramInstancePolicyRow, api.instance_id) is None


async def test_off_records_discard_intent_even_if_restored_before_reconcile(policy_api):
    api = policy_api
    link = await api.db.links.add(owner_user_id=api.state.owner, agent_kind="instance", agent_ref=api.instance_id, bot_id=9_000_000_001, bot_username="policy_fixture_bot", encrypted_token="wrapped-fixture", actor_id=api.state.owner)
    assert (await api.client.put(api.path, json={"policy": "off"})).status_code == 200
    intent = (await api.db.links.get(link.id)).notices.get("policy_discard")
    assert isinstance(intent, str) and len(intent) == 32
    assert (await api.client.put(api.path, json={"policy": "protected"})).status_code == 200
    assert (await api.db.links.get(link.id)).notices["policy_discard"] == intent
    assert (await api.client.put(api.path, json={"policy": "off"})).status_code == 200
    assert (await api.db.links.get(link.id)).notices["policy_discard"] != intent
