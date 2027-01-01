"""The current viewer sees a saved switch independently of a recorded call."""

import time
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
import pytest_asyncio
import sqlalchemy as sa
from _recovery_fields import arguments
from sqlalchemy.orm import sessionmaker
from support.account_cases import Accounts
from support.action_receiver import Caller, Case, Receiver, question
from test_agent_instances import instances as instances
from test_agent_work_records import work as work
from test_synth_worker import company as company
from test_work_execution import activation, run_record
from test_work_execution import execution as execution

from app.connections.service import build_service
from app.gateway.auth_disabled import AUTH_SOURCE_SESSION
from app.gateway.authz import AuthContext
from deerflow.agent_instances import connections
from deerflow.config import app_config, synth_start
from deerflow.mcp import service_credentials
from deerflow.mcp.action_questions import Reply
from deerflow.mcp.service_catalog import ServiceCatalog, ServiceEntry
from deerflow.mcp.service_connections import ServiceConnectionUnavailable, set_connection_store
from deerflow.mcp.service_host_binding import connection_hosts
from deerflow.mcp.service_questions import catalogue_account
from deerflow.mcp.tool_descriptions import parse_descriptions
from deerflow.persistence.models.run_event import RunEventRow
from deerflow.persistence.postgres_schema import dsn_with_search_path
from deerflow.persistence.service_connections.model import ConnectionServiceRow, ServiceConnectionRow
from deerflow.persistence.user.model import UserRow
from deerflow.runtime import result_history
from deerflow.scheduler.final_steps import FinalSteps

pytestmark = pytest.mark.asyncio


def catalogue(host):
    route = host.route
    entry = ServiceEntry(
        id=route.service,
        name="Work desk",
        mcp_url=route.destination,
        client_key=route.service,
        description={"en": "Work desk", "zh": "工作台"},
        kinds={"personal": None, "company": "key"},
        key_fields=[dict(name="code", label={"en": "Code", "zh": "代码"}, header="X-Code", prefix="", secret=True)],
        tools={"personal": None, "company": None, "shared_synth": None},
        actions={"critical": [route.tool], "ordinary": ["list"], "sorted": "2026-10-01"},
    )
    catalog = ServiceCatalog([entry], (), verification=True)
    catalog.descriptions[entry.id] = parse_descriptions(host.raw, entry.id)
    return catalog


