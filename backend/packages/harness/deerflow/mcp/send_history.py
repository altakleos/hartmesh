"""Group membership and stop rules over the existing action history."""

import time

from deerflow.mcp.action_review import _DONE, _UNCERTAIN, _age, _close, _hide, _limit, _release, _require
from deerflow.mcp.tool_descriptions import _digest

MAX_SENDS = 100
MAX_INPUT = 4 * 1024 * 1024


def validate(db):
    groups = db["groups"]
    _require(type(groups) is dict and len(groups) <= 1024)
    keys = set(db["actions"])
    chains = {a["chain"] for a in db["actions"].values() if "chain" in a}
    for key, group in groups.items():
        rows = group["members"]
        if "scheduled" in group:
            _require(group["prepared"] and group["scheduled"] and group["schedule_epoch"] and len(group["schedule_ref"]) == 2)
            _require(not group.get("schedule_closed") or "ended" in group)
        else:
            _require("ended" not in group and "schedule_ref" not in group)
            _require("schedule_issue" not in group or not group["prepared"])
        _require(type(rows) is list and 0 < len(rows) <= MAX_SENDS and key == group["key"])
        ids = [a["key"] for a in rows]
        _require(_digest([[a["key"], a["source"]] for a in rows]) == group["order"])
        _require(len(set(ids)) == len(ids) and keys.isdisjoint(ids))
        keys.update(ids)
        receipt = group["selection"]
        _require(bool(receipt) == ("accepted" in group))
        if receipt:
            selected = receipt["ids"]
            _require(selected and selected == [item for item in ids if item in selected])
            _require(_digest(receipt) == group["accepted"])
        ahead = False
        for a in rows:
            _require(group.get("scheduled", group.get("schedule_issue")) == a.get("scheduled"))
            _require(a["owner"] == group["owner"] and a["group"] == key and a["born"] == group["born"])
            _require(a["chain"] not in chains)
            chains.add(a["chain"])
            state = a["state"]
            _require(state in _DONE | _UNCERTAIN | {"active", "ready", "review", "wait", "service", "editing", "issued"})
            _require((state == "issued") == (not group["prepared"]))
            if group["prepared"]:
                _require(a["operation"] == group["operation"] and a["asked"] is True)
            if state == "success" and not group["stop"] and "ended" not in group:
                success = db["attempts"][a["chain"]]
                _require(success["state"] == "success" and success["owner"] == a["owner"])
            if state == "ready":
                _require(a["approver"])
            if state in _UNCERTAIN | {"service", "active"} or a.get("question"):
                attempt = db["attempts"][a["chain"]]
                _require(attempt["owner"] == a["owner"] and attempt["state"] == ("active" if state == "active" else "question" if state == "service" or a.get("question") else "unknown"))
            if not receipt:
                _require(state in {"issued", "review", "wait", "editing", "expired", "cancelled"})
                continue
            excluded = a["key"] not in selected
            if excluded and group.get("scheduled") and state == "expired":
                continue
            _require(excluded == (a.get("outcome") == "excluded"))
            if excluded:
                _require(state == "cancelled")
                continue
            if ahead:
                _require(state not in _UNCERTAIN | {"active", "service", "success"} and not a.get("question"))
            if state != "success":
                ahead = True
        if "ended" in group:
            _require(group["stop"] or (receipt and not ahead))
            _require(all(a["state"] in _DONE | _UNCERTAIN for a in rows))
    _require(len(keys) <= 1024 and len(db["attempts"]) <= 1024)


def stop(db, group, reason):
    group["stop"] = group["stop"] or reason
    for a in group["members"]:
        if a["state"] in _DONE:
            continue
        if a["state"] == "active":
            if a["lease"]["out"]:
                continue
            _release(db, a)
        if a["state"] in _UNCERTAIN:
            a["lost"] = False
            if not a.get("can_check"):
                _hide(a)
            continue
        a["outcome"] = "cancelled" if a.get("question") else "skipped"
        _close(db, a, "cancelled")


def current(group):
    if not group["selection"] or group["stop"]:
        return None
    selected = set(group["selection"]["ids"])
    return next((a for a in group["members"] if a["key"] in selected and a["state"] != "success"), None)


def _boundary(group, row):
    """A later cutoff cannot close a send that wasn't at the front yet."""
    return max(group["since"], row.get("schedule_expired", time.time()))


def advance(db, group):
    """Stop at the earliest pending send in the selection."""
    if not group["prepared"]:
        return
    scheduled = bool(group.get("scheduled"))
    for a in group["members"]:
        lease = a.get("lease")
        reserved_retry = lease and not lease["out"] and lease["from"] in _UNCERTAIN
        if scheduled and (a["state"] in _UNCERTAIN or reserved_retry) and a.get("lost"):
            cutoff = min(a["protected"], _limit(a))
            if time.time() >= cutoff:
                a["schedule_expired"] = cutoff
        _age(db, a)
    if scheduled and "ended" in group:
        return
    boundary = None
    if group["stop"]:
        stop(db, group, group["stop"])
        if scheduled and not any(a["state"] == "active" for a in group["members"]):
            boundary = max((a["schedule_expired"] for a in group["members"] if a["state"] in _UNCERTAIN and "schedule_expired" in a), default=time.time())
    elif not group["selection"]:
        if scheduled and all(a["state"] == "expired" for a in group["members"]):
            boundary = max(a["ends"] for a in group["members"])
            stop(db, group, "expired")
        elif not scheduled and any(a["state"] == "expired" for a in group["members"]):
            stop(db, group, "expired")
    elif a := current(group):
        if scheduled and group.get("head") != a["key"]:
            group.update(head=a["key"], since=time.time())
        state = a["state"]
        if state in _DONE or (state in _UNCERTAIN and not a.get("lost")):
            if scheduled:
                boundary = _boundary(group, a)
            stop(db, group, state)
    elif scheduled:
        boundary = time.time()
    if boundary is not None:
        group["ended"] = boundary


def reclaim(db, owner=None):
    for key, group in list(db["groups"].items()):
        rows = group["members"]
        if group.get("scheduled") and not group.get("schedule_closed"):
            # The occurrence still needs its durable outcome, even if a
            # different caller is reclaiming space after a restart.
            _require(owner is None or group["owner"] != owner)
            advance(db, group)
            continue
        if owner is not None:
            if group["owner"] != owner:
                continue
            for a in rows:
                if a["state"] == "active" and not a["lease"]["out"]:
                    _release(db, a)
        elif group["prepared"]:
            advance(db, group)
            if any(a["state"] not in _DONE for a in rows):
                continue
        elif min(group["valid"], *(a["valid"] for a in rows)) > time.time():
            continue
        del db["groups"][key]
    if not db["groups"]:
        del db["groups"]
