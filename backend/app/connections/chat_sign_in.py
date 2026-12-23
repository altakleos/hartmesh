"""Adding the provider's Slack app: to the sign-in service, back with a code, and what becomes of the token.

The way is that of a service's sign-in (``sign_in``): the same return address,
state, proof key and rules for who may come back. What is given is not a
connection but the app's token, and ``slack_app_changes`` decides where it goes.

The app stands in the workspace from the moment the service exchanges the code.
So whatever can refuse is asked before that. A token that nothing can use
afterwards is kept as one whose app has to leave. No code is tried twice.

Whether a token was lost is read from the sign-ins (``possible_loss``), never
remembered: a state that was used up is committed before the exchange, and its
outcome together with the token. ``_settle`` alone reads it, for the person who
comes back, for the operator, and at each round of ``service_status.poll``.
A token that is stored later settles it, but may be for another workspace: the
operator is told of that too.
"""

import asyncio
import base64
import hashlib
import re
import secrets
from collections.abc import Awaitable, Callable, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, timedelta
from typing import Any
from urllib.parse import urlencode
from uuid import uuid4

from sqlalchemy import and_, delete, or_, select, update

from app.channels import slack_app_changes as changes
from app.channels.brand import channel_product
from app.channels.runtime_config_store import SqlChannelRuntimeConfigStore
from app.channels.slack_app import SlackApp
from app.channels.slack_app_state import workspace_told
from app.connections import service_status
from app.connections.authority import lock_company_administrator
from app.connections.sign_in import _hash, _now, _safe_text, _verifier_variable, _write
from app.connections.store import ConnectionRefusal
from deerflow.agent_instances.contract import Refusal
from deerflow.mcp.service_connections import whom_to_ask
from deerflow.mcp.service_credentials import sign_in_service_refuses, tell_operator
from deerflow.mcp.service_http import SIGN_IN_ANSWER_BYTES, ServiceNotReached, ServiceTransportError, post_service_json
from deerflow.persistence.channel_app_tokens import ASKED, LEAVING, ChannelAppTokenRow
from deerflow.persistence.channel_connections.sql import active_accounts
from deerflow.persistence.channel_runtime_configs.switches import hold_app
from deerflow.persistence.service_connections.model import ServiceSignInRow
from deerflow.persistence.service_connections.sql import CHAT_SIGN_IN, CODE_WAITS, EXCHANGE_LOST, STORED_SINCE, ServiceConnectionRepository, end_lost_exchanges, past_sign_ins, possible_loss, under_way
from deerflow.utils.file_io import await_drained

APP = changes.PROVIDER
SIGN_IN = CHAT_SIGN_IN + APP
_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
_TOKEN = re.compile(r"[!-~]{1,4096}")
_OUTCOMES = {"access_denied": "declined", "approval_pending": "approval"}
# What the service promises as a refusal: nothing was added, or it is not this installation's.
_REFUSALS = {
    (400, "invalid_grant"): "sign-in-unreachable",
    (401, "invalid_client"): "sign-in-unreachable",
    (409, "workspace_taken"): "workspace-taken",
    (409, "organisation_not_supported"): "organisation",
}
# The detail of a loss that the operator was told of after a token was stored.
TOLD = "told"


@dataclass(frozen=True)
class SlackSide:
    """What this process has of Slack: its stored block, its block in ``config.yaml``, and who runs the app."""

    store: Any
    configured: Mapping[str, Any]
    follow_config: Callable[[str], Awaitable[Any]] | None

    async def follow(self):
        if self.follow_config:
            await self.follow_config(APP)

    async def change(self, change, *arguments, **options):
        _require_store(self)

        async def run():
            await asyncio.to_thread(change, self.store, *arguments, **options)
            await self.follow()

        await await_drained(run())


@dataclass(frozen=True)
class _Way:
    """The addresses of the app at the sign-in service."""

    address: str

    @property
    def token_endpoint(self):
        return f"{self.address}/{APP}/token"

    @property
    def authorization_endpoint(self):
        return f"{self.address}/{APP}/authorize"


@dataclass(frozen=True)
class _Exchange:
    url: str
    form: dict[str, str] = field(repr=False)
    # The code is not sent before ``_goes_on`` says so.
    waits: bool = False


