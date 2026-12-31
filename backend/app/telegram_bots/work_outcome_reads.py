"""Read exact action receipts and current Work context without issuing commands."""

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import and_, false, literal, null, select

from app.telegram_bots.attention_authority import current_attention
from app.telegram_bots.notifications import aware
from app.telegram_bots.producer import DeliveryRetry, ProductSourceRetired
from app.telegram_bots.settings import format_work_dates
from app.telegram_bots.statement_aliases import aliased
from app.telegram_bots.work_actions import same_body
from app.telegram_bots.work_details import WorkDetailsReader
from deerflow.access import tasks as task_access
from deerflow.agent_instances import timed_tasks
from deerflow.agent_instances.work import UNRESOLVED
from deerflow.persistence.agent_instances.human_input import HumanInputEventRow, HumanInputRequestRow, HumanInputResponseRow
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkEventRow, AgentWorkRow
from deerflow.persistence.telegram_bots.model import TelegramActRow, TelegramCallbackRow
from deerflow.persistence.user.directory import reads_as_address
from deerflow.persistence.user.model import UserRow
from deerflow.utils.file_io import await_drained


@dataclass(frozen=True)
class WorkOutcomeRead:
    act: object
    receipt: dict | None
    source: object
    permissions: int
    protected: bool
    attempt_status: str | None
    continued: bool
    supervisor: str | None
    file_answer: object = None
    primary_work_revision: int | None = None
    detail: object = None
    detail_reader: object = None
    detail_link: object = None
    detail_dates: dict | None = None
    origin_proof: dict | None = None
    decided_at: str | None = None
    holder: str | None = None
    holder_name: str | None = None

    @property
    def attempt_unresolved(self):
        return self.attempt_status in UNRESOLVED


class WorkOutcomeReader:
    def __init__(self, requests, acts):
        self.requests, self.acts = requests, acts
        self.details = WorkDetailsReader(work=requests.work, authority=requests.authority, links=requests.links, clock=requests.clock)
        if requests.links.session_factory.kw.get("bind") is not acts.session_factory.kw.get("bind"):
            raise ValueError("work-outcome-requires-shared-storage")

    async def read(self, link, act_id, *, native=False):
        async def perform():
            act = await self.acts._work_record(act_id)
            if (act.link_id, act.owner_user_id, act.instance_id, act.binding_generation, act.bot_id, act.telegram_user_id, act.chat_id) != (
                link.id,
                link.owner_user_id,
                link.agent_ref,
                link.binding_generation,
                link.bot_id,
                link.telegram_user_id,
                link.chat_id,
            ):
                raise ProductSourceRetired()
            # Receipt lookup has the service's actor/body/target checks. It is
            # read-only even for an uncertain action; only explicit Retry or
            # the bounded worker may attempt the original operation again.
            receipt = await self.acts.receipt_for(act)
            if act.state == "done" and receipt is None:
                raise ProductSourceRetired()
            if act.state != "done" and receipt is not None:
                # Recovery must first settle the journal from this receipt.
                raise DeliveryRetry(timedelta(seconds=5))
            source = await self.requests.read_request(link, act.request_id)
            if source.work["id"] != act.work_id:
                raise ProductSourceRetired()
            from app.telegram_bots.work_file_outcomes import file_answer_proof

            file_answer = await file_answer_proof(self, link, act)
            projection = _OutcomeProjection(act, source, receipt, file_answer=file_answer, native=native)
            _held, target = await current_attention(self.requests, link, projection=projection)
            combined = act.state == "done" and isinstance(act.continuation, Mapping) and "request_activation" in act.continuation
            detail = await self.details.detail(link, act.work_id) if native and not combined and act.state == "done" and act.kind in {"respond", "decide", "changes_requested"} and not projection.continued else None
            dates = None
            if detail is not None:
                settings = await self.acts.settings.get(link.owner_user_id)
                if settings is None:
                    raise ProductSourceRetired()
                zone = await asyncio.to_thread(ZoneInfo, settings.timezone)
                dates = format_work_dates(detail.record, settings, zone=zone)
            return WorkOutcomeRead(
                act,
                receipt,
                source,
                target[0],
                target[1] == "protected",
                (source.work.get("attempt") or {}).get("status"),
                projection.continued,
                projection.supervisor,
                file_answer,
                primary_work_revision=projection.primary_work_revision,
                decided_at=projection.decided_at,
                holder=projection.holder,
                holder_name=projection.holder_name,
                detail=detail,
                detail_reader=self.details,
                detail_link=link,
                detail_dates=dates,
                origin_proof=projection.proof if detail is not None else None,
            )

        return await await_drained(perform())


