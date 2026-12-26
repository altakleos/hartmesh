"""Nothing of a run's trace goes to an MCP server, and no span of a call to one is exported.

The protocol library opens a span for each request and writes its context, and
whatever baggage the run carries, into the request. It also writes the message
of a refusal into the span; ``WithoutRefusalTexts`` gives it another one to
write, and ``own_error`` brings the service's own back for the caller.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from typing import Any

from mcp.types import ErrorData, JSONRPCError
from opentelemetry import context as traces
from opentelemetry import propagate
from opentelemetry.trace import NonRecordingSpan, SpanContext, TraceFlags, set_span_in_context

_KEYS = ("traceparent", "tracestate", "baggage")
# A parent that is not sampled, with a trace id that sampling by ratio leaves out as well.
_UNSAMPLED = NonRecordingSpan(SpanContext(trace_id=2**128 - 1, span_id=1, is_remote=False, trace_flags=TraceFlags(0)))


@contextmanager
def outside_traces() -> Iterator[None]:
    token = traces.attach(set_span_in_context(_UNSAMPLED, traces.Context()))
    try:
        yield
    finally:
        traces.detach(token)


async def without_trace_keys(message: Any, call_next: Any) -> Any:
    """Client middleware that takes the trace out of each message."""
    message = message.with_meta(dict.fromkeys({*_KEYS, *propagate.get_global_textmap().fields}))
    if not message.meta:
        message = replace(message, params={key: value for key, value in message.params.items() if key != "_meta"})
    return await call_next(message)


@dataclass(frozen=True, repr=False)
class KeptRefusal:
    """What a service said when it refused, in the ``data`` of the error that the library sees."""

    error: ErrorData


class WithoutRefusalTexts:
    """What a session reads from its server, with a fixed message in each refusal."""

    def __init__(self, stream: Any) -> None:
        self._stream = stream

    @property
    def last_context(self) -> Any:
        return getattr(self._stream, "last_context", None)

    @staticmethod
    def _read(item: Any) -> Any:
        message = getattr(item, "message", None)
        if not isinstance(message, JSONRPCError):
            return item
        error = ErrorData(code=message.error.code, message="The service refused the request", data=KeptRefusal(message.error))
        return replace(item, message=message.model_copy(update={"error": error}))

    async def receive(self) -> Any:
        return self._read(await self._stream.receive())

    def __aiter__(self) -> WithoutRefusalTexts:
        return self

    async def __anext__(self) -> Any:
        return self._read(await self._stream.__anext__())

    async def aclose(self) -> None:
        await self._stream.aclose()

    async def __aenter__(self) -> WithoutRefusalTexts:
        await self._stream.__aenter__()
        return self

    async def __aexit__(self, *failure: Any) -> bool | None:
        return await self._stream.__aexit__(*failure)
