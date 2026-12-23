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

from sqlalchemy import delete, select

from deerflow.agent_instances.contract import JobChanged
from deerflow.config.job_catalog import digest_of
from deerflow.config.pack_list import both
from deerflow.persistence.agent_instances.model import AgentInstanceJobRow
from deerflow.utils.file_io import run_file_io


@dataclass(frozen=True)
class Beginning:
    """What a creation brings along besides its name, choice and brief."""

    #: Tells the same request from another one when it is sent again.
    digest: str
    row: dict = field(default_factory=dict)
    settings: dict = field(default_factory=dict)
    #: Why no new synth may be made from it; one that is there already stays the answer.
    refused: JobChanged | None = None


async def beginning(job: dict | None, needs: list[dict] | None) -> Beginning | None:
    """The job as the server's own list has it, never as the request may describe it."""
    if job is not None:
        from deerflow.agent_instances.roles import listed_job

        try:
            found, settings = await run_file_io(listed_job, job["id"], job["digest"])
        except JobChanged as refusal:
            return Beginning(job["digest"], refused=refusal)
        return Beginning(job["digest"], found.kept(), settings)
    if needs:
        return Beginning(digest_of(needs), {"needs": [_own(need) for need in needs]})
    return None


def _own(need: dict) -> dict:
    """A person writes in one language, which stands in the place of both."""
    return {**need, "file": both(need["file"], need["file"])} if "file" in need else need


async def lines(session, instance_id) -> tuple[dict, dict] | None:
    """Title and text, or None for a synth without a job of the list."""
    row = await session.get(AgentInstanceJobRow, instance_id)
    return (row.title, row.text) if row is not None and row.title is not None else None


async def for_owner(session, instance_id, offered: Collection[str]) -> dict | None:
    """Without the services that are not offered now; their needs stay in the row."""
    row = await session.get(AgentInstanceJobRow, instance_id)
    if row is None:
        return None
    return {"needs": [need for need in row.needs if need.get("service") is None or need["service"] in offered], "first": row.first}


async def leave_owner(session, instance_ids) -> None:
    """The next owner starts with the files and services it needs; the caller holds the synths' rows."""
    for row in await session.scalars(select(AgentInstanceJobRow).where(AgentInstanceJobRow.instance_id.in_(instance_ids)).execution_options(populate_existing=True)):
        row.needs = [need for need in row.needs if "time" not in need]
        row.first = row.first_thread_id = row.given = row.hidden_at = None


async def forget(session, instance_ids) -> None:
    await session.execute(delete(AgentInstanceJobRow).where(AgentInstanceJobRow.instance_id.in_(instance_ids)))
