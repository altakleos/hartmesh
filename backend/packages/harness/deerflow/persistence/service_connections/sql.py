"""Synchronous connection writes on a caller-owned application database transaction.

The Gateway owns session creation, commit, rollback and encryption. A worker can
use a fresh sync session, or an existing transaction can compose these operations
through its synchronous session. No network operation belongs inside a write.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Protocol
from uuid import uuid4

from sqlalchemy import and_, case, not_, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from deerflow.persistence.channel_leases.sql import db_now
from deerflow.persistence.service_connections.model import WITH, WITHOUT, ConnectionClientRow, ProviderAppRow, ServiceConnectionRow, ServiceSignInRow

_REFRESH_LEASE_SECONDS = 15
REMOVED_CLIENT_SECONDS = 3600
# How far apart the clocks of two processes may be.
_CLOCKS_DIFFER = timedelta(minutes=1)
# How long the outcome of a sign-in is told to the person who comes back.
_OUTCOME_LIFETIME = timedelta(minutes=10)
# How long a new connection's line waits to hear whether its synth was switched on.
_SWITCH_WAIT = timedelta(minutes=1)
# Before the name of a chat app that is being added. No service has a colon in its ID.
CHAT_SIGN_IN = "chat:"
# Outcome of such a sign-in whose exchange ended without a token, although the app may have been added.
EXCHANGE_LOST = "exchange-lost"
# Then its detail names the workspace that a token was stored for since, until the operator was told.
STORED_SINCE = "since:"
# Its detail before the code was sent, while a request to take the app out of a workspace may still be under way.
CODE_WAITS = "waiting"
_LOSS_KEPT = timedelta(days=30)
# Longer than an exchange takes. Whoever began it is gone by then, and so is the answer.
EXCHANGE_OVER = timedelta(minutes=1)


class _ScopedBinding(Protocol):
    def matches(self, service_id: str, scope: str, owner_user_id: str | None, method: str, client_origin: str, /) -> bool: ...


class InstallationBinding(_ScopedBinding, Protocol):
    def install(self, previous: ServiceConnectionRow | None, row_id: str, sign_in: str, /) -> dict | None: ...


class RenewalBinding(_ScopedBinding, Protocol):
    def renew(self, previous: ServiceConnectionRow, /) -> dict | None: ...


def _maintenance_versions():
    """Only advance evidence for the exact credential being maintained."""
    row = ServiceConnectionRow.__table__.c
    current = and_(row.credential_version == row.version, row.credential_sign_in.is_not(None))
    return dict(version=row.version + 1, credential_version=case((current, row.version + 1)))


def possible_loss():
    """The sign-ins of a chat app whose exchange began and left no token, as far as is known."""
    row = ServiceSignInRow
    return and_(row.service_id.startswith(CHAT_SIGN_IN), row.consumed_at.is_not(None), row.outcome_detail.is_(None), or_(row.outcome.is_(None), row.outcome == EXCHANGE_LOST))


def _untold():
    """True or false for every row, never NULL: the opposite of NULL is NULL too, and would clear nothing away."""
    row = ServiceSignInRow
    return or_(possible_loss(), and_(row.outcome.is_not(None), row.outcome_detail.is_not(None), row.outcome == EXCHANGE_LOST, row.outcome_detail.startswith(STORED_SINCE)))


def under_way(now: datetime):
    """An exchange that may still get its answer. Never NULL, as in ``_untold``."""
    row = ServiceSignInRow
    return and_(row.outcome.is_(None), row.consumed_at.is_not(None), row.consumed_at >= now - EXCHANGE_OVER)


def end_lost_exchanges(session: Session, now: datetime) -> None:
    """An exchange that is over without an outcome lost its answer. Where the code still waited, nothing was asked."""
    row = ServiceSignInRow
    for which, outcome in ((possible_loss(), EXCHANGE_LOST), (row.outcome_detail == CODE_WAITS, "sign-in-unreachable")):
        over = update(row).where(which, row.outcome.is_(None), not_(under_way(now)))
        session.execute(over.values(outcome=outcome, outcome_at=row.consumed_at, outcome_detail=None).execution_options(synchronize_session=False))


def past_sign_ins(now: datetime):
    """What is cleared away after a day. A loss stays until the operator was told and a token is stored."""
    return and_(ServiceSignInRow.expires_at < now - timedelta(days=1), not_(_untold()))


def old_losses(now: datetime):
    """What the operator had a month to read of. Clear it only at a start, and never what may still be told."""
    return and_(_untold(), ServiceSignInRow.outcome == EXCHANGE_LOST, ServiceSignInRow.expires_at < now - _LOSS_KEPT)


def released_sign_ins(user_id: str):
    """What goes with an account. A loss is the company's."""
    return and_(ServiceSignInRow.user_id == user_id, not_(_untold()))


