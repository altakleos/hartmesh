"""Match an authorised launch to an existing protected receipt. No lifecycle operations."""

from collections import Counter, defaultdict
from itertools import islice

import sqlalchemy as sa

from deerflow.agent_instances.call_origin import assignment_seal
from deerflow.agent_instances.timed_pieces import MAX_STARTS, _start_id
from deerflow.agent_instances.work_files import derived
from deerflow.mcp.action_review import origin_seal
from deerflow.mcp.service_questions import MAX_ROUNDS
from deerflow.scheduler.final_steps import _steps, _tasks

MAX_TOOLS = 64
MAX_LINK_CHARS = 64 * 1024


def _received(action, attempt):
    """The round counter advances only on a validated service question and survives close."""
    if not attempt or not action.get("owner") or action["owner"] != attempt.get("owner"):
        return False
    state, number = action.get("state"), action.get("number")
    if type(state) is not str or type(number) is not int or not 0 <= number <= MAX_ROUNDS:
        return False
    if state == "success":
        return attempt.get("state") == "success"
    if state == "submitted":
        return attempt.get("state") == "unknown"
    if not number:
        return False
    if state == "active":
        return attempt.get("state") == "active"
    if state in {"failed", "cancelled", "expired", "editing"}:
        return attempt.get("state") == "failure"
    if state == "unknown":
        return attempt.get("state") == "unknown"
    return state in {"service", "ready", "review", "wait"} and attempt.get("state") == "question"


def _receipts(rows):
    actions, attempts = rows["actions"], rows["attempts"]
    result = defaultdict(list)
    if len(actions) > 1024 or len(attempts) > 1024:
        return result
    chains = Counter(action["chain"] for action in actions.values() if type(action.get("chain")) is str)
    for key, action in actions.items():
        chain = action.get("chain")
        if key != action.get("key") or type(chain) is not str or not chain or chains[chain] != 1:
            continue
        if type(action.get("origin")) is str and _received(action, attempts.get(chain)):
            result[action["origin"]].append(action)
    return result


def _links(db, store, occurrences):
    """Read only the caller's bounded set of pieces. A missing link proves nothing."""
    tasks, steps = _tasks.c, _steps.c
    query = (
        sa.select(_tasks, steps.id.label("occurrence"), steps.data, steps.seal.label("step_seal"))
        .select_from(_steps.join(_tasks, tasks.id == steps.task))
        .where(steps.id.in_(occurrences), sa.or_(tasks.prior.is_(None), sa.func.length(tasks.prior) <= MAX_LINK_CHARS), sa.func.length(sa.cast(steps.data, sa.Text)) <= MAX_LINK_CHARS)
    )
    result = {}
    for row in db.execute(query):
        schedule = {field: getattr(row, field) for field in tasks.keys() if field != "seal"}
        if row.seal == store.seal(["schedule", schedule]) and row.step_seal == store.seal([row.id, row.occurrence, row.data]):
            result[row.occurrence] = row
    return result


def _scheduled(store, links, item):
    link = links.get(item.occurrence_id)
    if not link or link.id != item.task_id or not link.epoch or not 0 <= item.starts < MAX_STARTS:
        return None
    if derived("task-piece", item.occurrence_id) != item.work_id or _start_id(item.occurrence_id, item.starts) != item.activation_id:
        return None
    work = store.seal(["scheduled", item.task_id, link.epoch, item.occurrence_id, item.run_id, item.requester_id])
    return work if work == link.data.get("work") else None


def _matches(action, item, work, links):
    if not item.occurrence_id:
        return not any(name in action for name in ("schedule_issue", "scheduled", "schedule_epoch", "schedule_ref"))
    link = links[item.occurrence_id]
    # The scheduler can also close a question when the requester loses access.
    outcome = link.data.get("outcome")
    if link.data.get("end") is not None:
        expected = "refused" if action.get("refused") else action["state"]
        if outcome != expected and (expected, outcome) != ("cancelled", "withdrawn"):
            return False
    elif outcome is not None or action.get("schedule_closed"):
        return False
    return action.get("schedule_issue") == action.get("scheduled") == work and action.get("schedule_ref") == [item.task_id, item.occurrence_id] and action.get("schedule_epoch") == link.epoch and action["key"] == link.data.get("key")


def recorded(db, store, candidates, connection, entry, descriptions):
    """Return just matching candidate identities. Missing deployments have no evidence."""
    if not candidates or not descriptions or descriptions.service_id != entry.id:
        return set()
    receipts = _receipts(store.snapshot(db))
    if not receipts:
        return set()
    occurrences = {item.occurrence_id for item in candidates if item.occurrence_id}
    links = _links(db, store, occurrences) if occurrences else {}
    tools = tuple(islice(descriptions.tools, MAX_TOOLS))
    matched = set()
    for item in candidates:
        if item.occurrence_id:
            work = _scheduled(store, links, item)
            if not work:
                continue
        else:
            work = assignment_seal(store, item.synth_id, item.work_id, item.attempt_id, item.run_id, item.thread_id, item.incarnation, item.requester_id)
        for tool in tools:
            origin = origin_seal(store, "company", item.requester_id, work, connection, entry.id, entry.mcp_url, tool, True)
            if any(_matches(action, item, work, links) for action in receipts.get(origin, ())):
                matched.add(item)
                break
    return matched
