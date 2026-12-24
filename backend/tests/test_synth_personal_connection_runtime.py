"""Two participants can use only their own explicitly granted account in a foreground reply."""

from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from support.service_endpoint_stub import Grant
from test_agent_execution_runtime import execution
from test_agent_instances import instances as instances
from test_catalogue_run_integration import _file
from test_service_connection_runtime import installation as installation

from deerflow.agent_instances import connection_tools
from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY, ConnectionOrigin
from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER
from deerflow.mcp.service_host_binding import connection_hosts
from deerflow.persistence.agent_instances.model import AgentDefinitionRevisionRow, AgentInstanceRow
from deerflow.persistence.service_connections.model import ConnectionClientRow, ConnectionServiceRow, ServiceConnectionRow, SynthConnectionGrantRow
from deerflow.persistence.service_connections.sql import ServiceConnectionRepository
from deerflow.persistence.spaces.model import SpaceRow
from deerflow.persistence.user.access import DisabledIdentityRow
from deerflow.persistence.user.model import UserRow
from deerflow.runtime.journal import RunJournal
from deerflow.spaces.contract import PrincipalRef


@pytest.fixture
def conversation(installation, tmp_path, monkeypatch, request):
    env = installation("sample-mail")
    _file(tmp_path, monkeypatch)
    bound = replace(execution(), connection_origin=ConnectionOrigin("message"), requester=PrincipalRef("human", "ana"))
    sharing = getattr(request, "param", "shared")
    now = datetime.now(UTC)
    with env.store.sessions.begin() as db:
        for cls in (SpaceRow, AgentDefinitionRevisionRow):
            cls.__table__.create(db.connection(), checkfirst=True)
        db.add(SpaceRow(id="a" * 32, backing_handle="c" * 32, name="Home", custody_kind="company", mode="native"))
        db.add(AgentDefinitionRevisionRow(revision="d" * 64, owner_id="ana", config={}, soul=""))
        db.flush()
        AgentInstanceRow.__table__.create(db.connection(), checkfirst=True)
        SynthConnectionGrantRow.__table__.create(db.connection(), checkfirst=True)
        db.add(
            AgentInstanceRow(
                id=bound.instance.id,
                principal_id=bound.instance.principal.subject_id,
                owner_id="ana",
                creator_id="ana",
                creation_id="request",
                name="Research",
                definition_revision="d" * 64,
                creation_request={},
                home_id="a" * 32,
                generation=1,
                status="active",
                sharing=sharing,
                owner_set_how="created",
                created_at=now,
                updated_at=now,
            )
        )
        db.flush()
        ids = {}
        for user in ("ana", "ben"):
            token = user + "-access"
            env.stub.authority.access[token] = Grant(env.stub.client_id, env.entry.resource)
            db.add(UserRow(id=user, email=user + "@example.test"))
            ids[user], _ = ServiceConnectionRepository(db).save_connection(
                service_id="sample-mail",
                issued_hosts=connection_hosts(env.entry),
                scope="personal",
                owner_user_id=user,
                method="sign-in",
                client_id=env.stub.client_id,
                connected_by=user,
                connected_at=now,
                account_label=None,
                scopes_granted=[],
                access_expires_at=None,
                wrap_for_id=lambda row_id, token=token: (env.store.cipher.wrap(f"service-connection:{row_id}:access", token), None),
            )
            db.add(SynthConnectionGrantRow(agent_instance_id=bound.instance.id, connection_id=ids[user], user_id=user, granted_at=now, choice="with"))
    events = []

    class Journal(RunJournal):
        async def record_connection_call(self, changes):
            events.append(changes)

    context = {AGENT_EXECUTION_CONTEXT_KEY: bound, "__run_journal": object.__new__(Journal)}
    monkeypatch.setattr(connection_tools, "_execution_context", lambda: context)
    monkeypatch.setattr(connection_tools, "connections_enabled", lambda: True)
    validate = AsyncMock()
    monkeypatch.setattr(type(bound), "validate", validate)
    return SimpleNamespace(env=env, bound=bound, ids=ids, events=events, context=context, validate=validate)