class ServiceConnectionRepository:
    """Mutations of stored credentials, registrations and pending sign-ins."""

    def __init__(self, session: Session):
        self.session = session
        self.dialect = session.get_bind().dialect.name
        if self.dialect not in ("sqlite", "postgresql"):
            raise ValueError(f"Unsupported service connection database dialect: {self.dialect}")
        self._insert = sqlite_insert if self.dialect == "sqlite" else pg_insert

    def hold_client(self, client_key: str) -> None:
        """Hold a client until the transaction ends, also one without a row.

        The order is always the person, then the client, then the connection.
        On SQLite the caller's write transaction already excludes every other.
        """
        if self.dialect == "postgresql":
            self.session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": "connection-client:" + client_key})

    def provider_app(self, app: str) -> ProviderAppRow | None:
        return self.session.get(ProviderAppRow, app, populate_existing=True)

    def _write_app(self, app: str, values: dict, *where) -> bool:
        row = ProviderAppRow.__table__
        write = self._insert(row).values(app=app, **values).on_conflict_do_update(index_elements=[row.c.app], set_=values, where=or_(*where))
        return self.session.scalar(write.returning(row.c.app)) is not None

    def choose_app(self, app: str, use: str, actor: str, now: datetime) -> bool:
        """Record which app new sign-ins use. The same choice again keeps who made it first."""
        self.hold_client(app)
        row = ProviderAppRow.__table__
        return self._write_app(app, dict(in_use=use, in_use_by=actor, in_use_at=now), row.c.in_use.is_(None), row.c.in_use != use)

    def allow_private_accounts(self, app: str, allowed: bool, actor: str, now: datetime) -> bool:
        """Record a change of the decision. Without a row nothing is allowed, so there is nothing to forbid."""
        self.hold_client(app)
        row = ProviderAppRow.__table__
        values = dict(private_allowed=allowed, private_by=actor, private_at=now)
        if allowed:
            return self._write_app(app, values, row.c.private_allowed.is_(False))
        forbid = update(row).where(row.c.app == app, row.c.private_allowed.is_(True)).values(**values)
        return self.session.execute(forbid).rowcount == 1

    def record_app_state(self, app: str, state: str, asked_at: datetime) -> bool:
        """Keep the word of the sign-in service unless a later question was answered already.

        A word that did not change is written too: its moment keeps the answer
        to an earlier question from replacing it. A moment that is more than a
        minute ahead is from before the clock was put back, and holds against nothing.
        """
        row = ProviderAppRow.__table__
        asked_at = asked_at.astimezone(UTC)  # SQLite compares the text it stores.
        return self._write_app(app, dict(state=state, state_at=asked_at), row.c.state_at.is_(None), row.c.state_at < asked_at, row.c.state_at > datetime.now(UTC) + _CLOCKS_DIFFER)

    def asked_since(self, moment: datetime) -> bool:
        """Whether a later question about any app was answered already."""
        row = ProviderAppRow.__table__
        return self.session.scalar(select(row.c.app).where(row.c.state_at > moment, row.c.state_at <= datetime.now(UTC) + _CLOCKS_DIFFER).limit(1)) is not None

    def _locked_connection(self, *where) -> ServiceConnectionRow | None:
        """Always compare with the row at lock acquisition, even in a borrowed session."""
        if self.dialect == "sqlite":
            connection = self.session.connection()
            if not connection.connection.driver_connection.in_transaction:
                connection.exec_driver_sql("BEGIN IMMEDIATE")
            else:
                # Take the writer before selecting, or propagate a stale-snapshot failure.
                row = ServiceConnectionRow.__table__
                self.session.execute(update(row).where(text("1 = 0")).values(version=row.c.version))
        return self.session.scalar(select(ServiceConnectionRow).where(*where).with_for_update().execution_options(populate_existing=True))

    def save_connection(
        self,
        *,
        service_id: str,
        scope: str,
        owner_user_id: str | None,
        method: str,
        client_id: str | None,
        connected_by: str,
        connected_at: datetime,
        account_label: str | None,
        scopes_granted: list[str],
        access_expires_at: float | None,
        wrap_for_id: Callable[[str], tuple[str, str | None]],
        issued_hosts: list[str] | None = None,
        client_origin: str = "own",
        private_account: bool | None = None,
        first_choice: str | None = None,
        choice: str | None = None,
        binding: InstallationBinding | None = None,
    ) -> tuple[str, bool]:
        """Save new access with the app it came from, returning (persistent id, reconnected).

        Only call wrap_for_id to seal locally held credentials. A racing first
        insert may have to call it again for the other writer's winning id.
        The optional local binding runs exactly once, after that id is known.
        A company connection needs a ``first_choice``, which only a new one
        gets: connecting again keeps what an administrator saved. A ``choice``
        that was named replaces both.
        """
        if (first_choice in (WITH, WITHOUT)) != (scope == "company"):
            raise ValueError("A new company connection, and no other, begins with a choice.")
        if choice is not None and (scope != "company" or choice not in (WITH, WITHOUT)):
            raise ValueError("Only the company's connection has a choice of its own.")
        if binding is not None and not binding.matches(service_id, scope, owner_user_id, method, client_origin):
            raise ValueError("Credential binding does not match the connection.")
        row = ServiceConnectionRow.__table__
        key = (row.c.service_id == service_id, row.c.scope == scope, row.c.owner_user_id == owner_user_id)
        sign_in = uuid4().hex
        values = dict(
            credential_sign_in=sign_in,
            method=method,
            client_id=client_id,
            connected_by=connected_by,
            connected_at=connected_at,
            scopes_granted=scopes_granted,
            account_label=account_label,
            issued_hosts=issued_hosts,
            client_origin=client_origin,
            private_account=private_account,
            state="connected",
            state_reason=None,
            state_since=connected_at,
            access_expires_at=access_expires_at,
            refresh_lease_owner=None,
            refresh_lease_until=None,
        )
        previous = self._locked_connection(*key)
        while previous is None:
            candidate = uuid4().hex
            access, refresh = wrap_for_id(candidate)
            insert = self._insert(row).values(
                **values,
                id=candidate,
                service_id=service_id,
                scope=scope,
                owner_user_id=owner_user_id,
                access_token_enc=access,
                refresh_token_enc=refresh,
                version=1,
                credential_version=1,
                choice=choice or first_choice,
            )
            # Target the natural key only. Other errors, including a primary
            # key collision, belong to the caller's transaction.
            if scope == "company":
                index_columns = [row.c.service_id]
                predicate = text("scope = 'company'")
            else:
                index_columns = [row.c.service_id, row.c.owner_user_id]
                predicate = text("scope = 'personal'")
            inserted = self.session.scalar(insert.on_conflict_do_nothing(index_elements=index_columns, index_where=predicate).returning(row.c.id))
            if inserted is not None:
                if binding is not None:
                    proof = binding.install(None, inserted, sign_in)
                    self.session.execute(update(row).where(row.c.id == inserted).values(account_binding=proof))
                return inserted, False
            # If a disconnect already removed the winner, start over with a new id.
            previous = self._locked_connection(*key)
        row_id = previous.id
        access, refresh = wrap_for_id(row_id)
        if choice is not None:
            values["choice"] = choice
        proof = binding.install(previous, row_id, sign_in) if binding is not None else None
        self.session.execute(
            update(ServiceConnectionRow).where(row.c.id == row_id).values(**values, access_token_enc=access, refresh_token_enc=refresh, version=row.c.version + 1, credential_version=row.c.version + 1, account_binding=proof)
        )
        return row_id, True

    def claim_refresh(self, row_id: str, *, version: int, lease_owner: str) -> bool:
        """Claim only the same version and judge lease expiry against the database clock."""
        row = ServiceConnectionRow.__table__
        now = db_now(self.dialect)
        claim = (
            update(row).where(row.c.id == row_id, row.c.version == version, or_(row.c.refresh_lease_owner.is_(None), row.c.refresh_lease_until < now)).values(refresh_lease_owner=lease_owner, refresh_lease_until=now + _REFRESH_LEASE_SECONDS)
        )
        return self.session.execute(claim).rowcount == 1

    def renew_refresh(self, row_id: str, lease_owner: str) -> bool:
        """Extend only a lease this caller still owns and which has not expired."""
        row = ServiceConnectionRow.__table__
        now = db_now(self.dialect)
        renew = update(row).where(row.c.id == row_id, row.c.refresh_lease_owner == lease_owner, row.c.refresh_lease_until > now).values(refresh_lease_until=now + _REFRESH_LEASE_SECONDS)
        return self.session.execute(renew).rowcount == 1

    def release_refresh(self, row_id: str, lease_owner: str) -> bool:
        row = ServiceConnectionRow.__table__
        release = update(row).where(row.c.id == row_id, row.c.refresh_lease_owner == lease_owner).values(refresh_lease_owner=None, refresh_lease_until=None)
        return self.session.execute(release).rowcount == 1

    def finish_refresh(self, row_id: str, lease_owner: str, *, access_token_enc: str, refresh_token_enc: str | None, access_expires_at: float | None, binding: RenewalBinding | None = None) -> bool:
        """Store the rotated tokens only while the row still holds this lease."""
        row = ServiceConnectionRow.__table__
        held = (row.c.id == row_id, row.c.refresh_lease_owner == lease_owner)
        values = _maintenance_versions()
        if binding is not None:
            previous = self._locked_connection(*held)
            if previous is None:
                return False
            if not binding.matches(previous.service_id, previous.scope, previous.owner_user_id, previous.method, previous.client_origin):
                raise ValueError("Credential binding does not match the connection.")
            if previous.credential_sign_in and previous.credential_version == previous.version and previous.account_binding is not None:
                proof = binding.renew(previous)
                values["account_binding"] = proof
                if proof is None:
                    # Keep rotated tokens for legacy callers, retire the old sign-in for protected use.
                    values.update(credential_sign_in=None, credential_version=None)
        # Synchronize a predecessor that the caller may already hold in this session.
        finish = (
            update(ServiceConnectionRow)
            .where(*held)
            .values(
                access_token_enc=access_token_enc,
                refresh_token_enc=refresh_token_enc,
                access_expires_at=access_expires_at,
                **values,
                refresh_lease_owner=None,
                refresh_lease_until=None,
            )
        )
        return self.session.execute(finish).rowcount == 1

    def rewrap_connection(self, row_id: str, *, version: int, access_token_enc: str, refresh_token_enc: str | None) -> bool:
        """Replace ciphertext only for the credential version that was opened."""
        row = ServiceConnectionRow.__table__
        rewrap = update(row).where(row.c.id == row_id, row.c.version == version).values(access_token_enc=access_token_enc, refresh_token_enc=refresh_token_enc, **_maintenance_versions())
        return self.session.execute(rewrap).rowcount == 1

    def record_success(self, row_id: str, now: datetime) -> bool:
        row = ServiceConnectionRow.__table__
        record = update(row).where(row.c.id == row_id, or_(row.c.last_ok_at.is_(None), row.c.last_ok_at < now - timedelta(minutes=5))).values(last_ok_at=now)
        return self.session.execute(record).rowcount == 1

    def register_client(self, client_key: str, *, client_id: str, redirect_uri: str, set_at: datetime, expected_client_id: str | None = None) -> str | None:
        """Adopt the winner of a first registration or a replacement; a concurrent clear stays cleared."""
        row = ConnectionClientRow.__table__
        values = dict(client_id=client_id, client_secret_enc=None, issued_hosts=None, source="registered", redirect_uri=redirect_uri, set_at=set_at, set_by="system:registration", refused_at=None)
        if expected_client_id is None:
            statement = self._insert(row).values(client_key=client_key, **values).on_conflict_do_nothing(index_elements=[row.c.client_key])
        else:
            statement = update(row).where(row.c.client_key == client_key, row.c.client_id == expected_client_id).values(**values)
        self.session.execute(statement)
        return self.session.scalar(select(row.c.client_id).where(row.c.client_key == client_key))

    def mark_client_refused(self, client_key: str, used_client_id: str, now: datetime) -> bool:
        row = ConnectionClientRow.__table__
        mark = update(row).where(row.c.client_key == client_key, row.c.client_id == used_client_id, row.c.refused_at.is_(None)).values(refused_at=now)
        return self.session.execute(mark).rowcount == 1

    def end_client_access(self, service_ids: list[str], client_id: str, now: datetime) -> None:
        """The company's own app of this ID is gone: what was made with it works for an hour at most.

        Without a renewal token nothing would ask for the app again, so that
        access ends now, and no check brings it back, whatever its state was. A
        renewal under way loses its lease and saves nothing.
        """
        row = ServiceConnectionRow.__table__
        made = (row.c.service_id.in_(service_ids), row.c.client_id == client_id, row.c.client_origin == "own", row.c.method == "sign-in")
        # In the order in which a released seat locks them.
        ids = self.session.scalars(select(row.c.id).where(*made).order_by(row.c.id).with_for_update()).all()
        until = now.timestamp() + REMOVED_CLIENT_SECONDS
        ended = dict(version=row.c.version + 1, refresh_lease_owner=None, refresh_lease_until=None)
        sooner = case((row.c.access_expires_at < until, row.c.access_expires_at), else_=until)
        self.session.execute(update(row).where(row.c.id.in_(ids), row.c.refresh_token_enc.is_not(None)).values(**ended, access_expires_at=sooner))
        self.session.execute(update(row).where(row.c.id.in_(ids), row.c.refresh_token_enc.is_(None)).values(**ended, state="needs-reconnect", state_reason="client-replaced", state_since=now))

    def rewrap_client(self, client_key: str, *, expected: str, ciphertext: str) -> bool:
        row = ConnectionClientRow.__table__
        rewrap = update(row).where(row.c.client_key == client_key, row.c.client_secret_enc == expected).values(client_secret_enc=ciphertext)
        return self.session.execute(rewrap).rowcount == 1

    def consume_sign_in(self, state_hash: str, user_id: str, now: datetime) -> bool:
        row = ServiceSignInRow.__table__
        consume = update(row).where(row.c.state_hash == state_hash, row.c.user_id == user_id, row.c.consumed_at.is_(None), row.c.expires_at > now).values(consumed_at=now)
        return self.session.execute(consume).rowcount == 1

    def record_outcome(self, state_hash: str, user_id: str, *, outcome: str, detail: str | None, now: datetime, account: str | None = None) -> bool:
        row = ServiceSignInRow.__table__
        record = update(row).where(row.c.state_hash == state_hash, row.c.user_id == user_id, row.c.outcome.is_(None)).values(outcome=outcome, outcome_detail=detail, outcome_at=now, outcome_account=account)
        return self.session.execute(record).rowcount == 1

    def record_switched_on(self, state_hash: str, user_id: str, on: bool) -> None:
        row = ServiceSignInRow.__table__
        self.session.execute(update(row).where(row.c.state_hash == state_hash, row.c.user_id == user_id).values(switched_on=on))

    def forget_accounts(self, now: datetime) -> int:
        """Empty the accounts' names that nobody read while they could be."""
        row = ServiceSignInRow.__table__
        forget = update(row).where(row.c.outcome_account.is_not(None), row.c.outcome_at < now - _OUTCOME_LIFETIME).values(outcome_account=None)
        return self.session.execute(forget).rowcount

    def take_outcome(self, user_id: str, now: datetime, *, chat: bool = False) -> dict[str, str | None] | None:
        """Mark every unseen outcome seen atomically and return only the newest recent one.

        Those of services, or with ``chat`` those of chat apps, which another page tells.

        An account's name is given with it once, and none is kept.
        """
        row = ServiceSignInRow.__table__
        of_chat = row.c.service_id.startswith(CHAT_SIGN_IN)
        # Left for a later read: it would say "not switched on" of a switch that is still being made.
        undecided = and_(row.c.outcome == "connected", row.c.synth_id.is_not(None), row.c.switched_on.is_(None), row.c.outcome_at > now - _SWITCH_WAIT)
        take = (
            update(row)
            .where(of_chat if chat else ~of_chat, row.c.user_id == user_id, row.c.outcome.is_not(None), row.c.outcome_seen_at.is_(None), ~undecided)
            .values(outcome_seen_at=now)
            .returning(
                row.c.outcome_at,
                row.c.state_hash,
                row.c.service_id,
                row.c.scope,
                row.c.outcome,
                row.c.outcome_detail,
                row.c.outcome_account,
                row.c.synth_id,
                row.c.switched_on,
            )
        )
        taken = self.session.execute(take).all()
        latest = max(taken, key=lambda item: (item.outcome_at, item.state_hash), default=None)
        if latest is None:
            return None
        # RETURNING gives the new values, so the names are emptied in a second write under the same row locks.
        if named := [item.state_hash for item in taken if item.outcome_account is not None]:
            self.session.execute(update(row).where(row.c.state_hash.in_(named)).values(outcome_account=None))
        observed = latest.outcome_at
        if observed.tzinfo is None:
            observed = observed.replace(tzinfo=UTC)
        if observed < now - _OUTCOME_LIFETIME:
            return None
        account = {} if latest.outcome_account is None else {"account": latest.outcome_account}
        synth = {} if latest.synth_id is None else {"synth_id": latest.synth_id}
        # Nothing is claimed of a switch nobody recorded.
        if synth and latest.outcome == "connected" and latest.switched_on is not None:
            synth["switched_on"] = bool(latest.switched_on)
        return {"service_id": latest.service_id, "scope": latest.scope, "outcome": latest.outcome, "detail": latest.outcome_detail, **account, **synth}
