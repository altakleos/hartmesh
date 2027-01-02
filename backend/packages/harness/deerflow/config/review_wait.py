"""Installation policy for the first request for agreement."""

import time

END = 253402300800
DEFAULT_WAIT = 72 * 3600


def validate_wait(seconds, *, now=None) -> int:
    if now is None:
        now = time.time()
    if type(seconds) is not int or not 0 < seconds < END - now:
        raise ValueError("Action unavailable")
    return seconds


def installation_wait(*, snapshot=None) -> int:
    """Use the installation snapshot already read for this operation, or load it once."""
    if snapshot is None:
        from deerflow.config.app_config import get_app_config

        snapshot = get_app_config(use_runtime_override=False)
    return validate_wait(getattr(snapshot, "action_review_wait_seconds", DEFAULT_WAIT))
