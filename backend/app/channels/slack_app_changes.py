"""Every change between the company's own Slack app and the provider's.

The stored block alone decides which app runs. Each function here is one
transaction under the app's lock, reads the block again and checks again that
the person is an administrator. All of them block: call them in a worker thread,
and ``ChannelService.follow_config("slack")`` after they return.

The locks are taken in one order: the app, codes nobody has used, the person,
then rows. A confirmed code locks its own row before its owner's, so ending the
codes after the person would lock both up.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import uuid4

from sqlalchemy import and_, delete, not_, or_, select
from sqlalchemy.orm import Session

from app.channels.runtime_config_store import SqlChannelRuntimeConfigStore, runtime_channel_disconnected
from app.channels.slack_app import KEYS, SlackApp, running_block, settings_of, with_own_team
from app.channels.slack_app import app_changed as _changed
from app.connections.authority import lock_company_administrator
from deerflow.agent_instances.contract import Refusal
from deerflow.persistence.channel_app_tokens import ASKED, LEAVING, ChannelAppTokenRow
from deerflow.persistence.channel_connections.model import ChannelConnectionRow
from deerflow.persistence.channel_connections.sql import active_accounts, forget_provider_codes, revoke_provider_connections
from deerflow.persistence.channel_runtime_configs.model import ChannelRuntimeConfigRow
from deerflow.persistence.channel_runtime_configs.switches import ChannelSwitchRow, switch_on
from deerflow.persistence.service_connections.model import ProviderAppRow, ServiceSignInRow
from deerflow.persistence.service_connections.sql import CHAT_SIGN_IN, ServiceConnectionRepository, under_way

PROVIDER = "slack"
#: The company's last choice in ``provider_apps``. A service may have the key ``slack`` for its own app.
CHOICE = "chat:slack"
QUESTION_OPEN = timedelta(hours=1)
LEAVING_TRIED = timedelta(days=30)
LEAVING_AGAIN = timedelta(minutes=5)
#: For so long after ``tried_at`` a request to leave may be under way. An exchange waits for it,
#: and has to fit into the minute that its code and ``under_way`` last.
LEAVING_ASKED = timedelta(seconds=25)
LOOK_AGAIN_SECONDS = 0.2


@dataclass(frozen=True)
class NewBot:
    """The provider's app in a workspace, as the sign-in service hands it over."""

    token: str = field(repr=False)
    team_id: str
    team_name: str | None = None
    bot_user_id: str | None = None


@dataclass(frozen=True)
class Added:
    outcome: Literal["added", "other-workspace"]
    # Names the question that is open, for ``use_held`` and ``cancel_held``.
    held_id: str | None = None


def _utc(moment: datetime) -> datetime:
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _connected_at(row: ChannelConnectionRow) -> datetime:
    """When the person last confirmed the account. An older one has only the time of its row."""
    said = (row.metadata_json or {}).get("_connected_at")
    return _utc(datetime.fromisoformat(said) if said else row.created_at)


def _expired(row: ChannelAppTokenRow, now: datetime) -> bool:
    return _utc(row.expires_at) <= now


