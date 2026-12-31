"""Private source of the current task result and at most one reserved notification."""

import hashlib
import json
from uuid import uuid4

from deerflow.mcp.call_checkpoint import CallObservation, _emit
from deerflow.mcp.tasks.ordinary import ORDINARY_MCP_TASK_DRIVER

_KEY = "_mcp_result_source"


def _ref(*parts):
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


def _saved(data):
    value = data.get(_KEY)
    return value if isinstance(value, dict) else {}


def _observation(origin, identifier):
    if isinstance(origin, list) and len(origin) == 2 and all(isinstance(part, str) and part for part in origin):
        return CallObservation(identifier, origin[0], origin[1], True)
    return None


def source(record, observed, role):
    if observed:
        return [observed[-1].connection_ref, observed[-1].tool]
    # Ordinary drivers also support sessions without the HTTP checkpoint.
    data = record.get("driver_data") or {}
    tool = data.get(role)
    if record.get("driver_name") == ORDINARY_MCP_TASK_DRIVER and isinstance(tool, str) and tool:
        return [_ref(record["user_id"], record["server_name"], data.get("connection_scope", "deployment")), tool]
    return None


def driver_data(data):
    """A driver cannot supply or receive a result source."""
    return {key: value for key, value in (data or {}).items() if key != _KEY}


def remember_poll_failure(row, poll_source):
    # The previous successful status may still be displayed in task listings.
    remember(row, _saved(row.driver_data or {}).get("current"), poll_source=poll_source)


def remember_cancellation(row, current):
    # Cancellation replaces the result but leaves the last poll diagnostic intact.
    remember(row, current, poll_source=_saved(row.driver_data or {}).get("poll"))


def remember(row, current, *, poll_source=None):
    """Inside the fenced snapshot write, before advancing the event version."""
    data = driver_data(row.driver_data)
    old = _saved(row.driver_data or {})
    if current or poll_source or old:
        saved = {"current": current, "poll": poll_source}
        if row.dispatch_version is not None:
            # An earlier immutable launch can outlive several poll results.
            saved["version"] = row.dispatch_version
            reserved = old.get("version") == row.dispatch_version
            saved["reserved"] = old.get("reserved" if reserved else "current")
            saved["reserved_poll"] = old.get("reserved_poll" if reserved else "poll")
        data[_KEY] = saved
        row.driver_data = data


def separate_source(record):
    data = record.get("driver_data") or {}
    if _KEY in data:
        record[_KEY] = data[_KEY]
        record["driver_data"] = driver_data(data)


def deliver_error(record):
    if record.get("error") and (event := _observation(_saved(record).get("current"), uuid4().hex)):
        _emit(event)


def notification_source(record) -> CallObservation | tuple[CallObservation, CallObservation] | None:
    event = record.get("dispatch_event") or {}
    if event.get("task_id") != record["id"]:
        return None
    version = record["dispatch_version"]
    saved = _saved(record)
    reserved = saved.get("version") == version
    identity = _ref("notification", record["id"], version)[:32]
    poll = saved.get("reserved_poll" if reserved else "poll") if event.get("last_poll_error") else None
    diagnostic = _observation(poll, identity)
    if not any(event.get(k) is not None for k in ("result", "result_preview", "result_artifact", "error", "input_required")):
        return diagnostic
    current = saved.get("reserved" if reserved else "current")
    if not diagnostic:
        return _observation(current, identity)
    if current != poll and (result := _observation(current, _ref(identity, "result")[:32])):
        return diagnostic, result
    return diagnostic
