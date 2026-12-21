"""Installation-wide pause state. A missing row preserves legacy operation."""

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import Boolean, DateTime, String, delete, select, text
from sqlalchemy.orm import Mapped, mapped_column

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
    actor: Mapped[str] = mapped_column(String(255))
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


async def set_switch(sessions, provider: str, enabled: bool, actor: str, *, configured: bool = False) -> ChannelSwitch:
    """Serialize with code creation and key changes. Repeats preserve the original time."""
    async with sessions.begin() as db:
        if db.get_bind().dialect.name == "sqlite":
            await db.execute(text("UPDATE channel_switches SET switched_on=switched_on WHERE 0"))
        await db.run_sync(lock_runtime_provider, provider)
        shared = await db.get(ChannelRuntimeConfigRow, provider)
        has_keys = configured if shared is None else not shared.disconnected and bool(shared.config_ciphertext)
        if provider != "telegram" and not has_keys:
            raise MissingConfiguration
        row = await db.get(ChannelSwitchRow, provider)
        if row and row.switched_on == enabled:
            return _snapshot(row)
        if not row:
            row = ChannelSwitchRow(provider=provider)
            db.add(row)
        row.switched_on = enabled
        row.actor = actor
        row.changed_at = datetime.now(UTC)
        if shared:
            shared.version += 1
        if not enabled:
            await db.execute(delete(ChannelOAuthStateRow).where(ChannelOAuthStateRow.provider == provider, ChannelOAuthStateRow.consumed_at.is_(None)))
        return _snapshot(row)