class Desk:
    def __init__(self, c, local, tmp_path, other):
        self.c = c
        self.host = host = Caller(tmp_path)
        host.user = "alice"
        host.respondents = {"alice"}
        host.authority = replace(host.authority, actor=host.user)
        self.case = Case(local, host, Receiver(tmp_path / "receipts.db"), fresh=True)
        self.accounts = Accounts(self.case, method="key", other=other, provisioned=True)
        self.args = getattr(self.accounts, "args", arguments() | {"text": "Check the proof before printing."})
        FinalSteps.provision(self.case.store)
        self.steps = FinalSteps(self.case.store)
        managed = self.steps.sessions(c.sf.kw["bind"])
        c.sf.configure(sync_session_class=managed.kw["sync_session_class"], info=managed.kw["info"])
        self.raw = {"agentConnections": {"agents": {}}}
        self.service = build_service(SimpleNamespace(), sessions=sessionmaker(local, expire_on_commit=False), catalog=catalogue(host), environ={"HARTMESH_PROVIDER_KEYS_SECRET": "x" * 40}, read_extensions=lambda: self.raw)
        c.app.state.connection_service = self.service
        self.request = SimpleNamespace(state=SimpleNamespace(auth_source=AUTH_SOURCE_SESSION), app=c.app)
        with self.service.store.transaction(write=True) as db:
            for who in ("alice", "bob"):
                user = db.get(UserRow, who)
                if not user:
                    user = UserRow(id=who, email=f"{who}@example.test")
                    db.add(user)
                user.system_role = "admin"
            db.add(ConnectionServiceRow(service_id=host.route.service, enabled=True, enabled_by="alice", enabled_at=datetime.now(UTC)))
        self.viewer("alice")
        self.wrap()
        self.grant(c.instance.id, "with")

    def viewer(self, who):
        self.request.state.user = SimpleNamespace(id=who, system_role="admin", token_version=0)
        self.request.state.auth = AuthContext(self.request.state.user, permissions=["agents:read"])

    def wrap(self):
        with self.service.store.transaction(write=True) as db:
            row = db.get(ServiceConnectionRow, self.accounts.connection)
            row.access_token_enc = self.service.store.cipher.wrap(f"service-connection:{row.id}:key", "synthetic-access")
            row.issued_hosts = connection_hosts(self.service.catalog.entry(row.service_id))

    def grant(self, synth, choice):
        records = self.raw["agentConnections"]["agents"]
        if choice is None:
            records.pop(synth, None)
        else:
            records[synth] = {connections.catalogue_binding(self.accounts.connection): dict(given_by="alice", given_at=datetime.now(UTC).isoformat(), choice=choice)}

    def admit(self):
        server = connections.current_grant(self.c.instance.id, connections.catalogue_binding(self.accounts.connection)).server
        return service_credentials._read(server, self.host.route.tool, "alice")

    async def preview(self, **kwargs):
        from app.connections.usage import company_usage

        return await company_usage(self.request, self.host.route.service, **({"history": self.case.store, "installation": "local"} | kwargs))

    async def direct(self):
        from deerflow.agent_instances.call_origin import assignment_origin

        c = self.c
        scope = await c.service.reserve(execution=c.admitted, work_id=c.other["id"], request=activation(c.admitted, c.other))
        await scope.bind(c.admitted, run_record(c.admitted, scope), c.admitted.thread_incarnation)
        self.scope = scope
        return await assignment_origin(self.case.store, c.admitted, scope)

    def prepare(self, work, review=None, **changes):
        review = review or self.case.reviews
        self.host.authority = replace(self.host.authority, work=work)
        with result_history.bind(work, result_history.History("local")):
            key = review.create(review.issue(), self.args | changes, time.time() + 3600)
        state = review.view(key)
        if state["state"] == "review":
            review.answer(key, state["decision"], "approve")
        return key

    @property
    def direct_task(self):
        return dict(kind="assignment", synth_id=self.c.instance.id, task_id=self.c.other["id"])


@pytest_asyncio.fixture
async def desk(company, tmp_path, request, monkeypatch):
    engine = company.sf.kw["bind"]
    if engine.dialect.name == "sqlite":
        url = engine.url.set(drivername="sqlite")
    else:
        async with engine.connect() as connection:
            schema = await connection.scalar(sa.text("select current_schema()"))
        url = sa.make_url(dsn_with_search_path(engine.url.set(drivername="postgresql").render_as_string(hide_password=False), schema)).set(drivername="postgresql+psycopg")
    local = sa.create_engine(url)
    token = catalogue_account.set(None)
    try:
        for model in (ConnectionServiceRow, RunEventRow):
            model.__table__.create(local, checkfirst=True)
        d = Desk(company, local, tmp_path, getattr(request, "param", False))
        monkeypatch.setattr(synth_start, "SYNTH_START_READY", True)
        monkeypatch.setattr(app_config, "agent_connections_enabled", lambda: True)
        monkeypatch.setattr(connections, "_current", d.service.read_extensions)
        old = set_connection_store(d.service.store)
        try:
            yield d
        finally:
            set_connection_store(old)
    finally:
        catalogue_account.reset(token)
        local.dispose()