class _Change:
    """The rows of one change. It lives as long as its transaction."""

    def __init__(self, store: SqlChannelRuntimeConfigStore, session: Session):
        self.store, self.session, self.now = store, session, datetime.now(UTC)
        stored = store.read_in(session, PROVIDER)
        # After a disconnect not even the keys in ``config.yaml`` count.
        self.disconnected = stored is not None and runtime_channel_disconnected(stored)
        self.stored: dict[str, Any] = {} if stored is None or self.disconnected else stored
        self.app = SlackApp.of(self.stored)

    def _tokens(self, *where):
        return self.session.scalars(select(ChannelAppTokenRow).where(ChannelAppTokenRow.provider == PROVIDER, *where)).all()

    def _keep(self, bot: NewBot, purpose: str, lasts: timedelta, actor: str | None) -> str:
        row = ChannelAppTokenRow(id=uuid4().hex, provider=PROVIDER, purpose=purpose, team_id=bot.team_id, team_name=bot.team_name, bot_user_id=bot.bot_user_id, token_enc=self.store.seal(bot.token), user_id=actor)
        row.created_at, row.expires_at = self.now, self.now + lasts
        self.session.add(row)
        return row.id

    def forget(self, team: str) -> None:
        """This workspace's app is wanted again, or gone. What waited for it must not take it out."""
        self.session.execute(delete(ChannelAppTokenRow).where(ChannelAppTokenRow.provider == PROVIDER, ChannelAppTokenRow.team_id == team))

    def give_back(self, row: ChannelAppTokenRow) -> None:
        """End a question. The app leaves that workspace, unless it is the one in use."""
        if self.app.origin == "provider" and self.app.team_id == row.team_id:
            self.session.delete(row)
        else:
            row.purpose, row.expires_at, row.tried_at = LEAVING, self.now + LEAVING_TRIED, None

    def _make_room(self, team: str) -> None:
        self.forget(team)
        for row in self._tokens(ChannelAppTokenRow.purpose == ASKED):
            self.give_back(row)

    def held(self, held_id: str, actor: str) -> ChannelAppTokenRow:
        rows = self._tokens(ChannelAppTokenRow.id == held_id, ChannelAppTokenRow.purpose == ASKED, ChannelAppTokenRow.user_id == actor)
        if not rows:
            raise _changed()
        return rows[0]

    def hold(self, bot: NewBot, actor: str) -> str:
        """Keep the new token beside the block, which stays as it is until the answer."""
        self._make_room(bot.team_id)
        return self._keep(bot, ASKED, QUESTION_OPEN, actor)

    def _replace(self, block: dict[str, Any], actor: str, worked: bool) -> None:
        """Write the block of the app that is used from now on, and let go of the provider's it replaces."""
        old, new = self.app, SlackApp.of(block)
        token = self.stored.get("bot_token")
        if old.origin == "provider" and token:
            self._keep(NewBot(token, old.team_id, self.stored.get("team_name"), self.stored.get("bot_user_id")), LEAVING, LEAVING_TRIED, None)
        self.store.write_in(self.session, PROVIDER, block)
        self.app = new
        if not worked:
            switch_on(self.session, PROVIDER, actor)
        apps = ServiceConnectionRepository(self.session)
        # A company that only ever had its own app chose nothing, and can still go back a release.
        if "provider" in (old.origin, new.origin) or apps.provider_app(CHOICE):
            apps.choose_app(CHOICE, new.origin, actor, self.now)

    def _worked(self, configured: Mapping[str, Any]) -> tuple[bool, dict[str, Any]]:
        """Whether Slack could run on what is there, and on which block."""
        block = {} if self.disconnected else running_block(configured, self.stored)
        return bool(block.get("enabled")) and SlackApp.of(block).works, block

    def _own_team(self, configured: Mapping[str, Any]) -> str | None:
        """The workspace of the company's own app: the noted one, or that of the newest account connected since its keys were saved.

        Nothing else here knows it. An older account may be of another app, and
        with no newer one nobody can say. Keys saved only once may have been in
        use before, in a file, unless ``config.yaml`` has some that they replaced.
        """
        if self.app.own_team:
            return self.app.own_team
        row = self.session.get(ChannelRuntimeConfigRow, PROVIDER)
        replaced = row and (row.version > 1 or SlackApp.of(configured).has_credentials)
        since = datetime.fromtimestamp(row.updated_at, UTC) if replaced else None
        accounts = self.session.scalars(select(ChannelConnectionRow).where(ChannelConnectionRow.id.in_(active_accounts(PROVIDER))))
        newest = max(((_connected_at(row), row.workspace_id) for row in accounts), default=None)
        return newest[1] or None if newest and (since is None or newest[0] > since) else None

    def team_of(self, block: Mapping[str, Any], configured: Mapping[str, Any]) -> str | None:
        """The workspace of an own app that is saved, where it has the bot token that was used or kept before."""
        if self.app.origin == "provider":
            before, team = self.stored["kept"] if self.app.kept else {}, self.app.own_team
        else:
            before, team = self._worked(configured)[1], self._own_team(configured)
        return team if block.get("bot_token") and before.get("bot_token") == block["bot_token"] else None

    def join(self, bot: NewBot, actor: str, configured: Mapping[str, Any]) -> None:
        worked, running = self._worked(configured)
        if self.app.origin == "provider":
            kept = self.stored.get("kept")
        else:
            kept = {key: running[key] for key in KEYS} if SlackApp.of(running).set_up else None
            if kept and (team := self._own_team(configured)):
                kept["team_id"] = team
        block = settings_of(self.stored) | {"enabled": True, "app": "provider", "bot_token": bot.token, "team_id": bot.team_id, "team_name": bot.team_name, "bot_user_id": bot.bot_user_id, "added": uuid4().hex}
        self._replace(block | ({"kept": kept} if kept else {}), actor, worked)
        self._make_room(bot.team_id)

    def use_block(self, block: dict[str, Any], actor: str, configured: Mapping[str, Any]) -> None:
        self._replace(block, actor, self._worked(configured)[0])