@pytest.mark.asyncio
@pytest.mark.parametrize("installation", ["sqlite", "postgres"], indirect=True)
async def test_sender_bound_tools_and_journal_for_each_person(conversation):
    c = conversation
    wrappers = []
    for user in ("ana", "ben"):
        bound = replace(c.bound, requester=PrincipalRef("human", user))
        c.context[AGENT_EXECUTION_CONTEXT_KEY] = bound
        tools, inventory = await connection_tools.issue_connection_tools(bound)
        assert inventory == [("my_sample-mail", True)]
        assert inventory.personal_names == ["my_sample-mail"]
        assert not {"my_sample-mail_send_message", "my_sample-mail_reply", "my_sample-mail_forward"} & {t.name for t in tools}
        tool = next(t for t in tools if t.name == "my_sample-mail_read_message")
        connection_tools.verify_connection_inventory(bound, tools, [])
        await tool.ainvoke({"id": user, "name": tool.name, "args": {}, "type": "tool_call"})
        assert (c.events[-1]["scope"], c.events[-1]["owner_user_id"], c.events[-1]["service_name"]) == ("personal", user, "Sample Mail")
        assert any(req.headers.get("authorization") == "Bearer " + user + "-access" for req in c.env.stub.requests)
        wrappers.append(tool)
    before = len(c.env.stub.requests)
    with pytest.raises(connection_tools.ConnectionRefused) as denied:
        await wrappers[0].ainvoke({"id": "cross", "name": wrappers[0].name, "args": {}, "type": "tool_call"})
    assert denied.value.reason == "not-requester"
    assert len(c.env.stub.requests) == before


@pytest.mark.asyncio
@pytest.mark.parametrize("change,reason", [("withdraw", "not-granted"), ("disconnect", "removed"), ("account", "account-off"), ("service", "switched-off"), ("membership", "not-participant")])
async def test_revocation_before_next_call_sends_nothing(conversation, change, reason):
    from deerflow.agent_instances.contract import AgentDenied

    c = conversation
    tools, _ = await connection_tools.issue_connection_tools(c.bound)
    with c.env.store.transaction(write=True) as db:
        if change == "withdraw":
            db.delete(db.get(SynthConnectionGrantRow, (c.bound.instance.id, c.ids["ana"])))
        elif change == "disconnect":
            db.delete(db.get(ServiceConnectionRow, c.ids["ana"]))
        elif change == "service":
            db.get(ConnectionServiceRow, "sample-mail").enabled = False
        elif change == "membership":
            c.validate.side_effect = AgentDenied("Person left", reason="not-participant")
        else:
            db.add(DisabledIdentityRow(issuer=LOCAL_ACCOUNT_ISSUER, subject="ana", disabled_at=datetime.now(UTC)))
    before = len(c.env.stub.requests)
    with pytest.raises((connection_tools.ConnectionRefused, AgentDenied)) as denied:
        await tools[0].ainvoke({"id": "now", "name": tools[0].name, "args": {}, "type": "tool_call"})
    assert denied.value.reason == reason
    assert len(c.env.stub.requests) == before
    if change == "service":
        tools, inventory = await connection_tools.issue_connection_tools(c.bound)
        assert tools == [] and inventory == [("my_sample-mail", False)]
        assert "my_sample-mail" in connection_tools.personal_connection_guidance(inventory, "HartMesh", tools)
        assert len(c.env.stub.requests) == before


@pytest.mark.asyncio
@pytest.mark.parametrize("conversation", ["private"], indirect=True)
async def test_private_foreground_has_personal_tools_and_background_origins_have_none(conversation, monkeypatch):
    c = conversation
    tools, _ = await connection_tools.issue_connection_tools(c.bound)
    assert {"my_sample-mail_send_message", "my_sample-mail_forward", "my_sample-mail_reply"} <= {t.name for t in tools}
    for origin in (ConnectionOrigin("assignment"), ConnectionOrigin("package", "sample"), ConnectionOrigin("batch_followup"), None):
        assert not (await connection_tools.issue_connection_tools(replace(c.bound, connection_origin=origin)))[0]
    for scoped in (replace(c.bound, work=object()), replace(c.bound, batch_mode="results"), replace(c.bound, execution_allowed=False)):
        assert not (await connection_tools.issue_connection_tools(scoped))[0]
    monkeypatch.setattr(connection_tools, "connections_enabled", lambda: False)
    assert (await connection_tools.issue_connection_tools(c.bound)) == ([], None)


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["token-refused", "secret-unreadable"])
async def test_refused_call_names_only_its_owner_and_sets_admin_flag(conversation, reason):
    c = conversation
    tools, inventory = await connection_tools.issue_connection_tools(c.bound)
    with c.env.store.transaction(write=True) as db:
        row = db.get(ServiceConnectionRow, c.ids["ana"])
        if reason == "secret-unreadable":
            row.access_token_enc = "unreadable"
        else:
            row.state, row.state_reason = "needs-reconnect", reason
            db.get(ConnectionClientRow, c.env.entry.client_key).refused_at = datetime.now(UTC)
    with pytest.raises(connection_tools.ConnectionRefused) as denied:
        await tools[0].ainvoke({"id": "e", "type": "tool_call", "args": {}, "name": tools[0].name})
    assert denied.value.tool_artifact["connection_card"]["owner_user_id"] == "ana"
    assert c.events[-1]["ask_administrator"] is True
    tools, inventory = await connection_tools.issue_connection_tools(c.bound)
    assert not tools and inventory == [("my_sample-mail", False)] and inventory.personal_names == ["my_sample-mail"]


