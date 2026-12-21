"""The storage maintenance interval a Compose rehearsal runs at, and the waits that follow from it.

A rehearsal never writes a number of seconds of its own for something the Gateway
does once per maintenance pass. It derives the wait from the interval the bundle's
env file sets, so a pull request or queue run can shorten the interval and the full
run keeps the production 60 s with the same proofs.
"""

import os
from pathlib import Path

from app.gateway.storage_interval import DEFAULT_RECHECK_SECONDS, RECHECK_ENV, recheck_seconds

# A window of two intervals holds two pass starts; five seconds absorb passes that run a little long.
HELD_MARGIN_SECONDS = 5
# Settlement takes two passes (one sees the workspace blocking it, the next closes it) and then Docker's own work.
SETTLEMENT_MARGIN_SECONDS = 30
# One pass to notice a change, then the work it triggers and the polling that sees it.
REPAIR_MARGIN_SECONDS = 40


def configured_interval(env_file: str | os.PathLike | None = None) -> int | float:
    """What the bundle's env file sets (the last assignment wins, as in Compose), read by the Gateway's own parser; absent, 60."""
    path = Path(env_file or os.environ.get("HARTMESH_BUNDLE_ENV_FILE", ""))
    raw = None
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            key, separator, value = line.partition("=")
            if separator and key.strip() == RECHECK_ENV:
                raw = value.strip().strip("'\"")
    return recheck_seconds(raw)


def bundle_interval(compose) -> int | float:
    """The interval to derive from, once the Gateway itself confirms it runs at it.

    A rehearsal that waits two passes proves nothing if the Gateway is on another
    interval (the key did not reach it, or it fell back), so this is the one place
    that compares the file with the running Gateway.
    """
    if "recheck_seconds" not in compose.state:
        configured = configured_interval()
        running = compose.gateway("python", "-c", "from app.gateway.storage_spaces import RECHECK_SECONDS; print(RECHECK_SECONDS)")
        assert float(running) == configured, f"the Gateway runs its storage maintenance every {running} s; the bundle's env file sets {configured} s"
        compose.state["recheck_seconds"] = configured
    return compose.state["recheck_seconds"]


def held_window(interval: int | float) -> int | float:
    """How long a chat or assignment is kept live to span two maintenance passes."""
    return 2 * interval + HELD_MARGIN_SECONDS


def settlement_bound(interval: int | float) -> int | float:
    """How long after a write becomes eligible its settlement may take."""
    return 2 * interval + SETTLEMENT_MARGIN_SECONDS


def restart_eligibility(interval: int | float, *, cutoff: float, ready: float) -> float:
    """Only accelerated runs give the Gateway a separate startup budget."""
    return ready if interval < DEFAULT_RECHECK_SECONDS else cutoff


def repair_wait(interval: int | float) -> int | float:
    """How long a change only a maintenance pass notices may take to be seen."""
    return interval + REPAIR_MARGIN_SECONDS
