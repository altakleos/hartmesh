"""Independent database transactions arbitrate connection credentials and sign-in returns."""

import os
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from multiprocessing import get_context
from threading import Barrier
from uuid import uuid4

import pytest
import sqlalchemy as sa
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from deerflow.persistence.postgres_schema import dsn_with_search_path
from deerflow.persistence.service_connections.model import ConnectionClientRow, ServiceConnectionRow, ServiceSignInRow
from deerflow.persistence.service_connections.sql import ServiceConnectionRepository

NOW = datetime(2025, 7, 18, 12, tzinfo=UTC)


@pytest.fixture(params=["sqlite", "postgres"])
def sessions(request, tmp_path):
    """Use real independent connections on both database dialects."""
    schema = None
    if request.param == "sqlite":
        engine = sa.create_engine(f"sqlite:///{tmp_path / 'connections.db'}")
    else:
        uri = os.getenv("TEST_POSTGRES_URI")
        if not uri:
            pytest.skip("requires TEST_POSTGRES_URI")
        schema = "connection_test_" + uuid4().hex
        admin = sa.create_engine(make_url(uri).set(drivername="postgresql+psycopg"))
        try:
            with admin.begin() as conn:
                conn.execute(sa.schema.CreateSchema(schema))
        finally:
            admin.dispose()
        engine = sa.create_engine(make_url(dsn_with_search_path(uri, schema)).set(drivername="postgresql+psycopg"))
    try:
        for model in (ConnectionClientRow, ServiceConnectionRow, ServiceSignInRow):
            model.__table__.create(engine)
        yield sessionmaker(engine, expire_on_commit=False)
    finally:
        if schema is not None:
            with engine.begin() as conn:
                conn.execute(sa.schema.DropSchema(schema, cascade=True))
        engine.dispose()


def _race(*actions):
    start = Barrier(len(actions))

    def worker(action):
        start.wait(timeout=10)
        return action()

    with ThreadPoolExecutor(max_workers=len(actions)) as workers:
        return list(workers.map(worker, actions))


def _save(session, value, *, owner=None, first_wrap=None):
    def wrap(row_id):
        nonlocal first_wrap
        if first_wrap is not None:
            first_wrap.wait(timeout=10)
            first_wrap = None
        return f"access-{row_id}-{value}", f"refresh-{row_id}-{value}"

    return ServiceConnectionRepository(session).save_connection(
        service_id="mail",
        scope="company" if owner is None else "personal",
        owner_user_id=owner,
        connected_by=owner or "administrator",
        connected_at=NOW,
        method="sign-in",
        client_id="client",
        scopes_granted=["read"],
        account_label=value,
        access_expires_at=None,
        first_choice="with" if owner is None else None,
        wrap_for_id=wrap,
    )


@pytest.mark.parametrize("owner", [None, "ana"])
def test_competing_sign_ins_bind_both_credentials_to_the_one_persisted_row(sessions, owner):
    """Concurrent first connections select one stable id, even when a different writer updates it."""

    # PostgreSQL can have two first-time writers observe an empty slot.
    # SQLite takes its single writer reservation before the lookup.
    overlap = Barrier(2) if sessions.kw["bind"].dialect.name == "postgresql" else None

    def connect(value):
        with sessions.begin() as session:
            return _save(session, value, owner=owner, first_wrap=overlap)

    first, second = _race(lambda: connect("first"), lambda: connect("second"))
    assert first[0] == second[0]
    assert {first[1], second[1]} == {True, False}
    with sessions() as session:
        row = session.scalars(sa.select(ServiceConnectionRow)).one()
        assert (row.version, row.id) == (2, first[0])
        assert row.access_token_enc == f"access-{row.id}-{row.account_label}"
        assert row.refresh_token_enc == f"refresh-{row.id}-{row.account_label}"


