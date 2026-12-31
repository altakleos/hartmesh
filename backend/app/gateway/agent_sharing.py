"""What ends for a person when a synth is no longer shared with them."""

import logging

from deerflow.access import conversations as conversations_access

logger = logging.getLogger(__name__)


async def stop_work_of(app, instance_id: str, user_ids) -> None:
    """Cancel these people's replies, large jobs and assignment attempts on one synth.

    Called after their access is gone. It asks for what a person's own Stop asks for,
    which each run's owner applies whichever worker it is; nobody else's work is
    touched. A run that escapes it is refused at its next model or tool call, so a
    fault here is logged and stops nothing else.
    """
    for user_id in user_ids:
        await _stop_jobs(app, instance_id, user_id)
        for run_id in await _runs(app, instance_id, user_id):
            try:
                # A run of another worker keeps the request until that worker reads it.
                await app.state.run_store.request_cancel(run_id, action="interrupt")
                await app.state.run_manager.cancel(run_id, action="interrupt")
            except Exception:
                logger.warning("Failed to request cancellation of run %s", run_id, exc_info=True)


async def _runs(app, instance_id, user_id):
    manager, store = getattr(app.state, "run_manager", None), getattr(app.state, "run_store", None)
    if manager is None or store is None:
        return []
    found = [run_id for run_id, run in manager.task_runs("agent_instance_id").items() if run["value"] == instance_id and conversations_access.stamped_for(run, user_id)]
    listing = getattr(store, "list_active_by_user", None)
    if listing is None:
        return found
    try:
        rows = await listing(user_id)
    except Exception:
        logger.warning("Failed to read the active runs of a removed person", exc_info=True)
        return found
    return list(dict.fromkeys([*found, *(row["run_id"] for row in rows if (row.get("metadata") or {}).get("agent_instance_id") == instance_id)]))


async def _stop_jobs(app, instance_id, user_id):
    batches, conversations = getattr(app.state, "subagent_batch_repo", None), getattr(app.state, "agent_conversations", None)
    if batches is None or conversations is None:
        return
    try:
        for row in await batches.list_active_by_user(user_id):
            if await conversations.binding(row["thread_id"]) == instance_id:
                await batches.cancel_bound_batch(row["id"], user_id=user_id, reason="access-lost")
    except Exception:
        logger.warning("Failed to end the jobs of a removed person", exc_info=True)
