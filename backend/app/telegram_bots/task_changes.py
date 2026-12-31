"""Ask for changes to what one time of a repeating task reported.

Such a result is done without a review, so there is no question whose released
buttons could do this. The owner presses, types what should change, sees it once
more and confirms; only then is it sent. Who may ask, and for which result, is
decided by the same service call the web uses, under the synth's lock. The looks
at it before that only spare the person typing for nothing.

The typed answer goes through the prompt of ``settings_prompts``. The confirmed
note is an act of its own kind: the other acts belong to a question's row. An act
stays pending until the service has answered, also over a restart, and the
service takes the same act only once. "Resume" under the answer is an act of the
same kind, whose start is in ``task_resumes``.
"""

import asyncio
import logging
from copy import deepcopy
from datetime import timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app.telegram_bots import task_resumes
from app.telegram_bots.attention_authority import prepare_attention
from app.telegram_bots.authority import AccessOff, AuthorityUnavailable, CeilingRefused, ceilings
from app.telegram_bots.callbacks import CallbackRefused
from app.telegram_bots.notifications import aware
from app.telegram_bots.pages import page_address
from app.telegram_bots.producer import keyboard_cleanup_row
from app.telegram_bots.render import render
from app.telegram_bots.settings import _snapshot, format_day
from app.telegram_bots.settings_prompts import SettingsPrompts
from app.telegram_bots.split import split_html
from app.telegram_bots.work_result_identity import digest
from app.telegram_bots.work_result_navigation import NavigationOrigin
from app.telegram_bots.work_views import START_PERMISSIONS
from deerflow.access import synths as agent_access
from deerflow.agent_instances import timed_tasks
from deerflow.agent_instances.contract import AgentConflict, AgentDenied, Refusal
from deerflow.agent_instances.work_contract import WorkCommand
from deerflow.agent_instances.work_execution_contract import ActivateWork
from deerflow.config.app_config import peek_loaded_app_config
from deerflow.config.ui_config import product_name
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.agent_instances.work import AgentWorkEventRow, AgentWorkRow
from deerflow.persistence.scheduled_task_details.model import ScheduledTaskPieceRow
from deerflow.persistence.telegram_bots.model import TelegramActRow, TelegramBotLinkRow, TelegramCallbackRow, TelegramOutboxRow, TelegramPersonSettingsRow
from deerflow.spaces.contract import PrincipalRef
from deerflow.utils.file_io import await_drained

logger = logging.getLogger(__name__)

KIND = "task_changes"
GIVEN_UP_AFTER = timedelta(hours=1)
_REFUSED = {"piece-working": "task.newer.coming", "task-withdrawn": "task.newer.withdrawn"}


# ── Under the result ──────────────────────────────────────────────────────


async def result_controls(session, link, source) -> dict:
    """What a result message keeps for its two buttons, if a repeating task made it."""
    if source.key != "result.done" or not await timed_tasks.goes_without_review(session, source.work["id"]):
        return {}
    url = page_address("web.task", link, work_id=source.work["id"], public_base_url=source.navigation["public_base_url"])
    return {"task_controls": {"url": url, "product": product_name(peek_loaded_app_config())}}


def result_buttons(work, controls) -> list:
    target = {"work_id": work["id"], "outcome_id": work["outcome_id"], "assignment_revision": work["assignment_revision"]}
    return [[_button("changes_open", "label.request_changes", target)], *_open_in_product(controls["url"], controls["product"])]


def _button(kind, label, target, **more):
    return {"label": label, "kind": kind, "target_kind": "work", "target_id": target["work_id"], "payload": {KIND: 1, **target}, **more}


def _open_in_product(url, product) -> list:
    return [[{"label": "label.open_in_product", "url": url, "label_values": {"product": product}}]] if url else []


def _target(payload) -> dict:
    return {key: payload[key] for key in ("work_id", "outcome_id", "assignment_revision")}


def _fits(key, locale, **values) -> bool:
    return len(split_html(render(key, locale, **values))) == 1


async def _known(session, act) -> bool:
    """Whether the service has taken this act."""
    return await session.scalar(select(AgentWorkEventRow.id).where(AgentWorkEventRow.instance_id == act.instance_id, AgentWorkEventRow.operation_id == act.id)) is not None


