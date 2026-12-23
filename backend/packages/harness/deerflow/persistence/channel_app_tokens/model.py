"""Tokens of a provider's chat app that are not in use (``channel_app_tokens``).

The token in use is in the app's block in ``channel_runtime_configs``, and every
change of that block restarts the app. A token that waits is therefore kept here.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from deerflow.persistence.base import Base

#: An administrator was asked whether to use this workspace.
ASKED = "asked"
#: The app still has to be taken out of this workspace.
LEAVING = "leaving"


class ChannelAppTokenRow(Base):
    __tablename__ = "channel_app_tokens"
    __table_args__ = (CheckConstraint("purpose IN ('asked', 'leaving')", name="ck_channel_app_tokens_purpose"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    provider: Mapped[str] = mapped_column(String(64))
    purpose: Mapped[str] = mapped_column(String(16))
    team_id: Mapped[str] = mapped_column(String(128))
    team_name: Mapped[str | None] = mapped_column(String(256))
    bot_user_id: Mapped[str | None] = mapped_column(String(128))
    # Encrypted with the key of ``channel_runtime_configs``.
    token_enc: Mapped[str] = mapped_column(Text)
    # Who came back from the service with it.
    user_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # Until when the question is open, or until when leaving is tried.
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    tried_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