@contextmanager
def _changing(store: SqlChannelRuntimeConfigStore, actor: str, *, end_codes: bool = False) -> Iterator[_Change]:
    with store.changing(PROVIDER) as session:
        if end_codes:
            forget_provider_codes(session, PROVIDER)
        if not lock_company_administrator(session, actor):
            raise Refusal("Only an administrator can do this.", reason="not-administrator", status=403)
        yield _Change(store, session)


def add(store: SqlChannelRuntimeConfigStore, bot: NewBot, actor: str, *, configured: Mapping[str, Any] | None = None) -> Added:
    """Use the provider's app in the workspace somebody came back from.

    Where people connected accounts of another workspace, nothing changes yet:
    the token is held, and ``other-workspace`` asks the person first.
    Codes nobody has used end either way: an account they connect later would
    not have been asked about.
    ``configured`` is Slack's block in ``config.yaml``, as in the other functions.
    """
    with _changing(store, actor, end_codes=True) as change:
        in_use = change.app.origin == "provider" and change.app.team_id == bot.team_id
        if not in_use and change.session.scalar(active_accounts(PROVIDER, outside=bot.team_id).limit(1)):
            return Added("other-workspace", change.hold(bot, actor))
        change.join(bot, actor, configured or {})
        return Added("added")


def use_held(store: SqlChannelRuntimeConfigStore, held_id: str, actor: str, *, configured: Mapping[str, Any] | None = None) -> None:
    """Use the workspace that was asked about. Everybody connects again there."""
    with _changing(store, actor, end_codes=True) as change:
        row = change.held(held_id, actor)
        token = store.unseal(row.token_enc)
        if token is None or _expired(row, change.now):
            raise _changed()
        bot = NewBot(token, row.team_id, row.team_name, row.bot_user_id)
        change.join(bot, actor, configured or {})
        revoke_provider_connections(change.session, PROVIDER, outside=bot.team_id)


def cancel_held(store: SqlChannelRuntimeConfigStore, held_id: str, actor: str) -> None:
    """Leave everything as it is. The app is taken out of the workspace that was asked about."""
    with _changing(store, actor) as change:
        change.give_back(change.held(held_id, actor))


def back_keeps_accounts(session: Session, app: SlackApp) -> bool:
    """Whether everybody stays connected in ``use_own``: nobody is outside the workspace of the kept app."""
    return app.kept and session.scalar(active_accounts(PROVIDER, outside=app.own_team).limit(1)) is None


