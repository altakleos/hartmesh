"""Schedule filters. Callers still restrict the kinds of schedule on each surface."""

from sqlalchemy import or_


def owned_by(schedule, user_id):
    return schedule.user_id == user_id


def record_of(schedule, user_id):
    """Recheck a repository result or the host's scheduled-run binding."""
    return schedule.get("user_id") == user_id


def may_replay(act, actor_id, action, request, task_id):
    """A saved result is for the same operation by the same person."""
    return (act.actor_id, act.action, act.request) == (actor_id, action, request) and task_id in (None, act.task_id)


def created_in(schedule, thread_id):
    return schedule.origin_thread_id == thread_id


def manageable_from(schedule, thread_id, ran_in_thread):
    """SQL for the owner's schedules this conversation created or ran."""
    return or_(created_in(schedule, thread_id), ran_in_thread)


async def may_manage_from(schedule, task_id, thread_id, user_id, runs):
    """After owner admission, recheck the conversation on each tool call."""
    if schedule.get("origin_thread_id") == thread_id:
        return True
    run_task_ids = await runs.task_ids_for_thread(thread_id, user_id=user_id) if thread_id else []
    return task_id in run_task_ids


def may_launch(schedule, owner_id, synth_owner, trigger, pressed_by):
    """A manual start stays with its presser, including after a retry."""
    return owned_by(schedule, owner_id) and owner_id == synth_owner and (trigger != "manual" or pressed_by == owner_id)
