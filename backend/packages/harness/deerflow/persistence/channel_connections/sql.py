"""SQL repository for user-owned IM channel connections."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import delete, func, not_, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Session

from deerflow.config.auth_config import sign_on_only
from deerflow.config.credentials_key import CredentialsCipher
from deerflow.persistence.channel_connections.model import (
    ChannelConnectionRow,
    ChannelConversationRow,
    ChannelCredentialRow,
    ChannelOAuthStateRow,
)
from deerflow.persistence.channel_runtime_configs.sql import lock_runtime_provider
from deerflow.persistence.readers import lent_or_own, reader_session
from deerflow.persistence.user.access import disabled_at
from deerflow.persistence.user.model import UserRow
from deerflow.utils.time import coerce_iso

logger = logging.getLogger(__name__)

# Bounded retries for upsert_connection when a concurrent writer commits a
# conflicting row first (same owner identity, or the same active external
# identity guarded by the partial unique index). Each retry re-reads the
# now-visible state, so a small bound converges under realistic contention.
_UPSERT_MAX_ATTEMPTS = 3

# Legacy upserts replace capabilities, which the browser API already omits.
# A legacy rebind therefore clears the generation used by earlier receipts.
_BINDING_GENERATION = "_deerflow_binding_generation"
_BINDING_EVENT = "_deerflow_binding_event"
_BINDING_OWNER_VERSION = "_deerflow_binding_owner_version"
# On a code that was posted where others could read it: the only identity it still works for.
_POSTED_BY = "_posted_by"
# On a connection: its account has read how to continue a conversation.
_THREAD_HINT = "_thread_hint_said"


@dataclass(frozen=True, slots=True)
class BindingConfirmation:
    owner_user_id: str
    connection_id: str
    replayed: bool = False


#: A binding whose owner was turned off: it routes nothing until its owner
#: connects the same account again or the hold is restored. Not ``revoked``,
#: which is the owner's own choice; like any binding, it is revoked when
#: another person binds the same account.
HELD_STATUS = "held"


class _ManagedBotIdentity(Exception):
    """The platform identity belongs to the separate Telegram bot lifecycle."""


def _personal_channel():
    # Managed bots share storage with the deployment-wide Telegram adapter.
    # They are changed only through the bot lifecycle, never through Settings.
    return or_(ChannelConnectionRow.provider != "telegram", ChannelConnectionRow.bot_user_id.is_(None))


_RECEIPT_GRACE = timedelta(minutes=10)


def _expired(now: datetime):
    # Retain successful receipts only. A retained code cannot be redeemed again.
    return (ChannelOAuthStateRow.expires_at < now) & or_(
        ChannelOAuthStateRow.metadata_json["connection_id"].as_string().is_(None),
        ChannelOAuthStateRow.expires_at < now - _RECEIPT_GRACE,
    )


def _personal_code():
    return or_(ChannelOAuthStateRow.provider != "telegram", ChannelOAuthStateRow.metadata_json["telegram_bot_link_id"].as_string().is_(None))


def _delete_codes(*where, skip_locked: bool = False):
    """Locks the codes by their key first: two that delete the same ones never wait for each other in a circle."""
    chosen = select(ChannelOAuthStateRow.state_hash).where(*where).order_by(ChannelOAuthStateRow.state_hash).with_for_update(skip_locked=skip_locked)
    return delete(ChannelOAuthStateRow).where(ChannelOAuthStateRow.state_hash.in_(chosen)).execution_options(synchronize_session=False)


async def retire_personal_binding_attempts(session: AsyncSession, owner_user_ids: list[str]) -> None:
    """Forget remaining codes and replay receipts before withdrawing a refusal."""
    if owner_user_ids:
        await session.execute(_delete_codes(ChannelOAuthStateRow.owner_user_id.in_(owner_user_ids), _personal_code()))


async def forget_unused_codes(session: AsyncSession, owner_user_ids: list[str], *, of_bots: bool) -> int:
    """Forget every connect code these owners have not used yet; returns how many.

    A code minted before its owner was turned off would otherwise bind,
    or turn a held binding back on, once used in the channel. The codes of a
    person's own bots come after the users' rows, the others before them: that
    is how each kind is confirmed. With the users' rows locked nobody can be
    confirming a bot's code, so whoever holds one is ending it, and is not
    waited for: it may be about to wait for a connection.
    """
    if not owner_user_ids:
        return 0
    kind = not_(_personal_code()) if of_bots else _personal_code()
    result = await session.execute(_delete_codes(ChannelOAuthStateRow.owner_user_id.in_(owner_user_ids), kind, ChannelOAuthStateRow.consumed_at.is_(None), skip_locked=of_bots))
    return int(result.rowcount or 0)


async def hold_connections(session: AsyncSession, owner_user_ids: list[str]) -> tuple[list[ChannelConnectionRow], list[ChannelConnectionRow]]:
    """Stop routing these owners' connected bindings because their accounts are turned off.

    Returns those it stopped and those somebody else held before, locked by id
    in the caller's transaction. A row keeps its identity and credentials: its
    owner connecting the same account again, or the restore of this hold,
    turns it back on.
    """
    query = select(ChannelConnectionRow).where(ChannelConnectionRow.owner_user_id.in_(owner_user_ids), ChannelConnectionRow.status.in_(("connected", HELD_STATUS)))
    rows = (await session.scalars(query.order_by(ChannelConnectionRow.id).with_for_update().execution_options(populate_existing=True))).all()
    stopped = [row for row in rows if row.status == "connected"]
    held_before = [row for row in rows if row.status == HELD_STATUS]
    for row in stopped:
        # A restore may route messages again, but must never complete an
        # old browser attempt or authenticate a redelivered bind command.
        capabilities = dict(row.capabilities_json or {})
        capabilities.pop(_BINDING_GENERATION, None)
        row.capabilities_json = capabilities
        row.status = HELD_STATUS
    return stopped, held_before


def forget_provider_codes(session: Session, provider: str) -> None:
    """End every code nobody has used. Before any user's row, in the order of a confirmation."""
    session.execute(_delete_codes(ChannelOAuthStateRow.provider == provider, _personal_code(), ChannelOAuthStateRow.consumed_at.is_(None)))


