"""Verified receiver accounts under a controlled installation."""

import time
from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

import pytest
from support.action_receiver import question
from support.action_receiver import review_case as review_case
from test_action_store import action_engine as action_engine

from deerflow.mcp.account_continuity import Contract, Identity, Source, bind_exchange, current
from deerflow.mcp.action_questions import Reply


def setup():
    entry = SimpleNamespace(id="posts", mcp_url="https://post.test/actions", kinds=SimpleNamespace(company="key"))
    config = SimpleNamespace(contract=Contract(entry.id, entry.mcp_url, "unit", uuid4().hex), enabled=True)
    source = Source(b"local" * 8, lambda service: config.contract, lambda contract: config.enabled, lambda contract, context, material: Identity(context, material["region"], material["account"]))
    store = SimpleNamespace(identity_source=source, catalog=SimpleNamespace(entry=lambda *args: entry))
    return store, entry, config


def trial(store, entry, *, org="one", account="north"):
    return bind_exchange(store, entry, scope="company", owner=None, origin="own", method="key", material={"region": org, "account": account}, exchange=uuid4().hex)


def connected(store, entry, previous=None, **kwargs):
    event = trial(store, entry, **kwargs)
    sign_in = uuid4().hex
    proof = event.install(previous, "link", sign_in)
    return SimpleNamespace(service_id=entry.id, id="link", owner_user_id=None, scope="company", method="key", client_origin="own", credential_sign_in=sign_in, account_binding=proof, credential_version=1, version=1, state="connected")


def test_reconnection():
    s, e, config = setup()
    a = connected(s, e)
    b = connected(s, e, a)
    before, after = current(s, e, a), current(s, e, b)
    assert before.sign_in != after.sign_in and before.period == after.period and before.account == after.account
    assert "north" not in repr(b.account_binding)
    contract = config.contract
    config.contract = None
    assert current(s, e, b) is None
    config.contract = replace(contract, revision=uuid4().hex)
    assert current(s, e, b) is None
    c = connected(s, e, b)
    assert current(s, e, c).period != before.period
    c.version += 1
    assert current(s, e, c) is None


@pytest.mark.parametrize("account", [None, False, "", ["first", "second"], " two", 1.0])
def test_incomplete_identity(account):
    s, e, _ = setup()
    a = connected(s, e)
    assert current(s, e, connected(s, e, a, account=account)) is None


@pytest.mark.parametrize("other", [False, True])
def test_same_time_same_identity_replaces_only_sign_in(review_case, other):
    from support.account_cases import Accounts

    c = review_case
    a = Accounts(c, personal=True, other=other)
    old = a.current()
    key = c.create(a.args if other else None)
    c.receiver.responses = [question()]
    r = c.reviews
    r.send(key)
    token = r.view(key)["decision"]
    r.answer(key, token, "ALLOW")
    assert a.save(label="renamed") == "same"
    new = a.current()
    assert new.period == old.period and new.sign_in != old.sign_in
    with pytest.raises(ValueError):
        c.reviews.send(key)
    with pytest.raises(ValueError):
        r.view(key)
    assert c.counts() == (1, 0, 0)


def test_proof_is_for_one_exchange_and_one_use():
    s, e, config = setup()
    a = connected(s, e)
    b = trial(s, e)
    assert not b.matches(e.id, "personal", "owner", "key", "own")
    b.install(a, a.id, uuid4().hex)
    with pytest.raises(ValueError):
        b.install(a, a.id, uuid4().hex)
    old = []

    def replay(contract, context, material):
        if not old:
            old.append(Identity(context, "first", "user"))
        return old[0]

    s.identity_source = replace(s.identity_source, attest=replay)
    a = connected(s, e)
    assert current(s, e, a)
    assert current(s, e, connected(s, e, a)) is None
    s.identity_source = replace(s.identity_source, qualify=lambda service: None)
    assert current(s, e, a) is None
    assert trial(s, e) is None


def test_distinct_bindings_and_renewal_lease():
    s, e, config = setup()
    a = connected(s, e)
    assert current(s, e, SimpleNamespace(**(vars(a) | {"id": "other"}))) is None
    config.enabled = False
    assert current(s, e, a) is None
    config.enabled = True
    config.contract = replace(config.contract, destination="https://elsewhere.test")
    assert current(s, e, a) is None
    config.contract = replace(config.contract, destination=e.mcp_url)
    a.refresh_lease_owner = "next"
    with pytest.raises(ValueError):
        trial(s, e).renew(a)

    def renewal():
        return bind_exchange(s, e, scope="company", owner=None, origin="own", method="key", material={"region": "one", "account": "north"}, exchange="previous", renewing=True)

    with pytest.raises(ValueError):
        renewal().renew(a)
    with pytest.raises(ValueError):
        renewal().install(a, a.id, uuid4().hex)


