"""Credential exchanges through the Gateway and the ordinary runtime, with local services."""

import asyncio
import json
import logging
from dataclasses import replace
from secrets import token_bytes

import pytest
from _recovery_fields import arguments, pack
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from support.action_receiver import Caller, Case, Receiver, question
from support.provider_app import ADMINISTRATOR, MEMBER, NOW
from support.provider_app_company import BOTH_DATABASES
from support.provider_app_company import company as company
from support.provider_app_company import database as database
from support.sign_in_service_stub import until

from app.connections import probes, sign_in
from app.connections.store import ConnectionRefusal
from app.gateway.account_export import service_questions_export_document
from deerflow.mcp import service_connections, service_credentials
from deerflow.mcp.account_continuity import Contract, Identity, Source, current
from deerflow.mcp.tool_call import ToolCall
from deerflow.mcp.tool_descriptions import parse_descriptions
from deerflow.persistence.service_connections.model import ServiceConnectionRow, ServiceSignInRow
from deerflow.persistence.service_questions.model import ServiceQuestionRow
from deerflow.persistence.user.model import UserRow

pytestmark = pytest.mark.asyncio
ORGANISATION = "private-customer-63792"
ACCOUNT = "private-workspace-47221"


class LocalAdapter:
    """The loopback service records the effective account of each successful exchange once."""

    def __init__(self, here, monkeypatch, origin):
        entry = here.service.catalog.entry(here.slug, origin)
        self.account = ACCOUNT
        self.receipts = {}
        self.exchanges = set()
        contract = Contract(entry.id, entry.mcp_url, "workspace", "revision-one")
        here.service.store.identity_source = Source(token_bytes(32), {entry.id: contract}.get, lambda candidate: candidate == contract, self.attest)

        if here.vendor.typed_key:
            listing = service_connections._list_tools

            async def probe(definition, headers):
                exchange = probes.key_exchange.get()
                result = await listing(definition, headers)
                if exchange and definition.store_for_use() is here.service.store and definition.url == entry.mcp_url:
                    self.receipts[exchange] = self.account
                return result

            monkeypatch.setattr(service_connections, "_list_tools", probe)
        else:
            endpoint = here.signer if origin == "provider" else here.vendor
            issue = endpoint._issue

            def grant(*args, **kwargs):
                reply = issue(*args, **kwargs)
                self.receipts[reply.body["access_token"]] = self.account
                return reply

            monkeypatch.setattr(endpoint, "_issue", grant)

    def attest(self, contract, context, material):
        account = self.receipts.pop(material.get("access_token", context.exchange))
        self.exchanges.add(context.exchange)
        return Identity(context, ORGANISATION, account) if account else None


def _binding(here, row):
    entry = here.service.catalog.entry(row.service_id, row.client_origin)
    return current(here.service.store, entry, row)


def _read_access(here, owner):
    definitions = service_connections.stored_definitions(owner_user_id=owner, company=owner is None)
    definition = definitions[("my_" if owner else "") + here.slug]
    return service_credentials._read(definition, None, owner)