@pytest.mark.parametrize("response", ["success", "question", "accepted"])
async def test_proof_dispatch(desk, response):
    d = desk
    instance = d.c.instance
    for choice in ("without", "with"):
        d.grant(instance.id, choice)
        preview = await d.preview()
        assert preview == dict(grants=[dict(synth_id=instance.id, name=instance.name, choice=choice)], next_grant=None, recorded_tasks=[], coverage="examples", private_work_excluded=True)
        assert d.service._synth_counts(SimpleNamespace(id=d.accounts.connection)) == (1, int(choice == "with"))
        if choice == "without":
            with pytest.raises(ServiceConnectionUnavailable):
                d.admit()
        else:
            assert d.admit().id == d.accounts.connection
    work = await d.direct()
    r = d.case.reviews
    key = d.prepare(work)
    r.cancel(key)
    assert not (await d.preview())["recorded_tasks"]
    assert d.case.counts() == (0, 0, 0)

    with d.service.store.transaction(write=True) as db:
        for i, status in enumerate(("sending", "refused", "returned")):
            db.add(
                RunEventRow(thread_id=d.c.admitted.thread_id, run_id=d.scope.run_id, seq=i + 1, category="tool", event_type="connection", event_metadata={"binding": connections.catalogue_binding(d.accounts.connection), "status": status})
            )
    assert not (await d.preview())["recorded_tasks"]
    d.case.receiver.responses = [Reply("lost")]
    assert r.send(d.prepare(work)) == "unknown"
    assert not (await d.preview())["recorded_tasks"]
    assert d.case.counts() == (1, 0, 0)
    d.case.receiver.responses = [question() if response == "question" else Reply(response)]
    key = d.prepare(work, to="reader-two")
    assert r.send(key) == {"question": "service", "success": "success", "accepted": "submitted"}[response]
    assert (await d.preview())["recorded_tasks"] == [d.direct_task]
    if response == "question":
        r.cancel(key)
        assert (await d.preview())["recorded_tasks"] == [d.direct_task]
    assert d.case.counts() == (2, 0, int(response == "success"))


@pytest.mark.parametrize("desk", [True], indirect=True)
async def test_fixture_dates_and_a_single_shift(desk):
    from deerflow.persistence.scheduled_task_details.model import ScheduledTaskDetailsRow, ScheduledTaskPieceRow
    from deerflow.scheduler.final_steps import _record, _steps

    d = desk
    c = d.c
    await c.give(prompt="Reserve the next pitch for the home match")
    parent = dict(kind="schedule", synth_id=c.instance.id, task_id="weekly")
    for i in range(2):
        await c.come_due()
        await c.poll()
        row, piece = (await c.history())[-1]
        origin = d.steps.origin(row.task_id, row.id, row.run_id, "alice")
        review = d.steps.review(origin, d.host, d.case.adapter)
        key = d.prepare(origin.work, review, event=f"match-{i}")
        assert review.send(key) == "success"
        await c.settle()
        await c.poll()
        assert (await d.preview())["recorded_tasks"] == [parent]
        if i == 0:
            d.viewer("bob")
            assert not (await d.preview())["recorded_tasks"]
            await c.write(ScheduledTaskDetailsRow, open_to_everyone=True)
            assert (await d.preview())["recorded_tasks"] == [parent]
            d.viewer("alice")
            await c.write(ScheduledTaskPieceRow, activation_id="not-this-start")
            assert not (await d.preview())["recorded_tasks"]
            await c.write(ScheduledTaskPieceRow, activation_id=piece.activation_id)
            with d.service.store.transaction(write=True) as db:
                original = db.scalar(sa.select(_steps.c.seal).where(_steps.c.id == row.id))
                db.execute(_steps.update().where(_steps.c.id == row.id).values(seal="changed"))
            assert not (await d.preview())["recorded_tasks"]
            with d.service.store.transaction(write=True) as db:
                db.execute(_steps.update().where(_steps.c.id == row.id).values(seal=original))
                step = db.scalar(sa.select(_steps.c.data).where(_steps.c.id == row.id))
                _record(db, d.case.store, row.task_id, row.id, step | {"outcome": "failed"})
            assert not (await d.preview())["recorded_tasks"]
            with d.service.store.transaction(write=True) as db:
                _record(db, d.case.store, row.task_id, row.id, step)
            with d.case.store.write() as rows:
                original = rows["actions"][key]["schedule_epoch"]
                rows["actions"][key]["schedule_epoch"] = "changed"
            assert not (await d.preview())["recorded_tasks"]
            with d.case.store.write() as rows:
                rows["actions"][key]["schedule_epoch"] = original
    assert len(c.launched) == 2
    await c.give(task_id="copy", prompt="Reserve the next pitch for the home match")
    assert (await d.preview())["recorded_tasks"] == [parent]
    direct = await d.direct()
    assert d.case.reviews.send(d.prepare(direct, event="shift")) == "success"
    d.case.reviews.send(d.prepare("chat", event="outside"))
    d.prepare(direct, event="unfinished")
    d.service.catalog._offered[d.host.route.service] = d.service.catalog.entry(d.host.route.service).model_copy(update={"name": "Renamed"})
    assert (await d.preview())["recorded_tasks"] == [d.direct_task, parent]
    d.grant(c.instance.id, None)
    d.accounts.save("new-account", label="New name")
    d.wrap()
    d.case.reopen()
    expected = sorted([parent, d.direct_task], key=lambda row: row["kind"])
    result = await d.preview()
    assert result["grants"] == []
    assert result["recorded_tasks"] == expected
    assert d.case.counts() == (4, 0, 4)
    with d.service.store.transaction(write=True) as db:
        db.delete(db.get(ServiceConnectionRow, d.accounts.connection))
    assert await d.preview() is None
    d.accounts.save("new-account", label="New name")
    d.wrap()
    assert not (await d.preview())["recorded_tasks"]