def active_accounts(provider: str, *, outside: str | None = None):
    """The accounts people connected, all or only those ``outside`` a workspace."""
    query = select(ChannelConnectionRow.id).where(ChannelConnectionRow.provider == provider, ChannelConnectionRow.status != "revoked", _personal_channel())
    return query if outside is None else query.where(ChannelConnectionRow.workspace_id != outside)


def revoke_provider_connections(session: Session, provider: str, *, outside: str | None = None) -> int:
    # By id, as everybody who takes more than one: two removals never wait for each other in a circle.
    ids = list(session.scalars(active_accounts(provider, outside=outside).order_by(ChannelConnectionRow.id).with_for_update()))
    if ids:
        session.execute(update(ChannelConnectionRow).where(ChannelConnectionRow.id.in_(ids)).values(status="revoked"))
        session.execute(delete(ChannelCredentialRow).where(ChannelCredentialRow.connection_id.in_(ids)))
    return len(ids)


def _attempt_metadata(metadata: dict[str, Any] | None) -> dict[str, Any]:
    public = dict(metadata or {})
    public.pop(_BINDING_OWNER_VERSION, None)
    public.pop(_POSTED_BY, None)
    return public


async def _binding_owner_live(session: AsyncSession, attempt: ChannelOAuthStateRow) -> bool:
    """Serialize confirmation and replay with an account refusal, before any transfer."""
    # disable_identity locks every covered user before committing. Read the
    # disabled identity in a separate statement *after* acquiring this lock.
    user = await session.get(UserRow, attempt.owner_user_id, with_for_update={"read": True})
    metadata = attempt.metadata_json or {}
    if _BINDING_OWNER_VERSION in metadata:
        version = metadata[_BINDING_OWNER_VERSION]
        if user is None or type(version) is not int or user.token_version != version:
            return False
    # Legacy codes and synthetic owners have no session version. Check an
    # existing owner just the same, while preserving accountless channels.
    if user is None:
        return True
    if user.released_at is not None or user.needs_setup or await disabled_at(session, user) is not None:
        return False
    # The deployment may have switched to sign-on only since issuance.
    # Live configuration resolution can read files, even after startup.
    return user.oauth_provider is not None or not await asyncio.to_thread(sign_on_only)


class ChannelCredentialCipher(CredentialsCipher):
    """Historical constructors for the channel-credentials cipher.

    Production passes the deployment cipher from
    ``deerflow.config.credentials_key`` (``DEER_FLOW_CREDENTIALS_KEY``); this
    subclass only keeps the earlier API: a single ``Fernet`` and ``from_key``'s
    SHA-256 passphrase derivation. New values carry ``fernet:v2:``; the
    ``fernet:v1:`` values it wrote before remain readable under the same key.
    """

    def __init__(self, fernet: Fernet) -> None:
        super().__init__([fernet])

    @classmethod
    def from_key(cls, key: str) -> ChannelCredentialCipher:
        digest = hashlib.sha256(key.encode("utf-8")).digest()
        return cls(Fernet(base64.urlsafe_b64encode(digest)))

    def encrypt_text(self, value: str | None) -> str | None:  # type: ignore[override]  # historical None passthrough
        return None if value is None else super().encrypt_text(value)

    def decrypt_text(self, value: str | None) -> str | None:  # type: ignore[override]  # historical None passthrough
        return None if value is None else super().decrypt_text(value)