@BOTH_DATABASES
@pytest.mark.parametrize("reconnect", [False, True])
async def test_stored_definition_and_review_share_final_admission(company, database, tmp_path, monkeypatch, reconnect):
    instant = sign_in._now()
    monkeypatch.setattr(sign_in, "_now", lambda: instant)
    here = company("moss-crm")
    LocalAdapter(here, monkeypatch, "provider")
    here.vendor.tools = ("send", "inspect", "status")
    entry = here.service.catalog.entry(here.slug, "provider")
    here.service.catalog.descriptions[here.slug] = parse_descriptions(pack(here.slug), here.slug)
    assert await here.connect(MEMBER) == "connected"
    row = here.row(MEMBER)
    binding = _binding(here, row)
    name = "my_" + here.slug
    definition = service_connections.stored_definitions(owner_user_id=MEMBER, company=False)[name]
    found = await service_connections.discover_service_connection(name, expected_definition=definition)
    assert isinstance(found.definition, service_connections.StoredConnectionDefinition)
    assert found.definition.store_for_use() is here.service.store
    [tool] = [item for item in found.tools if item.remote_name == "send"]

    def prepare():
        host = Caller(tmp_path)
        host.company, host.user, host.respondents = False, MEMBER, {MEMBER}
        host.route = replace(host.route, service=entry.id, destination=entry.mcp_url, connection=row.id, account=binding.account)
        host.authority = replace(host.authority, route=host.route, owner=MEMBER, actor=MEMBER, sign_in=row.connected_at.isoformat())
        host.checkpoint = lambda: (found.definition, ToolCall(tool.remote_name, {}, name), tool.args_schema)
        host.warnings = ("approval",)
        case = Case(here.service.store.sessions.kw["bind"], host, Receiver(tmp_path / "receiver.sqlite"), fresh=True)
        # The timestamp alone cannot turn an old host into a protected sender.
        with pytest.raises(ValueError):
            case.reviews.issue()
        host.authority = replace(host.authority, credential_sign_in=binding.sign_in)
        host.account_context = lambda: (here.service.store, entry.model_copy(update={"mcp_url": "https://other.example.test/mcp"}))
        with pytest.raises(ValueError):
            case.reviews.issue()
        host.account_context = lambda: (here.service.store, entry)
        return case

    def exercise(case):
        def approved(work):
            key = case.create(arguments() | {"work": [work]})
            view = case.reviews.view(key)
            assert view["state"] == "review" and view["account"] == binding.account
            case.reviews.answer(key, view["decision"], "approve")
            return key

        key = approved("first")
        assert case.counts() == (0, 0, 0)
        case.receiver.responses = [question()]
        assert case.reviews.send(key) == "service"
        case.reopen()
        case.reviews.answer(key, case.reviews.view(key)["decision"], "ALLOW")
        assert case.counts() == (1, 0, 0)
        assert case.reviews.send(key) == "success" and case.counts() == (1, 1, 1)
        assert case.effects()[0]["args"]["work"] == ["first"]

        key = approved("second")
        submit = case.adapter.submit

        def revoke(exchange, *, before_send):
            here.service.set_enabled(here.slug, False, ADMINISTRATOR)
            return submit(exchange, before_send=before_send)

        case.adapter.submit = revoke
        with pytest.raises(service_connections.ServiceConnectionUnavailable) as refusal:
            case.reviews.send(key)
        assert refusal.value.reason == "switched-off"
        assert case.counts() == (1, 1, 1)

    async def operation(headers):
        assert headers == {"Authorization": "Bearer " + here.tokens(MEMBER)[0]}
        await asyncio.to_thread(exercise, case)

    async def original(headers):
        nonlocal binding, case
        assert headers == {"Authorization": "Bearer " + here.tokens(MEMBER)[0]}
        if reconnect:
            assert await here.connect(MEMBER) == "reconnected"
            saved = here.row(MEMBER)
            assert (saved.id, saved.connected_at) == (row.id, row.connected_at)
            assert saved.credential_sign_in != binding.sign_in
            binding = _binding(here, saved)
            assert headers != {"Authorization": "Bearer " + here.tokens(MEMBER)[0]}
        case = await asyncio.to_thread(prepare)
        if reconnect:
            with pytest.raises(ValueError):
                await asyncio.to_thread(case.reviews.issue)
            assert case.counts() == (0, 0, 0)
        else:
            await operation(headers)

    # Keep a nested transaction waiting on its own connection row from blocking the suite.
    @event.listens_for(database, "begin")
    def bound_wait(connection):
        connection.exec_driver_sql("PRAGMA busy_timeout=500" if connection.dialect.name == "sqlite" else "SET LOCAL lock_timeout='500ms'")

    case = None
    await service_credentials.authorized_operation(found.definition, original, tool="send", user_id=MEMBER)
    assert service_credentials._selected_sign_in.get() is None
    if reconnect:
        await service_credentials.authorized_operation(found.definition, operation, tool="send", user_id=MEMBER)
        assert service_credentials._selected_sign_in.get() is None


def _private(here, row, caplog, *outputs):
    binding = _binding(here, row)
    public = json.dumps([here.view(MEMBER), here.view(ADMINISTRATOR), here.service.services(), here.service.status(), here.service.pack(), *outputs], default=str)
    with here.sessions() as session:
        stored = json.dumps([dict(saved) for model in (ServiceConnectionRow, ServiceSignInRow) for saved in session.execute(select(model.__table__)).mappings()], default=str)
    access, refresh = here.tokens(row.owner_user_id)
    for marker in (ORGANISATION, ACCOUNT, json.loads(access)["token"] if row.method == "key" else access, refresh):
        if marker:
            assert marker not in stored and marker not in public and marker not in caplog.text
    for marker in (row.credential_sign_in, binding.period, binding.account):
        assert marker and marker not in public and marker not in caplog.text


