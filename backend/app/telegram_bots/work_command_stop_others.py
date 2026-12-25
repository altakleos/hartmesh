"""``Everything`` ends the work on others' closed tasks too, and tells nothing of them.

A saved act holds the task's words, so none is made here. The input itself keeps
which work it was, by the same keys as the owner's page, and one reply for all.
"""

from datetime import timedelta

from app.gateway.work_execution import dispatch_work_stop
from app.telegram_bots.authority import AccessOff, CeilingRefused, internal_request, require
from app.telegram_bots.producer import ProductSourceRetired
from app.telegram_bots.work_result_identity import digest
from deerflow.agent_instances import timed_tasks
from deerflow.agent_instances.contract import AgentConflict, AgentDenied, Refusal
from deerflow.agent_instances.others_tasks import OthersTasks
from deerflow.persistence.telegram_bots.model import TelegramOutboxRow
from deerflow.spaces.contract import PrincipalRef

RECEIPT = "stop_others_receipt"
ENDED = {"already-ended", "newer-work"}


async def capture_others(work, link):
    """What the basis of a command holds of them, or nothing where there are none for this person."""
    if not timed_tasks.SYNTH_TASKS_READY:
        return {}
    try:
        found = await OthersTasks(work).under_way(actor=PrincipalRef("human", link.owner_user_id), instance_id=link.agent_ref)
    except AgentDenied:
        return {}
    return {"others": found} if found["work"] else {}


def read_others(basis):
    """Those of a basis, each by the id of its task and the key of its work."""
    if "others" not in basis:
        return []
    others = basis["others"]
    if type(others) is not dict or set(others) != {"name", "work"} or type(others["name"]) is not str or type(others["work"]) is not list or not others["work"]:
        raise ProductSourceRetired()
    for one in others["work"]:
        if type(one) is not dict or set(one) != {"work_id", "key"} or any(type(value) is not str or len(value) != 32 or any(ch not in "0123456789abcdef" for ch in value) for value in one.values()):
            raise ProductSourceRetired()
    return others["work"]


def selected_others(basis):
    return read_others(basis) if basis["selection"] is not None and basis["selection"]["choice"] == "all" else []


async def stop_one(acts, link, basis, one):
    """Stop the very work of then. Returns whether it is stopped, has ended or may not be stopped."""
    actor = PrincipalRef("human", link.owner_user_id)
    try:
        await acts._work_link(link, kind="stop", writable=True)
        await require(link.owner_user_id, "agents:read", "agents:write", "runs:cancel")
        _told, attempt_id = await OthersTasks(acts.work).stop(actor=actor, instance_id=link.agent_ref, work_id=one["work_id"], operation_id=digest(["command-stop-others", basis["input"], one])[:32], key=one["key"], can_stop=True)
        await dispatch_work_stop(internal_request(acts.authority.app, link.owner_user_id), acts.work, actor=actor, instance_id=link.agent_ref, work_id=one["work_id"], expected_attempt_id=attempt_id)
    except Refusal as exc:
        return "ended" if exc.reason in ENDED else "refused"
    except (AgentDenied, AgentConflict, AccessOff, CeilingRefused):
        return "refused"
    return "stopped"


async def run_others(owner, link, origin, basis, *, guard):
    from app.telegram_bots.work_command_stop_completion import complete_selected
    from app.telegram_bots.work_command_stop_origins import read_command_choice

    async with owner.callbacks.writer(link, guard) as writer:
        incoming, accepted_at = await read_command_choice(writer, link, basis)
        mark = (await owner.outbox.inbox._rows(writer, [incoming]))[0]
        if RECEIPT in mark.route_basis:
            await complete_selected(owner.chat.executions, link, mark, writer, guard=guard)
            return
    outcomes = set()
    for one in selected_others(basis):
        guard.current()
        late = owner.outbox.clock() >= accepted_at + timedelta(hours=1)
        outcomes.add("refused" if late else await stop_one(owner.host.acts, link, basis, one))
    key = "stop.failed" if "refused" in outcomes else "stop.others" if "stopped" in outcomes else "stop.nothing"
    async with owner.callbacks.writer(link, guard) as writer:
        incoming, _accepted_at = await read_command_choice(writer, link, basis)
        identity = await owner.outbox.plan_product(
            link,
            source_id="command-stop-others:" + digest(basis["input"]),
            parts=[{"kind": "text", "source_ref": {"key": key, "values": {"name": basis["others"]["name"]} if key == "stop.others" else {}}}],
            inbox_rows=[incoming],
            session=writer,
        )
        mark = (await owner.outbox.inbox._rows(writer, [incoming]))[0]
        mark.route_basis = {**mark.route_basis, RECEIPT: {"version": 1, "delivery_id": identity}}
        await complete_selected(owner.chat.executions, link, mark, writer, guard=guard)


async def others_receipt(session, mark, basis):
    """The saved reply, or None as long as there is none."""
    saved = mark.route_basis.get(RECEIPT)
    if saved is None:
        return None
    if type(saved) is not dict or set(saved) != {"version", "delivery_id"} or saved["version"] != 1 or type(saved["delivery_id"]) is not str:
        raise ProductSourceRetired()
    row = await session.get(TelegramOutboxRow, saved["delivery_id"], populate_existing=True)
    if (
        row is None
        or row.dedupe_key != "notice:command-stop-others:" + digest(basis["input"])
        or (row.link_id, row.binding_generation, row.chat_id, row.owner_user_id) != (mark.link_id, mark.binding_generation, mark.chat_id, basis["owner_user_id"])
    ):
        raise ProductSourceRetired()
    return row