def test_qualification_stops_comparison():
    s, e, _ = setup()
    a = connected(s, e)

    def broken(service):
        raise RuntimeError

    pending = trial(s, e)
    s.identity_source = replace(s.identity_source, qualify=broken)
    assert current(s, e, a) is None
    assert not pending.install(a, a.id, uuid4().hex)
    assert trial(s, e) is None


def _renew(a, identity=None):
    from sqlalchemy.orm import Session

    from deerflow.persistence.service_connections.model import ServiceConnectionRow
    from deerflow.persistence.service_connections.sql import ServiceConnectionRepository

    lease = uuid4().hex
    with Session(a.case.engine) as db, db.begin():
        repo = ServiceConnectionRepository(db)
        row = db.get(ServiceConnectionRow, a.connection)
        assert repo.claim_refresh(row.id, version=row.version, lease_owner=lease)
        event = bind_exchange(a.store, a.entry, scope=a.scope, owner=a.owner, origin="own", method=a.method, material=identity, exchange=lease, renewing=True)
        assert repo.finish_refresh(row.id, lease, access_token_enc="rotated", refresh_token_enc=None, access_expires_at=None, binding=event)
    a.reopen()


@pytest.mark.parametrize("identity", [None, ("one", "a"), ("two", "a")])
def test_renewal_verification(review_case, identity):
    from support.account_cases import Accounts

    c = review_case
    a = Accounts(c, personal=True, other=True)
    key = c.create(a.args)
    c.receiver.responses = [question()]
    c.reviews.send(key)
    ticket = c.reviews.view(key)["decision"]
    original = a.current()
    _renew(a, identity)
    assert c.counts() == (1, 0, 0)
    if identity == ("two", "a"):
        assert not a.current()
        with pytest.raises(ValueError):
            c.reviews.answer(key, ticket, "ALLOW")
        assert c.counts() == (1, 0, 0)
    else:
        assert original == a.current()
        c.reviews.answer(key, ticket, "ALLOW")
        assert c.reviews.send(key) == "success"
        assert c.counts() == (1, 1, 1)


def test_interrupted_review_with_a_different_sender(review_case):
    from _recovery_fields import arguments
    from support.account_cases import Accounts

    c = review_case
    a = Accounts(c)
    key = c.create()
    c.receiver.responses = [question()]
    c.reviews.send(key)
    v = c.reviews.view(key)
    assert a.save("b") == "different"
    r = c.reopen()
    r.change_sender(key)
    r.replace(key, arguments(), time.time() + 600)
    assert r.view(key)["deadline"] == v["deadline"]
    assert r.view(key)["state"] == "review"
    with pytest.raises(ValueError):
        r.answer(key, v["decision"], "ALLOW")
    r.answer(key, r.view(key)["decision"], "approve")
    assert r.send(key) == "success"
    assert c.counts() == (2, 0, 1)


def test_restart_draft_and_uncertain_submission(review_case):
    from _attachment_fields import inline
    from _recovery_fields import arguments
    from support.account_cases import Accounts

    from deerflow.mcp.protected_calls import Receipt

    c = review_case
    a = Accounts(c, personal=True)
    r = c.reviews
    flow = c.host.open()
    item = flow.local("note")
    args = arguments(inline(item.content))
    grant = flow.prepare("first", args, [item], time.time() + 600)
    ready = c.create(args, draft=grant)
    lost = c.create()
    c.receiver.responses = [Reply("lost")]
    assert r.send(lost) == "unknown"
    assert a.save() == "same"
    c.engine.dispose()
    r = c.reopen()
    c.host.reference = lambda route, attempt, digest: Receipt(route, attempt, digest, "status")
    for action in [lambda: r.send(ready), lambda: r.send(lost, retry=True), lambda: r.status(lost), lambda: c.create(args, draft=grant)]:
        with pytest.raises(ValueError):
            action()
    assert c.counts() == (1, 0, 0) and not c.host.checks
    fresh = flow.local("note")
    new = c.create(args, draft=flow.prepare("second", args, [fresh], time.time() + 600))
    review = r.view(new)
    assert review["risk"] == "possible"
    r.answer(new, review["decision"], "approve")
    assert r.send(new) == "success"
    assert c.counts() == (2, 0, 1)
    assert r.view(c.create())["risk"] == "possible"