async def test_closed_work_and_no_access(desk, caplog, monkeypatch):
    from _storage_spaces_test_support import BOB
    from test_agent_instances import create, set_access
    from test_agent_work_records import delegate

    from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER
    from deerflow.persistence.agent_instances.work import AgentWorkRow
    from deerflow.persistence.user.access import DisabledIdentityRow

    d = desk
    c = d.c
    key = d.prepare(await d.direct())
    assert d.case.reviews.send(key) == "success"
    d.viewer("bob")
    visible = await d.preview(limit=1)
    assert visible["recorded_tasks"] == [d.direct_task]
    assert visible["grants"][0]["choice"] == "with"
    agents = c.service.work.agents
    for i in range(2):
        private = await create(agents, name=f"unlisted-{i}", sharing="private")
        d.grant(private.id, "without")
        await delegate(c.service.work, private, open_to_everyone=False)
        assert await d.preview(limit=1) == visible
        d.viewer("alice")
        assert await d.preview(limit=1) == visible
        d.viewer("bob")
    extra = await create(agents, name="unlisted-shared")
    d.grant(extra.id, "without")
    assert d.service._synth_counts(SimpleNamespace(id=d.accounts.connection)) == (2, 1)
    assert await d.preview(limit=1) == visible
    await set_access(c.sf, extra.id, BOB, "shared")
    first = await d.preview(limit=1)
    assert first["next_grant"] == first["grants"][0]["synth_id"]
    second = await d.preview(limit=1, after=first["next_grant"])
    assert second["next_grant"] is None
    assert {row["synth_id"]: row["choice"] for row in first["grants"] + second["grants"]} == {extra.id: "without", c.instance.id: "with"}
    await set_access(c.sf, extra.id, BOB, None)
    assert d.service._synth_counts(SimpleNamespace(id=d.accounts.connection)) == (2, 1)
    await c.write(AgentWorkRow, AgentWorkRow.id == c.other["id"], open_to_everyone=False)
    assert (await d.preview())["recorded_tasks"] == []
    await c.write(AgentWorkRow, AgentWorkRow.id == c.other["id"], open_to_everyone=True)
    d.grant(c.instance.id, None)
    assert not (await d.preview())["recorded_tasks"]
    d.grant(c.instance.id, "with")
    from deerflow.persistence.agent_instances.model import AgentInstanceGrantRow

    original = d.case.store.snapshot

    def withdraw(db):
        rows = original(db)
        with d.service.store.transaction(write=True) as tx:
            tx.delete(tx.get(AgentInstanceGrantRow, (c.instance.id, "bob")))
        return rows

    monkeypatch.setattr(d.case.store, "snapshot", withdraw)
    result = await d.preview()
    assert result["grants"] == result["recorded_tasks"] == []
    assert "unlisted" not in str(result) + caplog.text
    assert private.id not in str(result) + caplog.text
    assert "synthetic-access" not in str(result) + caplog.text
    assert connections.catalogue_binding(d.accounts.connection) not in str(result) + caplog.text
    with d.service.store.transaction(write=True) as db:
        db.get(UserRow, "bob").system_role = "user"
    assert await d.preview() is None
    with d.service.store.transaction(write=True) as db:
        db.get(UserRow, "bob").system_role = "admin"
        db.add(DisabledIdentityRow(subject="bob", issuer=LOCAL_ACCOUNT_ISSUER, disabled_at=datetime.now(UTC)))
    assert await d.preview() is None
    d.viewer("alice")
    d.request.state.auth.permissions.clear()
    assert await d.preview() is None
    d.viewer("alice")
    d.request.state.auth_source = "pat"
    assert await d.preview() is None


