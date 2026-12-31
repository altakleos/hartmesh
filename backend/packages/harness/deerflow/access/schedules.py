"""Personal schedule filters. Callers still restrict the kinds of schedule on each surface."""


def owned_by(schedule, user_id):
    return schedule.user_id == user_id
