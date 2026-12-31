"""Tell the owner of a synth's task of a time that started no work: skipped, not started, or given up.

Such a time has no assignment whose events the other notices are made from, so
the scheduler puts it in the queue in the transaction that ends it. The queue
keeps only its id. The words are read when they are sent, for the person who
owns the task then; when it no longer holds, nothing is sent. A time whose work
had a run is told by that work.
"""

import asyncio
import re
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from hashlib import sha256
from zoneinfo import ZoneInfo

from sqlalchemy import and_, or_, select

from app.telegram_bots.attempt_text import FAILED_REASONS, with_next
from app.telegram_bots.authority import AccessOff, AuthorityUnavailable, CeilingRefused, require
from app.telegram_bots.notifications import aware
from app.telegram_bots.pages import page_address
from app.telegram_bots.producer import DeliveryClaimRetired, DeliveryEligibility, Outbox
from app.telegram_bots.render import render, render_plain
from app.telegram_bots.scheduled_notices import TEXT_PART_FIELDS, connected_link, task_title
from app.telegram_bots.settings import format_day
from app.telegram_bots.token_pattern import TOKEN_IN_TEXT
from app.telegram_bots.work_attempt_notices import next_time
from app.telegram_bots.work_stop_news import NewsClock
from deerflow.access import schedules as schedules_access
from deerflow.access import tasks as task_access
from deerflow.agent_instances.timed_task_views import state_of
from deerflow.persistence.agent_instances.human_input import HumanInputRequestRow
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow
from deerflow.persistence.scheduled_task_details.model import ScheduledTaskDetailsRow, ScheduledTaskPieceRow
from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow
from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow
from deerflow.persistence.telegram_bots.model import TelegramInstancePolicyRow
from deerflow.utils.file_io import await_drained

KEY = "task.time"
# A skip waits for its owner only for these; one while the synth is paused or at work isn't told.
HELD = frozenset({"question", "answered", "changes"})


def owns(item) -> bool:
    return "task_time" in item.payload or any(part.get("source_ref", {}).get("key") == KEY for part in item.parts)


def valid_time_notice(item, part, link) -> bool:
    occurrence_id = item.payload.get("task_time")
    button = part.get("url_button")
    return (
        type(occurrence_id) is str
        and link.agent_kind == "instance"
        and item.class_ == "interrupt"
        and len(item.parts) == 1
        and item.message_thread_id is None
        and not set(item.payload) - {"task_time", "presentation_version"}
        and not set(part) - TEXT_PART_FIELDS
        and part.get("kind") == "text"
        and part.get("callback_group_id") is None
        and part.get("source_ref") == {"key": KEY, "values": {"occurrence_id": occurrence_id}}
        and (button is None or button.get("page") == "web.task")
    )


# ── Into the queue ────────────────────────────────────────────────────────


def task_time_observer(session_factory, config):
    if not config.enabled:
        return None
    return partial(_enqueue, config=config, outbox=Outbox(session_factory, config=config))


async def _enqueue(session, task, time, piece, *, config, outbox) -> None:
    from app.telegram_bots.links import TelegramPaused, require_telegram

    if time.status == "skipped":
        if piece.outcome not in HELD or time.trigger == "manual":
            return
        # Ten days with one open question are one message, also with a pause between them.
        about = (task.id, piece.outcome, piece.held_on or "")
    elif piece.outcome == "stopped":
        return  # by a person, who knows
    else:
        ran = select(AgentWorkAttemptRow.id).where(AgentWorkAttemptRow.work_id == piece.work_id, AgentWorkAttemptRow.run_id.is_not(None)).limit(1)
        if piece.work_id is not None and await session.scalar(ran) is not None:
            return
        about = (time.id,)
    try:
        await require_telegram(session)
    except TelegramPaused:
        return
    instance_id = await session.scalar(select(ScheduledTaskDetailsRow.instance_id).where(ScheduledTaskDetailsRow.task_id == task.id))
    link = await connected_link(session, task.user_id, "instance", instance_id)
    if link is None:
        return
    part = {"kind": "text", "source_ref": {"key": KEY, "values": {"occurrence_id": time.id}}}
    url = page_address("web.task", link, work_id=piece.held_by, task_id=task.id, time_id=time.id, public_base_url=config.public_base_url)
    if url and "\\" not in url and not re.search(TOKEN_IN_TEXT, url):
        part["url_button"] = {"page": "web.task", "url": url}
    digest = sha256("\0".join((*about, str(link.binding_generation))).encode()).hexdigest()
    await outbox.add(link, dedupe_key=f"task-time:{digest}", class_="interrupt", payload={"task_time": time.id, "parts": [part]}, session=session, instance_id=instance_id)


# ── Out of it ─────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class _Time:
    task: ScheduledTaskRow
    piece: ScheduledTaskPieceRow
    synth: str
    protected: bool
    asked_at: datetime | None


