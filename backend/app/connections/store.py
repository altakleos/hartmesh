"""Database transactions and installation-bound secret handling for service connections."""

from __future__ import annotations

from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy import delete, or_, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.connections.sign_in_service import SignInServiceSettings
from app.gateway.provider_keys.cipher import ProviderKeyCipher, UnreadableProviderKey
from deerflow.agent_instances.contract import Refusal
from deerflow.mcp.service_catalog import ServiceCatalog
from deerflow.mcp.service_host_binding import address_hosts, client_hosts, connection_hosts
from deerflow.persistence.service_connections.model import ConnectionClientRow, ProviderAppRow, ServiceConnectionRow, ServiceSignInRow
from deerflow.persistence.service_connections.sql import ServiceConnectionRepository, end_lost_exchanges, old_losses, past_sign_ins


class ConnectionRefusal(Refusal):
    """Browser and operator descriptions of one refusal, with no stored secrets."""

    def __init__(self, reason: str, detail: str, *, operator_message: str | None = None, status=409, **extra):
        super().__init__(detail, reason=reason, status=status, **extra)
        self.operator_message = operator_message if operator_message is not None else detail


def unavailable(cause: str) -> ConnectionRefusal:
    return ConnectionRefusal("sign-in-unavailable", "Connections cannot be made on this installation right now. Ask your provider.", operator_message=f"sign-in-unavailable: {cause}", cause=cause)


@dataclass(frozen=True)
class Registration:
    """An app as this installation uses it. No secret where it has none or none can be read."""

    client_id: str
    secret: str | None = field(repr=False)
    hosts: tuple[str, ...] | None
    redirect_uri: str | None
    source: str = "provided"
    refused: bool = False


