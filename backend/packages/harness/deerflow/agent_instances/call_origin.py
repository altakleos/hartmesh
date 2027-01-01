"""Bind a controlled catalogue call to one host-admitted assignment attempt."""


def assignment_seal(store, synth, work, attempt, run, thread, incarnation, actor):
    fields = [synth, work, attempt, run, thread, incarnation, actor]
    if not all(type(value) is str and value for value in fields):
        raise ValueError("Assignment unavailable")
    return store.seal(["assignment", *fields])


async def assignment_origin(store, execution, attempt):
    """For a trusted host holding the original admission. Use FinalSteps for schedules."""
    from deerflow.agent_instances.work_execution import WorkAttempt

    if type(attempt) is not WorkAttempt:
        raise ValueError("Assignment unavailable")
    await attempt.validate(execution)
    return assignment_seal(store, execution.instance.id, attempt.work_id, attempt.attempt_id, attempt.run_id, execution.thread_id, execution.thread_incarnation, execution.requester.subject_id)
