"""Which Slack app a stored block is for, and whether it is set up.

The only place that reads what a block says about that. A block that does not
name the provider's app is the company's own, as every block of an earlier
release is.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal


def _given(value: Any) -> bool:
    return bool(str(value or "").strip())


@dataclass(frozen=True)
class SlackApp:
    origin: Literal["own", "provider"]
    # Its own app with both keys, or the provider's in a workspace.
    set_up: bool
    # Something of either is stored, which is worth a warning while it is switched off.
    has_credentials: bool

    @classmethod
    def of(cls, block: Mapping[str, Any]) -> SlackApp:
        if block.get("app") == "provider":
            joined = _given(block.get("team_id"))
            return cls("provider", joined, joined)
        keys = [block.get("bot_token"), block.get("app_token")]
        return cls("own", all(map(_given, keys)), any(not isinstance(key, bool) and key is not None and str(key).strip() for key in keys))