async def test_retained_only_and_each_link_required(desk, monkeypatch):
    from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow
    from deerflow.persistence.thread_meta.model import ThreadMetaRow

    d = desk
    c = d.c
    work = await d.direct()
    key = d.prepare(work)
    assert d.case.reviews.send(key) == "success"
    before = await d.preview()
    assert before["recorded_tasks"] == [d.direct_task]
    absent = before | {"recorded_tasks": []}
    assert await d.preview(history=None) == absent
    assert await d.preview(history=SimpleNamespace()) == absent
    assert await d.preview(installation="other") == absent
    with monkeypatch.context() as patch:

        def fail(_db):
            raise OSError("hidden-account-marker")

        patch.setattr(d.case.store, "snapshot", fail)
        assert await d.preview() == absent
    with monkeypatch.context() as patch:
        patch.setattr(d.service, "read_extensions", lambda: {"agentConnections": {"agents": None}})
        assert (await d.preview())["grants"] is None
    with monkeypatch.context() as patch:
        patch.setattr(connections, "catalogue_binding", lambda key: None)
        assert (await d.preview())["grants"] is None
    with monkeypatch.context() as patch:
        patch.setattr(app_config, "agent_connections_enabled", lambda: False)
        assert (await d.preview())["grants"] is None
    grant = d.raw["agentConnections"]["agents"][c.instance.id]
    original = grant.copy()
    binding = connections.catalogue_binding(d.accounts.connection)
    grant[binding] = {"choice": "with"}
    assert (await d.preview())["grants"] is None
    grant.update(original)
    for model, column, wrong, right in ((ThreadMetaRow, "incarnation", "new", c.admitted.thread_incarnation), (AgentWorkAttemptRow, "run_id", "other", d.scope.run_id)):
        await c.write(model, **{column: wrong})
        assert await d.preview() == absent
        await c.write(model, **{column: right})
    for field, wrong in (("origin", "other"), ("key", "another"), ("owner", "other"), ("chain", "other")):
        with d.case.store.write() as rows:
            prior = rows["actions"][key][field]
            rows["actions"][key][field] = wrong
        assert await d.preview() == absent
        with d.case.store.write() as rows:
            rows["actions"][key][field] = prior
    with d.case.store.write() as rows:
        chain = rows["actions"][key]["chain"]
        rows["attempts"][chain]["state"] = "failure"
    assert await d.preview() == absent
    with d.case.store.write() as rows:
        rows["attempts"][chain]["state"] = "success"
    assert await d.preview() == before
    d.case.reviews.cleanup()
    assert await d.preview() == absent


async def test_expired_question_without_effect_is_retained_until_cleanup(desk):
    d = desk
    d.case.receiver.responses = [question()]
    key = d.prepare(await d.direct())
    assert d.case.reviews.send(key) == "service"
    with d.case.store.write() as rows:
        rows["actions"][key]["deadline"] = time.time() - 1
    assert d.case.reviews.view(key)["state"] == "expired"
    assert (await d.preview())["recorded_tasks"] == [d.direct_task]
    d.case.reviews.cleanup()
    assert not (await d.preview())["recorded_tasks"]
    assert d.case.counts() == (1, 0, 0)


