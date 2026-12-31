"""Host-only admission and replay evidence for a resident relay."""

import asyncio
import re
from dataclasses import dataclass

from deerflow.agent_instances.contract import Refusal
from deerflow.persistence.spaces.lifecycle import SpaceAttachmentRow
from deerflow.spaces.attachments import AttachmentPending, ResourceMount


class NetworkAllowUnapplied(Refusal):
    reason = "network-allow-unapplied"

    def __init__(self):
        super().__init__("The interrupted approval did not take effect.")


class NetworkRequestExpired(Refusal):
    reason = "network-request-expired"

    def __init__(self):
        super().__init__("This website request expired.")


@dataclass
class NetworkAnswer:
    reply: dict
    sandbox_id: str | None = None
    replay: bool = False
    verified: bool = False
    applied: bool = False
    submitted: bool = False


async def interrupted_allow(execution, record, accessor):
    """Only resolve this worker's own saved Allow as it commits interruption."""
    from langchain_core.messages import HumanMessage

    from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY
    from deerflow.agent_instances.runtime import check_network_decision, current_environment
    from deerflow.agents.human_input import read_human_input_response
    from deerflow.sandbox.overwrite import unwrap_sandbox
    from deerflow.utils.file_io import await_drained

    environment = current_environment()
    answer = environment.network_answer if environment is not None else None
    if answer is None or environment.execution is not execution or not answer.verified or answer.replay or answer.applied or answer.reply["option_id"] != "allow_temporary" or record.ownership_lost:
        return False
    snapshot = await accessor.aget({"configurable": {"thread_id": record.thread_id, "checkpoint_ns": ""}})
    values = snapshot.values
    human = next((message for message in reversed(values["messages"]) if isinstance(message, HumanMessage)), None)
    if human is None or human.additional_kwargs.get("run_id") != record.run_id or read_human_input_response(human.additional_kwargs) != answer.reply:
        return False
    sandbox, _ = unwrap_sandbox(values.get("sandbox"))
    if not sandbox or sandbox.get("sandbox_id") != answer.sandbox_id:
        return False
    await execution.validate()
    await await_drained(asyncio.to_thread(check_network_decision, {AGENT_EXECUTION_CONTEXT_KEY: execution}, "allow_temporary"))
    await require_original(execution, answer.sandbox_id)
    outcome = await await_drained(asyncio.to_thread(environment.provider.resident_network_decision, answer.sandbox_id, answer.reply["request_id"], "allow_temporary", action="retire"))
    return outcome == "retired"


async def require_original(execution, sandbox_id):
    """Require a checkpoint identity, exact durable Home and a completed census."""
    residents = execution.authority.instances.residents
    entry = residents.entry(execution.instance)
    if not residents.restoration_complete or residents._closing or entry.reconciling:
        raise AttachmentPending("Resident recovery is incomplete")
    mounts = residents.attachments
    mounts._identifier(sandbox_id)
    actor = execution.instance.principal
    home = ResourceMount(execution.instance.home_id, execution.home_generation, "home", True)
    async with mounts.registry._sf() as session:
        row = await session.get(SpaceAttachmentRow, sandbox_id)
        if row is None or (row.actor_kind, row.actor_id, row.host_id) != (actor.kind, actor.subject_id, mounts.provider.host_id) or not re.fullmatch(r"[a-f0-9]{64}", row.container_id or ""):
            raise AttachmentPending("Unverified original attachment")
        mounts._identifier(row.incarnation)
        scope = await mounts._mount_scope(session, (row.id,))
        if scope[row.id] != {(home.space_id, home.generation, home.alias, home.writable)}:
            raise AttachmentPending("Unverified original Home")
        retained = residents.retained.get(sandbox_id)
        if retained is not None and (retained.incarnation != row.incarnation or retained.identity != (row.id, row.incarnation, actor, row.host_id, (home,)) or retained.container_id != row.container_id):
            raise AttachmentPending("Original resident identity changed")
        if row.phase == "fenced" and mounts._closure_reason(row, None) is not None:
            raise NetworkRequestExpired()
        if row.phase != "active":
            raise AttachmentPending("The original sandbox is unavailable")
        claim = mounts._retained_claim(row, scope[row.id])
        if entry.attachment_id != sandbox_id or retained != claim:
            raise AttachmentPending("Unconfirmed resident attachment")
        return claim