def still_told():
    """The task of this time belongs to the person and to the synth of the chat it is sent to."""
    from deerflow.persistence.telegram_bots.model import TelegramBotLinkRow as bot

    task, details = ScheduledTaskRow, ScheduledTaskDetailsRow
    return and_(schedules_access.owned_by(task, bot.owner_user_id), task_access.holds_task(bot.owner_user_id), details.instance_id == bot.agent_ref, task.status != "cancelled")


async def _read(sessions, link, occurrence_id) -> _Time | None:
    """The time as it stands for this chat now, or None when there is nothing to tell any more."""
    from deerflow.persistence.telegram_bots.model import TelegramBotLinkRow as bot

    time, piece, task, details, synth, policy = ScheduledTaskRunRow, ScheduledTaskPieceRow, ScheduledTaskRow, ScheduledTaskDetailsRow, AgentInstanceRow, TelegramInstancePolicyRow
    query = (
        select(time.status, piece, task, synth.name, policy.policy)
        .select_from(time)
        .join(piece, piece.occurrence_id == time.id)
        .join(task, task.id == time.task_id)
        .join(details, details.task_id == task.id)
        .join(synth, synth.id == details.instance_id)
        .join(bot, bot.id == link.id)
        .outerjoin(policy, policy.instance_id == synth.id)
        .where(time.id == occurrence_id, still_told())
    )
    async with sessions() as session:
        found = (await session.execute(query)).one_or_none()
        if found is None:
            return None
        status, beside, given, name, kept = found
        asked_at = None
        if status == "skipped":
            if await state_of(session, beside.held_by) != beside.outcome:
                return None
            if beside.outcome == "question":
                asked_at = await session.scalar(select(HumanInputRequestRow.created_at).where(HumanInputRequestRow.id == beside.held_on))
        return _Time(given, beside, name, kept == "protected", asked_at)


async def eligibility(sessions, link, item) -> DeliveryEligibility | None:
    if not owns(item):
        return None
    found = await _read(sessions, link, item.payload.get("task_time"))
    return DeliveryEligibility.skip("superseded") if found is None else None


def may_speak():
    """A paused synth's bot keeps silent, except to say that a time was missed for the pause."""
    synth = AgentInstanceRow
    return or_(synth.status == "active", and_(synth.status == "suspended", ScheduledTaskPieceRow.outcome == "synth_paused"))


async def tells_of_pause(sessions, item) -> bool:
    if not owns(item):
        return False
    async with sessions() as session:
        piece = await session.get(ScheduledTaskPieceRow, item.payload.get("task_time"))
        return piece is not None and piece.outcome == "synth_paused"


def _why(found: _Time, write, locale: str) -> str:
    outcome, detail = found.piece.outcome, found.piece.detail or {}
    code = detail.get("code")
    if outcome in {"synth_paused", "paused", "waited_too_long"}:
        # "paused": its start was lost, and then all synths were paused.
        key = "task.why.waited" if outcome == "waited_too_long" else "task.why.paused_before"
    elif code == "source-missing":
        key = "task.why.file_gone"
    elif code == "run-never-started":
        key = "interrupted.reason.run-never-started"
    else:
        key = "attempt.failed." + code if code in FAILED_REASONS else "task.why.not_started"
    return write(key, locale, name=found.synth, file=detail.get("file") or "")


async def _may_not_start(person) -> bool:
    """As the web's list of tasks has it: a fault says nothing about the rights."""
    from app.gateway.synth_worker import STARTS

    try:
        await require(person, *STARTS)
    except CeilingRefused:
        return True
    except (AccessOff, AuthorityUnavailable):
        pass
    return False


async def render_time(services, link, source, *, now, plain=False) -> str:
    settings = await services.settings.get(link.owner_user_id)
    found = await await_drained(_read(services.links.session_factory, link, source["values"]["occurrence_id"]))
    if settings is None or found is None:
        raise DeliveryClaimRetired()
    locale, write = settings.locale, render_plain if plain else render
    outcome = found.piece.outcome
    held = outcome in HELD
    if found.protected:
        return write("concealed.info" if held else "concealed.not_started", locale)
    zone = await asyncio.to_thread(ZoneInfo, settings.timezone)
    moment = next_time(found.task, NewsClock(settings, zone, lambda: now))
    title = write("task.skipped" if held else "task.unfinished", locale, task=task_title(found.task.title))
    if held:
        day = format_day(aware(found.asked_at), settings, now=now, zone=zone) if found.asked_at is not None else ""
        body = write("task.held." + outcome, locale, name=found.synth, day=day)
    else:
        body = _why(found, write, locale)
    if moment is not None:
        body = with_next(body, "task.next" if held else "task.again", locale, moment, blocked=not held and await _may_not_start(link.owner_user_id))
    return title + "\n" + body
