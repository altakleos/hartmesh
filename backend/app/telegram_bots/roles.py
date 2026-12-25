"""Public role labels, read through the person's adopted-definition authority."""

import re

from sqlalchemy import select

from deerflow.agent_instances import jobs
from deerflow.agent_instances.contract import AgentConflict, AgentDenied
from deerflow.agent_instances.roles import role_templates
from deerflow.config import synth_start
from deerflow.persistence.telegram_bots.model import TelegramPersonSettingsRow
from deerflow.utils.file_io import await_drained, run_file_io


async def roles(app) -> list[dict]:
    return await await_drained(run_file_io(role_templates))


async def _kept_job(agents, actor, instance_id: str) -> dict | None:
    """What the synth was made for, in the reader's language; the caller has checked their access."""
    if not synth_start.SYNTH_START_READY:
        return None
    async with agents._sf() as session:
        lines = await jobs.lines(session, instance_id)
        if lines is None:
            return None
        locale = await session.scalar(select(TelegramPersonSettingsRow.locale).where(TelegramPersonSettingsRow.owner_user_id == actor.subject_id))
    language = "zh" if locale == "zh-CN" else "en"
    return {"name": lines[0][language], "description": lines[1][language]}


async def role_of(app, actor, instance_id: str) -> dict | None:
    """The job kept with the synth. An older definition has a role in its name instead."""
    agents = getattr(app.state, "agent_instances", None)
    if agents is None:
        return None
    try:
        definition = await await_drained(agents.definition(actor=actor, instance_id=instance_id))
    except (AgentDenied, AgentConflict):
        # A missing/invalid optional definition cannot suppress fixed help or
        # privacy. Unexpected service/storage failures still propagate.
        return None
    kept = await await_drained(_kept_job(agents, actor, instance_id))
    if kept is not None:
        return kept
    name = definition.config.get("name")
    matched = re.fullmatch(r"(.+)-[0-9a-fA-F]{8}", name) if isinstance(name, str) else None
    if matched is None:
        return None
    return next((role for role in await roles(app) if role["id"] == matched[1]), None)