class ChannelConnectionRepository:
    """Persistence facade for channel connections, credentials, and conversations."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        cipher: CredentialsCipher | None = None,
    ) -> None:
        self.session_factory = session_factory
        self._cipher = cipher

    @staticmethod
    def _new_id() -> str:
        return uuid.uuid4().hex

    @staticmethod
    def _normalize_optional_identity(value: str | None) -> str:
        return value or ""

    @staticmethod
    def _coerce_datetime(value: datetime | None) -> datetime | None:
        if value is None or value.tzinfo is not None:
            return value
        return value.replace(tzinfo=UTC)

    def _encrypt_optional_secret(self, value: str | None) -> str | None:
        if value is None:
            return None
        if self._cipher is None:
            raise RuntimeError("channel connection encryption key is required")
        return self._cipher.encrypt_text(value)

    def _decrypt_optional_secret(self, value: str | None) -> str | None:
        if value is None or self._cipher is None:
            return None
        return self._cipher.decrypt_text(value)

    @staticmethod
    def _connection_to_dict(row: ChannelConnectionRow) -> dict[str, Any]:
        data = row.to_dict()
        data["external_account_id"] = data["external_account_id"] or None
        data["workspace_id"] = data["workspace_id"] or None
        data["scopes"] = data.pop("scopes_json") or []
        data["capabilities"] = dict(data.pop("capabilities_json") or {})
        data["capabilities"].pop(_BINDING_GENERATION, None)
        data["capabilities"].pop(_THREAD_HINT, None)
        data["metadata"] = dict(data.pop("metadata_json") or {})
        data["connected_at"] = data["metadata"].pop("_connected_at", None)
        for key in ("created_at", "updated_at", "last_seen_at", "last_error_at"):
            value = data.get(key)
            if isinstance(value, datetime):
                data[key] = coerce_iso(value)
        return data

    async def upsert_connection(
        self,
        *,
        owner_user_id: str,
        provider: str,
        external_account_id: str | None = None,
        external_account_name: str | None = None,
        workspace_id: str | None = None,
        workspace_name: str | None = None,
        bot_user_id: str | None = None,
        scopes: list[str] | None = None,
        capabilities: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
        status: str = "connected",
    ) -> dict[str, Any]:
        async def write(session: AsyncSession) -> dict[str, Any]:
            row = await self._upsert_connection_row(
                session,
                owner_user_id=owner_user_id,
                provider=provider,
                external_account_id=external_account_id,
                external_account_name=external_account_name,
                workspace_id=workspace_id,
                workspace_name=workspace_name,
                bot_user_id=bot_user_id,
                scopes=scopes,
                capabilities=capabilities,
                metadata=metadata,
                status=status,
            )
            await session.flush()
            return self._connection_to_dict(row)

        return await self._write_connection(write, reserve_sqlite_writer=False)

    async def _write_connection[T](
        self,
        write: Callable[[AsyncSession], Awaitable[T]],
        *,
        reserve_sqlite_writer: bool,
    ) -> T:
        async with self.session_factory() as session:
            for attempt in range(_UPSERT_MAX_ATTEMPTS):
                try:
                    if reserve_sqlite_writer and session.get_bind().dialect.name == "sqlite":
                        connection = await session.connection()
                        await connection.exec_driver_sql("BEGIN IMMEDIATE")
                    result = await write(session)
                    await session.commit()
                    return result
                except IntegrityError:
                    # A competing insert can win the unique identity. Roll back
                    # the entire operation, including the binding code, and re-read.
                    await session.rollback()
                    if attempt + 1 == _UPSERT_MAX_ATTEMPTS:
                        raise
        raise AssertionError("Connection write retry limit must be positive")

    async def _upsert_connection_row(
        self,
        session: AsyncSession,
        *,
        owner_user_id: str,
        provider: str,
        external_account_id: str | None,
        external_account_name: str | None = None,
        workspace_id: str | None,
        workspace_name: str | None = None,
        bot_user_id: str | None = None,
        scopes: list[str] | None = None,
        capabilities: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
        status: str = "connected",
        attempt: ChannelOAuthStateRow | None = None,
    ) -> ChannelConnectionRow:
        account = self._normalize_optional_identity(external_account_id)
        workspace = self._normalize_optional_identity(workspace_id)
        identity = (
            ChannelConnectionRow.provider == provider,
            ChannelConnectionRow.external_account_id == account,
            ChannelConnectionRow.workspace_id == workspace,
        )
        if attempt is not None:
            # Lock the exact rows we will update. A new identity racing this
            # read is arbitrated by the unique indexes and retried above.
            matches = (await session.scalars(select(ChannelConnectionRow).where(*identity).order_by(ChannelConnectionRow.id).with_for_update())).all()
            if provider == "telegram" and any(match.bot_user_id is not None for match in matches):
                raise _ManagedBotIdentity
            row = next((match for match in matches if match.owner_user_id == owner_user_id), None)
            transferred = [match.id for match in matches if match.owner_user_id != owner_user_id and match.status != "revoked"]
        else:
            stmt = select(ChannelConnectionRow).where(ChannelConnectionRow.owner_user_id == owner_user_id, *identity)
            row = (await session.execute(stmt)).scalar_one_or_none()
            transferred = (await session.scalars(select(ChannelConnectionRow.id).where(*identity, ChannelConnectionRow.owner_user_id != owner_user_id, ChannelConnectionRow.status != "revoked"))).all() if status == "connected" else []

        if transferred:
            await session.execute(update(ChannelConnectionRow).where(ChannelConnectionRow.id.in_(transferred)).values(status="revoked"))
            await session.execute(delete(ChannelCredentialRow).where(ChannelCredentialRow.connection_id.in_(transferred)))

        if row is None:
            row = ChannelConnectionRow(id=self._new_id(), owner_user_id=owner_user_id, provider=provider, external_account_id=account, workspace_id=workspace)
        current_generation = (row.capabilities_json or {}).get(_BINDING_GENERATION) if row.status == "connected" else None
        said = (row.capabilities_json or {}).get(_THREAD_HINT)
        row.status = status
        row.external_account_name = external_account_name
        row.workspace_name = workspace_name
        row.bot_user_id = bot_user_id
        row.scopes_json = list(scopes or [])
        row.capabilities_json = dict(capabilities or {})
        row.capabilities_json.pop(_BINDING_GENERATION, None)
        if said:
            row.capabilities_json[_THREAD_HINT] = said
        row.metadata_json = dict(metadata or {})
        if attempt is not None:
            generation = current_generation or self._new_id()
            row.capabilities_json[_BINDING_GENERATION] = generation
            attempt.metadata_json = {
                **(attempt.metadata_json or {}),
                "connection_id": row.id,
                _BINDING_GENERATION: generation,
            }
        session.add(row)
        return row

    async def claim_thread_hint(self, connection_id: str) -> bool:
        """``True`` the first time for a connection, whichever Gateway asks."""
        return await self._set_thread_hint(connection_id, True)

    async def release_thread_hint(self, connection_id: str) -> None:
        """Undo a claim whose sentence was not delivered."""
        await self._set_thread_hint(connection_id, False)

    async def _set_thread_hint(self, connection_id: str, said: bool) -> bool:
        async def write(session: AsyncSession) -> bool:
            row = await session.scalar(select(ChannelConnectionRow).where(ChannelConnectionRow.id == connection_id, ChannelConnectionRow.status == "connected").with_for_update())
            if row is None or bool((row.capabilities_json or {}).get(_THREAD_HINT)) is said:
                return False
            await session.execute(
                update(ChannelConnectionRow)
                .where(ChannelConnectionRow.id == connection_id)
                # Not a change of the connection: its place in the owner's list stays.
                .values(capabilities_json={**(row.capabilities_json or {}), _THREAD_HINT: said}, updated_at=ChannelConnectionRow.updated_at)
            )
            return True

        return await self._write_connection(write, reserve_sqlite_writer=True)

    async def save_names(self, connection_id: str, owner: str, person: str | None, workspace: str | None) -> None:
        async with self.session_factory.begin() as session:
            await session.execute(
                update(ChannelConnectionRow)
                .where(ChannelConnectionRow.id == connection_id, ChannelConnectionRow.owner_user_id == owner, ChannelConnectionRow.status == "connected")
                .values(external_account_name=person, workspace_name=workspace)
            )

    async def connected_counts(self) -> dict[str, int]:
        async with reader_session(self.session_factory) as session:
            rows = await session.execute(select(ChannelConnectionRow.provider, func.count()).where(_personal_channel(), ChannelConnectionRow.status == "connected").group_by(ChannelConnectionRow.provider))
            return {provider: count for provider, count in rows}

    async def first_pending_expiry(self, *, owner_user_id: str, provider: str) -> datetime | None:
        async with reader_session(self.session_factory) as session:
            return self._coerce_datetime(
                await session.scalar(
                    select(func.min(ChannelOAuthStateRow.expires_at)).where(
                        ChannelOAuthStateRow.owner_user_id == owner_user_id, ChannelOAuthStateRow.provider == provider, ChannelOAuthStateRow.consumed_at.is_(None), ChannelOAuthStateRow.expires_at >= datetime.now(UTC)
                    )
                )
            )

    async def list_connections(self, owner_user_id: str, *, include_managed: bool = True) -> list[dict[str, Any]]:
        query = select(ChannelConnectionRow).where(ChannelConnectionRow.owner_user_id == owner_user_id)
        if not include_managed:
            query = query.where(_personal_channel())
        async with self.session_factory() as session:
            result = await session.execute(query.order_by(ChannelConnectionRow.updated_at.desc(), ChannelConnectionRow.id.desc()))
            return [self._connection_to_dict(row) for row in result.scalars()]

    async def disconnect_connection(self, *, connection_id: str, owner_user_id: str) -> bool:
        async with self.session_factory() as session:
            row = await session.scalar(select(ChannelConnectionRow).where(ChannelConnectionRow.id == connection_id, ChannelConnectionRow.owner_user_id == owner_user_id, _personal_channel()).with_for_update())
            if row is None:
                return False

            row.status = "revoked"
            credential = await session.get(ChannelCredentialRow, connection_id)
            if credential is not None:
                await session.delete(credential)
            await session.commit()
            return True

    async def restore_held_connection(self, connection_id: str, *, owner_user_id: str, session: AsyncSession | None = None) -> str:
        """Route a held binding again: ``restored``, ``changed_since`` when it is no longer held, or ``gone``.

        In the caller's transaction when it lends its ``session``.
        """
        if session is None:
            async with self.session_factory() as own, own.begin():
                return await self.restore_held_connection(connection_id, owner_user_id=owner_user_id, session=own)
        row = await session.get(ChannelConnectionRow, connection_id, with_for_update=True)
        if row is None or row.owner_user_id != owner_user_id:
            return "gone"
        if row.status != HELD_STATUS:
            return "changed_since"
        row.status = "connected"
        await session.flush()
        return "restored"

    async def disconnect_provider_connections(self, *, provider: str, persist_removal: Callable[[AsyncSession], Awaitable[None]] | None = None) -> int:
        """Revoke all active user connections for an instance-wide provider removal."""
        async with self.session_factory() as session:
            # A concurrent issuance must either commit before our sweep, or
            # see the changed provider version after the removal commits.
            await session.run_sync(lock_runtime_provider, provider)
            # Serialize against confirmation on the code before listing rows.
            # A confirmation which won the race will be included below.
            await session.run_sync(forget_provider_codes, provider)
            revoked = await session.run_sync(revoke_provider_connections, provider)
            if persist_removal is not None:
                await persist_removal(session)
            await session.commit()
            return revoked

    async def store_connection_context(
        self,
        connection_id: str,
        *,
        owner_user_id: str,
        provider: str,
        external_account_id: str,
        workspace_id: str | None,
        extra: dict[str, Any],
    ) -> bool:
        """Merge private context only while the captured binding is still connected."""
        if self._cipher is None:
            raise RuntimeError("channel connection encryption key is required")
        async with self.session_factory() as session:
            # The guarded write locks the parent on both SQLite and PostgreSQL.
            # Transfer/disconnect must finish before this check or wait until
            # our credential write commits, then revoke and delete it normally.
            result = await session.execute(
                update(ChannelConnectionRow)
                .where(
                    ChannelConnectionRow.id == connection_id,
                    ChannelConnectionRow.owner_user_id == owner_user_id,
                    ChannelConnectionRow.provider == provider,
                    ChannelConnectionRow.external_account_id == self._normalize_optional_identity(external_account_id),
                    ChannelConnectionRow.workspace_id == self._normalize_optional_identity(workspace_id),
                    ChannelConnectionRow.status == "connected",
                )
                .values(updated_at=ChannelConnectionRow.updated_at)
            )
            if result.rowcount != 1:
                return False
            await self._merge_credential_extra(session, connection_id, extra)
            await session.commit()
            return True

    async def _merge_credential_extra(self, session: AsyncSession, connection_id: str, extra: dict[str, Any]) -> None:
        """Merge encrypted context while the caller holds the connection row lock."""
        row = await session.get(ChannelCredentialRow, connection_id)
        if row is None:
            row = ChannelCredentialRow(connection_id=connection_id)
            session.add(row)
        previous = self._decrypt_optional_secret(row.encrypted_extra_json)
        merged = json.loads(previous) if previous else {}
        merged.update(extra)
        row.encrypted_extra_json = self._encrypt_optional_secret(json.dumps(merged, ensure_ascii=False))
        row.version = (row.version or 0) + 1

    async def store_credentials(
        self,
        connection_id: str,
        *,
        access_token: str | None,
        refresh_token: str | None = None,
        token_type: str | None = None,
        expires_at: datetime | None = None,
        refresh_expires_at: datetime | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        if self._cipher is None:
            raise RuntimeError("channel connection encryption key is required")
        async with self.session_factory() as session:
            row = await session.get(ChannelCredentialRow, connection_id)
            if row is None:
                row = ChannelCredentialRow(connection_id=connection_id)
                session.add(row)
            row.encrypted_access_token = self._encrypt_optional_secret(access_token)
            row.encrypted_refresh_token = self._encrypt_optional_secret(refresh_token)
            row.token_type = token_type
            row.expires_at = expires_at
            row.refresh_expires_at = refresh_expires_at
            row.encrypted_extra_json = self._encrypt_optional_secret(json.dumps(extra or {}, ensure_ascii=False))
            row.version = (row.version or 0) + 1
            await session.commit()

    async def get_credentials(self, connection_id: str) -> dict[str, Any] | None:
        if self._cipher is None:
            return None
        async with self.session_factory() as session:
            row = await session.get(ChannelCredentialRow, connection_id)
            if row is None:
                return None
            try:
                extra_raw = self._decrypt_optional_secret(row.encrypted_extra_json)
                return {
                    "connection_id": row.connection_id,
                    "access_token": self._decrypt_optional_secret(row.encrypted_access_token),
                    "refresh_token": self._decrypt_optional_secret(row.encrypted_refresh_token),
                    "token_type": row.token_type,
                    "expires_at": self._coerce_datetime(row.expires_at),
                    "refresh_expires_at": self._coerce_datetime(row.refresh_expires_at),
                    "extra": json.loads(extra_raw) if extra_raw else {},
                }
            except (InvalidToken, UnicodeError, json.JSONDecodeError):
                logger.warning(
                    "Unable to decrypt channel connection credentials; treating credentials as unavailable",
                    exc_info=True,
                )
                return None

    @staticmethod
    def hash_state(state: str) -> str:
        return hashlib.sha256(state.encode("utf-8")).hexdigest()

    async def create_oauth_state(
        self,
        *,
        owner_user_id: str,
        provider: str,
        state: str,
        expires_at: datetime,
        code_verifier: str | None = None,
        nonce_hash: str | None = None,
        redirect_after: str | None = None,
        requested_scopes: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        row = ChannelOAuthStateRow(
            state_hash=self.hash_state(state),
            owner_user_id=owner_user_id,
            provider=provider,
            code_verifier_encrypted=self._encrypt_optional_secret(code_verifier),
            nonce_hash=nonce_hash,
            redirect_after=redirect_after,
            requested_scopes_json=list(requested_scopes or []),
            metadata_json=_attempt_metadata(metadata),
            expires_at=expires_at,
        )
        async with self.session_factory() as session:
            session.add(row)
            await session.commit()

    async def create_oauth_state_within_cap(
        self,
        *,
        owner_user_id: str,
        provider: str,
        state: str,
        expires_at: datetime,
        max_pending: int,
        validate_issuance: Callable[[AsyncSession], Awaitable[int | None]] | None = None,
        now: datetime | None = None,
        code_verifier: str | None = None,
        nonce_hash: str | None = None,
        redirect_after: str | None = None,
        requested_scopes: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> bool:
        """Atomically enforce the per-(owner, provider) pending cap, then insert.

        delete-expired + count + insert run in a single transaction serialized
        per (owner, provider), so concurrent connect requests cannot each
        observe ``count < max_pending`` and all insert (which would leak past
        the cap). PostgreSQL takes a transaction-scoped advisory lock; SQLite
        serializes writers through the write lock the leading DELETE acquires.

        Returns ``True`` when the row was inserted, ``False`` when the cap is
        already reached.
        """
        current_time = now or datetime.now(UTC)
        async with self.session_factory() as session:
            await session.run_sync(lock_runtime_provider, provider, shared=True)
            await self._serialize_oauth_owner_scope(session, owner_user_id, provider)
            # Prune only this owner/provider's expired codes (the ones that affect
            # this cap), not every user's — avoids a global DELETE on each connect
            # POST. Issuing this write first also takes the SQLite database write
            # lock so the count below cannot race a concurrent inserter between
            # count and commit. Stale codes for other owners are pruned globally
            # by consume_oauth_state / delete_expired_oauth_states.
            await session.execute(
                delete(ChannelOAuthStateRow).where(
                    ChannelOAuthStateRow.owner_user_id == owner_user_id,
                    ChannelOAuthStateRow.provider == provider,
                    _expired(current_time),
                )
            )
            attempt_metadata = _attempt_metadata(metadata)
            if validate_issuance is not None:
                # After the leading DELETE has acquired the SQLite writer.
                version = await validate_issuance(session)
                if version is not None:
                    attempt_metadata[_BINDING_OWNER_VERSION] = version
            pending = await session.execute(
                select(func.count())
                .select_from(ChannelOAuthStateRow)
                .where(
                    ChannelOAuthStateRow.owner_user_id == owner_user_id,
                    ChannelOAuthStateRow.provider == provider,
                    ChannelOAuthStateRow.consumed_at.is_(None),
                    ChannelOAuthStateRow.expires_at >= current_time,
                )
            )
            if int(pending.scalar_one()) >= max_pending:
                await session.rollback()
                return False
            session.add(
                ChannelOAuthStateRow(
                    state_hash=self.hash_state(state),
                    owner_user_id=owner_user_id,
                    provider=provider,
                    code_verifier_encrypted=self._encrypt_optional_secret(code_verifier),
                    nonce_hash=nonce_hash,
                    redirect_after=redirect_after,
                    requested_scopes_json=list(requested_scopes or []),
                    metadata_json=attempt_metadata,
                    expires_at=expires_at,
                )
            )
            await session.commit()
            return True

    async def _serialize_oauth_owner_scope(self, session: AsyncSession, owner_user_id: str, provider: str) -> None:
        """Serialize concurrent pending-cap transactions for one (owner, provider).

        On PostgreSQL this takes a transaction-scoped advisory lock so concurrent
        issuers run their count+insert one at a time. On SQLite the leading
        DELETE in the caller's transaction already acquires the database write
        lock, which serializes writers, so no extra lock is required.
        """
        try:
            dialect = session.bind.dialect.name if session.bind is not None else ""
        except Exception:
            dialect = ""
        if dialect == "postgresql":
            await session.execute(text("SELECT pg_advisory_xact_lock(:lock_key)"), {"lock_key": self._oauth_scope_lock_key(owner_user_id, provider)})

    @staticmethod
    def _oauth_scope_lock_key(owner_user_id: str, provider: str) -> int:
        digest = hashlib.sha256(f"{owner_user_id}\x00{provider}".encode()).digest()
        # 63-bit non-negative key for pg_advisory_xact_lock(bigint).
        return int.from_bytes(digest[:8], "big") & 0x7FFFFFFFFFFFFFFF

    async def delete_expired_oauth_states(self, *, now: datetime | None = None) -> int:
        current_time = now or datetime.now(UTC)
        async with self.session_factory() as session:
            result = await session.execute(delete(ChannelOAuthStateRow).where(_expired(current_time)))
            await session.commit()
            return int(result.rowcount or 0)

    async def count_oauth_states(
        self,
        *,
        owner_user_id: str,
        provider: str,
        active_only: bool = False,
        now: datetime | None = None,
    ) -> int:
        current_time = now or datetime.now(UTC)
        conditions = [
            ChannelOAuthStateRow.owner_user_id == owner_user_id,
            ChannelOAuthStateRow.provider == provider,
        ]
        if active_only:
            conditions.extend(
                [
                    ChannelOAuthStateRow.consumed_at.is_(None),
                    ChannelOAuthStateRow.expires_at >= current_time,
                ]
            )

        async with self.session_factory() as session:
            result = await session.execute(select(func.count()).select_from(ChannelOAuthStateRow).where(*conditions))
            return int(result.scalar_one())

    async def consume_oauth_state(
        self,
        *,
        provider: str,
        state: str,
        now: datetime | None = None,
    ) -> dict[str, Any] | None:
        current_time = now or datetime.now(UTC)
        state_hash = self.hash_state(state)
        async with self.session_factory() as session:
            await session.execute(delete(ChannelOAuthStateRow).where(_expired(current_time)))
            row = await session.scalar(select(ChannelOAuthStateRow).where(ChannelOAuthStateRow.state_hash == state_hash, _personal_code()).with_for_update())
            if row is None or row.provider != provider or row.consumed_at is not None or not await _binding_owner_live(session, row):
                await session.commit()
                return None
            current_time = now or datetime.now(UTC)
            expires_at = self._coerce_datetime(row.expires_at)
            if expires_at is not None and expires_at < current_time:
                await session.commit()
                return None

            # Conditional UPDATE so two concurrent workers cannot both consume
            # the same binding code: only the writer that flips consumed_at
            # from NULL wins.
            result = await session.execute(
                update(ChannelOAuthStateRow)
                .where(
                    ChannelOAuthStateRow.state_hash == state_hash,
                    ChannelOAuthStateRow.consumed_at.is_(None),
                )
                .values(consumed_at=current_time)
            )
            await session.commit()
            if result.rowcount != 1:
                return None
            return {
                "owner_user_id": row.owner_user_id,
                "provider": row.provider,
                "requested_scopes": row.requested_scopes_json or [],
                "metadata": _attempt_metadata(row.metadata_json),
                "redirect_after": row.redirect_after,
            }

    async def get_pending_binding_metadata(self, *, provider: str, state: str) -> dict[str, Any] | None:
        """Recheck the owner before exposing a new code or preparing its confirmation."""
        statement = select(ChannelOAuthStateRow).where(
            ChannelOAuthStateRow.state_hash == self.hash_state(state),
            ChannelOAuthStateRow.provider == provider,
            _personal_code(),
            ChannelOAuthStateRow.consumed_at.is_(None),
            ChannelOAuthStateRow.expires_at >= datetime.now(UTC),
        )
        async with self.session_factory() as session:
            row = await session.scalar(statement)
            if row is None or not await _binding_owner_live(session, row):
                return None
            return _attempt_metadata(row.metadata_json)

    def _identity_hash(self, external_account_id: str | None, workspace_id: str | None) -> str:
        return self.hash_state(json.dumps((self._normalize_optional_identity(external_account_id), self._normalize_optional_identity(workspace_id))))

    async def reserve_binding_code(self, *, provider: str, state: str, external_account_id: str, workspace_id: str | None) -> None:
        """Leave an unused code to the first account seen to post it where others read it."""

        async def write(session: AsyncSession) -> None:
            attempt = await session.scalar(
                select(ChannelOAuthStateRow).where(ChannelOAuthStateRow.state_hash == self.hash_state(state), ChannelOAuthStateRow.provider == provider, ChannelOAuthStateRow.consumed_at.is_(None), _personal_code()).with_for_update()
            )
            if attempt is not None and _POSTED_BY not in (attempt.metadata_json or {}):
                attempt.metadata_json = {**(attempt.metadata_json or {}), _POSTED_BY: self._identity_hash(external_account_id, workspace_id)}

        await self._write_connection(write, reserve_sqlite_writer=True)

    async def confirm_binding(
        self,
        *,
        provider: str,
        state: str,
        external_account_id: str,
        workspace_id: str | None,
        platform_event_id: str | None = None,
        external_account_name: str | None = None,
        workspace_name: str | None = None,
        workspace_name_from_attempt: Callable[[dict[str, Any]], str | None] | None = None,
        metadata: dict[str, Any] | None = None,
        credential_extra: dict[str, Any] | None = None,
        now: datetime | None = None,
    ) -> BindingConfirmation | None:
        """Commit a validated platform binding and its browser receipt together.

        The code determines the owner. A replay of the same event can read
        the committed result during the code's lifetime without writing it again.
        Private credential_extra is encrypted in this transaction on first
        confirmation only. Replays must not overwrite fresher private context.
        The optional name resolver reads the locked attempt's metadata and must
        perform no I/O. Platform lookups belong before confirmation.
        """
        if not state or not external_account_id:
            return None
        state_hash = self.hash_state(state)
        workspace = self._normalize_optional_identity(workspace_id)
        event_fingerprint = self.hash_state(json.dumps((external_account_id, workspace, platform_event_id))) if platform_event_id else None

        async def write(session: AsyncSession) -> BindingConfirmation | None:
            await session.execute(delete(ChannelOAuthStateRow).where(_expired(now or datetime.now(UTC))))
            attempt = await session.scalar(select(ChannelOAuthStateRow).where(ChannelOAuthStateRow.state_hash == state_hash, ChannelOAuthStateRow.provider == provider, _personal_code()).with_for_update())
            if attempt is None or not await _binding_owner_live(session, attempt):
                return None
            posted_by = (attempt.metadata_json or {}).get(_POSTED_BY)
            if posted_by is not None and posted_by != self._identity_hash(external_account_id, workspace_id):
                return None
            confirmed_at = now or datetime.now(UTC)
            expires_at = self._coerce_datetime(attempt.expires_at)
            if expires_at is None or expires_at < confirmed_at:
                return None
            if attempt.consumed_at is not None:
                receipt = attempt.metadata_json or {}
                if not event_fingerprint or receipt.get(_BINDING_EVENT) != event_fingerprint:
                    return None
                connection_id = await self._active_receipt(session, attempt.owner_user_id, provider, state_hash, confirmed_at)
                return BindingConfirmation(attempt.owner_user_id, connection_id, replayed=True) if connection_id else None

            attempt_workspace_name = workspace_name_from_attempt(_attempt_metadata(attempt.metadata_json)) if workspace_name_from_attempt is not None else None
            row = await self._upsert_connection_row(
                session,
                owner_user_id=attempt.owner_user_id,
                provider=provider,
                external_account_id=external_account_id,
                external_account_name=external_account_name,
                workspace_id=workspace_id,
                workspace_name=attempt_workspace_name or workspace_name,
                metadata=metadata,
                attempt=attempt,
            )
            row.metadata_json = {**row.metadata_json, "_connected_at": confirmed_at.isoformat()}
            attempt.consumed_at = confirmed_at
            if event_fingerprint:
                attempt.metadata_json = {**attempt.metadata_json, _BINDING_EVENT: event_fingerprint}
            if credential_extra is not None:
                await session.flush()  # The credential references the newly bound connection.
                await self._merge_credential_extra(session, row.id, credential_extra)
            return BindingConfirmation(attempt.owner_user_id, row.id)

        try:
            return await self._write_connection(write, reserve_sqlite_writer=True)
        except _ManagedBotIdentity:
            return None

    async def get_binding_connection_id(self, *, owner_user_id: str, provider: str, attempt_id: str, now: datetime | None = None, retain_result: bool = False) -> str | None:
        """Read the active connection confirmed by this owner's short-lived binding attempt."""
        async with reader_session(self.session_factory) as session:
            return await self._active_receipt(session, owner_user_id, provider, attempt_id, (now or datetime.now(UTC)) - (_RECEIPT_GRACE if retain_result else timedelta()))

    @staticmethod
    async def _active_receipt(session: AsyncSession, owner_user_id: str, provider: str, attempt_id: str, now: datetime) -> str | None:
        return await session.scalar(
            select(ChannelConnectionRow.id)
            .join(ChannelOAuthStateRow, ChannelConnectionRow.id == ChannelOAuthStateRow.metadata_json["connection_id"].as_string())
            .where(
                ChannelOAuthStateRow.state_hash == attempt_id,
                _personal_code(),
                _personal_channel(),
                ChannelOAuthStateRow.owner_user_id == owner_user_id,
                ChannelOAuthStateRow.provider == provider,
                ChannelOAuthStateRow.consumed_at.is_not(None),
                ChannelOAuthStateRow.expires_at >= now,
                ChannelConnectionRow.owner_user_id == owner_user_id,
                ChannelConnectionRow.provider == provider,
                ChannelConnectionRow.status == "connected",
                ChannelConnectionRow.capabilities_json[_BINDING_GENERATION].as_string() == ChannelOAuthStateRow.metadata_json[_BINDING_GENERATION].as_string(),
            )
        )

    async def find_connection_by_external_identity(
        self,
        *,
        provider: str,
        external_account_id: str,
        workspace_id: str | None = None,
        status: str = "connected",
        session: AsyncSession | None = None,
    ) -> dict[str, Any] | None:
        async with lent_or_own(session, self.session_factory) as reader:
            result = await reader.execute(
                select(ChannelConnectionRow)
                .where(
                    ChannelConnectionRow.provider == provider,
                    ChannelConnectionRow.external_account_id == self._normalize_optional_identity(external_account_id),
                    ChannelConnectionRow.workspace_id == self._normalize_optional_identity(workspace_id),
                    ChannelConnectionRow.status == status,
                )
                .order_by(ChannelConnectionRow.updated_at.desc(), ChannelConnectionRow.id.desc())
                .limit(1)
                .execution_options(populate_existing=True)
            )
            row = result.scalar_one_or_none()
            return self._connection_to_dict(row) if row is not None else None

    async def set_thread_id(
        self,
        *,
        connection_id: str,
        owner_user_id: str,
        provider: str,
        external_conversation_id: str,
        thread_id: str,
        external_topic_id: str | None = None,
    ) -> None:
        """Bind a conversation to ``thread_id``, creating or replacing its row (``/new``).

        One atomic upsert on the natural key: two writers binding the same new
        conversation cannot both insert, and the row ID changes on every
        rebinding so it stays a replacement token (A -> B -> A).
        """
        topic_id = external_topic_id or ""
        async with self.session_factory() as session:
            dialect = session.get_bind().dialect.name
            insert = {"postgresql": postgres_insert, "sqlite": sqlite_insert}.get(dialect)
            if insert is None:
                raise ValueError("unsupported channel database")
            if dialect == "postgresql":
                # Match parent-before-mapping writers. Otherwise a speculative
                # insert can hold the unique mapping key while its foreign-key
                # check waits for a parent that is itself about to insert it.
                await session.scalar(select(ChannelConnectionRow.id).where(ChannelConnectionRow.id == connection_id).with_for_update(read=True, key_share=True))
            # The opaque row ID is a replacement token, including A -> B -> A.
            # Update by the natural key atomically: concurrent primary-key
            # reassignment through loaded ORM rows would lose that guarantee.
            statement = insert(ChannelConversationRow).values(
                id=self._new_id(),
                connection_id=connection_id,
                owner_user_id=owner_user_id,
                provider=provider,
                external_conversation_id=external_conversation_id,
                external_topic_id=topic_id,
                thread_id=thread_id,
            )
            await session.execute(
                statement.on_conflict_do_update(
                    index_elements=["connection_id", "external_conversation_id", "external_topic_id"],
                    set_={"id": statement.excluded.id, "thread_id": thread_id, "owner_user_id": owner_user_id, "provider": provider, "updated_at": datetime.now(UTC)},
                )
            )
            await session.commit()

    async def claim_thread_id(
        self,
        *,
        connection_id: str,
        owner_user_id: str,
        provider: str,
        external_conversation_id: str,
        thread_id: str,
        external_topic_id: str | None = None,
    ) -> str:
        """Bind a conversation to ``thread_id`` unless it is bound already; return its thread.

        The first binding of a conversation, unlike ``set_thread_id``'s
        rebinding (``/new``): two Gateway instances that both created a thread
        for one new conversation must converge on one of them. A single
        ``INSERT ... ON CONFLICT DO NOTHING`` lets the first writer win, and
        the SELECT in the same transaction returns whichever row won (Postgres
        READ COMMITTED reads the peer's committed row; SQLite serializes
        writers).
        """
        topic_id = external_topic_id or ""
        async with self.session_factory() as session:
            dialect = session.get_bind().dialect.name
            insert = {"postgresql": postgres_insert, "sqlite": sqlite_insert}.get(dialect)
            if insert is None:
                raise ValueError("unsupported channel database")
            if dialect == "postgresql":
                # Same parent-before-mapping lock order as ``set_thread_id``.
                await session.scalar(select(ChannelConnectionRow.id).where(ChannelConnectionRow.id == connection_id).with_for_update(read=True, key_share=True))
            await session.execute(
                insert(ChannelConversationRow)
                .values(
                    id=self._new_id(),
                    connection_id=connection_id,
                    owner_user_id=owner_user_id,
                    provider=provider,
                    external_conversation_id=external_conversation_id,
                    external_topic_id=topic_id,
                    thread_id=thread_id,
                )
                .on_conflict_do_nothing(index_elements=["connection_id", "external_conversation_id", "external_topic_id"])
            )
            bound = (
                await session.execute(
                    select(ChannelConversationRow.thread_id).where(
                        ChannelConversationRow.connection_id == connection_id,
                        ChannelConversationRow.external_conversation_id == external_conversation_id,
                        ChannelConversationRow.external_topic_id == topic_id,
                    )
                )
            ).scalar_one()
            await session.commit()
            return bound

    async def get_thread_id(
        self,
        connection_id: str,
        external_conversation_id: str,
        external_topic_id: str | None = None,
    ) -> str | None:
        async with self.session_factory() as session:
            stmt = select(ChannelConversationRow.thread_id).where(
                ChannelConversationRow.connection_id == connection_id,
                ChannelConversationRow.external_conversation_id == external_conversation_id,
                ChannelConversationRow.external_topic_id == (external_topic_id or ""),
            )
            return (await session.execute(stmt)).scalar_one_or_none()
