"""First-party web access signals. No tool arguments or responses travel here."""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

_reads: ContextVar[list[str] | None] = ContextVar("web_reads", default=None)


class LocalWebFailure(str):
    """Client guidance carrying no remote material. Tools return plain strings."""


@contextmanager
def observe_web_reads() -> Iterator[list[str]]:
    """Share the invocation's buffer with any provider worker thread."""
    reads: list[str] = []
    token = _reads.set(reads)
    try:
        yield reads
    finally:
        _reads.reset(token)


def web_read(tool: str) -> None:
    """Record the built-in identity after local validation."""
    reads = _reads.get()
    if reads is not None:
        reads.append(tool)
