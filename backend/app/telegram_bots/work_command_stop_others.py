"""What the owner of a synth ends with the buttons under "What should stop?", whether they can read it or not.

Their right to end it comes from owning the synth. A task can close or open at
any time after the question, so no saved act is made here, which needs a reader
and holds the task's words. Pressing keeps which work was under way, by the same
keys as the owner's page, and one reply that names no task answers for all.
"""

from datetime import timedelta

from app.gateway.work_execution import dispatch_work_stop
from app.telegram_bots.authority import AccessOff, CeilingRefused, internal_request, require
from app.telegram_bots.producer import ProductSourceRetired
from app.telegram_bots.work_result_identity import digest
from deerflow.agent_instances import timed_tasks
from deerflow.agent_instances.contract import AgentConflict, AgentDenied, Refusal
from deerflow.agent_instances.others_tasks import OthersTasks, work_key
from deerflow.persistence.telegram_bots.model import TelegramOutboxRow
from deerflow.spaces.contract import PrincipalRef

RECEIPT = "stop_others_receipt"
ENDED = {"already-ended", "newer-work"}


async def capture_others(work, link):
    """For the question to a synth's owner: the synth's name, and whether it works on something they cannot read. None for anybody else."""
    found = await _under_way(work, link) if timed_tasks.SYNTH_TASKS_READY else None
    return {"name": found["name"], "unread": found["unread"]} if found is not None else None


async def _under_way(work, link):
    try:
        return await OthersTasks(work).under_way(actor=PrincipalRef("human", link.owner_user_id), instance_id=link.agent_ref)
    except AgentDenied:
        return None


async def capture_pressed(work, link, basis, choice):
    """What a button under the question ends: ``all`` whatever the synth does now, one of the others the work it was made for. None if this person owns the synth no more."""
    found = await _under_way(work, link)
    if found is None or choice == "all":
        return found and found["work"]
    return [{"work_id": target["work_id"], "key": work_key(target["attempt_id"])} for target in basis["targets"] if choice == "attempt:" + target["attempt_id"]]


def read_others(basis):
    """Check what a basis holds of them."""
    selection = basis["selection"]
    if "others" not in basis:
        if type(selection) is dict and "work" in selection:
            raise ProductSourceRetired()
        return
    others = basis["others"]
    if type(others) is not dict or set(others) != {"name", "unread"} or type(others["name"]) is not str or type(others["unread"]) is not bool:
        raise ProductSourceRetired()
    if selection is None:
        return
    if type(selection) is not dict or ("work" in selection) != (selection.get("choice") != "answer"):
        raise ProductSourceRetired()
    pressed = selection.get("work")
    if pressed is not None and type(pressed) is not list:
        raise ProductSourceRetired()
    for one in pressed or []:
        if type(one) is not dict or set(one) != {"work_id", "key"} or any(type(value) is not str or len(value) != 32 or any(ch not in "0123456789abcdef" for ch in value) for value in one.values()):
            raise ProductSourceRetired()


def ends_as_owner(basis):
    """Whether a button of the question was pressed that ends work, by its owner's right."""
    return basis["selection"] is not None and "work" in basis["selection"]


async def stop_one(acts, link, basis, one):
    """Stop the very work of then. Returns whether it is stopped, has ended or may not be stopped."""
    actor = PrincipalRef("human", link.owner_user_id)
    try:
        await acts._work_link(link, kind="stop", writable=True)
        await require(link.owner_user_id, "agents:read", "agents:write", "runs:cancel")
        _none, attempt_id = await OthersTasks(acts.work).stop(
            actor=actor, instance_id=link.agent_ref, work_id=one["work_id"], operation_id=digest(["command-stop-others", basis["input"], one])[:32], key=one["key"], can_stop=True, opened=True
        )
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
    outcomes = set() if basis["selection"]["work"] is not None else {"refused"}
    for one in basis["selection"]["work"] or []:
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
