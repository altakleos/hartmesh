"""Move the files each synth held before the upgrade, at start and in every maintenance pass."""

import logging

from deerflow.agent_instances import upgrade_move

logger = logging.getLogger(__name__)


async def _close_idle(runtime, instance):
    """Close a workspace nobody uses, so that the move never waits for one that is kept open."""
    entry = runtime.registry.homes.get(instance.home_id)
    if entry is None or entry.attachment_id is None:
        return False
    return await runtime.registry.request_recycle(instance.id, instance.home_id, entry.attachment_id, "idle")


async def move_earlier_files(app):
    agents, status = getattr(app.state, "agent_instances", None), app.state.agent_execution
    if agents is None:
        return
    runtime = getattr(app.state, "resident_runtime", None)
    for instance in await upgrade_move.homes(agents):
        try:
            outcome = await upgrade_move.move(agents, instance)
            if outcome.waits == upgrade_move.OPEN and runtime is not None and await _close_idle(runtime, instance):
                outcome = await upgrade_move.move(agents, instance)
            if outcome.finished:
                await upgrade_move.tidy(agents, instance)
        except Exception as exc:
            logger.warning("agents: file move of synth %s could not be carried on (%s)", instance.id, type(exc).__name__)
            continue
        if outcome.entries:
            logger.info("agents: files of synth %s moved into its before-upgrade folder (%s entries)", instance.id, outcome.entries)
        if outcome.waits is not None and outcome.waits != status.file_moves_waiting.get(instance.id):
            logger.warning("agents: file move of synth %s waits (%s)", instance.id, upgrade_move.WAITS[outcome.waits])
        if outcome.finished:
            status.file_moves_waiting.pop(instance.id, None)
        elif outcome.waits is not None:
            status.file_moves_waiting[instance.id] = outcome.waits