def use_own(store: SqlChannelRuntimeConfigStore, actor: str) -> None:
    """Go back to the company's own app with the keys that were kept.

    Accounts of another workspace end, as in ``use_held``: that app never hears
    from them. Where its workspace is not known, that is all of them.
    """
    with _changing(store, actor, end_codes=True) as change:
        if not change.app.kept:
            raise _changed()
        revoke_provider_connections(change.session, PROVIDER, outside=change.app.own_team)
        block = settings_of(change.stored) | {key: change.stored["kept"][key] for key in KEYS}
        change.use_block(with_own_team(block, change.app.own_team), actor, {})


def drop_kept(store: SqlChannelRuntimeConfigStore, actor: str) -> None:
    """Remove the keys of the company's own app. The provider's goes on."""
    with _changing(store, actor) as change:
        if not change.app.kept:
            raise _changed()
        store.write_in(change.session, PROVIDER, {name: value for name, value in change.stored.items() if name != "kept"})


def save_own(store: SqlChannelRuntimeConfigStore, block: dict[str, Any], actor: str, *, configured: Mapping[str, Any] | None = None) -> None:
    """Save the keys of the company's own app as they were entered. It takes over from the provider's.

    The same bot token saved again is of the same workspace, which stays known.
    """
    if SlackApp.of(block).origin != "own":
        raise ValueError("not the block of a company's own Slack app")
    with _changing(store, actor) as change:
        change.use_block(with_own_team(block, change.team_of(block, configured or {})), actor, configured or {})


def mark_removed(store: SqlChannelRuntimeConfigStore, added: str) -> bool:
    """Slack has taken the provider's app out, so its token is worth nothing. Accounts and kept keys stay.

    Whoever holds the line finds it out, so no person is asked for. False if the
    app was added again or changed since ``added``.
    """
    with store.changing(PROVIDER) as session:
        change = _Change(store, session)
        if change.app.origin != "provider" or change.app.added != added or change.app.removed:
            return False
        store.write_in(session, PROVIDER, {name: value for name, value in change.stored.items() if name != "bot_token"} | {"removed_at": change.now.isoformat()})
        return True


@dataclass(frozen=True)
class Leaving:
    """The provider's app has to be taken out of this workspace, with this token if there is one."""

    id: str  # Of the token that waits, or ``added`` of the app in use.
    team_id: str
    token: str | None = field(repr=False)
    # When a claimed request has to be over: whoever adds the app waits no longer.
    until: datetime | None = None


def to_disconnect(store: SqlChannelRuntimeConfigStore, configured: Mapping[str, Any]) -> Leaving | None:
    """The provider's app that is in use; None where nothing is, as after a disconnect."""
    block = store.get_provider_config(PROVIDER) or {}
    if runtime_channel_disconnected(block):
        return None
    app = SlackApp.of(running_block(configured, block))
    if app.origin == "provider":
        return Leaving(app.added, app.team_id, None if app.removed else block.get("bot_token"))
    if app.set_up:
        raise _changed()
    return None


def _asking(now: datetime):
    return and_(ChannelAppTokenRow.provider == PROVIDER, ChannelAppTokenRow.purpose == LEAVING, ChannelAppTokenRow.tried_at.is_not(None), ChannelAppTokenRow.tried_at > now - LEAVING_ASKED)


def leaves_now(session: Session) -> bool:
    """Whether the service may be taking the app out of some workspace at this moment."""
    return session.scalar(select(ChannelAppTokenRow.id).where(_asking(datetime.now(UTC))).limit(1)) is not None


def _being_added(change: _Change) -> bool:
    return change.session.scalar(select(ServiceSignInRow.state_hash).where(ServiceSignInRow.service_id == CHAT_SIGN_IN + PROVIDER, under_way(change.now)).limit(1)) is not None


def claim_disconnect(store: SqlChannelRuntimeConfigStore, leaving: Leaving) -> Leaving | None:
    """Tell every process that the app in use is asked to leave now; None while somebody's sign-in is being exchanged.

    The claim is a token that waits like the others, for ``has_left``. One that
    is left over is dropped by ``next_to_leave`` while the app is in use.
    """
    with store.changing(PROVIDER) as session:
        change = _Change(store, session)
        if change.app.origin != "provider" or change.app.added != leaving.id:
            raise _changed()
        if _being_added(change):
            return None
        claim = change._keep(NewBot(leaving.token, leaving.team_id), LEAVING, LEAVING_TRIED, None)
        session.flush()
        session.get(ChannelAppTokenRow, claim).tried_at = change.now
        return Leaving(claim, leaving.team_id, leaving.token, change.now + LEAVING_ASKED)


