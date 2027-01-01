"""Installation settings, connected accounts and pending browser sign-ins."""

from datetime import datetime
from uuid import uuid4

from sqlalchemy import JSON, BigInteger, Boolean, CheckConstraint, DateTime, Double, ForeignKey, Index, String, Text, false, text
from sqlalchemy.orm import Mapped, mapped_column

from deerflow.persistence.base import Base


class ConnectionServiceRow(Base):
    __tablename__ = "connection_services"

    service_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean)
    enabled_by: Mapped[str] = mapped_column(String(128))
    enabled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ConnectionClientRow(Base):
    __tablename__ = "connection_clients"
    __table_args__ = (CheckConstraint("source IN ('registered', 'provided')", name="ck_connection_clients_source"),)

    client_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    client_id: Mapped[str] = mapped_column(String(255))
    client_secret_enc: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(16))
    redirect_uri: Mapped[str] = mapped_column(String(512))
    refused_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    set_by: Mapped[str] = mapped_column(String(128))
    set_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    issued_hosts: Mapped[list[str] | None] = mapped_column(JSON(none_as_null=True))


class ProviderAppRow(Base):
    """What an administrator chose for a client the provider has an app for, and the sign-in service's last word."""

    __tablename__ = "provider_apps"

    app: Mapped[str] = mapped_column(String(64), primary_key=True)
    # ``own`` or ``provider``; empty means that nobody chose.
    in_use: Mapped[str | None] = mapped_column(String(16))
    in_use_by: Mapped[str | None] = mapped_column(String(128))
    in_use_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    private_allowed: Mapped[bool] = mapped_column(Boolean, server_default=false())
    private_by: Mapped[str | None] = mapped_column(String(128))
    private_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # ``open``, ``stopped`` or ``ended``, and when the service was asked; empty means that it never answered.
    state: Mapped[str] = mapped_column(String(16), server_default="open")
    state_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ServiceConnectionRow(Base):
    __tablename__ = "service_connections"
    __table_args__ = (
        CheckConstraint("scope IN ('company', 'personal') AND ((scope = 'company') = (owner_user_id IS NULL))", name="ck_service_connections_scope"),
        CheckConstraint("method IN ('sign-in', 'key') AND ((method = 'sign-in') = (client_id IS NOT NULL))", name="ck_service_connections_method"),
        CheckConstraint("state IN ('connected', 'needs-reconnect') AND ((state = 'connected') = (state_reason IS NULL))", name="ck_service_connections_state"),
        CheckConstraint("state_reason IS NULL OR state_reason IN ('token-refused', 'renewal-refused', 'key-refused', 'client-replaced')", name="ck_service_connections_reason"),
        Index("uq_service_connections_company", "service_id", unique=True, sqlite_where=text("scope = 'company'"), postgresql_where=text("scope = 'company'")),
        Index("uq_service_connections_personal", "service_id", "owner_user_id", unique=True, sqlite_where=text("scope = 'personal'"), postgresql_where=text("scope = 'personal'")),
        Index("ix_service_connections_owner", "owner_user_id"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=lambda: uuid4().hex)
    service_id: Mapped[str] = mapped_column(String(64))
    scope: Mapped[str] = mapped_column(String(16))
    owner_user_id: Mapped[str | None] = mapped_column(String(64))
    method: Mapped[str] = mapped_column(String(8))
    client_id: Mapped[str | None] = mapped_column(String(255))
    connected_by: Mapped[str] = mapped_column(String(128))
    connected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    account_label: Mapped[str | None] = mapped_column(String(200))
    scopes_granted: Mapped[list[str]] = mapped_column(JSON)
    state: Mapped[str] = mapped_column(String(24))
    state_reason: Mapped[str | None] = mapped_column(String(24))
    state_since: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    access_token_enc: Mapped[str] = mapped_column(Text)
    refresh_token_enc: Mapped[str | None] = mapped_column(Text)
    access_expires_at: Mapped[float | None] = mapped_column(Double)
    last_ok_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(BigInteger, default=1)
    refresh_lease_owner: Mapped[str | None] = mapped_column(String(36))
    refresh_lease_until: Mapped[float | None] = mapped_column(Double)
    issued_hosts: Mapped[list[str] | None] = mapped_column(JSON(none_as_null=True))
    # Whose app holds this access, also for its renewal: the company's ``own`` or the ``provider``'s.
    client_origin: Mapped[str] = mapped_column(String(16), server_default="own")
    # Judged at each sign-in with the provider's app; empty means never judged.
    private_account: Mapped[bool | None] = mapped_column(Boolean)
    # What everybody may do with the company's account, ``WITH`` or ``WITHOUT``. A person's own has none here.
    choice: Mapped[str | None] = mapped_column(String(16))
    # Private to this credential installation. A version mismatch invalidates both the sign-in and the account proof.
    credential_sign_in: Mapped[str | None] = mapped_column(String(32))
    credential_version: Mapped[int | None] = mapped_column(BigInteger)
    account_binding: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))

    def to_dict(self, *, exclude: set[str] | None = None) -> dict:
        return super().to_dict(exclude={"credential_sign_in", "credential_version", "account_binding"} | (exclude or set()))

    def __repr__(self) -> str:
        return "ServiceConnectionRow()"


class ServiceSignInRow(Base):
    __tablename__ = "service_sign_ins"
    __table_args__ = (
        CheckConstraint("scope IN ('company', 'personal')", name="ck_service_sign_ins_scope"),
        Index("ix_service_sign_ins_user", "user_id", "created_at"),
        Index("ix_service_sign_ins_outcome", "user_id", "outcome_at"),
    )

    state_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64))
    service_id: Mapped[str] = mapped_column(String(64))
    scope: Mapped[str] = mapped_column(String(16))
    client_id: Mapped[str] = mapped_column(String(255))
    code_verifier_enc: Mapped[str] = mapped_column(Text)
    return_to: Mapped[str] = mapped_column(String(512))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    outcome: Mapped[str | None] = mapped_column(String(32))
    outcome_detail: Mapped[str | None] = mapped_column(String(200))
    outcome_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    outcome_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    client_origin: Mapped[str] = mapped_column(String(16), server_default="own")
    # The refused account's name, for the person who signed in; emptied when it is read.
    outcome_account: Mapped[str | None] = mapped_column(String(200))
    # What an administrator named for the company's connection before signing in. Empty: a connection in place keeps its own.
    choice: Mapped[str | None] = mapped_column(String(16))
    # Whether it is to enable the service, and the switch's time as the attempt began.
    switches_on: Mapped[bool] = mapped_column(Boolean, server_default=false())
    switch_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The synth a person's own account is for, and whether it was switched on there once connected.
    synth_id: Mapped[str | None] = mapped_column(String(32))
    switched_on: Mapped[bool | None] = mapped_column(Boolean)


# What may be done with an account: everything the service offers here, or only the tools the provider sorted as
# ordinary. It is saved with a person's switch for a synth, with the company's connection, and with its switch for
# a synth in the extensions file. Anything else, an empty value too, gives nothing.
WITH, WITHOUT = "with", "without"


class SynthConnectionGrantRow(Base):
    """A person enabled their own connection for a single synth."""

    __tablename__ = "synth_connection_grants"
    __table_args__ = (Index("ix_synth_connection_grants_user", "user_id"),)

    agent_instance_id: Mapped[str] = mapped_column(String(32), ForeignKey("agent_instances.id", ondelete="CASCADE"), primary_key=True)
    connection_id: Mapped[str] = mapped_column(String(32), ForeignKey("service_connections.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64))
    granted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    choice: Mapped[str | None] = mapped_column(String(16))