@BOTH_DATABASES
@pytest.mark.parametrize("origin", ["own", "provider"])
@pytest.mark.parametrize("scope,actor,owner", [("company", ADMINISTRATOR, None), ("personal", MEMBER, MEMBER)])
async def test_authenticated_exchange_reconnect_and_refresh(company, origin, scope, actor, owner, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    instant = sign_in._now()
    monkeypatch.setattr(sign_in, "_now", lambda: instant)
    here = company(own=origin == "own")
    adapter = LocalAdapter(here, monkeypatch, origin)
    assert await here.connect(actor, scope=scope) == "connected"
    first = here.row(owner)
    binding = _binding(here, first)
    assert first.client_origin == origin and binding and not adapter.receipts
    _private(here, first, caplog)

    # A failed exchange changes neither the credential nor its binding.
    back = await here.browse(await here.begin(actor, scope=scope))
    await here.come_back(actor, {**back, "code": "bad-code"})
    failure = await here.outcome(actor)
    assert failure["outcome"] == "exchange-failed"
    saved = here.row(owner)
    assert (saved.credential_sign_in, saved.version, saved.access_token_enc) == (first.credential_sign_in, first.version, first.access_token_enc)
    assert _binding(here, saved) == binding
    _private(here, saved, caplog, failure)

    adapter.account = None
    here.end_access(owner)
    assert await here.call(owner) is None
    renewed = here.row(owner)
    assert renewed.credential_sign_in == first.credential_sign_in and renewed.access_token_enc != first.access_token_enc
    assert _binding(here, renewed) == binding and not adapter.receipts

    adapter.account = ACCOUNT
    here.vendor.account_email = here.signer.person["email"] = "renamed@example.test"
    assert await here.connect(actor, scope=scope) == "reconnected"
    again = here.row(owner)
    assert (again.id, again.connected_at) == (first.id, first.connected_at)
    assert again.credential_sign_in != first.credential_sign_in
    assert _read_access(here, owner).credential_sign_in == again.credential_sign_in
    assert again.account_label != first.account_label and again.choice == first.choice
    assert _binding(here, again).period == binding.period
    _private(here, again, caplog)

    # A different effective account on renewal invalidates protected use only.
    adapter.account = "another-workspace"
    here.end_access(owner)
    assert await here.call(owner) is None
    changed = here.row(owner)
    assert changed.state == "connected" and changed.choice == first.choice and not adapter.receipts
    assert _binding(here, changed) is _read_access(here, owner).credential_sign_in is None
    assert len(adapter.exchanges) == 4
    await here.disconnect(actor, scope=scope)
    assert here.row(owner) is None


@BOTH_DATABASES
async def test_delayed_refresh_evidence_cannot_replace_the_winning_sign_in(company, monkeypatch):
    here = company()
    adapter = LocalAdapter(here, monkeypatch, "provider")
    assert await here.connect(MEMBER) == "connected"
    tool = await here.tool(MEMBER)
    here.end_access(MEMBER)
    with here.signer.holding("refresh_token") as renewal:
        pending = asyncio.create_task(here.use(tool, MEMBER))
        await until(renewal.reached.is_set)
        adapter.account = "new-workspace"
        assert await here.connect(MEMBER) == "reconnected"
        winner = here.row(MEMBER)
        adapter.account = ACCOUNT
    assert await pending is None and not adapter.receipts
    saved = here.row(MEMBER)
    assert saved.access_token_enc == winner.access_token_enc
    assert _binding(here, saved) == _binding(here, winner) is not None


@BOTH_DATABASES
async def test_identical_company_keys_have_independent_overlapping_probes(company, monkeypatch):
    here = company("hazel-pay")
    here.service.set_enabled(here.slug, True, ADMINISTRATOR)
    adapter = LocalAdapter(here, monkeypatch, "own")

    async def replace_key():
        return await probes.put_key(here.service, here.slug, ADMINISTRATOR, {"token": here.vendor.key})

    await replace_key()
    original = _binding(here, here.row())
    checked, release = asyncio.Event(), asyncio.Event()
    probe = probes.probe_service_key

    async def pause_first(*args, **kwargs):
        result = await probe(*args, **kwargs)
        if not checked.is_set():
            checked.set()
            await release.wait()
        return result

    monkeypatch.setattr(probes, "probe_service_key", pause_first)
    pending = asyncio.create_task(replace_key())
    try:
        await asyncio.wait_for(checked.wait(), 10)
        adapter.account = "different-workspace"
        await replace_key()
        intermediate = _binding(here, here.row())
        assert intermediate.account != original.account
    finally:
        release.set()
        await pending
    winner = _binding(here, here.row())
    assert winner and winner.account == original.account
    assert len({original.period, intermediate.period, winner.period}) == 3
    assert len(adapter.exchanges) == 3 and not adapter.receipts
    assert probes.key_exchange.get() is None
    assert all(exchange not in repr(here.vendor.requests) for exchange in adapter.exchanges)


@BOTH_DATABASES
async def test_replacing_a_checked_company_key(company, monkeypatch, caplog):
    here = company("hazel-pay")
    here.service.set_enabled(here.slug, True, ADMINISTRATOR)
    adapter = LocalAdapter(here, monkeypatch, "own")

    async def replace(token, actor=ADMINISTRATOR):
        return await probes.put_key(here.service, here.slug, actor, {"token": token})

    first_view = await replace(here.vendor.key)
    first = here.row()
    binding = _binding(here, first)
    assert binding and first_view["state"] == "connected"
    with pytest.raises(ConnectionRefusal) as refused:
        await replace("unaccepted-private-value")
    assert refused.value.reason == "service-refused"
    assert probes.key_exchange.get() is None
    assert "unaccepted-private-value" not in str(refused.value) + caplog.text
    assert here.row().credential_sign_in == first.credential_sign_in
    _private(here, first, caplog, first_view, str(refused.value))

    with here.sessions.begin() as session:
        session.get(UserRow, MEMBER).system_role = "admin"
    here.vendor.key = "next-private-value"
    await replace(here.vendor.key, MEMBER)
    second = here.row()
    assert second.connected_by == MEMBER and second.owner_user_id is None
    assert second.id == first.id and second.credential_sign_in != first.credential_sign_in
    assert _binding(here, second).period == binding.period
    _private(here, second, caplog)

    adapter.account = None
    await replace(here.vendor.key)
    unknown = here.row()
    assert unknown.credential_sign_in != second.credential_sign_in and _binding(here, unknown) is None
    adapter.account = ACCOUNT
    await replace(here.vendor.key)
    assert _binding(here, here.row()).period != binding.period and not adapter.receipts
    assert len(adapter.exchanges) == 4


@BOTH_DATABASES
async def test_no_proof_from_an_id_token_or_a_matching_label(company):
    here = company()
    here.signer.person.update(sub=ACCOUNT, org=ORGANISATION)
    assert await here.connect(MEMBER) == "connected"
    first = here.row(MEMBER)
    assert await here.connect(MEMBER) == "reconnected"
    second = here.row(MEMBER)
    assert first.account_label == second.account_label == here.signer.person["email"]
    assert first.credential_sign_in and second.credential_sign_in and first.credential_sign_in != second.credential_sign_in
    assert first.account_binding is second.account_binding is None
    assert _binding(here, second) is None


@BOTH_DATABASES
async def test_the_export_of_an_open_service_question_omits_private_binding(company, database, monkeypatch, caplog):
    here = company()
    LocalAdapter(here, monkeypatch, "provider")
    assert await here.connect(MEMBER) == "connected"
    row = here.row(MEMBER)
    binding = _binding(here, row)
    with here.sessions.begin() as session:
        session.add(
            ServiceQuestionRow(
                id="q",
                thread_id="t",
                run_id="r",
                requester_id=MEMBER,
                origin="web",
                server=here.slug,
                service_id=here.slug,
                scope="personal",
                connection_binding=row.credential_sign_in,
                vendor="Fern Mail",
                tool="read",
                remote_tool="read",
                tool_call_id="call",
                arguments={},
                request_state=binding.period,
                form={},
                round=1,
                state="open",
                created_at=NOW,
            )
        )
    url = database.url
    engine = create_async_engine(url.set(drivername="sqlite+aiosqlite") if url.drivername == "sqlite" else url)
    try:
        sessions = async_sessionmaker(engine)
        monkeypatch.setattr("deerflow.persistence.engine.get_session_factory", lambda: sessions)
        [exported] = await service_questions_export_document(MEMBER)
        assert exported["id"] == "q" and "connection_binding" not in exported and "request_state" not in exported
        _private(here, row, caplog, exported)
    finally:
        await engine.dispose()