def test_qualification_lapse_without_calls(review_case):
    from support.account_cases import Accounts

    c = review_case
    a = Accounts(c, personal=True)
    old = a.current()
    key = c.create()
    c.receiver.responses = [question()]
    c.reviews.send(key)
    token = c.reviews.view(key)["decision"]
    contract = a.contract
    a.contract = None
    a.contract = replace(contract, revision=uuid4().hex)
    c.engine.dispose()
    r = c.reopen()
    assert not a.current()
    with pytest.raises(ValueError):
        r.answer(key, token, "ALLOW")
    assert a.save() == "unknown"
    assert a.current().period != old.period
    assert c.counts() == (1, 0, 0)


def _change_worker(url, entry, contract, scope, owner, method):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from support.account_cases import NOW, _attest
    from support.action_receiver import SECRET

    from deerflow.persistence.service_connections.sql import ServiceConnectionRepository

    source = Source(SECRET, lambda _: contract, lambda candidate: candidate == contract, _attest)
    store = SimpleNamespace(identity_source=source, catalog=SimpleNamespace(entry=lambda *args: entry))
    engine = create_engine(url)
    try:
        with Session(engine) as db, db.begin():
            event = bind_exchange(store, entry, scope=scope, owner=owner, origin="own", method=method, material=("one", "a"), exchange=uuid4().hex)
            result = ServiceConnectionRepository(db).save_connection(
                service_id=entry.id,
                scope=scope,
                owner_user_id=owner,
                method=method,
                client_id="local",
                connected_by=owner,
                connected_at=NOW,
                account_label="updated",
                scopes_granted=[],
                access_expires_at=None,
                wrap_for_id=lambda _: ("local-new", None),
                binding=event,
            )
            return result, event.comparison
    finally:
        engine.dispose()


def test_proof_cannot_cross_namespaces():
    store, entry, config = setup()
    row = connected(store, entry)
    assert current(store, entry, row)
    assert current(store, entry, SimpleNamespace(**(vars(row) | {"owner_user_id": "someone"}))) is None
    original = config.contract
    config.contract = replace(original, scheme="other")
    assert current(store, entry, row) is None
    entry.id = row.service_id = "other"
    config.contract = replace(original, service=entry.id)
    assert current(store, entry, row) is None


def test_label_edit_is_not_a_new_sign_in(review_case):
    from sqlalchemy.orm import Session
    from support.account_cases import Accounts

    from deerflow.persistence.service_connections.model import ServiceConnectionRow

    case = review_case
    accounts = Accounts(case, personal=True)
    before = accounts.current()
    key = case.create()
    case.receiver.responses = [question()]
    case.reviews.send(key)
    token = case.reviews.view(key)["decision"]
    with Session(case.engine) as db, db.begin():
        db.get(ServiceConnectionRow, accounts.connection).account_label = "renamed"
    accounts.reopen()
    assert before == accounts.current()
    case.reviews.answer(key, token, "ALLOW")
    assert case.reviews.send(key) == "success"
    assert case.counts() == (1, 1, 1)


def test_new_work_after_renewal_and_reconnect(review_case):
    from support.account_cases import Accounts

    from deerflow.mcp.standing_choices import Choices, Limits
    from deerflow.runtime.result_history import Contribution

    case = review_case
    accounts = Accounts(case, personal=True, other=True)
    host = case.host
    choices = Choices(_manage)
    choices.grant(accounts.current(), host.authority, "connection", actor="actor")
    host.reasons = lambda: choices.reasons(accounts.current(), host.authority, limits=Limits(ordinary=frozenset({"reschedule"})), source=Contribution(frozenset(), False), definition={"name": "reschedule", "inputSchema": host.schema})
    _renew(accounts)
    assert accounts.save(label="different name") == "same"
    assert case.counts() == (0, 0, 0)
    assert case.reviews.send(case.create(accounts.args)) == "success"
    assert case.counts() == (1, 0, 1)


def test_temporary_tables_do_not_hide_primary(action_engine):
    if action_engine.dialect.name == "sqlite":
        from deerflow.mcp.action_store import ActionStore

        with action_engine.begin() as db:
            db.exec_driver_sql("CREATE TEMP TABLE local_preview (id INT)")
        store = ActionStore.create(action_engine, "installation", b"local" * 8)
        with store.write() as rows:
            assert not rows["actions"]


def test_borrowed_session_preserves_outer_transaction(action_engine):
    from sqlalchemy.orm import sessionmaker

    from deerflow.mcp.service_credentials import _credential_session

    sessions = sessionmaker(action_engine)
    store = SimpleNamespace(sessions=sessions)
    with action_engine.connect() as db:
        with db.begin():
            db.exec_driver_sql("CREATE TABLE probe (id INT)")
        with db.begin() as outer:
            db.exec_driver_sql("INSERT INTO probe VALUES (1)")
            with _credential_session(store, db) as borrowed:
                assert borrowed.connection() is db
                assert db.exec_driver_sql("SELECT count(*) FROM probe").scalar() == 1
            assert outer.is_active
            outer.rollback()
        assert db.exec_driver_sql("SELECT count(*) FROM probe").scalar() == 0