async def test_local_departure_without_receipt(desk):
    d = desk
    work = await d.direct()

    class Stopped(BaseException):
        pass

    def stop(exchange):
        raise Stopped

    d.case.adapter._send = stop
    with pytest.raises(Stopped):
        d.case.reviews.send(d.prepare(work))
    assert d.case.counts() == (0, 0, 0)
    assert (await d.preview())["recorded_tasks"] == []


async def test_only_bound_attempts_are_sampled(desk, monkeypatch):
    from app.connections import usage
    from deerflow.persistence.agent_instances.model import AgentConversationRow
    from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkRow
    from deerflow.persistence.thread_meta.model import ThreadMetaRow

    d = desk
    work = await d.direct()
    for i in range(5):
        key = d.prepare(work, to=f"station-{i}")
        assert d.case.reviews.send(key) == "success"
    d.viewer("bob")
    received = d.case.counts()
    assert received == (5, 0, 5)
    engine = d.case.engine
    rows = []
    original = usage.recorded

    def counted(db, store, candidates, *args):
        rows.append(len(candidates))
        return original(db, store, candidates, *args)

    monkeypatch.setattr(usage, "recorded", counted)
    statements = []

    def count(_db, _cursor, statement, *args):
        statements.append(statement)

    async def measure():
        statements.clear()
        sa.event.listen(engine, "before_cursor_execute", count)
        try:
            start = time.perf_counter()
            answer = await d.preview()
            seconds = time.perf_counter() - start
        finally:
            sa.event.remove(engine, "before_cursor_execute", count)
        assert len(statements) <= 20
        assert all(statement.startswith(("SELECT", "BEGIN", "SET TRANSACTION")) and "FOR UPDATE" not in statement and "run_events" not in statement for statement in statements)
        assert sum("mcp_action_history" in statement for statement in statements) == 1
        print(engine.dialect.name, rows[-1], len(statements), round(seconds * 1000, 2))
        return answer

    expected = await measure()
    assert expected["recorded_tasks"] == [d.direct_task]

    def copies(start, opened):
        with d.service.store.transaction(write=True) as db:
            work = db.get(AgentWorkRow, d.c.other["id"])
            attempt = db.get(AgentWorkAttemptRow, d.scope.attempt_id)
            for i in range(start, start + 150):
                ident = f"{i:032x}"
                db.add(
                    AgentWorkRow(
                        id=ident,
                        objective=work.objective,
                        success_criteria="",
                        instance_id=work.instance_id,
                        definition_revision=work.definition_revision,
                        assignment_revision=1,
                        revision=1,
                        creator_id="alice",
                        priority="normal",
                        status="open",
                        review_state="none",
                        review_required=False,
                        open_to_everyone=opened,
                    )
                )
                db.flush()
                db.add(
                    AgentWorkAttemptRow(
                        id=ident,
                        activation_id=ident,
                        work_id=ident,
                        thread_id=ident,
                        run_id=ident,
                        incarnation=ident,
                        instance_generation=1,
                        definition_revision=attempt.definition_revision,
                        assignment_revision=1,
                        requester_id="alice",
                        status="succeeded",
                        request={},
                    )
                )
                db.add(ThreadMetaRow(thread_id=ident, incarnation=ident))
                db.add(AgentConversationRow(instance_id=work.instance_id, thread_id=ident, work_id=ident, creation_id=ident, kind="assignment", requester_id="alice"))

    copies(0, False)
    assert await measure() == expected
    copies(150, True)
    assert (await measure())["recorded_tasks"] == []
    assert rows == [1, 1, usage.MAX_ATTEMPTS]
    assert received == d.case.counts()


@pytest.mark.parametrize("failed_pass", [1, 2])
async def test_missing_attempt_history_preserves_current_grants(desk, monkeypatch, failed_pass):
    from app.connections import usage

    d = desk
    assert d.case.reviews.send(d.prepare(await d.direct())) == "success"
    expected = await d.preview(history=None)
    assert expected["grants"] and not expected["recorded_tasks"]
    calls = []
    original = usage._candidates

    def unavailable(db, actor, accessible):
        calls.append(True)
        if len(calls) == failed_pass:
            db.execute(sa.text("SELECT * FROM absent_attempts"))
        return original(db, actor, accessible)

    monkeypatch.setattr(usage, "_candidates", unavailable)
    assert await d.preview() == expected
    assert len(calls) >= failed_pass


