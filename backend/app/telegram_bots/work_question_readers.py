"""Ask a waiting question of whoever became a reader of its task after it was asked.

A question is told where its event is read, to those who may answer it then. A
switch, an account that is turned off, deleted or on again, a new owner or a
new colleague change that later, each in its own place. So nothing is recorded
there: here the questions that wait now are compared with what each chat was
told, and the event of the question goes through the same projection again.
"""

import logging
from datetime import timedelta

from sqlalchemy import and_, case, func, or_, select

from app.telegram_bots.links import _snapshot
from app.telegram_bots.retention import OUTBOX_RETENTION_DAYS
from app.telegram_bots.task_relations import waits_in_query
from app.telegram_bots.work_event_facts import event_request
from deerflow.agent_instances import task_access, timed_tasks
from deerflow.persistence.agent_instances.human_input import HumanInputRequestRow
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.agent_instances.work import AgentWorkEventRow, AgentWorkRow
from deerflow.persistence.telegram_bots.model import TelegramBotLinkRow, TelegramOutboxRow, TelegramPersonSettingsRow
from deerflow.utils.file_io import await_drained

logger = logging.getLogger(__name__)
# Why a message was ended that its reader never got, because they could not read the task or use the product then.
_NOT_THEIRS_THEN = ("no-access", "disabled")


def _kept_from_them():
    sent = TelegramOutboxRow.sent_at.is_not(None)
    return and_(TelegramOutboxRow.state == "skipped", TelegramOutboxRow.skip_reason.in_(_NOT_THEIRS_THEN), ~sent)


class QuestionReaders:
    def __init__(self, *, links, ask, clock):
        self.links, self.ask, self.clock = links, ask, clock
        self._last = ("", "")

    def _untold(self):
        link, request, message, settings = TelegramBotLinkRow, HumanInputRequestRow, TelegramOutboxRow, TelegramPersonSettingsRow
        revision = message.payload["work_event_intent"]["request_revision"].as_integer()
        told = (
            select(message.id)
            .where(message.link_id == link.id, message.request_id == request.id, ~message.dedupe_key.startswith("edit:"), or_(revision.is_(None), revision == request.request_revision), ~_kept_from_them())
            .correlate(link, request)
            .exists()
        )
        # A chat hears nothing from before it was connected, and what it was told is only kept for so long.
        since = self.clock() - timedelta(days=OUTBOX_RETENTION_DAYS)
        last = and_(link.id == self._last[0], request.id > self._last[1])
        return (
            select(link.id, link.binding_generation, request.id)
            .join(AgentInstanceRow, AgentInstanceRow.id == link.agent_ref)
            .join(AgentWorkRow, AgentWorkRow.instance_id == AgentInstanceRow.id)
            .join(request, and_(request.work_id == AgentWorkRow.id, request.instance_id == AgentInstanceRow.id))
            .join(settings, settings.owner_user_id == link.owner_user_id)
            .where(
                link.agent_kind == "instance",
                link.state == "connected",
                link.work_baseline_generation == link.binding_generation,
                request.state == "pending",
                request.creator_id != link.owner_user_id,
                request.updated_at >= since,
                request.updated_at >= func.coalesce(link.connected_at, link.created_at),
                settings.notify.in_(("all", "questions")),
                ~task_access.has_left(link.owner_user_id),
                waits_in_query(link.owner_user_id, request.purpose),
                ~told,
            )
            .order_by(case((or_(link.id > self._last[0], last), 0), else_=1), link.id, request.id)
            .limit(self.links.config.producer.batch)
        )

    async def tick(self):
        return await await_drained(self._tick()) if timed_tasks.SYNTH_TASKS_READY else 0

    async def _tick(self):
        async with self.links.session_factory() as reader:
            found = (await reader.execute(self._untold())).all()
        asked = 0
        for identity, generation, request_id in found:
            self._last = (identity, request_id)
            try:
                asked += await self._tell(identity, generation, request_id)
            except Exception:
                logger.warning("Telegram question for a new reader deferred: link=%s request=%s", identity, request_id)
        return asked

    async def _tell(self, identity, generation, request_id):
        async with self.links._transaction() as writer:
            binding = await writer.get(TelegramBotLinkRow, identity, with_for_update=True, populate_existing=True)
            if binding is None or binding.state != "connected" or binding.binding_generation != generation:
                return 0
            request = await writer.get(HumanInputRequestRow, request_id)
            asked = AgentWorkEventRow
            events = await writer.scalars(select(asked).where(asked.work_id == request.work_id, asked.action.in_(("request_input", "revise_input", "attempt_settled"))).order_by(asked.revision.desc()))
            for event in events.all():
                about, _receipt = await event_request(writer, event)
                if about is not None and about.id == request_id:
                    break
            else:
                return 0
            message = TelegramOutboxRow
            for ended in await writer.scalars(select(message).where(message.link_id == identity, message.request_id == request_id, message.dedupe_key == f"event:{event.id}:question", _kept_from_them())):
                ended.dedupe_key += ":" + ended.id[:8]
            await writer.flush()
            return int(await self.ask(writer, _snapshot(binding), event))
