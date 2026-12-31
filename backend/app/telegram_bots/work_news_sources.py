"""Current recipient reads for colleague Work command notifications."""

from dataclasses import asdict, dataclass
from datetime import UTC, datetime

from sqlalchemy import and_, select

from app.telegram_bots.attempt_text import ATTEMPT_KEYS
from app.telegram_bots.attention_authority import _SCOPE, prepare_attention
from app.telegram_bots.authority import AccessOff, CeilingRefused
from app.telegram_bots.producer import ProductSourceRetired, _item
from app.telegram_bots.result_notice_sources import fields
from app.telegram_bots.statement_aliases import aliased
from app.telegram_bots.task_relations import is_told
from app.telegram_bots.work_actions import same_body, thaw
from app.telegram_bots.work_answer_news import AnswerNews
from app.telegram_bots.work_attempt_notices import AttemptNotice
from app.telegram_bots.work_details import WorkDetailsReader
from app.telegram_bots.work_event_source import event_signature
from app.telegram_bots.work_news import news_class
from app.telegram_bots.work_proposal_news import ProposalNews
from app.telegram_bots.work_result_identity import digest
from app.telegram_bots.work_resume_reminders import ResumeReminder
from app.telegram_bots.work_status_text import STATUS_KEYS
from app.telegram_bots.work_stop_news import STOP_KEYS, NewsClock, StopNews, prepare_news_clock
from deerflow.access import tasks as task_access
from deerflow.agent_instances.contract import AgentConflict, AgentDenied
from deerflow.agent_instances.work_contract import WorkCommand
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkEventRow, AgentWorkRow
from deerflow.persistence.telegram_bots.model import TelegramOutboxRow
from deerflow.persistence.user.model import UserRow
from deerflow.spaces.contract import PrincipalRef
from deerflow.utils.file_io import await_drained, run_file_io

COMMAND_KEYS = {"work.changed": "edit", "work.cancelled": "cancel", "work.reopened": "reopen", "result.accepted": "accept", "result.changes": "changes_requested", "decision.recorded": "decide"}
_WORK = ("id", "instance_id", "objective", "creator_id", "revision", "assignment_revision", "status")
_ATTEMPT = ("id", "work_id", "requester_id", "activation_id", "assignment_revision")


@dataclass(frozen=True)
class WorkNewsRead:
    work_id: str | None
    key: str
    values: dict
    protected: bool
    work: dict
    event_signature: str
    signature: str


def same_news_origin(previous, current):
    if (previous.event_signature, previous.work_id) != (current.event_signature, current.work_id):
        return False
    if previous.key in STATUS_KEYS or current.key in STATUS_KEYS:
        if previous.key not in STATUS_KEYS or current.key not in STATUS_KEYS or previous.work.get("attempt_id") != current.work.get("attempt_id"):
            return False
        old, new = previous.work.get("event_proofs"), current.work.get("event_proofs")
        if type(old) is not dict or type(new) is not dict or not old or not new:
            return False
        return all(old[identity] == new[identity] for identity in old.keys() & new.keys())
    return True


@dataclass(frozen=True)
class InterruptionClock(NewsClock):
    provider: str | None


class WorkNewsReader(WorkDetailsReader):
    def __init__(self, *, work, authority, links, clock=None):
        super().__init__(work=work, authority=authority, links=links)
        self.clock = clock or (lambda: datetime.now(UTC))

    async def read(self, link, item, *, include_detail=True):
        try:
            return await await_drained(self._read(link, item, include_detail=include_detail))
        except (AccessOff, CeilingRefused, AgentConflict, AgentDenied):
            raise ProductSourceRetired() from None

    async def prepare_clock(self, link, item):
        clock = await prepare_news_clock(self, link, item)
        if clock is None or item.payload.get("work_event_intent", {}).get("key") != "interrupted":
            return clock
        from app.telegram_bots.support import support_name

        provider = await run_file_io(support_name)
        return InterruptionClock(clock.settings, clock.zone, clock.now, provider)

    async def _read(self, link, item, *, include_detail=True):
        authority = await self._current(link)
        current = await self.work.get(actor=PrincipalRef("human", link.owner_user_id), instance_id=link.agent_ref, work_id=item.work_id)
        work = {key: current[key] for key in _WORK}
        from app.telegram_bots.work_news_carriers import read_news_detail

        detail = await read_news_detail(self, link, item) if include_detail else None
        projection = WorkNewsProjection(self, link, item, work=work, protected=authority[1][1] == "protected", clock=await self.prepare_clock(link, item), detail=detail)
        admission = await prepare_attention(self, link)
        await admission(projection=projection)
        return projection.source


