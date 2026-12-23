"""Installation-wide pause state. A missing row preserves legacy operation."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import Boolean, DateTime, String, delete, select, text
from sqlalchemy.orm import Mapped, Session, mapped_column

from deerflow.persistence.base import Base
from deerflow.persistence.channel_connections.model import ChannelOAuthStateRow
from deerflow.persistence.channel_runtime_configs.model import ChannelRuntimeConfigRow
from deerflow.persistence.channel_runtime_configs.sql import lock_runtime_provider
from deerflow.persistence.readers import reader_session


class MissingConfiguration(Exception):
    """The shared app has no saved credentials to start."""


class ChannelSwitchRow(Base):
    __tablename__ = "channel_switches"

    provider: Mapped[str] = mapped_column(String(64), primary_key=True)
    switched_on: Mapped[bool] = mapped_column(Boolean)
    actor: Mapped[str] = mapped_column(String(128))
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


@dataclass(frozen=True)
class ChannelSwitch:
    switched_on: bool
    actor: str
    changed_at: datetime

    def permits(self, sent: datetime) -> bool:
        return self.switched_on and sent >= self.changed_at


def _snapshot(row: ChannelSwitchRow) -> ChannelSwitch:
    stamp = row.changed_at
    return ChannelSwitch(row.switched_on, row.actor, stamp.astimezone(UTC) if stamp.tzinfo else stamp.replace(tzinfo=UTC))


async def current(sessions) -> dict[str, ChannelSwitch]:
    async with reader_session(sessions) as db:
        return {row.provider: _snapshot(row) for row in await db.scalars(select(ChannelSwitchRow))}


def hold_app(db: Session, provider: str) -> None:
    """Become the only writer of the app's keys, switch and codes. Take this before any row lock."""
    if db.get_bind().dialect.name == "sqlite":
        db.execute(text("UPDATE channel_switches SET switched_on=switched_on WHERE 0"))
    lock_runtime_provider(db, provider)


async def lock_app(db, provider: str) -> None:
    await db.run_sync(hold_app, provider)


def _store(db, row: ChannelSwitchRow | None, provider: str, enabled: bool, actor: str) -> ChannelSwitchRow:
    now = datetime.now(UTC)
    if row is None:
        row = ChannelSwitchRow(provider=provider)
        db.add(row)
    else:
        # Followers order changes by time, also when a clock was set back.
        now = max(now, _snapshot(row).changed_at + timedelta(microseconds=1))
    row.switched_on, row.actor, row.changed_at = enabled, actor, now
    return row


def switch_on(db: Session, provider: str, actor: str) -> None:
    """Record who brought an app without usable keys into service, beside the keys. Needs ``hold_app``."""
    _store(db, db.get(ChannelSwitchRow, provider), provider, True, actor)


async def switch_on_with_new_keys(db, provider: str, actor: str) -> None:
    await db.run_sync(switch_on, provider, actor)


async def set_switch(sessions, provider: str, enabled: bool, actor: str, *, configured: bool = False) -> ChannelSwitch | None:
    """Serialize with code creation and key changes. Repeats preserve the original time.

    ``actor`` is the account's id. Without a stored row the app is on:
    switching it on changes nothing and returns ``None``, so nobody is named
    for it.
    """
    async with sessions.begin() as db:
        await lock_app(db, provider)
        shared = await db.get(ChannelRuntimeConfigRow, provider)
        has_keys = configured if shared is None else not shared.disconnected and bool(shared.config_ciphertext)
        if provider != "telegram" and not has_keys:
            raise MissingConfiguration
        row = await db.get(ChannelSwitchRow, provider)
        if row and row.switched_on == enabled:
            return _snapshot(row)
        if row is None and enabled:
            return None
        row = _store(db, row, provider, enabled, actor)
        if shared:
            shared.version += 1
        if not enabled:
            await db.execute(delete(ChannelOAuthStateRow).where(ChannelOAuthStateRow.provider == provider, ChannelOAuthStateRow.consumed_at.is_(None)))
        return _snapshot(row)