def _page(outcome):
    """Where the browser goes. The outcome itself is read there, once."""
    return f"/workspace?settings=channels&chat_app=company/{APP}/{'ready' if outcome == 'added' else 'setup'}&channel_return=1"


def _not_offered():
    return ConnectionRefusal("way-not-offered", "Your provider's Slack app is not offered on this installation, so nothing was changed.")


def _require_store(slack):
    if not isinstance(slack.store, SqlChannelRuntimeConfigStore):
        raise _not_offered()


def _offered(service, slack):
    """As every page and the operator are told. The store is there where it is offered; without it nothing may be exchanged."""
    return service.channels.shared_offered(APP) and isinstance(slack.store, SqlChannelRuntimeConfigStore) and slack.store.can_store_credentials


def _require_offered(service, slack):
    if not _offered(service, slack):
        raise _not_offered()


def _word(session):
    row = ServiceConnectionRepository(session).provider_app(APP)
    return row.state if row else "open"


def _stopped(service, session):
    kept = "Every account is kept. " if session.scalar(active_accounts(APP).limit(1)) else ""
    return ConnectionRefusal("sign-in-stopped", f"{channel_product()} can't be added to Slack right now. {kept}Ask {whom_to_ask(service.store, True)} when it comes back.")


def _settle(session):
    """Read whether a token may be lost, and after which losses one was stored, by its workspace.

    The app is held, so nothing is stored or taken for it meanwhile.
    """
    hold_app(session, APP)
    end_lost_exchanges(session, _now())
    row = ServiceSignInRow
    since = and_(row.service_id == SIGN_IN, row.outcome == EXCHANGE_LOST, row.outcome_detail.startswith(STORED_SINCE))
    teams = sorted({detail.removeprefix(STORED_SINCE) for detail in session.scalars(select(row.outcome_detail).where(since))})
    if teams:
        session.execute(update(row).where(since).values(outcome_detail=TOLD).execution_options(synchronize_session=False))
    return session.scalar(select(row.state_hash).where(possible_loss(), row.outcome == EXCHANGE_LOST).limit(1)) is not None, teams


def _tell_losses(service):
    with service.store.transaction(write=True) as session:
        lost, since = _settle(session)
        # Within the transaction: a line that is told twice is better than none.
        for team in since:
            service_status.logger.warning(
                "connections: chat app %s: an answer of the sign-in service was lost before a token for workspace %s was stored; "
                "if that answer was for another workspace, the provider's app may still be there without a token here, and adding it there again repairs that",
                APP,
                team,
            )
    tell_operator(
        f"{SIGN_IN} lost",
        lost,
        f"connections: chat app {APP}: the provider's app may be in a workspace without this installation having its token, because an answer of the sign-in service was lost or could not be stored; adding it there again repairs that",
        f"connections: chat app {APP}: no lost answer of the sign-in service is open any more: a token was stored since, or a month has passed",
    )


async def watch(service):
    """The round that needs nobody to come back."""
    if service.channels.shared_offered(APP):
        await _write(_tell_losses, service)


def _tell_refused(present, error=None):
    tell_operator(
        f"{SIGN_IN} refused",
        present,
        f"connections: chat app {APP}: the sign-in service does not take what this installation asks for ({error}); check the permissions in the pack",
        f"connections: chat app {APP}: the sign-in service takes what this installation asks for again",
    )


# The way there


