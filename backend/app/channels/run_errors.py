"""Opaque exact-run host error facts; native diagnostic text is never retained."""

import re
from dataclasses import asdict, dataclass

from app.channels.execution import ChannelExecutionProtocolError, ChannelExecutionScope

_ISSUER = object()
_CODE = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,127}\Z")


def error_facts(value):
    """Only structured host codes; an absent/malformed shape proves nothing."""
    if type(value) is not dict:
        return None
    result = {key: value.get(key) for key in ("name", "reason", "cause", "status")}
    if type(result["name"]) is not str or not _CODE.fullmatch(result["name"]):
        return None
    if any(result[key] is not None and (type(result[key]) is not str or not _CODE.fullmatch(result[key])) for key in ("reason", "cause")):
        return None
    if result["status"] is not None and (type(result["status"]) is not int or not 100 <= result["status"] <= 599):
        return None
    return result


def host_error_facts(frame):
    """Encode one execution subreason in the existing v1 cause slot."""
    from deerflow.agent_instances.contract import WORKSPACE_OUTCOME_UNVERIFIED

    facts = error_facts(frame)
    if facts is None or (facts["name"], facts["reason"]) != ("ExecutionUnavailable", "execution-unavailable"):
        return facts
    # Only execution_reason can attest this on the wire. A cause supplied
    # instead is not proof, and must not become proof on a later read.
    if facts["cause"] == WORKSPACE_OUTCOME_UNVERIFIED:
        return None
    if frame.get("execution_reason") == WORKSPACE_OUTCOME_UNVERIFIED:
        if facts["cause"] is not None:
            raise ChannelExecutionProtocolError()
        facts["cause"] = WORKSPACE_OUTCOME_UNVERIFIED
    return facts


# ``name`` of the facts read from a run's recorded failed model call; ``reason`` is the call's class.
MODEL_FAILURE = "ModelFailure"
_MODEL_NAME_LIMIT = 255


def classify_model_failure(events):
    """Only a consistent set of structured failure events proves a class."""
    from deerflow.models.call_failures import CLASSES, RUN_ERROR_TYPE

    if type(events) is not list or len(events) > 64:
        raise ChannelExecutionProtocolError()
    told, previous = set(), 0
    for event in events:
        if type(event) is not dict or event.get("event_type") != "run.error" or type(event.get("seq")) is not int or event["seq"] <= previous or type(event.get("content")) is not str or type(event.get("metadata")) is not dict:
            raise ChannelExecutionProtocolError()
        previous = event["seq"]
        failed = event["metadata"].get("error_type") == RUN_ERROR_TYPE and event["content"] in CLASSES
        told.add((event["content"], model_name(event["metadata"].get("model"))) if failed else None)
    if len(told) != 1 or None in told:
        return None
    ((cls, model),) = told
    return None if cls == "rejected_request" and model is None else (cls, model)


def model_name(value):
    """A model's display name as a reply may give it, or None."""
    return value if type(value) is str and 0 < len(value) <= _MODEL_NAME_LIMIT and value.isprintable() and value.strip() == value else None


@dataclass(frozen=True, init=False)
class RunErrorEvidence:
    _issuer: object
    _scope: ChannelExecutionScope
    _run_id: str
    _facts: tuple
    # The model a rejected call's sentence names; never saved with the facts.
    _model: str | None

    def __copy__(self):
        return self

    def __deepcopy__(self, memo):
        return self


def _issue_run_error(scope, run_id, facts, *, model=None):
    """Trusted facade only, after scoped replay and terminal-row revalidation."""
    if type(scope) is not ChannelExecutionScope or type(facts) is not dict or error_facts(facts) != facts or model is not None and model_name(model) is None:
        raise ChannelExecutionProtocolError()
    result = object.__new__(RunErrorEvidence)
    for key, value in {"_issuer": _ISSUER, "_scope": scope, "_run_id": run_id, "_facts": tuple(facts.items()), "_model": model}.items():
        object.__setattr__(result, key, value)
    return result


def validate_run_error(value, scope, run_id):
    if type(value) is not RunErrorEvidence or getattr(value, "_issuer", None) is not _ISSUER or value._scope != scope or value._run_id != run_id:
        raise ChannelExecutionProtocolError()
    return dict(value._facts)


def run_error_model(value, scope, run_id):
    """The model the evidence's sentence names, if it names one."""
    validate_run_error(value, scope, run_id)
    return value._model


def saved_run_error(value, scope, run_id):
    return {"version": 1, "scope": asdict(scope), "run_id": run_id, "facts": validate_run_error(value, scope, run_id)}


def validate_saved_run_error(value, scope, run_id):
    """Read authenticated saved host data; this never issues a live capability."""
    if (
        type(value) is not dict
        or set(value) != {"version", "scope", "run_id", "facts"}
        or type(value["version"]) is not int
        or value["version"] != 1
        or value["scope"] != asdict(scope)
        or value["run_id"] != run_id
        or type(value["facts"]) is not dict
        or set(value["facts"]) != {"name", "reason", "cause", "status"}
        or error_facts(value["facts"]) != value["facts"]
    ):
        raise ChannelExecutionProtocolError()
    return dict(value["facts"])