class WorkNewsProjection:
    def __init__(self, reader, link, item, source=None, *, work=None, protected=None, clock=None, detail=None, origin=None, activation_id=None, historical=False):
        self.reader, self.link, self.item, self.source = reader, link, item, source
        self.origin = origin
        snapshot = source.work if source else work
        self.work = {key: snapshot[key] for key in _WORK} if snapshot is not None else None
        self.protected = source.protected if source else protected
        self.stop = StopNews(link, item, clock) if item.payload.get("work_event_intent", {}).get("key") in STOP_KEYS else None
        self.answer = AnswerNews(item) if item.payload.get("work_event_intent", {}).get("key") == "request.answered" else None
        self.reminder = item.payload.get("work_event_intent", {}).get("key") == "remind.ready_to_resume"
        if self.reminder:
            self.answer = ResumeReminder(link, item)
        self.proposal = ProposalNews(link, item, activation_id=activation_id if origin is not None else None, historical=historical and origin is not None) if item.payload.get("work_event_intent", {}).get("key") == "work.proposed" else None
        self.notice = AttemptNotice(link, item, provider=getattr(clock, "provider", None), clock=clock) if item.payload.get("work_event_intent", {}).get("key") in ATTEMPT_KEYS else None
        from app.telegram_bots.work_details import WorkDetailProjection
        from app.telegram_bots.work_view_sources import detail_read

        if detail is None and source is not None and "detail" in source.work:
            detail = detail_read(source.work["detail"])
        self.detail = WorkDetailProjection(reader, link, detail.record, detail.request, expected=detail) if detail is not None else None
        self.clock = clock

    def extend(self, query):
        self.column = len(query.column_descriptions)
        self.delivery_column = self.column + 5
        work, event, attempt, delivery = AgentWorkRow, AgentWorkEventRow, AgentWorkAttemptRow, TelegramOutboxRow
        actor, activation, candidate = aliased(UserRow), aliased(AgentWorkEventRow), aliased(AgentWorkEventRow)
        prior = (
            select(candidate.id)
            .where(candidate.work_id == event.work_id, candidate.instance_id == event.instance_id, candidate.action == "activate", candidate.revision < event.revision)
            .order_by(candidate.revision.desc())
            .limit(1)
            .correlate(event)
            .scalar_subquery()
        )
        result = query.add_columns(work, event, attempt, activation, actor.email, delivery).join(work, work.id == self.item.work_id).join(event, event.id == self.item.event_id)
        if self.stop or self.proposal or self.notice:
            source_work = event.request["source_work_id"].as_string() if self.proposal else work.id
            result = result.outerjoin(attempt, and_(attempt.id == event.request["attempt_id"].as_string(), attempt.work_id == source_work)).outerjoin(
                activation, and_(activation.work_id == source_work, activation.operation_id == attempt.activation_id)
            )
        else:
            result = result.outerjoin(activation, activation.id == prior).outerjoin(attempt, and_(attempt.work_id == work.id, attempt.activation_id == activation.operation_id))
        result = result.outerjoin(actor, actor.id == event.actor_id).join(delivery, delivery.id == self.item.id)
        result = self.answer.extend(result) if self.answer else self.stop.extend(result, activation) if self.stop else self.proposal.extend(result) if self.proposal else self.notice.extend(result, activation) if self.notice else result
        return self.detail.extend(result) if self.detail is not None else result

    def check_with_permissions(self, rows, held):
        if self.detail is not None:
            self.detail.check_with_permissions(rows, held)
        if self.notice:
            self.notice.route_permissions = held
        self.check(rows)

    def check(self, rows):
        bot, instance, _permission, policy = rows[0][:4]
        work, event, attempt, activation, person, delivery = rows[0][self.column : self.column + 6]
        if self.origin is not None:
            # A prior event stays the human gesture's source after this action
            # reserves its own attempt. Current assignment authority is checked
            # separately by the Work operation, never taken from this preview.
            self.work = fields(work, _WORK)
            self.protected = policy == "protected"
        intent = self.item.payload.get("work_event_intent", {})
        key = intent.get("key")
        from app.telegram_bots.work_navigation_sources import delivery_scope

        expected_class, expected_key = delivery_scope(
            self.item, "work_news_basis", "reply" if self.item.payload.get("work_news_basis", {}).get("reveal") else news_class(key), "remind:" + intent["response_id"] if self.reminder else "event:" + event.id + ":" + news_class(key)
        )
        answer_signature = self.answer.qualify(rows, event, work, intent) if self.answer else None
        stop_signature, stop_values = self.stop.qualify(rows, event, work, instance, attempt, activation, intent) if self.stop else (None, {})
        proposal_signature, proposal_values = self.proposal.qualify(rows, event, work, instance, attempt, activation, intent) if self.proposal else (None, {})
        notice_signature, notice_values = self.notice.qualify(rows, event, work, instance, attempt, activation, intent) if self.notice else (None, {})
        if self.answer is None and self.stop is None and self.proposal is None and self.notice is None:
            try:
                command = WorkCommand.model_validate(event.request)
            except ValueError:
                raise ProductSourceRetired() from None
            expected_assignment = command.expected_assignment_revision + (event.action in {"edit", "cancel", "reopen", "changes_requested"})
            if (
                not same_body(command.model_dump(mode="json", exclude_unset=True), event.request)
                or command.operation_id != event.operation_id
                or command.action != event.action
                or command.expected_revision + 1 != event.revision
                or expected_assignment != event.assignment_revision
                or type(event.result.get("revision")) is not int
                or event.result["revision"] != event.revision
                or type(event.result.get("assignment_revision")) is not int
                or event.result["assignment_revision"] != event.assignment_revision
                or event.result.get("creator_id") != work.creator_id
            ):
                raise ProductSourceRetired()
        if (
            type(event.result.get("revision")) is not int
            or event.result["revision"] != event.revision
            or type(event.result.get("assignment_revision")) is not int
            or event.result["assignment_revision"] != event.assignment_revision
            or event.result.get("creator_id") != work.creator_id
        ):
            raise ProductSourceRetired()
        if (
            key not in COMMAND_KEYS
            and key != "request.answered"
            and key not in STOP_KEYS
            and key != "work.proposed"
            and not self.reminder
            and key not in ATTEMPT_KEYS
            or type(intent.get("version")) is not int
            or intent["version"] != 1
            or any(type(intent.get(name)) is not int for name in ("event_revision", "assignment_revision"))
            or (event.instance_id, event.work_id, event.revision, event.assignment_revision, event.action)
            != (
                self.link.agent_ref,
                work.id,
                intent["event_revision"],
                intent["assignment_revision"],
                ("human_response" if self.answer else "attempt_contained" if key == "interrupted" else "attempt_settled" if self.stop or self.notice else "derived" if self.proposal else COMMAND_KEYS[key]),
            )
            or task_access.own_event(event, self.link.owner_user_id)
            and not self.reminder
            or self.stop is None
            and self.proposal is None
            and self.notice is None
            and event.actor_kind != "human"
            or self.answer is None
            and self.stop is None
            and self.proposal is None
            and self.notice is None
            and event.request.get("action") != event.action
            or (event.result.get("id"), event.result.get("instance_id")) != (work.id, self.link.agent_ref)
            or work.instance_id != self.link.agent_ref
            or any(getattr(bot, field) != getattr(self.link, field) for field in _SCOPE)
            or _item(delivery) != self.item
            or delivery.state != "sending"
            and any(getattr(delivery, field) is not None for field in ("claim_owner", "claim_id", "claimed_at"))
            or (delivery.link_id, delivery.owner_user_id, delivery.binding_generation, delivery.chat_id, delivery.instance_id, delivery.class_)
            != (self.link.id, self.link.owner_user_id, self.link.binding_generation, self.link.chat_id, self.link.agent_ref, expected_class)
            or delivery.dedupe_key != expected_key
            or self.reminder
            and delivery.silent is not True
            or (attempt.id if attempt else None) != intent.get("attempt_id")
            or (event.request.get("attempt_id") is not None or activation is not None)
            and attempt is None
            or not same_body(self.work, fields(work, _WORK))
            or self.protected != (policy == "protected")
        ):
            raise ProductSourceRetired()
        requester = attempt.requester_id if attempt else None
        recipients = {work.creator_id} if key in {"work.changed", "work.reopened"} else {requester, work.creator_id} if key in {"result.accepted", "work.cancelled"} else {requester}
        # A reminder is about the reader's own answer; it asks itself who has the task in hand.
        told = task_access.acted_by(event, self.link.owner_user_id) if self.reminder else is_told(rows[0][2], self.link.owner_user_id, recipients)
        if not told:
            raise ProductSourceRetired()
        values = {"objective": work.objective, "person": person, **stop_values, **proposal_values, **notice_values}
        if self.answer:
            values["open_assignment"] = self.answer.open_assignment
        if self.reminder:
            values.update(name=instance.name, due=self.answer.due.isoformat())
        if key == "result.changes":
            values["text"] = event.request["note"]
        elif key == "decision.recorded":
            # Work stores one decision statement, not independent choice/note
            # fields. Do not invent or duplicate a second annotation.
            values.update(decision=event.request["note"], note=None)
        signature = answer_signature or stop_signature or proposal_signature or notice_signature or event_signature(event, None, intent)
        data = self.work
        if self.detail is not None:
            from app.telegram_bots.work_news_carriers import detail_dates

            detail = self.detail.source
            if detail is None:
                raise ProductSourceRetired()
            dates = detail_dates(detail, self.clock) if self.clock is not None else self.source.work["detail_dates"]
            data = {**data, "detail": thaw(asdict(detail)), "detail_dates": dates}
        fresh = WorkNewsRead(work.id, key, values, self.protected, data, signature, digest([signature, data, values, fields(attempt, _ATTEMPT), None if activation is None else event_signature(activation, None, {})]))
        if self.origin is not None:
            if (fresh.work_id, fresh.key, fresh.event_signature) != (self.origin.work_id, self.origin.key, self.origin.event_signature):
                raise ProductSourceRetired()
            return
        if self.source is not None and self.source != fresh:
            raise ProductSourceRetired()
        self.source = fresh