class _OutcomeProjection:
    """One final joined account/role/claim-free action and source read."""

    def __init__(self, act, source, receipt, *, file_answer=None, native=False):
        self.act, self.source, self.receipt = act, source, receipt
        self.file_answer = file_answer
        self.continued = False
        self.supervisor = None
        self.primary_work_revision = self.decided_at = self.holder = self.holder_name = None
        self.native, self.proof = native, None

    def extend(self, query):
        act, work, request = TelegramActRow, AgentWorkRow, HumanInputRequestRow
        event = HumanInputEventRow if self.act.kind == "respond" else AgentWorkEventRow
        effect = aliased(AgentWorkEventRow)
        supervisor = aliased(UserRow)
        other, attempt = aliased(AgentWorkAttemptRow), AgentWorkAttemptRow
        latest = select(other.id).where(other.work_id == work.id).order_by(other.created_at.desc(), other.id.desc()).limit(1).scalar_subquery()
        # A conclusive old operation transfers presentation ownership when its
        # source controls are retired for a fresh preview. Apply this inside
        # the final joined authority read, including queued SDK deliveries.
        original = aliased(TelegramCallbackRow)
        transferred = (
            select(original.id)
            .where(
                original.id == act.id,
                original.link_id == act.link_id,
                original.chat_id == act.chat_id,
                original.binding_generation == act.binding_generation,
                original.payload["work_action_id"].as_string() == act.id,
                original.consumed_at.is_not(None),
                original.closed_reason.in_(("work-refresh", "superseded")),
            )
            .correlate(act)
            .exists()
        )
        self.file_evidence_column = len(query.column_descriptions) + 7
        result = (
            query.add_columns(act, work, request, event, attempt, effect, supervisor.email, self.file_answer.expression() if self.file_answer else literal(None).label("work_file_evidence"))
            .join(act, act.id == self.act.id)
            .where(~and_(act.state.in_(("conflict", "refused")), transferred))
            .join(work, work.id == self.act.work_id)
            .join(request, request.id == self.act.request_id)
            .outerjoin(event, and_(event.instance_id == act.instance_id, event.operation_id == act.id))
            .outerjoin(attempt, attempt.id == latest)
            .outerjoin(effect, and_(effect.instance_id == act.instance_id, effect.operation_id == act.id))
            .outerjoin(supervisor, supervisor.id == AgentInstanceRow.owner_id)
        )
        self.holder_column = len(result.column_descriptions)
        elsewhere = [task_access.who_else(self.act.owner_user_id, column, account=aliased(UserRow)) for column in (UserRow.id, UserRow.display_name)] if timed_tasks.SYNTH_TASKS_READY else [null(), null().label("name")]
        result = result.add_columns(*elsewhere)
        if self.native:
            answer = aliased(HumanInputResponseRow)
            self.answer_column = len(result.column_descriptions)
            result = result.add_columns(answer).outerjoin(answer, answer.id == event.receipt["response_id"].as_string() if self.act.kind == "respond" else false())
        return result

    def check(self, rows):
        from app.telegram_bots.acts import _snapshot
        from app.telegram_bots.work_outcome_transfer import transferred

        if transferred(self.act):
            raise ProductSourceRetired()

        if self.file_answer is not None:
            self.file_answer.check(rows[0][self.file_evidence_column])
        bot, target, permissions, policy = rows[0][:4]
        saved, work, request, event, attempt, effect = rows[0][8:14]
        self.supervisor, self.holder = rows[0][14], rows[0][self.holder_column]
        name = (rows[0][self.holder_column + 1] or "").strip()
        # Without a name the web shows the address. Nobody gets one in a chat.
        self.holder_name = name if name and not reads_as_address(name) else None
        # Journal transitions during read must be observed before wording is
        # chosen. This also covers a completed callback replay after restart.
        if _snapshot(saved) != self.act or not same_body(saved.body, self.act.body) or not same_body(saved.result, self.act.result):
            raise DeliveryRetry(timedelta(seconds=5))
        if (work.instance_id, request.instance_id, request.work_id) != (bot.agent_ref, bot.agent_ref, work.id):
            raise ProductSourceRetired()
        previous_attempt = self.source.work.get("attempt") or {}
        if (
            work.revision != self.source.work["revision"]
            or request.revision != self.source.request["revision"]
            or target.name != self.source.request["instance_name"]
            or (attempt.id if attempt else None, attempt.status if attempt else None) != (previous_attempt.get("id"), previous_attempt.get("status"))
            or (policy == "protected") != self.source.protected
        ):
            raise DeliveryRetry(timedelta(seconds=5))
        if self.act.state != "done":
            if event is not None or effect is not None:
                raise DeliveryRetry(timedelta(seconds=5))
            return
        if event is None or (event.actor_kind, event.actor_id, event.action) != ("human", bot.owner_user_id, self.act.kind) or not same_body(event.request, self.act.body):
            raise ProductSourceRetired()
        if self.act.kind == "respond":
            if event.request_id != request.id or not same_body(event.receipt, self.receipt.get("receipt")):
                raise ProductSourceRetired()
        elif event.work_id != work.id or self.act.kind == "accept" and not same_body(event.result.get("review"), self.receipt.get("review")):
            raise ProductSourceRetired()

        action = {"respond": "human_response"}.get(self.act.kind, self.act.kind)
        if effect is None or (effect.work_id, effect.actor_kind, effect.actor_id, effect.action) != (work.id, "human", bot.owner_user_id, action) or not same_body(effect.request, self.act.body):
            raise ProductSourceRetired()
        if self.native:
            answer = rows[0][self.answer_column]
            if self.act.kind == "respond" and (
                answer is None
                or (answer.request_id, answer.actor_id, answer.disposition, answer.text, answer.choice, answer.request_revision, answer.assignment_revision)
                != (
                    self.act.request_id,
                    bot.owner_user_id,
                    self.act.body.get("disposition", "supplied"),
                    self.act.body.get("text"),
                    self.act.body.get("choice"),
                    self.act.body["expected_request_revision"],
                    self.act.body["expected_assignment_revision"],
                )
                or not same_body(answer.sources, self.act.body.get("sources", []))
            ):
                raise ProductSourceRetired()
            from app.telegram_bots.work_outcome_proof import native_proof

            self.proof = native_proof(saved, event, effect, answer)
        if self.act.kind == "decide":
            self.decided_at = aware(effect.created_at).isoformat()
        self.primary_work_revision = effect.revision
        # The activation's expected Work revision provides logical ordering,
        # independent of wall-clock skew or current execution availability.
        if attempt is not None:
            revision = attempt.request.get("expected_revision")
            if type(revision) is not int or revision < 1:
                raise ProductSourceRetired()
            self.continued = revision >= effect.revision
