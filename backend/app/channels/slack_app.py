"""Which Slack app a stored block is for, and whether it is set up.

The only place that reads what a block says about that. A block that does not
name the provider's app is the company's own, as every block of an earlier
release is. ``slack_app_changes`` writes them.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

from deerflow.agent_instances.contract import Refusal

KEYS = ("bot_token", "app_token")
# ``kept`` holds the two keys of the company's own app while the provider's is used, and its workspace if known.
# Once these keys are in use again, ``own_team`` holds that workspace (``with_own_team``).
_APP_FIELDS = frozenset({"app", *KEYS, "team_id", "team_name", "bot_user_id", "added", "removed_at", "kept", "own_team"})


def _given(value: Any) -> bool:
    return bool(str(value or "").strip())


def _mark(token: Any) -> str:
    return hashlib.sha256(str(token).encode()).hexdigest()[:16]


def with_own_team(block: Mapping[str, Any], team: str | None) -> dict[str, Any]:
    """The block of the company's own app, with the workspace that its bot token belongs to."""
    return {**block, **({"own_team": {"team_id": team, "of": _mark(block["bot_token"])}} if team else {})}


def _own_team(block: Mapping[str, Any]) -> str | None:
    """The workspace noted in an own app's block. New keys are saved over the old block, so the note may be of others."""
    noted = block.get("own_team")
    return noted.get("team_id") if isinstance(noted, Mapping) and noted.get("of") == _mark(block.get("bot_token")) else None


@dataclass(frozen=True)
class SlackApp:
    origin: Literal["own", "provider"]
    # Its own app with both keys, or the provider's in a workspace.
    set_up: bool
    # Something of either is stored, which is worth a warning while it is switched off.
    has_credentials: bool
    team_id: str | None = None
    # A new value for each time the provider's app was added.
    added: str | None = None
    # Slack has taken the provider's app out of the workspace.
    removed: bool = False
    # The company can go back to the app it had before.
    kept: bool = False
    # The workspace of the company's own app, used or kept, where an account told it.
    own_team: str | None = None

    @classmethod
    def of(cls, block: Mapping[str, Any]) -> SlackApp:
        if block.get("app") == "provider":
            joined = _given(block.get("team_id"))
            kept = block["kept"] if isinstance(block.get("kept"), Mapping) else {}
            return cls("provider", joined, joined, block.get("team_id"), block.get("added"), _given(block.get("removed_at")), all(_given(kept.get(key)) for key in KEYS), kept.get("team_id"))
        keys = [block.get(key) for key in KEYS]
        return cls("own", all(map(_given, keys)), any(not isinstance(key, bool) and key is not None and str(key).strip() for key in keys), own_team=_own_team(block))

    @property
    def works(self) -> bool:
        return self.set_up and not self.removed


def settings_of(block: Mapping[str, Any]) -> dict[str, Any]:
    """What a block says beside the app, such as who may write. It holds for either app."""
    return {name: value for name, value in block.items() if name not in _APP_FIELDS}


def running_block(configured: Mapping[str, Any], stored: Mapping[str, Any]) -> dict[str, Any]:
    """The block the app runs on, from ``config.yaml`` and the stored one.

    The provider's app takes no key from ``config.yaml``. The kept keys and the
    note of the own app's workspace are left out: nothing runs on them, and
    removing them must not restart the app.
    """
    runs = {name: value for name, value in stored.items() if name not in ("kept", "own_team")}
    return {**(configured if SlackApp.of(stored).origin == "own" else settings_of(configured)), **runs}


def app_changed() -> Refusal:
    return Refusal("Slack was changed in the meantime, so nothing was changed now.", reason="app-changed")


def refuse_provider_app(block: Mapping[str, Any] | None) -> None:
    """Removing keys is for a company's own app. The provider's first has to leave the workspace."""
    if SlackApp.of(block or {}).origin == "provider":
        raise app_changed()


def provider_app_in_play(catalog: Any, block: Mapping[str, Any] | None) -> bool:
    """Whether the provider's app is offered or in use. Elsewhere a company's own app goes the way it always did."""
    if SlackApp.of(block or {}).origin == "provider":
        return True
    if not catalog or not catalog.shared_offered("slack"):
        return False
    from deerflow.mcp.service_connections import get_connection_store

    store = get_connection_store()
    return store is not None and store.offers_chat_app(catalog, "slack")