def waits(store: SqlChannelRuntimeConfigStore) -> bool:
    """Whether ``next_to_leave`` has something to do. Asked without holding the app."""
    row, now = ChannelAppTokenRow, datetime.now(UTC)
    due = or_(and_(row.purpose == ASKED, row.expires_at <= now), and_(row.purpose == LEAVING, or_(row.tried_at.is_(None), row.tried_at <= now - LEAVING_AGAIN)))
    with store.reading() as session:
        return session.scalar(select(row.id).where(row.provider == PROVIDER, due).limit(1)) is not None


def untouched(store: SqlChannelRuntimeConfigStore) -> bool:
    """Whether the company never chose the provider's app and none of its tokens is here."""
    with store.reading() as session:
        token = session.scalar(select(ChannelAppTokenRow.id).where(ChannelAppTokenRow.provider == PROVIDER).limit(1))
        return token is None and session.get(ProviderAppRow, CHOICE) is None


def next_to_leave(store: SqlChannelRuntimeConfigStore, *, gave_up: Callable[[str], None]) -> Leaving | None:
    """Take the next workspace the app has to leave, for whoever asks the service now.

    Nobody else gets it before ``LEAVING_AGAIN``, so a process that ends in
    between costs only that time. A question that nobody answered in time ends
    here, and what was tried for ``LEAVING_TRIED`` is given up, but only after a
    last try: every process may have been off for that time. While somebody's
    sign-in is being exchanged nothing leaves: it may be for the same workspace.
    """
    with store.changing(PROVIDER) as session:
        change = _Change(store, session)
        due = []
        for row in change._tokens():
            tried = row.tried_at and _utc(row.tried_at)
            if row.purpose == ASKED:
                if _expired(row, change.now):
                    change.give_back(row)
                    due.append(row)
            elif tried and tried > change.now - LEAVING_AGAIN:
                continue
            elif change.app.origin == "provider" and change.app.team_id == row.team_id:
                session.delete(row)
            elif tried and tried >= _utc(row.expires_at):
                session.delete(row)
                gave_up(row.team_id)
            else:
                due.append(row)
        session.flush()
        if _being_added(change):
            return None
        for row in due:
            if row in session:  # A question about the workspace in use just ended without a trace.
                row.tried_at = change.now
                return Leaving(row.id, row.team_id, store.unseal(row.token_enc), change.now + LEAVING_ASKED)
        return None


def has_left(store: SqlChannelRuntimeConfigStore, waiting_id: str) -> None:
    with store.changing(PROVIDER) as session:
        session.execute(delete(ChannelAppTokenRow).where(ChannelAppTokenRow.id == waiting_id))


def disconnect(store: SqlChannelRuntimeConfigStore, added: str, actor: str) -> None:
    """Forget the provider's app, every account, the kept keys and the switch.

    Only after the sign-in service took the app out of the workspace, or Slack
    did. Refused if it was added again or changed since ``added``.
    """
    with _changing(store, actor, end_codes=True) as change:
        if change.app.origin != "provider" or change.app.added != added:
            raise _changed()
        store.write_in(change.session, PROVIDER, None)
        # Another administrator's request may still be under way, and holds up whoever adds the app.
        change.session.execute(delete(ChannelAppTokenRow).where(ChannelAppTokenRow.provider == PROVIDER, ChannelAppTokenRow.team_id == change.app.team_id, not_(_asking(change.now))))
        revoke_provider_connections(change.session, PROVIDER)
        change.session.execute(delete(ChannelSwitchRow).where(ChannelSwitchRow.provider == PROVIDER))