def test_existing_controlled_issuance(review_case):
    from _recovery_fields import arguments

    c = review_case
    until = time.time() + 300
    identity = c.reviews.issue()
    key = c.reviews.create(identity, arguments(), until)
    with c.store.write() as db:
        db["actions"][key]["signature"] = c.store.seal([arguments(), until, None])
    assert c.reopen().create(identity, arguments(), until) == key


@pytest.mark.parametrize("lapse", [False, True])
def test_separate_worker_reads_current_revision(review_case, tmp_path, lapse):
    import json
    from concurrent.futures import ProcessPoolExecutor
    from dataclasses import asdict
    from multiprocessing import get_context

    from support.account_cases import Accounts

    from deerflow.mcp.standing_choices import Choices

    c = review_case
    a = Accounts(c, personal=True)
    choices = Choices(_manage)
    choices.grant(a.current(), c.host.authority, "connection", actor="actor")
    installed = tmp_path / "settings.json"
    contract = asdict(a.contract)
    installed.write_text(json.dumps({"contract": contract}))
    if lapse:
        installed.write_text(json.dumps({}))
        contract["revision"] = uuid4().hex
    installed.write_text(json.dumps({"contract": contract, "unrelated": True}))
    (tmp_path / "worker").mkdir()
    with ProcessPoolExecutor(1, mp_context=get_context("spawn")) as pool:
        outcome = pool.submit(_verify_permission_worker, c.engine.url, c.receiver, tmp_path / "worker", a.connection, installed, choices).result(timeout=60)
    assert outcome == ("unavailable" if lapse else "success")
    assert c.counts() == (int(not lapse), 0, int(not lapse))


@pytest.mark.parametrize("when", ["answer", "reserved", "departed"])
def test_sign_in_at_transport_boundary(review_case, when, monkeypatch):
    from concurrent.futures import ProcessPoolExecutor
    from multiprocessing import get_context

    from support.account_cases import Accounts

    c = review_case
    a = Accounts(c, personal=True)
    key = c.create()
    c.receiver.responses = [question(), Reply("lost")]
    r = c.reviews
    r.send(key)
    token = r.view(key)["decision"]
    with ProcessPoolExecutor(1, mp_context=get_context("spawn")) as pool:

        def reconnect():
            assert pool.submit(_change_worker, c.engine.url, a.entry, a.contract, a.scope, a.owner, a.method).result(timeout=45) == ((a.connection, True), "same")

        if when == "answer":
            reconnect()
            with pytest.raises(ValueError):
                r.answer(key, token, "ALLOW")
        else:
            r.answer(key, token, "ALLOW")
            submit = c.adapter.submit

            def send(exchange, *, before_send):
                if when == "reserved":
                    reconnect()
                return submit(exchange, before_send=before_send)

            def receiver(exchange):
                reconnect()
                return c.receiver.send(exchange)

            c.adapter.submit = send
            c.adapter._send = receiver
            with pytest.raises(ValueError):
                r.send(key)
    a.reopen()
    now = time.time() + 65
    monkeypatch.setattr(time, "time", lambda: now)
    c.reviews.cleanup()
    assert c.counts() == (1, int(when == "departed"), 0)
    if when == "departed":
        assert c.reviews.view(c.create())["risk"] == "possible"


def _manage(actor, auth, kind):
    return actor == "actor"


def _verify_permission_worker(url, receiver, root, connection, installed, choices):
    import json

    from sqlalchemy import create_engine
    from support.account_cases import Accounts
    from support.action_receiver import Caller, Case

    from deerflow.mcp.standing_choices import Limits
    from deerflow.runtime.result_history import Contribution

    engine = create_engine(url)
    try:
        contract = Contract(**json.loads(installed.read_text())["contract"])
        case = Case(engine, Caller(root), receiver)
        accounts = Accounts(case, personal=True, existing=(connection, contract))
        host = case.host
        host.reasons = lambda: choices.reasons(accounts.current(), host.authority, limits=Limits(ordinary=frozenset({"send"})), source=Contribution(frozenset(), False), definition={"name": "send", "inputSchema": host.schema})
        try:
            key = case.create()
        except ValueError:
            return "unavailable"
        view = case.reviews.view(key)
        return case.reviews.send(key) if view["state"] == "ready" else view["state"]
    finally:
        engine.dispose()
