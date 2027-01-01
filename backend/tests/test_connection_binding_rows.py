"""Prove ordering of the credential and its private evidence across independent writers."""

from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from uuid import UUID

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import sessionmaker
from test_service_connection_repository import NOW
from test_service_connection_repository import sessions as sessions

from deerflow.persistence.service_connections.model import ServiceConnectionRow
from deerflow.persistence.service_connections.sql import ServiceConnectionRepository


class Binding:
    """Observe the exact row seen by the repository while it owns the write."""

    def __init__(self, *, service="mail", contradict=False):
        self.service = service
        self.contradict = contradict
        self.calls = []

    def matches(self, service_id, scope, owner_user_id, method, client_origin):
        return (service_id, scope, owner_user_id, method, client_origin) == (self.service, "personal", "ana", "sign-in", "provider")

    def install(self, previous, row_id, sign_in):
        self.calls.append((previous and previous.credential_sign_in, row_id, sign_in))
        return {"stamp": sign_in}

    def renew(self, previous):
        self.calls.append(previous.credential_sign_in)
        return None if self.contradict else previous.account_binding


def _save(session, value, binding=None):
    return ServiceConnectionRepository(session).save_connection(
        service_id="mail",
        scope="personal",
        owner_user_id="ana",
        connected_by="ana",
        connected_at=NOW,
        method="sign-in",
        client_id="client",
        client_origin="provider",
        scopes_granted=[],
        account_label="unchanged",
        access_expires_at=None,
        wrap_for_id=lambda row_id: (f"{row_id}-{value}", None),
        binding=binding,
    )


def _finish(repo, row_id, binding=None):
    return repo.finish_refresh(row_id, "lease", access_token_enc="rotated", refresh_token_enc=None, access_expires_at=None, binding=binding)


def _read(sessions):
    with sessions() as session:
        return session.scalars(sa.select(ServiceConnectionRow)).one()


def test_replacement_without_evidence_and_rollback(sessions):
    with sessions.begin() as session:
        row_id, _ = _save(session, "same", Binding())
    first = _read(sessions)
    assert first.credential_sign_in not in repr(first)
    assert not {"credential_sign_in", "credential_version", "account_binding", "account_label"} & first.to_dict(exclude={"account_label"}).keys()
    with sessions() as session:
        _save(session, "discarded", Binding())
        session.rollback()
    with sessions.begin() as session:
        previous = session.get(ServiceConnectionRow, row_id)
        assert (previous.credential_sign_in, previous.account_binding, previous.access_token_enc) == (first.credential_sign_in, first.account_binding, first.access_token_enc)
        assert _save(session, "same") == (row_id, True)
    current = _read(sessions)
    assert current.credential_sign_in != first.credential_sign_in
    assert UUID(hex=current.credential_sign_in).version == UUID(hex=first.credential_sign_in).version == 4
    assert current.account_binding is None and current.credential_version == current.version == 2
    assert current.access_token_enc == first.access_token_enc


def test_wrong_exchange_scope_never_installs_or_renews(sessions):
    wrong = Binding(service="other")
    with pytest.raises(ValueError), sessions.begin() as session:
        _save(session, "bad", wrong)
    with sessions.begin() as session:
        row_id, replaced = _save(session, "good", Binding())
        assert not replaced
        assert ServiceConnectionRepository(session).claim_refresh(row_id, version=1, lease_owner="lease")
    with pytest.raises(ValueError), sessions.begin() as session:
        _finish(ServiceConnectionRepository(session), row_id, wrong)
    assert not wrong.calls and _read(sessions).version == 1


def test_borrowed_session_compares_the_locked_row_even_if_it_cached_an_older_one(sessions):
    with sessions.begin() as session:
        row_id, _ = _save(session, "initial", Binding())
    with sessions() as borrowed:
        cached = borrowed.get(ServiceConnectionRow, row_id)
        borrowed.commit()
        with sessions.begin() as other:
            _save(other, "intervening", Binding())
        current = _read(sessions)
        assert cached.credential_sign_in != current.credential_sign_in
        binding = Binding()
        with borrowed.begin():
            _save(borrowed, "last", binding)
    assert binding.calls == [(current.credential_sign_in, row_id, _read(sessions).credential_sign_in)]


