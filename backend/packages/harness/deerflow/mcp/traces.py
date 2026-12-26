"""Nothing of a run's trace goes to an MCP server, and no span of a call to one is exported.

The protocol library opens a span for each request and writes its context, and
whatever baggage the run carries, into the request. A span would also keep the
service's own error text.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from typing import Any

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
