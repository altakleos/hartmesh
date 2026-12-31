"""Recipient-specific Work delivery intents, without content or transport.

Called only in WorkEventReader's locked pair transaction. Rendering, exact edit
anchors, current delivery authority and supervisor installation remain separate.
"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import select

from app.telegram_bots.notifications import aware
from app.telegram_bots.question_messages import MUTED, shows_nothing
from app.telegram_bots.task_relations import is_told, may_start, relation_to, waits_for_reader
from app.telegram_bots.work_actions import same_body
from app.telegram_bots.work_event_facts import event_attempt, event_request, event_response
from deerflow.access import synths as agent_access
from deerflow.access import tasks as task_access
from deerflow.agent_instances import timed_tasks
from deerflow.agent_instances.contract import AgentDenied
from deerflow.agent_instances.timed_pieces import starts_again
from deerflow.agent_instances.work import UNRESOLVED
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkEventRow
from deerflow.persistence.telegram_bots.model import TelegramActRow, TelegramCallbackRow, TelegramOutboxRow, TelegramPersonSettingsRow
from deerflow.spaces.contract import PrincipalRef

_QUIET_KEYS = frozenset({"result.waiting_review", "attempt.stopped", "attempt.stopped_changed", "attempt.stopped_withdrawn", "request.answered", "result.accepted", "work.changed", "work.reopened"})
# "request_route" is in the history of earlier releases only.
_IGNORED = frozenset({"delegate", "outcome", "suggest", "stop", "derive", "input", "reconcile_mandate", "reconcile_attempt", "request_route"})


def _acknowledged_control(control, parent):
    """Only the actual displayed group or ForceReply can own this message."""
    if type(parent.payload) is not dict or type(parent.parts) is not list or type(control.message_id) is not int or control.message_id < 1:
        return False
    version = parent.payload.get("presentation_version")
    if type(version) is not int or type(control.payload.get("presentation_version")) is not int or control.payload["presentation_version"] != version:
        return False
    part = parent.parts[-1] if parent.parts else None
    if type(part) is not dict or type(part.get("presentation_version")) is not int or part["presentation_version"] != version or part.get("state") != "sent" or not same_body(part.get("message_ids"), [control.message_id]):
        return False
    try:
        if datetime.fromisoformat(part["sent_at"]).utcoffset() is None:
            return False
    except (KeyError, TypeError, ValueError):
        return False
    if control.kind == "prompt":
        basis = parent.payload.get("work_request_basis")
        return type(basis) is dict and basis.get("prompt_id") == control.id and part.get("force_reply") is True
    return part.get("callback_group_id") == control.group_id


async def eligible(agents, writer, parent, person):
    """What this person is to the synth, if their account is on and they still have access to it."""
    if not person or parent.status in {"provisioning", "deleted"}:
        return None
    try:
        await agents._human(PrincipalRef("human", person), session=writer)
    except AgentDenied:
        return None
    held = await agent_access.access(writer, parent.id, person)
    return held if agent_access.meets(held) else None


class WorkEventIntents:
    def __init__(self, *, links, human):
        self.links, self.human = links, human
        if links.session_factory.kw.get("bind") is not human._sf.kw.get("bind"):
            raise ValueError("work-event-shared-storage-required")

    async def project(self, writer, link, event):
        if event.action not in _IGNORED and (context := await self._context(writer, link, event)) is not None:
            await context.write()

    async def ask(self, writer, link, event):
        """Only the question of this event, for somebody who may answer it since. Whether it is told: whoever wants no messages gets it ``MUTED``."""
        context = await self._context(writer, link, event)
        if context is None:
            return False
        context.keeps_muted = True
        return bool(await context.question()) and context.settings.notify != "none"

    async def _context(self, writer, link, event):
        parent = await writer.get(AgentInstanceRow, event.instance_id)
        if parent is None or link.agent_ref != event.instance_id:
            raise ValueError("work-event-instance-scope")
        held = await eligible(self.human.agents, writer, parent, link.owner_user_id)
        if held is None:
            return
        try:
            held = await relation_to(writer, event.work_id, link.owner_user_id, held)
        except AgentDenied:
            return  # Nobody hears of a task that they may not read.
        settings = await writer.get(TelegramPersonSettingsRow, link.owner_user_id)
        if settings is None:
            raise ValueError("work-event-settings-missing")
        attempt = await event_attempt(writer, event)
        request, receipt = await event_request(writer, event)
        return _Projection(self, writer, link, event, parent, held, settings, attempt, request, receipt)


class _Projection:
    def __init__(self, owner, writer, link, event, parent, held, settings, attempt, request, receipt):
        self.owner, self.writer, self.link, self.event = owner, writer, link, event
        self.parent, self.settings, self.attempt, self.request, self.receipt = parent, settings, attempt, request, receipt
        self.person = link.owner_user_id
        self.requester = attempt.requester_id if attempt else None
        self.creator = event.result.get("creator_id")
        # What this person is to the assignment (``task_relations``).
        self.held = held
        self.keeps_muted = False

    async def eligible(self, person):
        return await eligible(self.owner.human.agents, self.writer, self.parent, person) is not None

    def told(self, *before):
        """This person, if they hear of it. ``before``: who did until scheduled tasks are ready."""
        return self.person if is_told(self.held, self.person, before) else None

    def request_revision(self):
        if self.receipt is not None:
            return self.receipt.receipt.get("request_revision")
        if self.event.action == "assess_input":
            return (self.event.request.get("request_basis") or {}).get("request_revision")
        if self.event.action in {"request_input", "revise_input", "attempt_settled"} and self.request is not None:
            return 1
        return None

    async def save(self, key, class_, *, recipient=None, actor=False, edit=False, response=None, hold=False, edit_request_revision=None, decision_anchor=None):
        if not task_access.may_notify(self.event, self.person, recipient, include_actor=actor):
            return
        muted = not edit and (class_ in {"question", "reminder"} and self.settings.notify not in {"all", "questions"} or class_ in {"result", "interrupt", "info"} and self.settings.notify != "all")
        if muted and not self.keeps_muted:
            return
        event, link = self.event, self.link
        # One event may tell the same person two things (a question and a
        # result, say), so the class is part of the key.
        dedupe = "edit:" + event.id if edit else "event:" + event.id + ":" + class_
        if class_ == "progress" and event.action == "activate":
            dedupe = "progress:" + self.attempt.id
        if class_ == "reminder":
            dedupe = "remind:" + response.id
        existing = await self.writer.scalar(select(TelegramOutboxRow.id).where(TelegramOutboxRow.link_id == link.id, TelegramOutboxRow.dedupe_key == dedupe))
        if existing is not None:
            return
        created = aware(event.created_at)
        intent = {
            "version": 1,
            "key": key,
            "event_revision": event.revision,
            "assignment_revision": event.assignment_revision,
            "attempt_id": self.attempt.id if self.attempt else None,
            "request_revision": self.request_revision(),
            "edit_request_revision": edit_request_revision,
            **({"decision_anchor": decision_anchor, "decision_operation": event.operation_id} if decision_anchor is not None else {}),
            "response_id": response.id if response else None,
            "hold_until": (created + timedelta(seconds=self.owner.links.config.outbox.decision_hold_seconds)).isoformat() if hold else None,
        }
        self.writer.add(
            TelegramOutboxRow(
                id=uuid4().hex,
                link_id=link.id,
                owner_user_id=self.person,
                dedupe_key=dedupe,
                class_=class_,
                binding_generation=link.binding_generation,
                instance_id=event.instance_id,
                work_id=event.work_id,
                request_id=self.request.id if self.request else None,
                event_id=event.id,
                payload={"work_event_intent": intent, "presentation_version": 0},
                parts=[],
                **({"state": "skipped", "skip_reason": MUTED, "closed_at": datetime.now(UTC)} if muted else {"state": "pending"}),
                not_before=aware(response.created_at) + timedelta(minutes=60) if class_ == "reminder" else created,
                silent=True if edit or class_ in {"progress", "reminder"} or key in _QUIET_KEYS else None,
                chat_id=link.chat_id,
                created_at=created,
            )
        )
        await self.writer.flush()
        return True

    async def decision_edit(self):
        """Follow the confirmed card back through choices, typed inputs and notes."""
        if self.request is None or not task_access.acted_by(self.event, self.person):
            return
        control = await self.writer.get(TelegramCallbackRow, self.event.operation_id)
        if control is None or control.kind not in {"decide_confirm", "decide_confirm_resume"} or type(control.payload) is not dict or control.payload.get("work_action_id") != control.id:
            return
        visited = set()
        while control is not None and control.id not in visited:
            visited.add(control.id)
            if (control.link_id, control.chat_id, control.binding_generation) != (self.link.id, self.link.chat_id, self.link.binding_generation):
                return
            anchor_id = control.payload.get("anchor_outbox_id")
            parent = await self.writer.get(TelegramOutboxRow, anchor_id) if type(anchor_id) is str else None
            if (
                parent is None
                or (parent.link_id, parent.owner_user_id, parent.binding_generation, parent.chat_id, parent.message_thread_id, parent.request_id, parent.work_id)
                != (self.link.id, self.person, self.link.binding_generation, self.link.chat_id, control.message_thread_id, self.request.id, self.event.work_id)
                or parent.state != "sent"
                or not _acknowledged_control(control, parent)
            ):
                return
            if control.kind in {"decide_choice", "decide_own"}:
                await self.save("decide.done_line", "question", recipient=self.person, actor=True, edit=True, edit_request_revision=self.request_revision(), decision_anchor=parent.id)
                return
            basis = parent.payload.get("work_request_basis")
            origin = basis.get("origin") if type(basis) is dict else None
            if type(origin) is not dict or any(type(origin.get(key)) is not str for key in ("callback_id", "anchor_outbox_id")) or any(type(origin.get(key)) is not int for key in ("message_id", "presentation_version")):
                return
            control = await self.writer.get(TelegramCallbackRow, origin["callback_id"])
            if (
                control is None
                or type(control.payload) is not dict
                or control.payload.get("anchor_outbox_id") != origin["anchor_outbox_id"]
                or control.payload.get("presentation_version") != origin["presentation_version"]
                or control.message_id != origin["message_id"]
            ):
                return

    async def question_edit(self, key):
        if self.request is None:
            return
        revision = self.event.request.get("expected_request_revision") if self.event.action == "request_route" else self.request_revision()
        if type(revision) is not int or revision < 1:
            raise ValueError("work-event-edit-revision")
        candidates = await self.writer.execute(
            select(TelegramOutboxRow.payload["work_event_intent"], TelegramOutboxRow.payload["work_request_basis"]["source"]["seen"]).where(
                TelegramOutboxRow.link_id == self.link.id,
                TelegramOutboxRow.binding_generation == self.link.binding_generation,
                TelegramOutboxRow.request_id == self.request.id,
                TelegramOutboxRow.class_ == "question",
                ~TelegramOutboxRow.dedupe_key.startswith("edit:"),
                *([~shows_nothing()] if timed_tasks.SYNTH_TASKS_READY else []),
            )
        )
        for intent, shown in candidates:
            basis = intent if type(intent) is dict else shown
            if type(basis) is dict and type(basis.get("request_revision")) is int and type(basis.get("assignment_revision")) is int and (basis["request_revision"], basis["assignment_revision"]) == (revision, self.event.assignment_revision):
                await self.save(key, "question", recipient=self.person, actor=True, edit=True, edit_request_revision=revision)
                return

    async def progress(self, key):
        await self.save(key, "progress", recipient=self.requester, actor=True, edit=True)

    async def question(self):
        req = self.request
        if req is None:
            raise ValueError("work-event-question-missing")
        if req.state != "pending":
            return
        if waits_for_reader(self.held, req.purpose) and (req.purpose != "review" or self.event.action == "attempt_settled"):
            key = {"information": "ask.info", "decision": "ask.decision", "review": "review.ready"}[req.purpose]
            return await self.save(key, "question", recipient=self.person, hold=req.purpose == "decision")

    async def write(self):
        action = self.event.action
        if action in {"request_input", "revise_input"}:
            await self.question()
            if self.request.purpose == "information":
                await self.progress("status.waiting_you" if waits_for_reader(self.held, "information") else "status.waiting_answer")
        elif action == "request_withdraw":
            await self.question_edit("request.withdrawn")
        elif action == "assess_input":
            await self.question_edit("request.assessed")
        elif action == "human_response":
            await self.response()
        elif action == "activate":
            await self.save("status.starting", "progress", recipient=self.requester, actor=True)
        elif action == "progress":
            await self.progress("status.working")
        elif action == "attempt_uncertain":
            await self.progress("status.checking")
        elif action == "attempt_contained":
            await self.progress("status.ended")
            if self.attempt is None or not await starts_again(self.writer, self.attempt):
                await self.save("interrupted", "interrupt", recipient=self.told(self.requester))
        elif action == "attempt_settled":
            await self.settled()
        elif action in {"decide", "changes_requested", "derived"}:
            if action == "decide":
                await self.decision_edit()
            await self.save({"decide": "decision.recorded", "changes_requested": "result.changes", "derived": "work.proposed"}[action], "info", recipient=self.told(self.requester))
        elif action in {"accept", "cancel"}:
            key = "result.accepted" if action == "accept" else "work.cancelled"
            await self.save(key, "info", recipient=self.told(self.requester, self.creator))
        elif action in {"edit", "reopen"}:
            await self.save("work.changed" if action == "edit" else "work.reopened", "info", recipient=self.told(self.creator))

    async def response(self):
        response = await event_response(self.writer, self.event, self.request, self.receipt)
        if response.disposition != "supplied" or self.request.purpose != "information":
            return
        act = await self.writer.get(TelegramActRow, self.event.operation_id)
        own_telegram = act is not None and (act.kind, act.link_id, act.instance_id, act.work_id, act.request_id, act.owner_user_id) == (
            "respond",
            self.link.id,
            self.event.instance_id,
            self.event.work_id,
            self.request.id,
            self.event.actor_id,
        )
        mine = task_access.acted_by(self.event, self.person)
        if not own_telegram or not mine:
            await self.question_edit("request.answered_elsewhere" if mine else "request.answered_by")
        await self.save("request.answered", "info", recipient=self.told(self.requester), response=response)
        unresolved = await self.writer.scalar(select(AgentWorkAttemptRow.id).where(AgentWorkAttemptRow.work_id == self.event.work_id, AgentWorkAttemptRow.status.in_(UNRESOLVED)).limit(1))
        if unresolved is None and may_start(self.held) and await self.eligible(response.actor_id):
            await self.save("remind.ready_to_resume", "reminder", recipient=response.actor_id, actor=True, response=response)

    async def settled(self):
        status = self.event.request.get("status")
        state = self.event.result.get("status")
        if self.attempt is None:
            raise ValueError("work-event-settlement-attempt")
        if status == "succeeded" and state in {"submitted", "completed"}:
            await self.progress("status.finished")
            if state == "submitted":
                # Review creation currently shares the settlement transaction;
                # it has no separate Work request_input event.
                await self.question()
                if not waits_for_reader(self.held, "review"):
                    await self.save("result.waiting_review", "result", recipient=self.told(self.requester))
            else:
                await self.save("result.done", "result", recipient=self.told(self.requester, self.creator))
        elif status == "succeeded":
            await self.progress("status.ended")
            if state == "open":
                await self.save("attempt.no_result", "interrupt", recipient=self.told(self.requester))
        elif status == "failed":
            await self.progress("status.ended")
            await self.save("attempt.failed", "interrupt", recipient=self.told(self.requester))
        elif status == "cancelled":
            activation = await self.writer.scalar(select(AgentWorkEventRow).where(AgentWorkEventRow.work_id == self.attempt.work_id, AgentWorkEventRow.operation_id == self.attempt.activation_id))
            if activation is None:
                raise ValueError("work-event-cancellation-activation")
            cause = await self.writer.scalar(
                select(AgentWorkEventRow)
                .where(AgentWorkEventRow.work_id == self.event.work_id, AgentWorkEventRow.revision > activation.revision, AgentWorkEventRow.revision < self.event.revision, AgentWorkEventRow.action.in_(("stop", "edit", "cancel")))
                .order_by(AgentWorkEventRow.revision.desc())
                .limit(1)
            )
            own_stop = cause is not None and task_access.own_event(cause, self.person)
            await self.progress("status.stopped" if own_stop and cause.action == "stop" else "status.ended")
            if cause is None:
                await self.save("attempt.stopped_restart", "interrupt", recipient=self.told(self.requester))
            elif not own_stop:
                key = {"stop": "attempt.stopped", "edit": "attempt.stopped_changed", "cancel": "attempt.stopped_withdrawn"}[cause.action]
                await self.save(key, "info", recipient=self.told(self.requester))
