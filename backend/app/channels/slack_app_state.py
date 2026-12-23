"""Where the provider's Slack app stands, and what an administrator is told of it.

It is read from the database, so that every process says the same, also after a
restart and where another one holds the line. What runs is ``ChannelService``'s
to say. Members never learn that there are two apps.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from sqlalchemy import inspect, select

from app.channels.brand import channel_product
from app.channels.runtime_config_store import SqlChannelRuntimeConfigStore, runtime_channel_disconnected
from app.channels.slack_app import SlackApp
from app.channels.slack_app_changes import CHOICE, LEAVING_ASKED, PROVIDER, back_keeps_accounts
from deerflow.mcp.service_connections import get_connection_store, whom_to_ask
from deerflow.persistence.channel_app_tokens import LEAVING, ChannelAppTokenRow
from deerflow.persistence.channel_runtime_configs import ChannelRuntimeConfigRow
from deerflow.persistence.service_connections.model import ProviderAppRow

Word = Literal["open", "stopped", "ended"]


def _offering(catalog: Any):
    connections = get_connection_store()
    return connections if catalog and catalog.shared_offered(PROVIDER) else None


def provider_word(catalog: Any) -> Word:
    """The sign-in service's last word on the app. One that is not offered any more is as good as ended. Blocks."""
    if (connections := _offering(catalog)) is None:
        return "ended"
    with connections.transaction() as session:
        return session.scalar(select(ProviderAppRow.state).where(ProviderAppRow.app == PROVIDER)) or "open"


def workspace_told(team_id: str, name: str | None) -> dict[str, str]:
    """A workspace as the pages get it. Names are not unique, so only the ID tells two apart."""
    return {"id": team_id, "name": name or team_id}


@dataclass(frozen=True)
class SlackState:
    app: SlackApp
    word: Word
    offered: bool
    # The company's last choice was the provider's app, whether or not it is used now.
    chosen: bool
    team_name: str | None
    changed_at: float
    back_keeps_accounts: bool = False

    @property
    def in_use(self) -> bool:
        """Whether the provider's app is the one that is set up, working or not."""
        return self.app.origin == "provider" and self.app.set_up

    @property
    def reason(self) -> Literal["app-ended", "app-removed"] | None:
        """Why the app in use cannot run at all. A line that is down is a matter of the moment instead."""
        if not self.in_use:
            return None
        return "app-ended" if self.word == "ended" else "app-removed" if self.app.removed else None

    def shared_app(self, catalog: Any, *, own_in_use: bool) -> dict[str, Any] | None:
        """The answer's field, or None where the company has nothing to do with the provider's app."""
        own_offered, app = catalog.own_offered(PROVIDER), catalog.shared.get(PROVIDER)
        if not self.in_use and (not self.offered or (not own_in_use and self.word != "open" and not self.chosen and own_offered)):
            return None
        return {
            "in_use": "provider" if self.in_use else "own" if own_in_use else None,
            "state": self.word,
            "tested": bool(app and app.verified),
            "own_offered": own_offered,
            "workspace": workspace_told(self.app.team_id, self.team_name) if self.in_use else None,
            "removed": self.app.removed,
            "kept": self.app.kept,
            "back_keeps_accounts": self.back_keeps_accounts,
        }

    def text(self, reason: str, *, accounts: bool) -> str:
        kept = "Every account is kept. " if accounts else ""
        ask = f"Ask {whom_to_ask(get_connection_store(), True)} when it comes back."
        if reason == "app-ended":
            return f"{channel_product()} can't be used in Slack right now. {kept}{ask}"
        if reason == "line-down":
            return "Messages in Slack do not arrive right now. This passes by itself."
        removed = f"{channel_product()} was removed in Slack. {kept}"
        return removed + ("Add it again to go on." if self.word == "open" else f"It can't be added right now. {ask}")


def operator_facts(sessions: Any) -> dict[str, Any]:
    """What the operator reads of Slack beside the pack: whose app, the service's word, and what still has to leave. Blocks.

    Whose app it is stands only in the block: the last choice may be an older
    one. ``in_use`` is None where this command cannot open the block. A company
    that never chose the provider's app has its own, so nothing is opened for it,
    and before the migration nobody has chosen.
    """
    from deerflow.config.credentials_key import get_credentials_cipher
    from deerflow.persistence.channel_runtime_configs import SqlChannelRuntimeConfigRepository

    facts: dict[str, Any] = {}
    with sessions() as session:
        schema = inspect(session.connection())
        if not all(schema.has_table(row.__tablename__) for row in (ProviderAppRow, ChannelRuntimeConfigRow, ChannelAppTokenRow)):
            return facts
        chose = session.get(ProviderAppRow, CHOICE) is not None
        if (row := session.get(ProviderAppRow, PROVIDER)) and row.state_at:
            facts |= {"state": row.state, "state_at": (row.state_at if row.state_at.tzinfo else row.state_at.replace(tzinfo=UTC)).isoformat()}
        stored = session.get(ChannelRuntimeConfigRow, PROVIDER)
        waiting = select(ChannelAppTokenRow.team_id).where(ChannelAppTokenRow.provider == PROVIDER, ChannelAppTokenRow.purpose == LEAVING)
        teams = set(session.scalars(waiting))
        asked = set(session.scalars(waiting.where(ChannelAppTokenRow.tried_at <= datetime.now(UTC) - LEAVING_ASKED)))
    if stored and not stored.disconnected and not chose:
        facts["in_use"] = "own"
    elif stored and not stored.disconnected:
        try:
            block = SqlChannelRuntimeConfigStore(SqlChannelRuntimeConfigRepository(sessions), cipher=get_credentials_cipher()).get_provider_config(PROVIDER)
        except (OSError, ValueError):
            block = None
        app = SlackApp.of(block) if block else None
        facts["in_use"] = app and app.origin
        if app and app.origin == "provider":
            facts |= {"workspace": app.team_id, "removed": app.removed}
            teams.discard(app.team_id)  # A disconnect that got no answer.
    return facts | ({"leaving": sorted(teams), "not_left": sorted(teams & asked)} if teams else {})


def read_state(catalog: Any, store: Any) -> SlackState | None:
    """None where the provider's app is neither offered nor in use. Blocks."""
    if not catalog or not isinstance(store, SqlChannelRuntimeConfigStore):
        return None
    offered = _offering(catalog) is not None
    with store.reading() as session:
        choice = session.scalar(select(ProviderAppRow.in_use).where(ProviderAppRow.app == CHOICE))
        if choice is None and not offered:
            return None
        chosen = choice == "provider"
        block = store.read_in(session, PROVIDER) or {}
        if runtime_channel_disconnected(block):
            block = {}
        changed_at = session.scalar(select(ChannelRuntimeConfigRow.updated_at).where(ChannelRuntimeConfigRow.provider == PROVIDER)) or 0.0
        app = SlackApp.of(block)
        stay = back_keeps_accounts(session, app)
    if app.origin != "provider" and not offered:
        return None
    return SlackState(app, provider_word(catalog), offered, chosen, block.get("team_name"), changed_at, stay)