@pytest.mark.asyncio
@pytest.mark.parametrize("withdrawal", ["leave", "disable"])
async def test_departure_or_disabled_sender_stops_cached_tool(instances, installation, tmp_path, monkeypatch, withdrawal):
    import asyncio
    from uuid import uuid4

    import _conversation_people_test_support as people
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import sessionmaker

    from app.connections.store import ConnectionStore
    from app.gateway.auth.account_acts import OPERATOR
    from app.gateway.auth.repositories.sqlite import SQLiteUserRepository
    from app.gateway.storage_spaces import human_lookup
    from deerflow.agent_instances.contract import LeftConversation
    from deerflow.agent_instances.middleware import InstanceAuthorityMiddleware
    from deerflow.mcp.service_connections import get_connection_store, set_connection_store
    from deerflow.persistence.channel_connections.model import ChannelConnectionRow, ChannelOAuthStateRow
    from deerflow.persistence.personal_access_tokens import PersonalAccessTokenRow
    from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow
    from deerflow.persistence.user.access import AccountActRow, AccountReturnedWorkRow, AccountWorkRow, HeldConnectionGrantRow, IdentityHoldRow, RoleLimitRow
    from deerflow.persistence.user.password_link import PasswordLinkRow

    env = installation("sample-mail")
    sender = PrincipalRef("human", str(uuid4()))
    monkeypatch.setattr(people, "BOB", sender)
    case = await people.people_case(instances, monkeypatch, shared_with=(sender, people.CAROL))
    chat = await case.conversation(sender)
    await case.add(sender, chat, people.CAROL)
    bound = replace(await case.authority.execution(actor=sender, thread_id=chat), connection_origin=ConnectionOrigin("message"))
    sf = instances[2]
    url = sf.kw["bind"].url
    if url.get_backend_name() == "postgresql":
        async with sf() as db:
            schema = await db.scalar(text("SELECT current_schema()"))
        engine = create_engine(url.set(drivername="postgresql+psycopg"), connect_args={"options": "-c search_path=" + schema})
    else:
        engine = create_engine(url.set(drivername="sqlite"))
    previous = get_connection_store()
    store = ConnectionStore(sessionmaker(engine), env.store.cipher, env.store.catalog)
    try:
        with store.sessions.begin() as db:
            held = (PersonalAccessTokenRow, IdentityHoldRow, AccountWorkRow, AccountReturnedWorkRow, HeldConnectionGrantRow, ScheduledTaskRow, ChannelConnectionRow, ChannelOAuthStateRow)
            for model in (*held, PasswordLinkRow, AccountActRow, RoleLimitRow, DisabledIdentityRow, ConnectionClientRow, ConnectionServiceRow, ServiceConnectionRow, SynthConnectionGrantRow):
                model.__table__.create(db.connection(), checkfirst=True)
            now = datetime.now(UTC)
            db.add(ConnectionServiceRow(service_id="sample-mail", enabled=True, enabled_by="admin", enabled_at=now))
            id_, _ = ServiceConnectionRepository(db).save_connection(
                service_id="sample-mail",
                issued_hosts=connection_hosts(env.entry),
                scope="personal",
                owner_user_id=sender.subject_id,
                method="sign-in",
                client_id=env.stub.client_id,
                connected_by=sender.subject_id,
                connected_at=now,
                account_label=None,
                scopes_granted=[],
                access_expires_at=None,
                wrap_for_id=lambda id_: (store.cipher.wrap(f"service-connection:{id_}:access", "access-seed"), None),
            )
            db.add(SynthConnectionGrantRow(agent_instance_id=bound.instance.id, connection_id=id_, user_id=sender.subject_id, granted_at=now, choice="with"))
        set_connection_store(store)
        _file(tmp_path, monkeypatch)
        monkeypatch.setattr(connection_tools, "connections_enabled", lambda: True)

        events = []

        class Journal(RunJournal):
            async def record_connection_call(self, changes):
                events.append(changes)

        context = {AGENT_EXECUTION_CONTEXT_KEY: bound, "__run_journal": object.__new__(Journal)}
        monkeypatch.setattr(connection_tools, "_execution_context", lambda: context)
        tools, _ = await connection_tools.issue_connection_tools(bound)
        assert tools
        if withdrawal == "leave":
            assert (await case.leave(sender, chat)).status_code == 204
            refusal, reason = LeftConversation, "not-participant"
        else:
            accounts = SQLiteUserRepository(sf)
            case.agents.directory.human = human_lookup(accounts)
            await accounts.disable_identity(LOCAL_ACCOUNT_ISSUER, sender.subject_id, actor=OPERATOR)
            refusal, reason = connection_tools.ConnectionRefused, "account-off"
        count = len(env.stub.requests)
        tool = tools[0]
        call = {"id": "after", "name": tool.name, "args": {}, "type": "tool_call"}
        with pytest.raises(refusal) as stopped:
            await tool.ainvoke(call)
        assert stopped.value.reason == reason and len(env.stub.requests) == count

        middleware = InstanceAuthorityMiddleware(allowed_tool_names={tool.name}, lead=True)
        request = SimpleNamespace(runtime=SimpleNamespace(context=context), tool=tool, tool_call=call)
        unexpected = AsyncMock(side_effect=AssertionError("A refused call cannot be dispatched"))
        with pytest.raises(refusal) as stopped:
            await middleware.awrap_tool_call(request, unexpected)
        assert stopped.value.reason == reason
        with pytest.raises(refusal) as stopped:
            await asyncio.to_thread(middleware.wrap_tool_call, request, unexpected)
        assert stopped.value.reason == reason
        unexpected.assert_not_called()
        assert len(env.stub.requests) == count
        if withdrawal == "disable":
            assert [(e["outcome"], e["reason"], e["owner_user_id"]) for e in events] == [("refused", "account-off", sender.subject_id)] * 3
    finally:
        set_connection_store(previous)
        engine.dispose()


