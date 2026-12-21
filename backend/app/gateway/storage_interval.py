"""How often the Gateway's storage maintenance pass runs.

One parser serves the Gateway and the Compose rehearsals, so the waits a rehearsal
derives from the interval are derived from the interval the Gateway runs at.
"""

import logging
import math

logger = logging.getLogger(__name__)

RECHECK_ENV = "HARTMESH_STORAGE_RECHECK_SECONDS"
DEFAULT_RECHECK_SECONDS = 60
MINIMUM_RECHECK_SECONDS = 5


def recheck_seconds(raw: str | None) -> int | float:
    """The configured interval: unset or blank is the default, and a bad value is the default with a warning, never a refusal to start."""
    text = (raw or "").strip()
    if not text:
        return DEFAULT_RECHECK_SECONDS
    try:
        value = float(text)
    except ValueError:
        value = math.nan
    if not math.isfinite(value) or value < MINIMUM_RECHECK_SECONDS:
        logger.warning("storage: %s must be a number of at least %s seconds; using %s", RECHECK_ENV, MINIMUM_RECHECK_SECONDS, DEFAULT_RECHECK_SECONDS)
        return DEFAULT_RECHECK_SECONDS
    return int(value) if value.is_integer() else value