async def test_new_grant_never_borrows_old_sharing(desk, monkeypatch):
    from deerflow.persistence.agent_instances.model import AgentInstanceGrantRow

    d = desk
    d.viewer("bob")
    d.grant(d.c.instance.id, None)
    reads = []
    original = d.service.read_extensions

    def change():
        reads.append(True)
        if len(reads) == 2:
            with d.service.store.transaction(write=True) as db:
                db.delete(db.get(AgentInstanceGrantRow, (d.c.instance.id, "bob")))
            d.grant(d.c.instance.id, "without")
        return original()

    monkeypatch.setattr(d.service, "read_extensions", change)
    result = await d.preview()
    assert len(reads) >= 2 and result["grants"] == []
    assert not result["recorded_tasks"]


@pytest.mark.parametrize("when", ["before", "during"])
async def test_route_permission_changes_without_a_new_session(desk, monkeypatch, when):
    from app.gateway import authz

    d = desk
    assert d.case.reviews.send(d.prepare(await d.direct())) == "success"
    grants = ["agents:read"] if when == "during" else []
    seen = []
    original = d.case.store.snapshot

    async def resolve(user, *, is_internal):
        return list(grants)

    def withdraw(db):
        seen.append(True)
        grants.clear()
        return original(db)

    monkeypatch.setattr(authz, "resolve_route_permissions", resolve)
    monkeypatch.setattr(d.case.store, "snapshot", withdraw)
    assert await d.preview() is None
    assert d.request.state.auth.has_permission("agents", "read")
    assert seen == ([True] if when == "during" else [])


async def test_connection_and_viewer_still_current(desk, monkeypatch):
    d = desk
    key = d.prepare(await d.direct())
    assert d.case.reviews.send(key) == "success"
    original = d.case.store.snapshot

    def end_session(db):
        rows = original(db)
        with d.service.store.transaction(write=True) as tx:
            tx.get(UserRow, "alice").token_version += 1
        return rows

    monkeypatch.setattr(d.case.store, "snapshot", end_session)
    assert await d.preview() is None
    d.request.state.user.token_version += 1

    def replace_connection(db):
        rows = original(db)
        with d.service.store.transaction(write=True) as tx:
            tx.delete(tx.get(ServiceConnectionRow, d.accounts.connection))
        d.accounts.save("a")
        d.wrap()
        return rows

    monkeypatch.setattr(d.case.store, "snapshot", replace_connection)
    assert await d.preview() is None
    monkeypatch.setattr(d.case.store, "snapshot", original)
    current = await d.preview()
    assert current["grants"] == current["recorded_tasks"] == []


async def test_removed_synth_and_unavailable_connection(desk):
    from deerflow.persistence.agent_instances.model import AgentInstanceRow

    d = desk
    key = d.prepare(await d.direct())
    assert d.case.reviews.send(key) == "success"
    await d.c.write(ConnectionServiceRow, enabled=False)
    assert (await d.preview())["recorded_tasks"] == [d.direct_task]
    d.viewer("bob")
    view = await d.preview()
    assert view["recorded_tasks"] == view["grants"] == []
    d.viewer("alice")
    await d.c.write(AgentInstanceRow, status="deleted")
    assert await d.preview() == view


async def test_untrusted_or_failed_replies_have_no_receipt(desk):
    d = desk
    work = await d.direct()
    d.case.receiver.responses = [Reply("unsent"), Reply("question", {}, before_effect=True)]
    assert d.case.reviews.send(d.prepare(work)) == "failed"
    assert d.case.reviews.send(d.prepare(work, to="other")) == "unknown"
    assert not (await d.preview())["recorded_tasks"]
    assert d.case.counts() == (2, 0, 0)