@pytest.mark.asyncio
async def test_prompt_distinguishes_a_legacy_company_name_from_its_senders_grant(conversation):
    c = conversation
    tools, inventory = await connection_tools.issue_connection_tools(c.bound)
    inventory.append(("my_company", True))
    text = connection_tools.personal_connection_guidance(inventory, "HartMesh", tools)
    assert "my_sample-mail" in text and "my_company" not in text
    assert not connection_tools.personal_connection_guidance(inventory, "HartMesh", [])
    inventory[0] = ("my_sample-mail", False)
    assert "my_sample-mail" in connection_tools.personal_connection_guidance(inventory, "HartMesh", [])


@pytest.mark.asyncio
async def test_grant_withdrawn_during_renewal_blocks_tool_dispatch(conversation):
    import asyncio
    import time

    c = conversation
    tools, _ = await connection_tools.issue_connection_tools(c.bound)
    tool = next(t for t in tools if t.name == "my_sample-mail_read_message")
    with c.env.store.transaction(write=True) as db:
        row = db.get(ServiceConnectionRow, c.ids["ana"])
        row.refresh_token_enc = c.env.store.cipher.wrap(f"service-connection:{row.id}:refresh", "ana-refresh")
        row.access_expires_at = time.time()
    c.env.stub.authority.refresh["ana-refresh"] = Grant(c.env.stub.client_id, c.env.entry.resource)
    c.env.stub.renewal_delay = 0.3
    called = asyncio.create_task(tool.ainvoke({"id": "r", "type": "tool_call", "name": tool.name, "args": {}}))
    async with asyncio.timeout(8):
        while not c.env.stub.bodies("/token"):
            await asyncio.sleep(0.01)
    with c.env.store.transaction(write=True) as db:
        db.delete(db.get(SynthConnectionGrantRow, (c.bound.instance.id, c.ids["ana"])))
    with pytest.raises(connection_tools.ConnectionRefused) as refused:
        await called
    assert refused.value.reason == "not-granted"
    assert not any(b'"tools/call"' in body for body in c.env.stub.bodies("/mcp"))
    assert c.events[-1]["outcome"] == "refused"