def _begin(service, user):
    with service.store.transaction(write=True) as session:
        if not lock_company_administrator(session, user):
            raise ConnectionRefusal("not-administrator", "Only an administrator can do this.", status=403)
        # What is kept may be newer than the answer that was waited for.
        if _word(session) != "open":
            raise _stopped(service, session)
        way, client = _Way(service.store.catalog.sign_in_address), service.store.registration(None, APP, "provider")
        now, state, verifier = _now(), secrets.token_urlsafe(32), secrets.token_urlsafe(64)
        hashed = _hash(state)
        # As many as of services: a few tabs may be open, and none is kept for ever.
        mine = ServiceSignInRow.user_id == user
        session.execute(delete(ServiceSignInRow).where(mine, past_sign_ins(now)))
        older = select(ServiceSignInRow.state_hash).where(mine, ServiceSignInRow.consumed_at.is_(None)).order_by(ServiceSignInRow.created_at.desc(), ServiceSignInRow.state_hash.desc()).offset(9)
        session.execute(delete(ServiceSignInRow).where(ServiceSignInRow.state_hash.in_(older)))
        session.add(
            ServiceSignInRow(
                state_hash=hashed,
                user_id=user,
                service_id=SIGN_IN,
                scope="company",
                client_id=client.client_id,
                client_origin="provider",
                code_verifier_enc=service.store.cipher.wrap(_verifier_variable(hashed, way, "provider"), verifier),
                return_to=_page(None),
                created_at=now,
                expires_at=now + timedelta(minutes=15),
            )
        )
        params = {
            "response_type": "code",
            "client_id": client.client_id,
            "redirect_uri": service.return_address,
            "scope": " ".join(service.channels.shared[APP].permissions),
            "state": state,
            "code_challenge": base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode(),
            "code_challenge_method": "S256",
        }
        return f"{way.authorization_endpoint}?{urlencode(params)}"


async def start(service, slack, *, user):
    """The address to open. The sign-in service is asked first, and nothing in the database is held meanwhile."""
    _require_offered(service, slack)
    if not await service_status.ask(service):
        whom = whom_to_ask(service.store, True)
        raise ConnectionRefusal("sign-in-unreachable", f"Slack cannot be added right now, so nothing was changed. Try again in a few minutes. If it goes on, tell {whom}.", status=502)
    return await _write(_begin, service, user)


# The way back


def _take(service, slack, hashed, user, administrator, parameters):
    """Use the state up. What may still be exchanged, or the page of what it came to.

    From here on no request to take the app out begins.
    """
    with service.store.transaction(write=True) as session:
        hold_app(session, APP)
        administrator = lock_company_administrator(session, user) and administrator
        row = session.get(ServiceSignInRow, hashed, with_for_update=True)
        if row is None or row.consumed_at is not None or row.outcome is not None:
            return _page(row.outcome if row else None)
        repo, now = ServiceConnectionRepository(session), _now()

        def stop(outcome):
            repo.record_outcome(hashed, user, outcome=outcome, detail=None, now=now)
            return _page(outcome)

        if not repo.consume_sign_in(hashed, user, now):
            return stop("state-expired")
        if not administrator:
            return stop("not-administrator")
        if error := parameters.get("error"):
            if error in ("invalid_request", "invalid_scope"):
                _tell_refused(True, error)
            stopped = error == "temporarily_unavailable" and _word(session) != "open"
            return stop("sign-in-stopped" if stopped else _OUTCOMES.get(error, "sign-in-unreachable"))
        if not _offered(service, slack):
            return stop("way-not-offered")
        way, client = _Way(service.store.catalog.sign_in_address), service.store.registration(None, APP, "provider")
        verifier = service.store.open(_verifier_variable(hashed, way, "provider"), row.code_verifier_enc)
        if not parameters.get("code") or verifier is None or client.client_id != row.client_id:
            return stop("state-invalid")
        form = {"grant_type": "authorization_code", "code": parameters["code"], "redirect_uri": service.return_address, "code_verifier": verifier.key, "client_id": client.client_id, "client_secret": client.secret}
        # One that has begun may be for this workspace, and would take out what is added now.
        if waits := changes.leaves_now(session):
            row.outcome_detail = CODE_WAITS
        return _Exchange(way.token_endpoint, form, waits)


def _bot(body):
    """The app in its workspace, or None where the answer cannot be used."""
    team = body["team"] if isinstance(body.get("team"), dict) else {}
    token, kind, team_id, name, bot_user = body.get("access_token"), body.get("token_type"), team.get("id"), team.get("name"), body.get("bot_user_id")
    if not (isinstance(token, str) and _TOKEN.fullmatch(token) and isinstance(kind, str) and kind.lower() == "bearer" and isinstance(team_id, str) and _ID.fullmatch(team_id)):
        return None
    return changes.NewBot(token, team_id, _safe_text(name, redact=(token,)), bot_user if isinstance(bot_user, str) and _ID.fullmatch(bot_user) else None)


