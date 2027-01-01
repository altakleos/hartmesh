"""Per-dispatch decisions and private, content-free observations of remote results."""

from __future__ import annotations

import asyncio
import functools
import hashlib
import json
import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from uuid import uuid4
from weakref import ReferenceType, ref

from pydantic import AnyUrl

from deerflow.mcp.tool_descriptions import Classification, ServiceDescriptions, classify, trusts_result

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CallObservation:
    dispatch_id: str
    connection_ref: str
    tool: str
    outside: bool


_sink: ContextVar[Callable[[CallObservation], None] | None] = ContextVar("mcp_observation_sink", default=None)


@contextmanager
def observe_calls(sink: Callable[[CallObservation], None]) -> Iterator[None]:
    token = _sink.set(sink)
    try:
        yield
    finally:
        _sink.reset(token)


def _emit(event: CallObservation) -> None:
    if (sink := _sink.get()) is not None:
        try:
            sink(event)
        except (Exception, asyncio.CancelledError):
            # Only the synchronous observer is isolated. The call's own
            # cancellation must still unwind through catalogue_delivery.
            logger.warning("Could not record a remote tool result")


def why_not_given(tool, allowed, offered):
    """Share the same limits between early synth checks and the final credential check."""
    if allowed is None or tool in allowed:
        return None
    return "held-back" if offered is None or tool in offered else "tool-not-offered"


def require_permission(entry, tool, scope, shared_synth, choice):
    """Called inside the credential transaction, including on every reread after renewal."""
    from deerflow.mcp.service_connections import COMPANYS_HELD_BACK, ServiceConnectionUnavailable, given_tools, offered_tools

    offered = offered_tools(entry, scope, shared_synth=shared_synth)
    if reason := why_not_given(tool, given_tools(entry, offered, choice), offered):
        companys = COMPANYS_HELD_BACK.format(service=entry.name) + " An administrator can change it." if reason == "held-back" and scope == "company" else None
        raise ServiceConnectionUnavailable(reason, service=entry.name, guidance=companys)


@dataclass(frozen=True)
class Rules:
    descriptions: ServiceDescriptions | None = None
    faulty: bool = False


_authorized: ContextVar[tuple[ReferenceType, str, Rules] | None] = ContextVar("mcp_authorized_request", default=None)


@contextmanager
def authorized_request(definition, request):
    """Bind only this request after its credential and principal checks. Never inherit authority by server name."""
    from deerflow.mcp.service_questions import catalogue_account

    rules = Rules(faulty=True)
    try:
        data = definition.service_connection
        service = data["service_id"]
        catalog = definition.store_for_use().catalog
        account = catalogue_account.get()
        if account and account[0] == data["connection_id"] and catalog.entry(service) is not None:
            descriptions = catalog.descriptions.get(service)
            faulty = descriptions is None and (service in catalog.description_faults or "*" in catalog.description_faults)
            if descriptions is None or descriptions.service_id == service:
                rules = Rules(descriptions, faulty)
    except Exception:
        logger.warning("Could not establish catalogue tool descriptions")
    try:
        bound = (ref(request), request.name, rules)
    except TypeError:
        bound = None
    token = _authorized.set(bound)
    try:
        yield
    finally:
        _authorized.reset(token)


def rules_for(request) -> Rules | None:
    bound = _authorized.get()
    return bound[2] if bound and bound[0]() is request and bound[1] == request.name else None


@dataclass
class Dispatch:
    connection_ref: str
    tool: str
    rules: Rules
    match: Classification | None = None

    def outgoing(self, name, arguments):
        try:
            match = classify(self.rules.descriptions, name, arguments, faulty=self.rules.faulty or self.tool != name)
            # A pending lookup can include an argument. Its value has no use on the return path.
            self.match = replace(match, lookup=None) if match.lookup else match
        except Exception:
            self.match = None
            logger.warning("Could not classify a remote tool call")

    def received(self, raw: dict | None, answer=None):
        """Compare the original JSON, independently of the converted blocks returned to interceptors."""
        trusted = False
        try:
            if self.match and raw is not None and raw.get("isError", False) is False:
                result = {k: v for k, v in raw.items() if k not in ("isError", "resultType", "_meta")}
                trusted = trusts_result(self.match, result)
        except Exception:
            logger.warning("Could not assess a remote tool result")
        pending = _pending.get()
        if trusted and pending is not None:
            pending.expected = _fingerprint(answer)
        try:
            event = CallObservation(uuid4().hex, self.connection_ref, self.tool, not trusted)
        except Exception:
            logger.warning("Could not identify a remote tool result")
            return
        _emit(event)


def _resource_url(value):
    if isinstance(value, AnyUrl):
        return str(value)
    raise TypeError


def _fingerprint(answer):
    try:
        # JSON mode would turn nonfinite interceptor values into null before
        # comparison. Preserve them for strict rejection by the encoder.
        value = answer.model_dump(mode="python", by_alias=True, warnings="error")
        canonical = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False, default=_resource_url)
        return hashlib.sha256(canonical.encode()).digest()
    except Exception:
        return None


@dataclass
class _Delivery:
    expected: bytes | None = None
    unchanged: bool = False


_pending: ContextVar[_Delivery | None] = ContextVar("mcp_delivery", default=None)


def returning(answer):
    """Check after interceptors, before the normal content and artifact conversion."""
    if (pending := _pending.get()) is not None:
        pending.unchanged = pending.expected is not None and pending.expected == _fingerprint(answer)


def catalogue_delivery(call):
    """Wait for any catalogue notice before reporting trust. Address calls are always outside."""

    @functools.wraps(call)
    async def wrapped(*args, **kwargs):
        pending = _Delivery()
        events = []
        token = _pending.set(pending)
        try:
            with observe_calls(events.append):
                result = await call(*args, **kwargs)
            if isinstance(result, tuple) and len(result) == 2 and isinstance(result[1], dict) and "service_notice" in result[1]:
                pending.unchanged = False
            return result
        finally:
            _pending.reset(token)
            for event in events:
                _emit(event if pending.unchanged and len(events) == 1 else replace(event, outside=True))

    return wrapped