def test_rotation_preserves_current_proof_until_contradiction(sessions):
    with sessions.begin() as session:
        row_id, _ = _save(session, "initial", Binding())
    first = _read(sessions)
    with sessions.begin() as session:
        repo = ServiceConnectionRepository(session)
        assert repo.rewrap_connection(row_id, version=1, access_token_enc="rewrapped", refresh_token_enc=None)
        assert repo.claim_refresh(row_id, version=2, lease_owner="lease")
        assert _finish(repo, row_id)
        same = Binding()
        assert repo.claim_refresh(row_id, version=3, lease_owner="lease")
        assert _finish(repo, row_id, same)
        assert same.calls == [first.credential_sign_in]
    rotated = _read(sessions)
    assert rotated.credential_version == rotated.version == 4
    assert (rotated.credential_sign_in, rotated.account_binding) == (first.credential_sign_in, first.account_binding)
    with sessions.begin() as session:
        repo = ServiceConnectionRepository(session)
        cached = session.get(ServiceConnectionRow, row_id)
        assert repo.claim_refresh(row_id, version=4, lease_owner="lease")
        assert _finish(repo, row_id, Binding(contradict=True))
        assert cached.credential_sign_in is cached.account_binding is None
    retired = _read(sessions)
    assert retired.credential_sign_in is retired.account_binding is retired.credential_version is None
    assert (retired.state, retired.version, retired.access_token_enc) == ("connected", 5, "rotated")


@pytest.mark.parametrize("stale", [None, 0, 2])
def test_maintenance_cannot_bring_back_outdated_evidence(sessions, stale):
    with sessions.begin() as session:
        row_id, _ = _save(session, "initial", Binding())
        session.execute(sa.update(ServiceConnectionRow).values(credential_version=stale))
    with sessions.begin() as session:
        repo = ServiceConnectionRepository(session)
        assert repo.rewrap_connection(row_id, version=1, access_token_enc="rewrapped", refresh_token_enc=None)
    assert _read(sessions).credential_version is None
    with sessions.begin() as session:
        repo = ServiceConnectionRepository(session)
        session.execute(sa.update(ServiceConnectionRow).values(credential_version=3))
        assert repo.claim_refresh(row_id, version=2, lease_owner="lease")
        late = Binding()
        assert _finish(repo, row_id, late)
    assert _read(sessions).credential_version is None and not late.calls


def _worker_ready(event):
    global _started
    _started = event


def _compete(url, action, row_id):
    engine = sa.create_engine(url)

    @sa.event.listens_for(engine, "before_cursor_execute")
    def started(conn, cursor, statement, parameters, context, many):
        # On PostgreSQL make both first writers actually try INSERT.
        if action != "first" or engine.dialect.name == "sqlite" or statement.startswith("INSERT"):
            _started.set()

    try:
        with sessionmaker(engine).begin() as session:
            binding = Binding()
            if action == "refresh":
                return _finish(ServiceConnectionRepository(session), row_id, binding), binding.calls
            return _save(session, action, binding), binding.calls
    finally:
        engine.dispose()


def test_independent_writers_compare_to_the_committed_predecessor(sessions):
    ctx = get_context("spawn")
    started = ctx.Event()
    url = sessions.kw["bind"].url
    with ProcessPoolExecutor(max_workers=1, mp_context=ctx, initializer=_worker_ready, initargs=(started,)) as worker:

        def compete(action, row_id):
            started.clear()
            pending = worker.submit(_compete, url, action, row_id)
            assert started.wait(timeout=30)
            return pending

        predecessor = None
        for action in ("first", "replace"):
            binding = Binding()
            with sessions.begin() as session:
                row_id, replaced = _save(session, "parent", binding)
                assert replaced == (predecessor is not None)
                [(_, _, installed)] = binding.calls
                assert binding.calls == [(predecessor, row_id, installed)]
                pending = compete(action, row_id)
            result, calls = pending.result(timeout=30)
            row = _read(sessions)
            assert result == (row.id, True)
            assert calls == [(installed, row_id, row.credential_sign_in)]
            assert row.credential_sign_in != installed
            assert row.id == row_id and row.access_token_enc == f"{row.id}-{action}"
            assert row.account_binding == {"stamp": row.credential_sign_in}
            assert row.credential_version == row.version
            predecessor = row.credential_sign_in

        with sessions.begin() as session:
            assert ServiceConnectionRepository(session).claim_refresh(row.id, version=4, lease_owner="lease")
        with sessions.begin() as session:
            _save(session, "parent", Binding())
            late = compete("refresh", row.id)
        assert late.result(timeout=30) == (False, [])
        replacement = _read(sessions)
        assert replacement.access_token_enc == f"{row.id}-parent"
        assert replacement.account_binding == {"stamp": replacement.credential_sign_in}
        assert replacement.credential_sign_in != row.credential_sign_in

        with sessions.begin() as session:
            session.execute(sa.delete(ServiceConnectionRow))
            new = compete("disconnect", row.id)
        result, calls = new.result(timeout=30)
        recreated = _read(sessions)
        assert result == (recreated.id, False) and recreated.id != row.id
        assert calls == [(None, recreated.id, recreated.credential_sign_in)]
        assert recreated.access_token_enc == f"{recreated.id}-disconnect"