async def _ask_for_token(exchange):
    """The new bot, or the outcome without one."""
    try:
        status, body = await post_service_json(exchange.url, form=exchange.form, timeout=15, limit=SIGN_IN_ANSWER_BYTES)
    except ServiceNotReached:
        return "sign-in-unreachable"  # The code was not sent.
    except ServiceTransportError:
        return EXCHANGE_LOST
    sign_in_service_refuses(status, body)  # Tells the operator of a wrong ID or secret.
    if 200 <= status < 300:
        return _bot(body) or EXCHANGE_LOST
    error = body.get("error")
    # Every other fault may mean that the maker did it and its answer was lost.
    return _REFUSALS.get((status, error), EXCHANGE_LOST) if isinstance(error, str) else EXCHANGE_LOST


def _write_outcome(session, hashed, outcome):
    """End an exchange. It may have taken so long that it was given up already."""
    row = ServiceSignInRow
    mine = update(row).where(row.state_hash == hashed, or_(row.outcome.is_(None), row.outcome == EXCHANGE_LOST))
    session.execute(mine.values(outcome=outcome, outcome_at=_now(), outcome_detail=None, outcome_seen_at=None).execution_options(synchronize_session=False))


def _place(store, session, bot):
    """What the app in this workspace has a token for, and whose question it is."""
    app = SlackApp.of(store.read_in(session, APP) or {})
    if app.origin == "provider" and app.works and app.team_id == bot.team_id:
        return "added", None
    asked = session.execute(select(ChannelAppTokenRow.user_id).where(ChannelAppTokenRow.provider == APP, ChannelAppTokenRow.team_id == bot.team_id, ChannelAppTokenRow.purpose == ASKED)).first()
    return ("other-workspace", asked.user_id) if asked else (None, None)


def _settle_with_token(session, hashed, outcome, team):
    """The app has a token for this workspace now, and this sign-in is over.

    Nobody knows which workspace an answer that was lost before was for, so the
    operator is still told. An exchange that is under way is not lost yet.
    """
    end_lost_exchanges(session, _now())
    lost = and_(possible_loss(), ServiceSignInRow.outcome == EXCHANGE_LOST, ServiceSignInRow.state_hash != hashed)
    session.execute(update(ServiceSignInRow).where(lost).values(outcome_detail=STORED_SINCE + team).execution_options(synchronize_session=False))
    _write_outcome(session, hashed, outcome)


class _WithOutcome:
    """The store for one ``add``: what came of the sign-in is committed together with the token."""

    def __init__(self, store, bot, hashed):
        self._store, self._bot, self._hashed = store, bot, hashed

    def __getattr__(self, name):
        return getattr(self._store, name)

    @contextmanager
    def changing(self, provider):
        with self._store.changing(provider) as session:
            yield session
            session.flush()
            _settle_with_token(session, self._hashed, _place(self._store, session, self._bot)[0], self._bot.team_id)


def _let_leave(store, bot, user, hashed, refused):
    """Keep a token that was not taken, so that the app can be taken out again.

    Unless the workspace has one: a change was stored although it seemed to
    fail, or somebody else added the app there or was asked about it.
    """
    with store.changing(APP) as session:
        place, asked = _place(store, session, bot)
        outcome = refused or ("sign-in-unreachable" if place is None or asked not in (None, user) else place)
        _settle_with_token(session, hashed, outcome, bot.team_id)
        if place:
            return outcome
        session.execute(delete(ChannelAppTokenRow).where(ChannelAppTokenRow.provider == APP, ChannelAppTokenRow.team_id == bot.team_id))
        now = _now()
        session.add(
            ChannelAppTokenRow(
                id=uuid4().hex, provider=APP, purpose=LEAVING, team_id=bot.team_id, team_name=bot.team_name, bot_user_id=bot.bot_user_id, token_enc=store.seal(bot.token), created_at=now, expires_at=now + changes.LEAVING_TRIED
            )
        )
        return outcome


def _keep(slack, bot, user, hashed):
    """Store the token in one way or another, with what came of it. None where nothing could be stored."""
    refused = None
    try:
        return changes.add(_WithOutcome(slack.store, bot, hashed), bot, user, configured=slack.configured).outcome
    except Refusal as refusal:
        refused = refusal.reason
    except Exception as exc:
        service_status.logger.error("connections: chat app %s: the provider's app could not be stored (%s)", APP, type(exc).__name__)
    try:
        return _let_leave(slack.store, bot, user, hashed, refused)
    except Exception:
        return None


