"""Private evidence for durable subagent attempts. Nothing here is a message field."""

from dataclasses import dataclass
from enum import Enum, auto


class ProviderFailure(Enum):
    """A rate limit affects one item. An outage also counts against the batch."""

    RATE_LIMIT = auto()
    OUTAGE = auto()


@dataclass
class ProviderObservation:
    """Owned by one native graph invocation, outside its compactable history."""

    calls: int = 0
    fallback: object | None = None
    failure: ProviderFailure | None = None

    def begin_call(self) -> None:
        self.calls += 1
        self.fallback = None
        self.failure = None


_ACCOUNT_ERRORS = frozenset({"authentication_error", "billing_hard_limit_reached", "insufficient_quota", "invalid_api_key", "permission_denied", "quota_exceeded"})
_RATE_LIMITS = frozenset({"limit_burst_rate", "rate_limit_error", "rate_limit_exceeded"})


def classify_provider_failure(*, reason: str, status: int | None, codes: tuple[object, ...], transport_error: bool) -> ProviderFailure | None:
    """Narrow the middleware's retry classification to positive provider evidence."""
    known = {code.strip().casefold() for code in codes if isinstance(code, str)}
    if reason not in {"transient", "burst_rate", "busy"} or status in {401, 403} or known & _ACCOUNT_ERRORS:
        return None
    if status == 429 or known & _RATE_LIMITS:
        return ProviderFailure.RATE_LIMIT
    if transport_error or status == 408 or (status is not None and 500 <= status <= 599):
        return ProviderFailure.OUTAGE
    return None
