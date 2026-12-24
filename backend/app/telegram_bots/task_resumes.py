"""Start a repeating task's work again after changes to its result were asked for.

The start is the one the web uses, taken once under the press's own ID.
``task_changes`` keeps the press, repeats it after a restart and says what came
of it. Here is only what a start needs beyond that: why it was refused, and how
long it waits for room.
"""

from datetime import timedelta
from types import SimpleNamespace

from sqlalchemy import select

from app.telegram_bots.authority import AccessOff, CeilingRefused, internal_request
from app.telegram_bots.execution_notices import execution_notice
from app.telegram_bots.instance_refusals import describe_send_refusal
from app.telegram_bots.notifications import aware
from app.telegram_bots.render import _clip, render_plain
from deerflow.agent_instances.contract import AgentConflict, AgentDenied, Refusal
from deerflow.agent_instances.work import UNRESOLVED
from deerflow.agent_instances.work_execution_contract import ActivateWork
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkRow

# What passes by itself, or by another press: the button is offered again.
_PASSES = frozenset({"tap.failed", "start.busy_gave_up", "start.not_settled", "start.settings_changing"})


class NoRoom(Exception):
    """Too much is running at once. The start is tried again for a while."""


def passes(key) -> bool:
    return key in _PASSES or key.startswith("start.refused.")


def no_longer_waits(services, act) -> bool:
    """A start much later than its press would surprise whoever pressed."""
    return services.outbox.clock() - aware(act.created_at) >= timedelta(seconds=services.config.queue.max_wait_seconds)


async def start(services, link, act, *, admission, standing, taken) -> str | None:
    """Start the work; returns the sentence of a refusal. ``taken``: whether the service already has this press."""
    from app.gateway.work_execution import activate_work

    async def in_the_way():
        """What keeps this start from going through, however much room there is."""
        if refused := await standing():
            return refused
        async with services.outbox.sessions() as reader:
            return await unfinished(reader, act.work_id)

    late = no_longer_waits(services, act)
    if late and not await taken():
        return await in_the_way() or ("start.busy_gave_up" if act.reason == "busy" else "tap.failed")
    try:
        # Also if it was taken before: a restart may have come between the attempt and its run.
        await activate_work(internal_request(services.authority.app, act.owner_user_id), instance_id=act.instance_id, work_id=act.work_id, body=ActivateWork.model_validate(act.body["resume"]), admission=admission)
    except CeilingRefused:
        return "denied.start"
    except (AccessOff, AgentDenied, AgentConflict, Refusal) as error:
        if await taken():
            return None
        reason = getattr(error, "reason", None)
        if reason == "execution-unavailable":
            return (await describe_send_refusal(services.authority, link, error)).text_key
        refused = await in_the_way()
        if refused is not None:
            return refused
        if reason in {"busy", "work-limit"}:
            raise NoRoom from None
        key = execution_notice(SimpleNamespace(kind="activate", state="refused", reason=reason, cancel_requested_at=None)).key
        # That sentence announces the current version below itself, and here is none.
        return "task.changes_changed" if key == "start.changed" else key
    except Exception:
        if late:
            # The service has it, and tells itself what becomes of it.
            return None
        raise
    return None


async def unfinished(session, work_id) -> str | None:
    """The sentence about a start from elsewhere, which this one comes too late for."""
    status = await session.scalar(select(AgentWorkAttemptRow.status).where(AgentWorkAttemptRow.work_id == work_id, AgentWorkAttemptRow.status.in_(UNRESOLVED)))
    return None if status is None else "start.already" if status in {"starting", "running"} else "start.not_settled"


async def words(services, writer, act, locale) -> dict:
    """What the sentences about a start name."""
    name = await writer.scalar(select(AgentInstanceRow.name).where(AgentInstanceRow.id == act.instance_id))
    objective = await writer.scalar(select(AgentWorkRow.objective).where(AgentWorkRow.id == act.work_id))
    seconds = services.config.queue.max_wait_seconds
    wait = render_plain("start.wait_two_minutes", locale) if seconds == 120 else render_plain("start.wait_seconds", locale, n=seconds)
    return {"name": name, "objective": _clip(" ".join((objective or "").split()), 200), "wait": wait}