def _record(service, hashed, outcome):
    with service.store.transaction(write=True) as session:
        _write_outcome(session, hashed, outcome)


def _goes_on(service, hashed):
    """Whether the code that waits may be sent now; None while it has to wait.

    From then on a token may be lost. False where the sign-in is over, or gone
    with its account: nothing holds back a request to leave any more.
    """
    row = ServiceSignInRow
    with service.store.transaction(write=True) as session:
        hold_app(session, APP)
        if changes.leaves_now(session):
            return None
        waiting = update(row).where(row.state_hash == hashed, row.outcome_detail == CODE_WAITS, under_way(_now()))
        return session.execute(waiting.values(outcome_detail=None).execution_options(synchronize_session=False)).rowcount == 1


async def come_back(service, slack, hashed, *, user, administrator, parameters):
    """The path to go on to. The state is the person's own: the caller has looked."""
    result = await _write(_take, service, slack, hashed, user, administrator, parameters)
    if isinstance(result, str):
        return result

    async def finish():
        goes_on = True
        while result.waits and (goes_on := await asyncio.to_thread(_goes_on, service, hashed)) is None:
            await asyncio.sleep(changes.LOOK_AGAIN_SECONDS)
        outcome = await _ask_for_token(result) if goes_on else "sign-in-unreachable"
        stored = await asyncio.to_thread(_keep, slack, outcome, user, hashed) if isinstance(outcome, changes.NewBot) else None
        try:
            if stored is None:
                await asyncio.to_thread(_record, service, hashed, EXCHANGE_LOST if isinstance(outcome, changes.NewBot) else outcome)
            await asyncio.to_thread(_tell_losses, service)
        finally:
            service.chat_app_added.set()  # Whatever came of it: a token may be kept to leave with.
            if stored == "added":
                _tell_refused(False)
                await slack.follow()
        return _page(stored)

    # Somebody who closes the page meanwhile must not cost the token.
    return await await_drained(finish())


# What the page asks and answers


def _question(service, user):
    """The person's open question, and the ID of one whose hour is over."""
    with service.store.transaction() as session:
        row = session.scalar(select(ChannelAppTokenRow).where(ChannelAppTokenRow.provider == APP, ChannelAppTokenRow.purpose == ASKED, ChannelAppTokenRow.user_id == user))
        if row is None:
            return None, None
        until = row.expires_at if row.expires_at.tzinfo else row.expires_at.replace(tzinfo=UTC)
        if until <= _now():
            return None, row.id
        return {"id": row.id, "workspace": workspace_told(row.team_id, row.team_name), "expires_at": until.isoformat()}, None


async def _open_question(service, slack, user):
    """The question that can still be answered. One that cannot ends here, as with Cancel."""
    question, overdue = await _write(_question, service, user)
    if overdue:
        try:
            await slack.change(changes.cancel_held, overdue, user)
        except Refusal:
            pass  # Somebody was faster.
    return question


def _take_outcome(service, user):
    _tell_losses(service)
    with service.store.transaction(write=True) as session:
        hold_app(session, APP)
        taken = ServiceConnectionRepository(session).take_outcome(user, _now(), chat=True)
    return taken and {"outcome": "sign-in-unreachable" if taken["outcome"] == EXCHANGE_LOST else taken["outcome"]}


async def read_return(service, slack, *, user):
    """What the last sign-in came to, once, and the open question for as long as it is open."""
    outcome = await _write(_take_outcome, service, user)
    return {"returned": outcome, "question": await _open_question(service, slack, user)}


def _require_not_ended(service):
    with service.store.transaction() as session:
        if _word(session) == "ended":
            raise _stopped(service, session)


async def use_workspace(service, slack, held_id, *, user):
    _require_offered(service, slack)
    await _open_question(service, slack, user)
    # Nobody gives up an app that works for one that does not.
    await _write(_require_not_ended, service)
    await slack.change(changes.use_held, held_id, user, configured=slack.configured)


async def cancel_workspace(slack, held_id, *, user):
    await slack.change(changes.cancel_held, held_id, user)