def test_only_one_peer_claims_refresh_and_reconnect_fences_the_slow_peer(sessions):
    """A stale refresher cannot rotate, release or renew after another token or a disconnect."""
    with sessions.begin() as session:
        row_id, _ = _save(session, "first")

    def claim(holder):
        with sessions.begin() as session:
            return ServiceConnectionRepository(session).claim_refresh(row_id, version=1, lease_owner=holder)

    accepted = _race(lambda: claim("one"), lambda: claim("two"))
    assert sum(accepted) == 1
    winner, loser = ("one", "two") if accepted[0] else ("two", "one")
    with sessions.begin() as session:
        repo = ServiceConnectionRepository(session)
        assert not repo.release_refresh(row_id, loser)
        assert repo.renew_refresh(row_id, winner)
        assert repo.finish_refresh(row_id, winner, access_token_enc="fresh", refresh_token_enc="rotated", access_expires_at=100)
        assert not repo.claim_refresh(row_id, version=1, lease_owner=loser)
        assert repo.claim_refresh(row_id, version=2, lease_owner=winner)
    with sessions.begin() as session:
        assert _save(session, "replacement") == (row_id, True)
    with sessions.begin() as session:
        repo = ServiceConnectionRepository(session)
        assert not repo.finish_refresh(row_id, winner, access_token_enc="stale", refresh_token_enc="stale", access_expires_at=100)
        assert not repo.renew_refresh(row_id, winner)
        assert not repo.release_refresh(row_id, winner)
        assert repo.claim_refresh(row_id, version=3, lease_owner=loser)
        session.delete(session.get(ServiceConnectionRow, row_id))
    with sessions.begin() as session:
        repo = ServiceConnectionRepository(session)
        assert not repo.finish_refresh(row_id, loser, access_token_enc="stale", refresh_token_enc="stale", access_expires_at=None)
        assert not repo.claim_refresh(row_id, version=3, lease_owner=winner)


def test_expired_refresh_lease_and_rewrapping_are_fenced_by_the_row_read(sessions):
    """A new claimant can take an expired lease and stale rotation cannot overwrite a newer credential."""
    with sessions.begin() as session:
        row_id, _ = _save(session, "original")
        repo = ServiceConnectionRepository(session)
        assert repo.claim_refresh(row_id, version=1, lease_owner="old")
        session.execute(sa.update(ServiceConnectionRow).values(refresh_lease_until=0))
        assert not repo.renew_refresh(row_id, "old")
        assert repo.claim_refresh(row_id, version=1, lease_owner="new")
        assert not repo.release_refresh(row_id, "old")
        assert repo.release_refresh(row_id, "new")
        assert repo.rewrap_connection(row_id, version=1, access_token_enc="rewrapped", refresh_token_enc="rewrapped-refresh")
        assert not repo.rewrap_connection(row_id, version=1, access_token_enc="stale", refresh_token_enc=None)
        assert repo.record_success(row_id, NOW)
        assert not repo.record_success(row_id, NOW + timedelta(minutes=5))
        assert repo.record_success(row_id, NOW + timedelta(minutes=6))
    with sessions() as session:
        row = session.get(ServiceConnectionRow, row_id)
        assert (row.access_token_enc, row.refresh_token_enc, row.version) == ("rewrapped", "rewrapped-refresh", 2)


def test_registration_and_invalid_client_reports_retain_the_winning_registration(sessions):
    """Racing registrations converge; a refusal under a retired client cannot mark its replacement."""

    def register(client_id, expected=None):
        with sessions.begin() as session:
            return ServiceConnectionRepository(session).register_client("mail", client_id=client_id, redirect_uri="https://app.example/callback", set_at=NOW, expected_client_id=expected)

    first, second = _race(lambda: register("first"), lambda: register("second"))
    assert first == second and first in ("first", "second")
    with sessions.begin() as session:
        repo = ServiceConnectionRepository(session)
        assert repo.mark_client_refused("mail", first, NOW)
        assert not repo.mark_client_refused("mail", first, NOW + timedelta(minutes=1))
    new, other = _race(lambda: register("new", first), lambda: register("other", first))
    assert new == other and new in ("new", "other")
    with sessions.begin() as session:
        repo = ServiceConnectionRepository(session)
        assert not repo.mark_client_refused("mail", first, NOW)
        row = session.get(ConnectionClientRow, "mail")
        assert (row.client_id, row.source, row.refused_at, row.client_secret_enc, row.set_by) == (new, "registered", None, None, "system:registration")
        row.source = "provided"
        row.client_secret_enc = "stored"
        session.flush()
        assert repo.rewrap_client("mail", expected="stored", ciphertext="rewrapped")
        assert not repo.rewrap_client("mail", expected="stored", ciphertext="stale")