class ConnectionStore:
    """The harness and the CLI use synchronous sessions on the application's configured database."""

    def __init__(self, sessions: sessionmaker[Session] | None, cipher: ProviderKeyCipher | None, catalog: ServiceCatalog):
        self.sessions = sessions
        self.cipher = cipher
        self.catalog = catalog
        self.sign_in_settings = SignInServiceSettings()
        self.provider_name: str | None = None

    def registration(self, session, client_key: str, origin: str, *, for_use: bool = False) -> Registration | None:
        """The company's ``own`` app from its row, or the ``provider``'s from this installation's settings.

        ``for_use`` locks the row and rotates its secret, so it needs a writer.
        """
        if origin != "own":
            settings, hosts = self.sign_in_settings, address_hosts(self.catalog.sign_in_address)
            if not settings.client_id or not settings.client_secret or not hosts:
                return None
            return Registration(settings.client_id, settings.client_secret, tuple(hosts), getattr(self, "return_address", None))
        row = session.get(ConnectionClientRow, client_key, with_for_update=for_use)
        if row is None:
            return None
        if for_use:
            secret = self.open_client_secret(row, session=session)
        else:
            opened = self.inspect_client(row)
            secret = opened.key if opened else None
        return Registration(row.client_id, secret, tuple(row.issued_hosts) if row.issued_hosts is not None else None, row.redirect_uri, row.source, row.refused_at is not None)

    def _provider_app(self, entry) -> bool:
        """Whether the pack and the settings give this installation the provider's app for this service."""
        return self.catalog.with_origin(entry, "provider") is not None and self.registration(None, entry.client_key, "provider") is not None

    def provider_apps(self) -> list[str]:
        """The client keys whose provider's app this installation can use; none while they are closed."""
        return sorted({entry.client_key for entry in self.catalog.entries() if self._provider_app(entry)})

    def offers_chat_app(self, channels, name: str) -> bool:
        """Whether the pack gives the provider's app for this chat service, and the address, ID and secret to add it with are there."""
        return channels.shared_offered(name) and self.registration(None, name, "provider") is not None

    def provider_app_state(self, session, entry) -> str | None:
        """The sign-in service's last word on the provider's app, ``open`` until it says one. None where the app is not there."""
        if not self._provider_app(entry):
            return None
        return session.scalar(select(ProviderAppRow.state).where(ProviderAppRow.app == entry.client_key)) or "open"

    def app_for_sign_in(self, session, entry, own: ConnectionClientRow | None) -> str:
        """Whose app a new sign-in uses: what an administrator chose, if that app is there, else the company's ``own``, working or not, else the ``provider``'s."""
        if not self._provider_app(entry):
            return "own"
        if own is None:
            return "provider"
        return session.scalar(select(ProviderAppRow.in_use).where(ProviderAppRow.app == entry.client_key)) or "own"

    def work_account_claim(self, entry) -> str | None:
        """What the ``id_token`` of a work account has with the provider's app. None where nobody tells private accounts apart."""
        return self.catalog.shared_apps()[entry.client_key].work_account_claim if self._provider_app(entry) else None

    def private_accounts_allowed(self, session, entry) -> bool | None:
        """The administrators' decision, read anew each time. None where nobody tells private accounts apart."""
        if self.work_account_claim(entry) is None:
            return None
        return bool(session.scalar(select(ProviderAppRow.private_allowed).where(ProviderAppRow.app == entry.client_key)))

    @contextmanager
    def transaction(self, *, write: bool = False):
        if self.sessions is None:
            raise unavailable("no-database")
        try:
            with self.sessions.begin() as session:
                connection = session.connection()
                if connection.dialect.name == "sqlite":
                    connection.exec_driver_sql("BEGIN IMMEDIATE" if write else "BEGIN")
                elif not write:
                    connection.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                yield session
        except SQLAlchemyError as exc:
            origin = getattr(exc, "orig", None)
            missing = getattr(origin, "sqlstate", None) == "42P01" or str(origin).startswith("no such table:")
            message = "the database has no connection tables; this release has not started on it yet" if missing else "the database cannot be reached: database operation failed"
            raise ConnectionRefusal("sign-in-unavailable", "The connections database is unavailable.", operator_message=message, status=503) from None

    def open(self, variable: str, ciphertext: str | None):
        """Return an opened value, or None when unavailable or unreadable. Never log plaintext or row ids."""
        if not self.cipher or not ciphertext:
            return None
        try:
            return self.cipher.unwrap(variable, ciphertext)
        except UnreadableProviderKey:
            return None

    @staticmethod
    def credential_columns(row):
        """Each field has a distinct binding to its purpose and stored row."""
        purpose = "access" if row.method == "sign-in" else "key"
        yield "access_token_enc", f"service-connection:{row.id}:{purpose}", row.access_token_enc
        if row.refresh_token_enc is not None:
            yield "refresh_token_enc", f"service-connection:{row.id}:refresh", row.refresh_token_enc

    def inspect_credentials(self, row):
        return [(column, variable, self.open(variable, ciphertext)) for column, variable, ciphertext in self.credential_columns(row)]

    def inspect_client(self, client):
        return self.open(f"connection-client:{client.client_key}:secret", client.client_secret_enc)

    def _rotate_client(self, row, opened, session=None):
        if opened is None or not opened.under_previous:
            return 0
        wrapped = self.cipher.wrap(f"connection-client:{row.client_key}:secret", opened.key)
        with nullcontext(session) if session is not None else self.transaction(write=True) as writer:
            written = ServiceConnectionRepository(writer).rewrap_client(row.client_key, expected=row.client_secret_enc, ciphertext=wrapped)
        return 1 if written else None

    def _rotate_credentials(self, row, inspected, session=None):
        changed = {column: self.cipher.wrap(variable, value.key) for column, variable, value in inspected if value is not None and value.under_previous}
        if not changed:
            return 0
        with nullcontext(session) if session is not None else self.transaction(write=True) as writer:
            written = ServiceConnectionRepository(writer).rewrap_connection(
                row.id, version=row.version, access_token_enc=changed.get("access_token_enc", row.access_token_enc), refresh_token_enc=changed.get("refresh_token_enc", row.refresh_token_enc)
            )
        return len(changed) if written else None

    def open_client_secret(self, row, *, session=None):
        """Open for use and rotate if needed. A superseded read gives the caller no credential.

        Supply the active writer for a compound operation, or pass a detached row.
        """
        value = self.inspect_client(row)
        if value is None or self._rotate_client(row, value, session) is None:
            return None
        return value.key

    def open_connection_secrets(self, row, *, session=None):
        """Open access/key and optional refresh together, observing any concurrent token replacement."""
        inspected = self.inspect_credentials(row)
        if any(value is None for _, _, value in inspected) or self._rotate_credentials(row, inspected, session) is None:
            return None
        values = {column: value.key for column, _, value in inspected}
        return values["access_token_enc"], values.get("refresh_token_enc")

    def bind_legacy_credentials(self) -> tuple[int, int]:
        """Record the first known hosts without overwriting a credential issuance."""
        if self.sessions is None:
            return 0, 0
        connection_count = client_count = 0
        entries = self.catalog.valid_entries()
        provided = {entry.client_key: client_hosts(entry) for entry in entries if entry.client == "provided"}
        with self.transaction(write=True) as session:
            # Clients before connections, as everywhere.
            for client_key, hosts in provided.items():
                client_count += session.execute(
                    update(ConnectionClientRow).where(ConnectionClientRow.client_key == client_key, ConnectionClientRow.source == "provided", ConnectionClientRow.issued_hosts.is_(None)).values(issued_hosts=hosts)
                ).rowcount
            for entry in entries:
                connection_count += session.execute(
                    update(ServiceConnectionRow).where(ServiceConnectionRow.service_id == entry.id, ServiceConnectionRow.client_origin == "own", ServiceConnectionRow.issued_hosts.is_(None)).values(issued_hosts=connection_hosts(entry))
                ).rowcount
        return connection_count, client_count

    def sweep(self) -> int:
        """Retire expired verifier rows and rewrap previous ciphertext with the original write fences."""
        if self.sessions is None:
            return 0
        with self.transaction(write=True) as session:
            now = datetime.now(UTC)
            session.execute(delete(ServiceSignInRow).where(or_(past_sign_ins(now), old_losses(now))))
            # After the clearing: nobody was told of these yet, and nobody asks where the app is not offered any more.
            end_lost_exchanges(session, now)
            ServiceConnectionRepository(session).forget_accounts(datetime.now(UTC))
        if self.cipher is None:
            return 0

        # A large installation must not keep its SQLite writer or PostgreSQL
        # row locks for the time it takes to open the whole credential store.
        with self.transaction() as session:
            clients = list(session.scalars(select(ConnectionClientRow).where(ConnectionClientRow.client_secret_enc.is_not(None))))
            connections = list(session.scalars(select(ServiceConnectionRow)))
            session.expunge_all()
        changed = sum(self._rotate_client(client, self.inspect_client(client)) or 0 for client in clients)
        changed += sum(self._rotate_credentials(row, self.inspect_credentials(row)) or 0 for row in connections)
        return changed
