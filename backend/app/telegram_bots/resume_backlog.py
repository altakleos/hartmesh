"""What Telegram kept for one bot while the company had Telegram switched off."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from telegram import Update

FETCH_LIMIT = 100  # What Telegram returns at most, and so what a fetch with nothing left behind stays under.


class ResumeBacklog:
    """Tell what a person did after Telegram was switched on from what the pause left.

    A message carries its time. A press carries none, so it counts as new only
    behind an update that proves it, or once everything that waited at the
    first fetch was taken. ``taken`` then says that Telegram has been told so,
    and the caller saves it: a client that starts earlier begins again.
    """

    def __init__(self, since: datetime, *, drained: bool) -> None:
        self.since = since
        self.draining = not drained
        self.taken = False
        self._last_batch = False
        self._proven = drained

    def fetched(self, count: int, *, kept: int) -> None:
        """After every successful fetch; ``kept`` updates of it will be admitted, the rest is fetched again."""
        if not self.draining:
            return
        if self._last_batch:
            self._proven = self.taken = True
        elif count < FETCH_LIMIT and kept == count:
            self._last_batch = True
            self.taken = not count

    def saved(self) -> None:
        self.draining = self.taken = False
        self._proven = True

    def admits(self, update: Update) -> bool:
        if update.my_chat_member is not None:
            return True  # Whether the person blocked the bot is a fact, not a request.
        if update.edited_message is not None:
            written = update.edited_message.edit_date
        else:
            written = update.message.date if update.message is not None else None
        if written is None:
            return self._proven
        if written < self.since:
            return False
        self._proven = True
        return True
