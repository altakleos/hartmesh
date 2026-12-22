"""The company's Telegram pause as this process follows it.

Two questions are answered here and nowhere else: may anything be sent now, and
does a saved delivery belong to something that happened after Telegram was
switched on again. The policy of a single bot stays with the authority.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime

from app.telegram_bots.inbox import CALLBACK_PUBLICATION_KEY
from app.telegram_bots.producer import DeliveryEligibility
from deerflow.persistence.channel_runtime_configs.switches import ChannelSwitch
from deerflow.persistence.readers import reader_session
from deerflow.persistence.telegram_bots.model import TelegramCallbackRow, TelegramInboundMarkRow


def _aware(stamp: datetime) -> datetime:
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=UTC)


class CompanyPause:
    def __init__(self, sessions=None) -> None:
        self.sessions = sessions
        self.state: ChannelSwitch | None = None
        self._followed: ChannelSwitch | None = None

    @property
    def active(self) -> bool:
        """Off, or changed and not yet followed by every bot."""
        return not self.settled or self.state is not None and not self.state.switched_on

    @property
    def settled(self) -> bool:
        return self.state == self._followed

    def observe(self, state: ChannelSwitch | None) -> None:
        """Take what was read, unless a read that began earlier ends later."""
        if state is None or self.state is None or state.changed_at >= self.state.changed_at:
            self.state = state

    def follow(self, state: ChannelSwitch | None) -> None:
        self._followed = state

    def recent(self, stamp: datetime) -> bool:
        return self.state is None or _aware(stamp) >= self.state.changed_at

    async def deliverable(self, eligibility, link, item, part=None) -> DeliveryEligibility:
        if self.active:
            return DeliveryEligibility.wait()
        if self.state is not None and not await self._answers_something_new(link, item):
            return DeliveryEligibility.skip("policy-off")
        verdict = await eligibility(link, item, part)
        return DeliveryEligibility.wait() if self.active else verdict

    async def _answers_something_new(self, link, item) -> bool:
        """Judge an answer by the time of the message or the press it answers.

        A turn started by a press keeps the original message as its origin, so
        the press decides there. The steps of an open form exist only because
        somebody went on with it.
        """
        payload = item.payload
        if item.created_at is None or not self.recent(item.created_at):
            # Only a person's retry makes a failed delivery pending again, and
            # switching off ended every one that was asked for before.
            return "failure_version" in payload or any(event.get("reason") == "file-retry" for event in payload.get("file_events") or ())
        reply = payload.get("reply_basis") or {}
        publication = (reply or payload.get("turn_outcome_basis") or payload.get("inbound_file_basis") or {}).get("publication") or {}
        if reply.get("version") in (5, 7) and item.dedupe_key != f"reply:{publication.get('turn_id')}":
            return True
        async with reader_session(self.sessions) as session:
            if press := publication.get("owner_callback_id") or payload.get("input_owner_callback_id"):
                row = await session.get(TelegramCallbackRow, press)
                stamp = row.payload.get(CALLBACK_PUBLICATION_KEY, {}).get("pressed_at") if row is not None else None
                return stamp is not None and self.recent(datetime.fromisoformat(stamp))
            messages = [(origin["message_id"], origin["chat_id"]) for origin in publication.get("origins") or ()]
            if not messages:
                # A notice about a message is named after it; one made by a press is not.
                basis = payload.get("product_basis") or payload.get("status_basis") or {}
                messages = [(message, chat) for _link, message, chat in basis.get("origins") or ()]
                if re.split(r"[.:]", item.dedupe_key)[-1] not in {str(message) for message, _chat in messages}:
                    return True
            for message, chat in messages:
                mark = await session.get(TelegramInboundMarkRow, (link.id, message, chat))
                if mark is not None and self.recent(mark.accepted_at):
                    return True
        return False