def _pending(state_hash, user="ana"):
    return ServiceSignInRow(
        state_hash=state_hash,
        user_id=user,
        service_id="mail",
        scope="personal",
        client_id="client",
        code_verifier_enc="wrapped",
        return_to="/workspace",
        created_at=NOW,
        expires_at=NOW + timedelta(minutes=15),
    )


def test_only_the_starting_person_can_consume_an_unexpired_state_once(sessions):
    """A concurrent return can exchange once, and the first recorded outcome remains authoritative."""
    with sessions.begin() as session:
        session.add(_pending("state"))
    with sessions.begin() as session:
        repo = ServiceConnectionRepository(session)
        assert not repo.consume_sign_in("state", "ben", NOW)
        assert not repo.consume_sign_in("state", "ana", NOW + timedelta(minutes=15))
        assert not repo.record_outcome("state", "ben", outcome="declined", detail=None, now=NOW)

    def consume():
        with sessions.begin() as session:
            return ServiceConnectionRepository(session).consume_sign_in("state", "ana", NOW)

    assert sorted(_race(consume, consume)) == [False, True]
    with sessions.begin() as session:
        repo = ServiceConnectionRepository(session)
        assert repo.record_outcome("state", "ana", outcome="connected", detail=None, now=NOW)
        assert not repo.record_outcome("state", "ana", outcome="declined", detail=None, now=NOW)


def test_outcome_read_claims_all_unseen_results_only_for_its_reader(sessions):
    """Two tabs cannot display the same result, and earlier and stale outcomes disappear on that read."""
    with sessions.begin() as session:
        for key, user, moment in (("1", "ana", NOW - timedelta(hours=1)), ("2", "ana", NOW - timedelta(minutes=2)), ("3", "ana", NOW), ("4", "ben", NOW)):
            pending = _pending(key, user)
            pending.outcome = "connected" if key != "3" else "reconnected"
            pending.outcome_at = moment
            session.add(pending)

    def read(user):
        with sessions.begin() as session:
            return ServiceConnectionRepository(session).take_outcome(user, NOW)

    answers = _race(lambda: read("ana"), lambda: read("ana"))
    assert answers.count(None) == 1
    assert next(result for result in answers if result is not None)["outcome"] == "reconnected"
    assert read("ben")["outcome"] == "connected"
    with sessions.begin() as session:
        pending = _pending("5")
        pending.outcome, pending.outcome_at = "connected", NOW - timedelta(hours=1)
        session.add(pending)
    assert read("ana") is None
    with sessions() as session:
        assert session.get(ServiceSignInRow, "5").outcome_seen_at is not None


def test_connection_mutations_can_be_rolled_back_in_the_callers_transaction(sessions):
    """Compound cleanup and credential writes can join another operation's transaction."""
    with sessions() as session:
        _save(session, "discard")
        session.rollback()
    with sessions() as session:
        assert session.scalars(sa.select(ServiceConnectionRow)).all() == []


def _claim_from_worker(url, row_id, holder):
    engine = sa.create_engine(url)
    try:
        with sessionmaker(engine).begin() as session:
            return ServiceConnectionRepository(session).claim_refresh(row_id, version=1, lease_owner=holder)
    finally:
        engine.dispose()


def test_a_second_process_cannot_claim_the_live_refresh_lease(sessions):
    """Processes with independent engines observe the same live lease on the database row."""
    with sessions.begin() as session:
        row_id, _ = _save(session, "initial")
        url = session.get_bind().url
    with ProcessPoolExecutor(max_workers=1, mp_context=get_context("spawn")) as pool:
        assert pool.submit(_claim_from_worker, url, row_id, "child").result(timeout=30)
        with sessions.begin() as session:
            assert not ServiceConnectionRepository(session).claim_refresh(row_id, version=1, lease_owner="parent")
