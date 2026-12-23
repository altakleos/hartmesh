"""What an administrator chose and the sign-in service said about an app, written by several at once.

The order is always the person, then the client, then the connection.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta, timezone
from threading import Event

import pytest
import sqlalchemy as sa
from test_service_connection_repository import NOW, _pending, _race
from test_service_connection_repository import sessions as sessions

from app.connections.authority import hold_person
from deerflow.persistence.service_connections.model import ProviderAppRow, ServiceConnectionRow, ServiceSignInRow
from deerflow.persistence.service_connections.sql import ServiceConnectionRepository

LATER = NOW + timedelta(minutes=5)


@pytest.fixture
def apps(sessions):
    ProviderAppRow.__table__.create(sessions.kw["bind"])
    return sessions


def _write(sessions, operation, *args, **kwargs):
    with sessions.begin() as session:
        return getattr(ServiceConnectionRepository(session), operation)(*args, **kwargs)


def _app(sessions, app="fennel"):
    with sessions() as session:
        row = ServiceConnectionRepository(session).provider_app(app)
        return row and {column.name: getattr(row, column.name).replace(tzinfo=NOW.tzinfo) if column.name.endswith("_at") and getattr(row, column.name) else getattr(row, column.name) for column in row.__table__.columns}


def _save(session, *, owner="ana", **changes):
    return ServiceConnectionRepository(session).save_connection(
        **{
            "service_id": "mail",
            "scope": "personal",
            "owner_user_id": owner,
            "connected_by": owner,
            "connected_at": NOW,
            "method": "sign-in",
            "client_id": "client",
            "scopes_granted": [],
            "account_label": None,
            "access_expires_at": None,
            "wrap_for_id": lambda row_id: ("access", "renewal"),
            **changes,
        }
    )


def test_a_choice_and_a_decision_hold_with_who_made_them_and_when(apps):
    assert _app(apps) is None
    assert _write(apps, "choose_app", "fennel", "provider", "dora", NOW)
    assert not _write(apps, "choose_app", "fennel", "provider", "ben", LATER), "The same choice again changes nothing."
    # Nobody allowed anything yet, so there is nothing to take back.
    assert not _write(apps, "allow_private_accounts", "fennel", False, "ben", NOW)
    assert not _write(apps, "allow_private_accounts", "moss", False, "ben", NOW)
    nothing = {"private_allowed": False, "private_by": None, "private_at": None, "state": "open", "state_at": None}
    assert _app(apps) == {"app": "fennel", "in_use": "provider", "in_use_by": "dora", "in_use_at": NOW, **nothing}
    assert _app(apps, "moss") is None
    assert _write(apps, "allow_private_accounts", "fennel", True, "dora", NOW)
    assert not _write(apps, "allow_private_accounts", "fennel", True, "ben", LATER)
    assert _write(apps, "allow_private_accounts", "fennel", False, "ben", LATER)
    assert _write(apps, "choose_app", "fennel", "own", "ben", LATER)
    assert _app(apps) == {"app": "fennel", "in_use": "own", "in_use_by": "ben", "in_use_at": LATER, "private_allowed": False, "private_by": "ben", "private_at": LATER, "state": "open", "state_at": None}


def test_the_word_of_an_older_question_never_replaces_a_newer_one(apps):
    assert _write(apps, "record_app_state", "fennel", "stopped", NOW)
    # An answer that confirms the word still makes every earlier question old.
    assert _write(apps, "record_app_state", "fennel", "stopped", LATER)
    assert not _write(apps, "record_app_state", "fennel", "ended", NOW + timedelta(minutes=1))
    assert not _write(apps, "record_app_state", "fennel", "ended", LATER)
    # The moment decides and not how its zone writes it.
    west = (LATER + timedelta(seconds=1)).astimezone(timezone(timedelta(hours=-8)))
    assert _write(apps, "record_app_state", "fennel", "open", west)
    assert not _write(apps, "record_app_state", "fennel", "ended", LATER)
    row = _app(apps)
    assert (row["state"], row["state_at"]) == ("open", LATER + timedelta(seconds=1))
    assert (row["in_use"], row["private_allowed"]) == (None, False)


def test_a_word_from_before_the_clock_was_put_back_gives_way_to_the_next(apps):
    now = datetime.now(UTC)
    assert _write(apps, "record_app_state", "fennel", "ended", now + timedelta(days=400))
    assert _write(apps, "record_app_state", "fennel", "open", now)
    assert (_app(apps)["state"], _app(apps)["state_at"]) == ("open", now)
    assert not _write(apps, "record_app_state", "fennel", "ended", now - timedelta(seconds=1))


def test_a_clock_that_is_a_little_ahead_does_not_let_an_older_answer_in(apps):
    """Another process of the Gateway asked later, and its clock is some seconds ahead of this one."""
    now = datetime.now(UTC)
    assert _write(apps, "record_app_state", "fennel", "stopped", now + timedelta(seconds=30))
    assert _write(apps, "asked_since", now)
    assert not _write(apps, "record_app_state", "fennel", "open", now)
    assert _app(apps)["state"] == "stopped"


def test_two_answers_at_once_leave_the_newer(apps):
    for app in ("fennel", "moss", "reed", "larch"):
        _race(lambda: _write(apps, "record_app_state", app, "ended", NOW), lambda: _write(apps, "record_app_state", app, "open", LATER))
        assert (_app(apps, app)["state"], _app(apps, app)["state_at"]) == ("open", LATER)


def test_first_choices_at_once_make_one_row_and_one_of_them_holds(apps):
    changed = _race(
        lambda: _write(apps, "choose_app", "fennel", "provider", "dora", NOW),
        lambda: _write(apps, "choose_app", "fennel", "own", "ben", NOW),
        lambda: _write(apps, "allow_private_accounts", "fennel", True, "ana", NOW),
        lambda: _write(apps, "record_app_state", "fennel", "stopped", NOW),
    )
    assert changed == [True] * 4
    row = _app(apps)
    assert (row["in_use"], row["in_use_by"]) in {("provider", "dora"), ("own", "ben")}
    assert (row["private_allowed"], row["private_by"], row["state"]) == (True, "ana", "stopped")


def _postgres(sessions):
    if sessions.kw["bind"].dialect.name != "postgresql":
        pytest.skip("SQLite has one writer at a time")


def _waits(sessions, count=1):
    """Until ``count`` transactions wait for an advisory lock."""
    query = sa.text("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted AND database = (SELECT oid FROM pg_database WHERE datname = current_database())")
    pause = Event()
    for _ in range(500):
        with sessions() as session:
            if session.scalar(query) >= count:
                return
        pause.wait(0.02)
    raise AssertionError("Nobody waits for the client")


def test_a_client_is_held_before_it_has_a_row_and_holds_no_other(apps):
    _postgres(apps)
    with ThreadPoolExecutor(1) as worker:
        with apps.begin() as session:
            ServiceConnectionRepository(session).hold_client("fennel")
            assert _write(apps, "choose_app", "moss", "own", "dora", NOW)
            waiting = worker.submit(_write, apps, "choose_app", "fennel", "own", "dora", NOW)
            _waits(apps)
            assert not waiting.done()
        assert waiting.result(timeout=10)


@pytest.mark.parametrize("first", ["the sign-in", "the switch"])
def test_a_finishing_sign_in_and_the_switch_for_private_accounts_come_one_after_the_other(apps, first):
    """Both hold the client, so the sign-in never saves by a decision that is already gone."""
    _postgres(apps)
    _write(apps, "allow_private_accounts", "fennel", True, "dora", NOW)
    holding, go_on = Event(), Event()

    def sign_in(leading):
        with apps.begin() as session:
            repo = ServiceConnectionRepository(session)
            hold_person(session, "ana")
            repo.hold_client("fennel")
            allowed = repo.provider_app("fennel").private_allowed
            if leading:
                holding.set()
                assert go_on.wait(10)
            if allowed:
                _save(session, client_origin="provider", private_account=True)
            return allowed

    def switch(leading):
        with apps.begin() as session:
            repo = ServiceConnectionRepository(session)
            hold_person(session, "dora")
            changed = repo.allow_private_accounts("fennel", False, "dora", LATER)
            if leading:
                holding.set()
                assert go_on.wait(10)
            connected = session.scalar(sa.select(sa.func.count()).select_from(ServiceConnectionRow).where(ServiceConnectionRow.private_account))
            return changed, connected

    leader, follower = (sign_in, switch) if first == "the sign-in" else (switch, sign_in)
    with ThreadPoolExecutor(2) as workers:
        leading = workers.submit(leader, True)
        try:
            assert holding.wait(10)
            following = workers.submit(follower, False)
            _waits(apps)
        finally:
            go_on.set()
        results = {leader: leading.result(timeout=10), follower: following.result(timeout=10)}
    # The switch counts the connection of a sign-in that came first; after it nobody gets in.
    assert (results[sign_in], results[switch]) == ((True, (True, 1)) if first == "the sign-in" else (False, (True, 0)))


def test_many_in_the_order_person_client_connection_all_finish(apps):
    _postgres(apps)

    def sign_in(owner, origin):
        def work():
            for _ in range(10):
                with apps.begin() as session:
                    hold_person(session, owner)
                    ServiceConnectionRepository(session).hold_client("fennel")
                    _save(session, owner=owner, client_origin=origin)

        return work

    def administrator(actor, use):
        def work():
            for _ in range(10):
                with apps.begin() as session:
                    hold_person(session, actor)
                    ServiceConnectionRepository(session).choose_app("fennel", use, actor, NOW)
                    session.execute(sa.update(ServiceConnectionRow).where(ServiceConnectionRow.client_origin == "own").values(last_error_at=NOW))

        return work

    _race(sign_in("ana", "own"), sign_in("ana", "provider"), sign_in("ben", "own"), administrator("dora", "own"), administrator("ben", "provider"))
    with apps() as session:
        assert session.scalar(sa.select(sa.func.count()).select_from(ServiceConnectionRow)) == 2


def test_signing_in_again_replaces_the_app_and_the_judgement_with_the_access(sessions):
    def saved(**changes):
        with sessions.begin() as session:
            identifier, _ = _save(session, **changes)
        with sessions() as session:
            row = session.get(ServiceConnectionRow, identifier)
            return identifier, row.client_origin, row.private_account

    first, origin, private = saved()
    assert (origin, private) == ("own", None)
    assert saved(client_origin="provider", private_account=True) == (first, "provider", True)
    assert saved(client_origin="provider", private_account=False) == (first, "provider", False)
    assert saved() == (first, "own", None)


def test_a_late_renewal_leaves_the_app_of_a_newer_sign_in(sessions):
    with sessions.begin() as session:
        identifier, _ = _save(session)
        assert ServiceConnectionRepository(session).claim_refresh(identifier, version=1, lease_owner="late")
    with sessions.begin() as session:
        _save(session, client_origin="provider", private_account=False)
    assert not _write(sessions, "finish_refresh", identifier, "late", access_token_enc="old", refresh_token_enc="old", access_expires_at=None)
    with sessions() as session:
        row = session.get(ServiceConnectionRow, identifier)
        assert (row.client_origin, row.private_account, row.access_token_enc) == ("provider", False, "access")


def test_the_accounts_name_is_read_once_and_then_forgotten(sessions):
    with sessions.begin() as session:
        session.add_all([_pending("1"), _pending("2"), _pending("3", "ben")])
    for state, user, moment in (("1", "ana", NOW), ("2", "ana", LATER), ("3", "ben", LATER)):
        assert _write(sessions, "record_outcome", state, user, outcome="private-account", detail=None, now=moment, account=f"{user}-{state}@example.test")
    taken = _race(*[lambda: _write(sessions, "take_outcome", "ana", LATER)] * 2)
    outcome = {"service_id": "mail", "scope": "personal", "outcome": "private-account", "detail": None}
    assert sorted(taken, key=bool) == [None, outcome | {"account": "ana-2@example.test"}]
    with sessions() as session:
        assert dict(session.execute(sa.select(ServiceSignInRow.state_hash, ServiceSignInRow.outcome_account)).tuples().all()) == {"1": None, "2": None, "3": "ben-3@example.test"}


def test_an_accounts_name_that_nobody_reads_is_forgotten_when_its_time_is_over(sessions):
    with sessions.begin() as session:
        session.add_all([_pending("1"), _pending("2", "ben")])
    for state, user, moment in (("1", "ana", NOW), ("2", "ben", LATER)):
        _write(sessions, "record_outcome", state, user, outcome="private-account", detail=None, now=moment, account=f"{user}@example.test")
    assert _write(sessions, "forget_accounts", NOW + timedelta(minutes=10)) == 0, "It can still be read."
    assert _write(sessions, "forget_accounts", NOW + timedelta(minutes=11)) == 1
    with sessions() as session:
        assert dict(session.execute(sa.select(ServiceSignInRow.state_hash, ServiceSignInRow.outcome_account)).tuples().all()) == {"1": None, "2": "ben@example.test"}
    assert _write(sessions, "take_outcome", "ben", LATER)["account"] == "ben@example.test"


def test_an_outcome_without_an_account_is_answered_as_before(sessions):
    with sessions.begin() as session:
        session.add(_pending("1"))
    _write(sessions, "record_outcome", "1", "ana", outcome="connected", detail=None, now=NOW)
    assert _write(sessions, "take_outcome", "ana", NOW) == {"service_id": "mail", "scope": "personal", "outcome": "connected", "detail": None}
