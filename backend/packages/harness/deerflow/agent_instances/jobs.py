"""What a synth keeps of the job it was made from, or of what its creator's own words named.

A copy, so that a later change of the list changes no synth. Everybody with
access may read ``lines``. ``for_owner`` is for the owner alone: what the
job needs and what to say first. When somebody else becomes the owner,
``leave_owner`` drops what may hold the former one's words. The unchanged
skills and work policy are in no answer.

Written only while ``synth_start`` is open; what removes it does not ask.
"""

from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy import delete, select

from deerflow.access import synths as synths_access
from deerflow.agent_instances.contract import PRIVATE, AgentDenied, JobChanged, NotPrivate, Refusal
from deerflow.agent_instances.roles import listed_job, public_skills
from deerflow.config.job_catalog import digest_of
from deerflow.config.pack_list import both
from deerflow.persistence.agent_instances.model import AgentConversationRow, AgentInstanceJobRow, AgentInstanceRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.utils.file_io import run_file_io


@dataclass(frozen=True)
class Beginning:
    """What a creation brings along besides its name, choice and brief."""

    #: Tells the same request from another one when it is sent again. A copy has none: its row would say that it is one.
    digest: str | None = None
    row: dict = field(default_factory=dict)
    settings: dict = field(default_factory=dict)
    #: Why no new synth may be made from it; one that is there already stays the answer.
    refused: AgentDenied | Refusal | None = None


async def beginning(job: dict | None, needs: list[dict] | None) -> Beginning | None:
    """The job as the server's own list has it, never as the request may describe it."""
    if job is not None:
        try:
            found, settings = await run_file_io(listed_job, job["id"], job["digest"])
        except JobChanged as refusal:
            return Beginning(job["digest"], refused=refusal)
        return Beginning(job["digest"], found.kept(), settings)
    if needs:
        return Beginning(digest_of(needs), {"needs": [_own(need) for need in needs]})
    return None


async def beginning_of_copy(agents, actor, instance_id: str) -> Beginning:
    """What a shared copy of one's own private synth takes along besides the instructions that are sent.

    The needs but a time, and the provider's skills and work policy; not the
    title and the text, which would tell colleagues what the private one is for.
    Nothing written may say where it came from, and no answer or log either.
    """
    try:
        original = await agents.get(actor=actor, instance_id=instance_id, owner=True)
        if original.sharing != PRIVATE:
            raise NotPrivate(original.name)
        if original.status not in ("active", "suspended"):
            raise AgentDenied("Agent instance is unavailable")
        async with agents._sf() as session:
            await agents.require_settled(session, original)
            row = await _owned(session, original.id, actor.subject_id)
    except (AgentDenied, Refusal) as refusal:
        return Beginning(refused=refusal)
    if row is None:
        return Beginning()
    needs = _without_time(row.needs)
    if row.job_id is None:
        return Beginning(row={"needs": needs} if needs else {})
    settings = {"skills": await run_file_io(public_skills, row.skills)}
    if row.work_policy is not None:
        settings["work_policy"] = row.work_policy
    return Beginning(row={"needs": needs, "skills": row.skills, "work_policy": row.work_policy}, settings=settings)


def _without_time(needs: list[dict]) -> list[dict]:
    return [need for need in needs if "time" not in need]


def _own(need: dict) -> dict:
    """A person writes in one language, which stands in the place of both."""
    return {**need, "file": both(need["file"], need["file"])} if "file" in need else need


async def lines(session, instance_id) -> tuple[dict, dict] | None:
    """Title and text, or None for a synth without a job of the list."""
    row = await session.get(AgentInstanceJobRow, instance_id)
    return (row.title, row.text) if row is not None and row.title is not None else None


async def _owned(session, instance_id, person_id) -> AgentInstanceJobRow | None:
    """Asks for the owner in the same query: a synth may change hands after a check that came before."""
    owner = select(AgentInstanceRow.owner_id).where(AgentInstanceRow.id == AgentInstanceJobRow.instance_id, AgentInstanceRow.status != "deleted").scalar_subquery()
    return await session.scalar(select(AgentInstanceJobRow).where(AgentInstanceJobRow.instance_id == instance_id, synths_access.owner_matches(owner, person_id)))


async def _stands(session, thread_id) -> bool:
    """A deleted chat keeps its binding but not its own row: it counts no more."""
    return thread_id is not None and await session.get(ThreadMetaRow, thread_id) is not None


def _in_library(needs, given) -> dict:
    """What was given without the files attached to a message, which go with their conversation."""
    files = [need for need in needs if "file" in need]
    return {number: name for number, name in (given or {}).items() if files[int(number)]["for"] != "message"}


async def for_owner(session, instance_id, person_id, offered: Collection[str]) -> dict | None:
    """Without the services that are not offered now; their needs stay in the row.

    ``given`` counts the files the job asks for, from 0, in the order of ``needs``. With no
    conversation it lists only those in the library.
    """
    row = await _owned(session, instance_id, person_id)
    if row is None:
        return None
    conversation = row.first_thread_id if await _stands(session, row.first_thread_id) else None
    return {
        "needs": [need for need in row.needs if need.get("service") is None or need["service"] in offered],
        "first": row.first,
        "conversation": conversation,
        "given": _in_library(row.needs, row.given) if conversation is None else row.given or {},
        "hidden": row.hidden_at is not None,
    }


# What the owner saves on the card. The caller holds the synth's row lock and has checked that the person owns it.


async def _card(session, instance_id, person_id) -> AgentInstanceJobRow:
    row = await _owned(session, instance_id, person_id)
    if row is None:
        raise AgentDenied("Agent instance is unavailable")
    return row


async def claim_conversation(session, instance_id, person_id, thread_id) -> str:
    """The first conversation is the first that is named: one the person began with this synth.

    Once that one is deleted, the next to be named takes its place. What was attached to a
    message went with the deleted chat; the files in the library stay given.
    """
    row = await _card(session, instance_id, person_id)
    bound = await session.get(AgentConversationRow, thread_id)
    if bound is None or (bound.instance_id, bound.requester_id, bound.kind) != (instance_id, person_id, "conversation") or not await _stands(session, thread_id):
        raise AgentDenied("Conversation is unavailable")
    if not await _stands(session, row.first_thread_id):
        if row.first_thread_id is not None:
            row.given = _in_library(row.needs, row.given)
        row.first_thread_id = thread_id
    return row.first_thread_id


async def note_file(session, instance_id, person_id, number: int, name: str | None) -> None:
    """``name`` is what the file the job asks for was given as; None takes that back."""
    row = await _card(session, instance_id, person_id)
    if number >= sum("file" in need for need in row.needs):
        raise AgentDenied("Agent instance is unavailable")
    given = {key: value for key, value in (row.given or {}).items() if key != str(number)}
    row.given = given if name is None else {**given, str(number): name}


async def hide(session, instance_id, person_id) -> None:
    row = await _card(session, instance_id, person_id)
    row.hidden_at = row.hidden_at or datetime.now(UTC)


async def leave_owner(session, instance_ids) -> None:
    """The next owner starts with the files and services it needs; the caller holds the synths' rows."""
    for row in await session.scalars(select(AgentInstanceJobRow).where(AgentInstanceJobRow.instance_id.in_(instance_ids)).execution_options(populate_existing=True)):
        row.needs = _without_time(row.needs)
        row.first = row.first_thread_id = row.given = row.hidden_at = None


async def forget(session, instance_ids) -> None:
    await session.execute(delete(AgentInstanceJobRow).where(AgentInstanceJobRow.instance_id.in_(instance_ids)))
