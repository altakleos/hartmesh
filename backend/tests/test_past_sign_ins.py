"""Which sign-ins are cleared away, by age or with their account: every one but a lost chat app that was not told."""

from datetime import timedelta

import pytest
import sqlalchemy as sa
from support.slack_app_company import company as company
from test_service_connection_repository import NOW

from deerflow.persistence.service_connections import sql
from deerflow.persistence.service_connections.model import ServiceSignInRow

# service, used up, outcome, detail
GOES = {
    "abandoned": ("mail", False, None, None),
    "used up": ("mail", True, None, None),
    "connected": ("mail", True, "connected", None),
    "refused with a detail": ("mail", True, "wrong-account", "a detail"),
    "chat abandoned": ("chat:slack", False, None, None),
    "chat added": ("chat:slack", True, "added", None),
    "chat expired": ("chat:slack", False, "state-expired", None),
    "chat still waiting": ("chat:slack", True, None, sql.CODE_WAITS),
    "loss told": ("chat:slack", True, sql.EXCHANGE_LOST, "told"),
}
STAYS = {
    "chat without an answer": ("chat:slack", True, None, None),
    "loss open": ("chat:slack", True, sql.EXCHANGE_LOST, None),
    "loss with a later token": ("chat:slack", True, sql.EXCHANGE_LOST, sql.STORED_SINCE + "T1"),
}


@pytest.fixture
def sign_ins(company):
    ServiceSignInRow.__table__.create(company.engine)
    for name, (service, used, outcome, detail) in (GOES | STAYS).items():
        row = ServiceSignInRow(state_hash=name, user_id="ana", service_id=service, scope="company", client_id="id", code_verifier_enc="opaque", return_to="/workspace", created_at=NOW, expires_at=NOW)
        row.consumed_at, row.outcome, row.outcome_detail = NOW if used else None, outcome, detail
        company.put(row)

    def clear(condition):
        with company.sessions.begin() as session:
            session.execute(sa.delete(ServiceSignInRow).where(condition))
            return set(session.scalars(sa.select(ServiceSignInRow.state_hash)))

    return clear


def test_after_a_day_only_an_untold_loss_is_left(sign_ins):
    assert sign_ins(sql.past_sign_ins(NOW + timedelta(hours=23))) == {*GOES, *STAYS}
    assert sign_ins(sql.past_sign_ins(NOW + timedelta(days=2))) == {*STAYS}


def test_only_an_untold_loss_outlives_the_account(sign_ins):
    assert sign_ins(sql.released_sign_ins("ben")) == {*GOES, *STAYS}
    assert sign_ins(sql.released_sign_ins("ana")) == {*STAYS}


def test_no_condition_leaves_open_whether_it_holds(sign_ins, company):
    """Its opposite would then pass such a row over."""
    with company.sessions() as session:
        for condition in (sql.possible_loss(), sql._untold(), sql.under_way(NOW)):
            assert session.scalars(sa.select(ServiceSignInRow.state_hash).where(condition.is_(None))).all() == []