class TaskChanges(SettingsPrompts):
    purposes = frozenset({KIND})

    def __init__(self, services):
        super().__init__(services)
        self._under_way = set()

    # ── May this person still ask for it? ─────────────────────────────────

    async def _standing(self, link, target, *, starts=False) -> int:
        """The revision to change or to start, or a refusal with the sentence that says why not."""
        try:
            held = await ceilings(link.owner_user_id)
        except AccessOff:
            raise CallbackRefused("access.agent_off") from None
        async with self.services.outbox.sessions() as reader:
            synth = await reader.get(AgentInstanceRow, link.agent_ref)
            access = await agent_access.access(reader, link.agent_ref, link.owner_user_id)
            if synth is None or access is None or "agents:read" not in held:
                raise CallbackRefused("access.agent_off")
            if not agent_access.manages(access):
                raise CallbackRefused("denied.other" if starts else "denied.changes")
            if not (START_PERMISSIONS if starts else {"agents:write"}) <= held:
                raise CallbackRefused("denied.start" if starts else "denied.permission")
            if synth.status != "active":
                raise CallbackRefused("agent.paused" if synth.status == "suspended" else "unavailable.fix")
            try:
                await timed_tasks.require_newest(reader, target["work_id"], changes=True)
            except Refusal as refused:
                raise CallbackRefused(_REFUSED.get(refused.reason) or "task.newer." + refused.extra["because"]) from None
            work = await reader.get(AgentWorkRow, target["work_id"])
            if work is None or (work.instance_id, work.outcome_id, work.assignment_revision) != (synth.id, target["outcome_id"], target["assignment_revision"]):
                raise CallbackRefused("task.changes_changed")
            return work.revision

    # ── Asking what should change ─────────────────────────────────────────

    async def _question(self, writer, link, target) -> dict:
        settings = _snapshot(await writer.get(TelegramPersonSettingsRow, link.owner_user_id))
        name = await writer.scalar(select(AgentInstanceRow.name).where(AgentInstanceRow.id == link.agent_ref))
        due = await writer.scalar(select(ScheduledTaskPieceRow.due_at).where(ScheduledTaskPieceRow.work_id == target["work_id"]))
        if due is None:
            raise CallbackRefused("task.changes_changed")
        zone = await asyncio.to_thread(ZoneInfo, settings.timezone)
        day = format_day(aware(due), settings, now=self.services.outbox.clock(), zone=zone)
        return {"key": "task.changes_prompt", "values": {"name": name, "day": day}, "payload": target}

    async def _again(self, writer, link, prompt):
        return await self._question(writer, link, _target(prompt.payload))

    async def execute_callback(self, channel, row, *, query_id=None, update_id=None):
        if row.kind in {"prompt_reopen", "prompt_send_new", "prompt_discard"}:
            return await super().execute_callback(channel, row, query_id=query_id, update_id=update_id)
        if row.payload.get(KIND) != 1:
            return False
        press = {"changes_open": self._ask, "changes_confirm": self._confirm, "work_start": self._resume, "cancel_wait": self._cancel, "dismiss": self._discard}.get(row.kind)
        if press is None:
            raise CallbackRefused()
        await await_drained(press(channel, deepcopy(channel.link), row, query_id))
        return True

    async def _locked(self, link, row, guard, writer):
        return await self.services.callbacks.lock_current(link, row.id, chat_id=row.chat_id, message_id=row.message_id, message_thread_id=row.message_thread_id, guard=guard, session=writer)

    async def _spend(self, writer, link, group):
        await self.services.callbacks.consume_group(group, session=writer)
        writer.add(keyboard_cleanup_row(group.selected, owner_user_id=link.owner_user_id, now=self.services.outbox.clock()))

    async def _ask(self, channel, link, row, query_id):
        """Under the result the button stays; "Edit note" gives up the note it stands under."""
        target = _target(row.payload)
        await self._standing(link, target)
        guard = self.services.commands._guard(channel, link)
        async with self.services.callbacks.writer(link, guard) as writer:
            group = await self._locked(link, row, guard, writer)
            if "edit" in row.payload:
                await self._spend(writer, link, group)
            identity = digest([link.id, link.binding_generation, row.id, query_id, KIND])[:32]
            await self._plan(writer, link, identity=identity, guard=guard, topic=row.message_thread_id, **await self._question(writer, link, target))

    async def _discard(self, channel, link, row, query_id):
        guard = self.services.commands._guard(channel, link)
        async with self.services.callbacks.writer(link, guard) as writer:
            await self.services.callbacks.consume_group(await self._locked(link, row, guard, writer), session=writer)
            await self._say(writer, link, guard, "task-changes-discard:" + row.id, "prompt.discarded", kind="edit", target_message_id=row.message_id, topic=row.message_thread_id)

    async def _say(self, writer, link, guard, source_id, key, *, values=None, keyboard=(), topic=None, inbox_rows=(), kind="text", **part):
        if key == "agent.paused":
            # A paused synth's bot sends nothing else, and this is why the person gets no more.
            name = await writer.scalar(select(AgentInstanceRow.name).where(AgentInstanceRow.id == link.agent_ref))
            said = [{"kind": "text", "source_ref": {"key": key, "values": {"name": name}}}]
            return await self.services.outbox.plan_status_notice(link, source_id=source_id, parts=said, inbox_rows=inbox_rows, finish_route=bool(inbox_rows), message_thread_id=topic, session=writer)
        return await self.services.outbox.plan_product_keyboard(
            link,
            source_id=source_id,
            parts=[{"kind": kind, "source_ref": {"key": key, "values": values or {}}, **part}],
            keyboard=list(keyboard),
            callbacks=self.services.callbacks,
            guard=guard,
            inbox_rows=inbox_rows,
            finish_route=bool(inbox_rows),
            message_thread_id=topic,
            session=writer,
        )

    # ── The answer ────────────────────────────────────────────────────────

    async def handle(self, channel, update, *, captured_link=None, question=None) -> bool:
        link, message = deepcopy(captured_link or channel.link), update.message
        if not timed_tasks.SYNTH_TASKS_READY or link.agent_kind != "instance" or message is None:
            return False
        if await self.handle_text(channel, update, captured_link=link, question=question):
            return True
        if message.text is not None:
            return False

        async def perform():
            guard = self.services.commands._guard(channel, link)
            async with self.services.callbacks.writer(link, guard) as writer:
                prompt = await self._addressed(writer, link, message, guard)
                if prompt is None or prompt.consumed_at is not None or prompt.expires_at <= self.services.callbacks.clock():
                    return False
                # The pictures of an album arrive one by one and get one answer.
                album = message.media_group_id
                reply = {} if album else {"reply_to_message_id": message.message_id}
                source_id = f"task-changes-typed:{prompt.id}:{album or message.message_id}"
                await self._say(writer, link, guard, source_id, "task.changes_typed", values={"product": self.services.product_name}, topic=message.message_thread_id, **reply)
            return True

        return await await_drained(perform())

    async def _apply(self, channel, link, origin, prompt_id, guard):
        """Show the typed note once more, with the button that sends it."""
        prompt = await self.services.callbacks.get(prompt_id)
        target, refused = _target(prompt.payload), None
        try:
            await self._standing(link, target)
        except CallbackRefused as error:
            refused = error.key
        async with self.services.callbacks.writer(link, guard) as writer:
            captured = await self._capture(writer, link, origin, prompt_id, guard)
            if captured is None:
                return
            prompt, projection, original = captured
            key, values, keyboard = refused, {}, ()
            if refused is None:
                note = original.sanitized_input["text"].strip()
                settings = await writer.get(TelegramPersonSettingsRow, link.owner_user_id)
                key, values = "task.changes_confirm", {"note": note}
                if not _fits(key, settings.locale, **values):
                    key, values = "task.changes_confirm_long", {}
                ends = {"expires_at": self.services.callbacks.clock() + timedelta(hours=self.services.callbacks.config.callbacks.draft_ttl_hours)}
                keyboard = [
                    [_button("changes_confirm", "label.request_these_changes", {**target, "note": note}, **ends)],
                    [_button("changes_open", "label.edit_note", {**target, "edit": 1}, **ends)],
                    [_button("dismiss", "label.discard", target, **ends)],
                ]
            projection.outcome = await self._say(writer, link, guard, "task-changes-note:" + prompt_id, key, values=values, keyboard=keyboard, topic=original.message_thread_id, inbox_rows=[original], reply_to_message_id=original.message_id)
            prompt.consumed_at, prompt.closed_reason = self.services.callbacks.clock(), "answered"
            await writer.flush()
            await guard.check_projection(writer, projection)

    async def recover(self, channel, link, entry, *, guard):
        """A note that was saved when the process ended gets its confirmation now."""
        identity = entry.origins[0].route_basis.get("settings_prompt_id") if len(entry.origins) == 1 else None
        if self._mine(await self.services.callbacks.get(identity)) is None:
            return False
        await self._apply(channel, link, entry.origins[0], identity, guard)
        return True

    # ── Sending it ────────────────────────────────────────────────────────

    async def _confirm(self, channel, link, row, query_id):
        """Keep the confirmed note before it is sent, so that a restart in between loses nothing and sends nothing twice."""
        target = _target(row.payload)
        revision = await self._standing(link, target)
        request = WorkCommand(operation_id=row.id, action="changes_requested", note=row.payload["note"], expected_revision=revision, expected_assignment_revision=target["assignment_revision"])
        await self._keep(channel, link, row, target, {"request": request.model_dump(mode="json", exclude_unset=True)})

    async def _resume(self, channel, link, row, query_id):
        """Go on with the changes. What stands in the way now is said and leaves the button."""
        target = _target(row.payload)
        revision = await self._standing(link, target, starts=True)
        start = ActivateWork(operation_id=row.id, expected_revision=revision, expected_assignment_revision=target["assignment_revision"])
        await self._keep(channel, link, row, target, {"resume": start.model_dump(mode="json")})

    async def _cancel(self, channel, link, row, query_id):
        """Give up a start that waits for room. One that has begun may go through all the same, and that is said."""
        act_id = row.payload["act_id"]
        starting = act_id in self._under_way
        # Until this is written, no other look at the act begins the start.
        self._under_way.add(act_id)
        try:
            guard = self.services.commands._guard(channel, link)
            async with self.services.callbacks.writer(link, guard) as writer:
                await self.services.callbacks.consume_group(await self._locked(link, row, guard, writer), session=writer)
                act = await writer.get(TelegramActRow, act_id, with_for_update=True, populate_existing=True)
                if act is None or act.state != "pending":
                    raise CallbackRefused()
                begun = starting or await _known(writer, act)
                act.state, act.reason = "refused", "cancel-unconfirmed" if begun else "cancelled"
                act.cancel_requested_at = act.updated_at = self.services.outbox.clock()
                # That nothing started is true of this press alone: the work may have been started on the page.
                key = "start.cancel_unconfirmed" if begun else await task_resumes.unfinished(writer, act.work_id) or "start.cancelled"
                settings = await writer.get(TelegramPersonSettingsRow, link.owner_user_id)
                url = page_address("web.task", link, work_id=act.work_id, public_base_url=NavigationOrigin().base)
                await self._say(
                    writer,
                    link,
                    guard,
                    "task-resume-cancelled:" + act_id,
                    key,
                    values=await task_resumes.words(self.services, writer, act, settings.locale),
                    kind="edit",
                    target_message_id=row.message_id,
                    keyboard=_open_in_product(url, self.services.product_name),
                    topic=row.message_thread_id,
                )
        finally:
            if not starting:
                self._under_way.discard(act_id)

    async def _keep(self, channel, link, row, target, body):
        guard, now = self.services.commands._guard(channel, link), self.services.outbox.clock()
        async with self.services.callbacks.writer(link, guard) as writer:
            await self._spend(writer, link, await self._locked(link, row, guard, writer))
            writer.add(
                TelegramActRow(
                    id=row.id,
                    link_id=link.id,
                    **{name: getattr(link, name) for name in ("bot_id", "owner_user_id", "binding_generation", "telegram_user_id", "chat_id")},
                    message_id=row.message_id,
                    kind=KIND,
                    instance_id=link.agent_ref,
                    work_id=target["work_id"],
                    operation_ids=[row.id],
                    body={**body, "target": target, "topic": row.message_thread_id},
                    state="pending",
                    attempts=0,
                    created_at=now,
                    updated_at=now,
                )
            )
        await self._send(channel, row.id)

    async def _admission(self, channel, link, act, needed=frozenset({"agents:write"})):
        """The account and its bot are looked at again inside the transaction that changes the assignment."""
        prepared = await prepare_attention(self.services.acts, link)

        async def admission(writer):
            await writer.scalar(select(TelegramBotLinkRow.id).where(TelegramBotLinkRow.id == link.id).with_for_update())
            held, (access, *_rest) = await prepared(session=writer)
            if not needed <= held:
                raise CeilingRefused()
            if not agent_access.manages(access):
                raise AgentDenied("Only the owner asks for changes", reason="not-owner")
            if not channel._callback_current(link):
                raise AuthorityUnavailable()
            if await writer.scalar(select(TelegramActRow.cancel_requested_at).where(TelegramActRow.id == act.id)) is not None:
                raise AgentDenied("The person cancelled it")

        return admission

    async def _sent(self, act) -> bool:
        async with self.services.outbox.sessions() as reader:
            return await _known(reader, act)

    async def _send(self, channel, act_id):
        if act_id in self._under_way:
            return
        # A start can take longer than the next look at what is pending. Marked before it is read, so that what is read is not answered meanwhile.
        self._under_way.add(act_id)
        try:
            link = deepcopy(channel.link)
            async with self.services.outbox.sessions() as reader:
                act = await reader.get(TelegramActRow, act_id)
            if act is None or act.state != "pending":
                return
            if "resume" in act.body:
                refused = await self._start(channel, link, act)
            else:
                refused = None if await self._sent(act) else await self._command(channel, link, act)
            await self._finish(channel, link, act, refused)
        except task_resumes.NoRoom:
            await self._wait(channel, link, act)
        except Exception as error:
            logger.warning("Telegram task changes deferred: act=%s cause=%s", act_id, type(error).__name__)
            await self._later(act_id)
        finally:
            self._under_way.discard(act_id)

    async def _start(self, channel, link, act) -> str | None:
        async def standing():
            try:
                await self._standing(link, act.body["target"], starts=True)
            except CallbackRefused as refused:
                return refused.key

        async def taken():
            return await self._sent(act)

        return await task_resumes.start(self.services, link, act, admission=await self._admission(channel, link, act, START_PERMISSIONS), standing=standing, taken=taken)

    async def _wait(self, channel, link, act):
        """Say once that the start waits for room."""
        guard = self.services.commands._guard(channel, link)
        async with self.services.callbacks.writer(link, guard) as writer:
            saved = await writer.get(TelegramActRow, act.id, with_for_update=True, populate_existing=True)
            if saved is None or saved.state != "pending":
                return
            if saved.reason is None:
                settings = await writer.get(TelegramPersonSettingsRow, link.owner_user_id)
                values = await task_resumes.words(self.services, writer, act, settings.locale)
                await self._say(
                    writer,
                    link,
                    guard,
                    "task-resume-waits:" + act.id,
                    "start.busy_wait",
                    values=values,
                    keyboard=[[_button("cancel_wait", "label.cancel", {**act.body["target"], "act_id": act.id})]],
                    topic=act.body["topic"],
                    reply_to_message_id=act.message_id,
                )
            saved.reason, saved.attempts, saved.updated_at = "busy", saved.attempts + 1, self.services.outbox.clock()

    async def _waited(self, writer, link, act):
        """The wait is over: its message loses "Cancel", or does not go out any more."""
        now = self.services.outbox.clock()
        told = await writer.scalar(select(TelegramOutboxRow).where(TelegramOutboxRow.link_id == link.id, TelegramOutboxRow.dedupe_key == "notice:task-resume-waits:" + act.id).with_for_update())
        if told is None:
            return
        if told.state == "pending" and told.claim_id is None:
            told.state, told.skip_reason, told.closed_at = "skipped", "superseded", now
        groups = [part["callback_group_id"] for part in told.parts if part.get("callback_group_id")]
        for cancel in await writer.scalars(select(TelegramCallbackRow).where(TelegramCallbackRow.group_id.in_(groups), TelegramCallbackRow.consumed_at.is_(None)).with_for_update()):
            cancel.consumed_at, cancel.closed_reason = now, "completed"
            if cancel.message_id is not None:
                writer.add(keyboard_cleanup_row(cancel, owner_user_id=link.owner_user_id, now=now))

    async def _command(self, channel, link, act) -> str | None:
        """Ask the service; returns the sentence of a refusal."""
        try:
            await self.services.acts.work.command(
                actor=PrincipalRef("human", act.owner_user_id),
                instance_id=act.instance_id,
                work_id=act.work_id,
                request=WorkCommand.model_validate(act.body["request"]),
                admission=await self._admission(channel, link, act),
            )
        except CeilingRefused:
            return "denied.permission"
        except (AccessOff, AgentDenied, AgentConflict, Refusal):
            try:
                await self._standing(link, act.body["target"])
            except CallbackRefused as refused:
                return refused.key
            return "task.changes_changed"
        except Exception:
            if self.services.outbox.clock() - aware(act.created_at) < GIVEN_UP_AFTER or await self._sent(act):
                raise
            return "task.changes_unsent"
        return None

    async def _may_start(self, link) -> bool:
        try:
            return START_PERMISSIONS <= await ceilings(link.owner_user_id)
        except AccessOff:
            return False

    async def _finish(self, channel, link, act, refused):
        guard, may_start = self.services.commands._guard(channel, link), await self._may_start(link)
        async with self.services.callbacks.writer(link, guard) as writer:
            saved = await writer.get(TelegramActRow, act.id, with_for_update=True, populate_existing=True)
            if saved is None or saved.state != "pending":
                return
            await self._waited(writer, link, act)
            if refused is None and "resume" in act.body:
                # The message every start has tells the rest.
                saved.state, saved.reason = "done", None
                saved.attempts, saved.updated_at = saved.attempts + 1, self.services.outbox.clock()
                return
            key, values, resume = refused, {}, None
            settings = await writer.get(TelegramPersonSettingsRow, link.owner_user_id)
            if refused is not None and "resume" in act.body:
                if refused.startswith("start."):
                    values = await task_resumes.words(self.services, writer, act, settings.locale)
                if task_resumes.passes(refused):
                    resume = act.body["target"]
            if refused is None:
                work = await writer.get(AgentWorkRow, act.work_id)
                if may_start and work is not None and work.status == "open" and work.outcome_id is None:
                    resume = {"work_id": work.id, "outcome_id": None, "assignment_revision": work.assignment_revision}
                name = await writer.scalar(select(AgentInstanceRow.name).where(AgentInstanceRow.id == link.agent_ref))
                key, values = "task.changes_saved", {"text": act.body["request"]["note"], "name": name}
                if not _fits(key, settings.locale, **values):
                    key, values = "task.changes_saved_long", {"name": name}
            url = page_address("web.task", link, work_id=act.work_id, public_base_url=NavigationOrigin().base)
            keyboard = [*([[_button("work_start", "label.resume", resume)]] if resume else []), *_open_in_product(url, self.services.product_name)]
            await self._say(writer, link, guard, "task-changes:" + act.id, key, values=values, keyboard=keyboard, topic=act.body["topic"], reply_to_message_id=act.message_id)
            saved.state, saved.reason = ("done", None) if refused is None else ("refused", refused)
            saved.attempts, saved.updated_at = saved.attempts + 1, self.services.outbox.clock()

    async def _later(self, act_id, *, state="pending"):
        async with self.services.callbacks._writer() as writer:
            act = await writer.get(TelegramActRow, act_id, with_for_update=True)
            if act is not None and act.state == "pending":
                act.state, act.attempts, act.updated_at = state, act.attempts + 1, self.services.outbox.clock()

    async def tick(self):
        """Go on with the confirmed notes and the starts that have no answer yet."""
        now, act = self.services.outbox.clock(), TelegramActRow
        async with self.services.outbox.sessions() as reader:
            waiting = (await reader.scalars(select(act).where(act.kind == KIND, act.state == "pending").order_by(act.updated_at, act.id).limit(20))).all()
        for row in waiting:
            # What waits for room starts soon after there is some.
            longest = 15 if row.reason == "busy" else 300
            if now < aware(row.updated_at) + timedelta(seconds=min(longest, 5 * 2 ** min(row.attempts, 6))):
                continue
            bound = (row.owner_user_id, row.binding_generation)
            async with self.services.outbox.sessions() as reader:
                link = await reader.get(TelegramBotLinkRow, row.link_id) if row.link_id is not None else None
            channel = self.services.channel(row.link_id) if link is not None else None
            if link is None or (link.owner_user_id, link.binding_generation) != bound:
                # The chat it came from is no longer connected, so there is nobody to tell either.
                await self._later(row.id, state="refused")
            elif channel is not None and (channel.link.owner_user_id, channel.link.binding_generation) == bound:
                await self._send(channel, row.id)
            else:
                # Its bot is away and may come back. The note is sent then, or the chat is told why not.
                await self._later(row.id)
