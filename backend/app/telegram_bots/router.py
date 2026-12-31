"""The browser's Telegram routes. Every route acts on the signed-in person's rows.

Routes 2 and 3 read their own bodies: a framework validation error would repeat
what was sent, and what was sent holds a token. No response, refusal or log
carries a token or a connect code other than the caller's own Connect address.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
from contextlib import nullcontext
from datetime import UTC, datetime
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, StrictBool
from sqlalchemy import func, select
from telegram.error import InvalidToken, TelegramError

from app.gateway.auth_disabled import AUTH_SOURCE_SESSION
from app.gateway.authz import get_auth_context, resolve_route_permissions_for_request
from app.gateway.deps import get_current_user_from_request, require_admin_user
from app.telegram_bots.config import load_config, section_present
from app.telegram_bots.deployment import GuardRefused
from app.telegram_bots.links import CONNECT_CODES_MAX, AgentLinked, BotLinked, BotLinkRepository, LimitDeployment, LimitPerson, TelegramPaused, TooManyCodes
from app.telegram_bots.token_pattern import TOKEN_IN_TEXT
from app.telegram_bots.voice import resolve_transcriber, voice_rows
from deerflow.config import get_app_config
from deerflow.persistence.telegram_bots.model import TelegramOutboxRow
from deerflow.utils.file_io import await_drained

logger = logging.getLogger(__name__)
_BODY_MAX_BYTES = 16384
_TOKEN = re.compile(TOKEN_IN_TEXT)
_OPERATION = re.compile(r"[0-9a-f]{32}\Z")
_TIME = re.compile(r"([01][0-9]|2[0-3]):[0-5][0-9]\Z")
_REFUSALS = {
    "session-required": (403, "Telegram bots are managed from a signed-in browser session."),
    "ceiling": (403, "This account is not permitted to do that."),
    "telegram-off": (409, "Telegram is switched off for this deployment."),
    "secret-missing": (409, "HARTMESH_PROVIDER_KEYS_SECRET is not set, so a bot token cannot be stored."),
    "secret-invalid": (409, "HARTMESH_PROVIDER_KEYS_SECRET must be at least 32 characters."),
    "host-changed": (409, "Telegram is paused because this deployment runs on a different host than before."),
    "polled-elsewhere": (409, "Telegram is paused because another process is polling this deployment's bots."),
    "misconfigured": (409, "Telegram did not start on this deployment. The Gateway's log says why."),
    "timezone-required": (400, "A time zone is required with a person's first bot."),
    "invalid-timezone": (400, "The time zone is not an IANA time zone name."),
    "invalid-locale": (400, "The language must be en-US or zh-CN."),
    "invalid-time": (400, "Times are written as HH:MM, and quiet hours need two different times."),
    "invalid-notify": (400, "The choice must be all, questions or none."),
    "token-invalid": (400, "Telegram does not accept this token."),
    "invalid-request": (400, "The request is not valid."),
    "telegram-unreachable": (502, "Telegram could not be reached. Nothing was saved."),
    "webhook-set": (409, "This bot is connected to another service by a webhook."),
    "bot-linked": (409, "This bot is already connected."),
    "agent-linked": (409, "You already have a bot for this chat, custom agent or synth."),
    "replacement-gone": (410, "The replacement completed, and that bot was later removed."),
    "operation-mismatch": (409, "That retry does not match the original token replacement."),
    "token-same": (409, "This is the token this bot already has."),
    "limit-person": (409, "You have as many Telegram bots as one person may have here."),
    "limit-deployment": (409, "This deployment has as many Telegram bots as it allows."),
    "agent-not-found": (404, "That custom agent is not available to you."),
    "unavailable": (404, "This synth is not available."),
    "not-found": (404, "That bot is not one of yours."),
    "already-connected": (409, "This bot is already connected to a Telegram account."),
    "not-connected": (409, "This bot is not connected to a Telegram account."),
    "too-many-codes": (429, "Five of your bots are waiting for Start."),
    "no-conflict": (409, "This bot has nothing to acknowledge."),
    "not-owner": (403, "Only {who} can do this."),
    "ownerless": (409, "{name} has no owner right now, so this cannot be changed. An administrator can assign an owner."),
    "policy-off": (409, "The owner turned Telegram off for this synth."),
    "execution-unavailable": (409, "Synths cannot run on this deployment right now."),
}


class Refusal(Exception):
    """``words`` fills the names of the sentence; only ``extra`` is sent beside it."""

    def __init__(self, reason: str, *, words: dict | None = None, **extra) -> None:
        super().__init__(reason)
        self.reason, self.words, self.extra = reason, words, extra


class _RefusingRoute(APIRoute):
    """Every refusal is ``{detail, reason}`` with only the keys its row names."""

    def get_route_handler(self):
        original = super().get_route_handler()

        async def handler(request: Request) -> Response:
            try:
                return await original(request)
            except RequestValidationError:
                refusal = Refusal("invalid-request")
            except TelegramPaused:
                refusal = Refusal("telegram-off")
            except Refusal as raised:
                refusal = raised
            status, detail = _REFUSALS[refusal.reason]
            if refusal.words is not None:
                detail = detail.format(**refusal.words)
            return JSONResponse({"detail": detail, "reason": refusal.reason, **refusal.extra}, status_code=status)

        return handler


router = APIRouter(prefix="/api/telegram-bots", tags=["telegram-bots"], route_class=_RefusingRoute)


def _supervisor(request: Request):
    return getattr(request.app.state, "telegram_bots", None)


def telegram_feature(app, config):
    """The features key: null without the section, closed defaults on any failure."""
    from app.gateway.routers.features import TelegramFeature

    if not section_present(config):
        return None
    try:
        settings = load_config(config)
        transcriber = resolve_transcriber(settings, models=voice_rows(config))
        provider = getattr(transcriber, "provider", None)
        reason = app.state.telegram_bots.reason()
        if reason is None and getattr(app.state.telegram_bots, "paused", False) is True:
            reason = "off"
        return TelegramFeature(enabled=settings.enabled, bots="ready" if reason is None else "unavailable", reason=reason, voice="available" if provider else "unavailable", voice_provider=provider)
    except Exception as error:
        logger.warning("telegram_bots feature_unavailable error=%s", type(error).__name__)
        return TelegramFeature()


async def _caller(request: Request) -> str:
    user = await get_current_user_from_request(request)
    if getattr(request.state, "auth_source", None) != AUTH_SOURCE_SESSION:
        raise Refusal("session-required")
    return str(user.id)


async def _require(request: Request, *permissions: str) -> None:
    context = get_auth_context(request)
    if context is not None:
        allowed = all(context.has_permission(*permission.split(":")) for permission in permissions)
    else:
        granted = await resolve_route_permissions_for_request(request, await get_current_user_from_request(request))
        allowed = all(permission in granted for permission in permissions)
    if not allowed:
        raise Refusal("ceiling")


def _config(request: Request):
    supervisor = _supervisor(request)
    return supervisor.config if supervisor is not None else load_config(get_app_config())


def _links(request: Request) -> BotLinkRepository:
    """A deployment that refused to start Telegram still serves a person's rows."""
    supervisor = _supervisor(request)
    if supervisor is not None and supervisor.links is not None:
        return supervisor.links
    from deerflow.persistence.channel_connections.sql import ChannelConnectionRepository
    from deerflow.persistence.engine import get_session_factory

    sessions = (supervisor.session_factory if supervisor is not None else None) or get_session_factory()
    if sessions is None:
        raise Refusal("telegram-off")
    return BotLinkRepository(sessions, ChannelConnectionRepository(sessions), _config(request))


async def _switch(request: Request):
    from deerflow.persistence.channel_runtime_configs.switches import current

    sessions = getattr(_supervisor(request), "session_factory", None)
    return (await current(sessions)).get("telegram") if sessions is not None else None


async def _live(request: Request, *, first_link=False):
    """Routes that need Telegram refuse with the deployment's reason."""
    supervisor = _supervisor(request)
    reason = "telegram-off" if supervisor is None else supervisor.reason()
    if reason is not None:
        raise Refusal("telegram-off" if reason == "off" else reason)
    if (state := await _switch(request)) and not state.switched_on:
        raise Refusal("telegram-off")
    if not first_link and getattr(supervisor, "awaiting_first_link", False):
        state = await supervisor.copy_guard.first_link_state()
        if state is None:
            raise Refusal("not-found")
        if state != "running":
            raise Refusal(state.replace("_", "-"))
        supervisor.first_link_written()
        if not await supervisor._available():
            raise Refusal(supervisor.reason() or "telegram-off")
    return supervisor


async def _own(request: Request, link_id: str, owner: str):
    link = await _links(request).get(link_id)
    if link is None or link.owner_user_id != owner:
        raise Refusal("not-found")
    return link


async def _agent_name(request: Request, link) -> str | None:
    from deerflow.config.agents_config import load_agent_config

    try:
        if link.agent_kind == "lead_agent":
            supervisor = _supervisor(request)
            return supervisor.product_name if supervisor is not None else None
        if link.agent_kind == "instance":
            view = await _instance_view(request, link)
            return view.name if view is not None else None
        target = await await_drained(asyncio.to_thread(load_agent_config, link.agent_ref, user_id=link.owner_user_id))
        return target.display_name or target.name
    except Exception:
        return None


async def _instance_view(request, link):
    from deerflow.agent_instances.contract import AgentDenied
    from deerflow.spaces.contract import PrincipalRef

    agents = getattr(request.app.state, "agent_instances", None)
    if agents is None or link.agent_kind != "instance":
        return None
    try:
        await _require(request, "agents:read")
        return await await_drained(agents.get(actor=PrincipalRef("human", link.owner_user_id), instance_id=link.agent_ref))
    except (AgentDenied, Refusal):
        return None


async def _bot(request: Request, link) -> dict:
    from app.telegram_bots.policy import InstancePolicy

    links = _links(request)
    instance = await _instance_view(request, link)
    hidden_instance = link.agent_kind == "instance" and instance is None
    now = datetime.now(UTC)
    open_rows = TelegramOutboxRow.state.in_(("pending", "sending"))
    counts = select(func.count().filter(open_rows), func.count().filter(open_rows, TelegramOutboxRow.degraded_at.is_not(None)), func.count().filter(TelegramOutboxRow.state == "failed"))
    async with links.session_factory() as session:
        waiting, degraded, failed = (await session.execute(counts.where(TelegramOutboxRow.link_id == link.id, TelegramOutboxRow.binding_generation == link.binding_generation))).one()
    return {
        "id": link.id,
        "bot_id": link.bot_id,
        "agent_kind": link.agent_kind,
        "agent_ref": None if hidden_instance else link.agent_ref,
        "agent_name": instance.name if instance is not None else None if link.agent_kind == "instance" else await _agent_name(request, link),
        "bot_username": link.bot_username,
        "bot_name": None if hidden_instance else link.bot_name,
        "url": f"https://t.me/{link.bot_username}",
        "origin": link.origin,
        "managed_by": link.manager_link_id,
        "can_manage_bots": link.can_manage_bots,
        "bind_mode": link.bind_mode,
        "state": link.state,
        "health": link.health,
        "connected_as": link.connected_name,
        "connect_expires_at": link.connect_expires_at,
        "profile_synced": not link.profile_pending,
        "acts_paused_since": link.acts_paused_since,
        "probing_ended": link.health == "conflict" and link.webhook_host is None and (link.probe_until is None or link.probe_until <= now),
        "limited_since": link.limited_since,
        "delivery_pending": waiting,
        "delivery_degraded": bool(degraded),
        "delivery_failed": failed,
        "webhook_host": link.webhook_host,
        "topics_enabled": link.topics_enabled,
        "policy": await InstancePolicy(links.session_factory).get(instance.id) if instance is not None else None,
        "last_update_at": link.last_update_at,
        "created_at": link.created_at,
    }


def _connect(connect) -> dict:
    return {"url": connect.url, "expires_at": connect.expires_at}


def _time(minute: int) -> str:
    return f"{minute // 60:02d}:{minute % 60:02d}"


def _minute(value) -> int:
    if type(value) is not str or _TIME.match(value) is None:
        raise Refusal("invalid-time")
    return int(value[:2]) * 60 + int(value[3:])


def _settings(row) -> dict | None:
    if row is None:
        return None
    return {
        "timezone": row.timezone,
        "locale": row.locale,
        "quiet_enabled": row.quiet_enabled,
        "quiet_start": _time(row.quiet_start_minute),
        "quiet_end": _time(row.quiet_end_minute),
        "notify": row.notify,
        "summary_enabled": row.summary_enabled,
        "summary_time": _time(row.summary_minute),
    }


async def _zone(value) -> str:
    try:
        if type(value) is not str or not value:
            raise ValueError
        await await_drained(asyncio.to_thread(ZoneInfo, value))
    except Exception:
        raise Refusal("invalid-timezone") from None
    return value


def _locale(value) -> str:
    if value not in ("en-US", "zh-CN"):
        raise Refusal("invalid-locale")
    return value


async def _body(request: Request, *, required: set[str], optional: set[str]) -> dict:
    """Read a body that holds a token, without echoing any of it back."""
    raw = bytearray()
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > _BODY_MAX_BYTES:
            raise Refusal("token-invalid")
    try:
        body = json.loads(raw)
    except (ValueError, RecursionError):
        raise Refusal("token-invalid") from None
    if type(body) is not dict or type(body.get("token")) is not str:
        raise Refusal("token-invalid")
    if not required <= set(body) or set(body) - required - optional:
        raise Refusal("invalid-request")
    takeover = body.get("take_over_webhook", False)
    if type(takeover) is not bool:
        raise Refusal("invalid-request")
    return body


async def _settled(operation) -> None:
    """After commit the change stands: a failure here is the link's health, not a refusal."""
    try:
        await operation
    except Exception as error:
        logger.warning("telegram_bots after_commit_failed error=%s", type(error).__name__)


def _bot_linked(refusal: BotLinked, name: str | None) -> Refusal:
    return Refusal("bot-linked", own=refusal.own, **({"agent_name": name} if refusal.own else {}))


async def _linked_name(request: Request, bot_id: int) -> str | None:
    existing = await _links(request).get_by_bot(bot_id)
    return None if existing is None else await _agent_name(request, existing)


async def _inspect(supervisor, sent: str, *, takeover: bool):
    """The token's shape, then Telegram's answer. Nothing is stored here."""
    match = _TOKEN.search(sent)
    if match is None:
        raise Refusal("token-invalid")
    token = match.group(0)
    try:
        bot_id, username, webhook_host = await supervisor.inspect_token(token)
    except InvalidToken:
        raise Refusal("token-invalid") from None
    except Exception as error:
        logger.warning("telegram_bots token_check_failed error=%s", type(error).__name__)
        raise Refusal("telegram-unreachable") from None
    if webhook_host is not None and not takeover:
        raise Refusal("webhook-set", webhook_host=webhook_host)
    return token, bot_id, username


async def _target(request: Request, owner: str, kind, ref, *, writer=None, expected_service=None, creating=True):
    from deerflow.config.agents_config import load_agent_config

    if type(kind) is not str or type(ref) is not str or not ref or kind not in {"lead_agent", "custom_agent", "instance"}:
        raise Refusal("invalid-request")
    if kind == "lead_agent":
        if ref != "lead_agent":
            raise Refusal("agent-not-found")
        return
    if kind == "instance":
        return await _instance_target(request, owner, ref, writer=writer, expected_service=expected_service, creating=creating)
    try:
        await await_drained(asyncio.to_thread(load_agent_config, ref, user_id=owner))
    except Exception:
        raise Refusal("agent-not-found") from None


async def _instance_target(request, owner, ref, *, writer=None, expected_service=None, creating=True):
    """Access precedes policy/readiness; the final writer asks for it again under the synth's row."""
    from app.gateway.storage_spaces import require_execution
    from app.telegram_bots.policy import POLICIES, InstancePolicy
    from deerflow.access import synths as agent_access
    from deerflow.agent_instances.contract import AgentDenied, ExecutionUnavailable
    from deerflow.agent_instances.service import AgentInstances
    from deerflow.persistence.agent_instances.model import AgentInstanceRow
    from deerflow.persistence.telegram_bots.model import TelegramInstancePolicyRow
    from deerflow.spaces.contract import PrincipalRef

    await _require(request, "agents:read")
    agents = getattr(request.app.state, "agent_instances", None)
    if type(agents) is not AgentInstances or expected_service is not None and agents is not expected_service:
        raise Refusal("unavailable")
    if agents.directory.session_factory.kw.get("bind") is not _links(request).session_factory.kw.get("bind"):
        raise Refusal("unavailable")
    actor = PrincipalRef("human", owner)
    try:
        if writer is None:
            view = await agents.get(actor=actor, instance_id=ref)
        else:
            # The instance lock is also the policy writer's first lock. Reading
            # an absent policy here cannot race an off upsert past this commit.
            view = await writer.scalar(select(AgentInstanceRow).where(AgentInstanceRow.id == ref).with_for_update())
            held = await agent_access.access(writer, ref, owner)
            if not callable(getattr(agents.directory.human, "in_session", None)):
                raise Refusal("unavailable")
            if held is None:
                raise Refusal("unavailable")
    except AgentDenied:
        raise Refusal("unavailable") from None
    if view is None or view.status not in {"active", "suspended"}:
        raise Refusal("unavailable")
    if creating:
        if writer is None:
            policy = await InstancePolicy(_links(request).session_factory).get(ref)
        else:
            row = await writer.get(TelegramInstancePolicyRow, ref)
            policy = row.policy if row is not None else "allowed"
        if policy not in POLICIES or policy == "off":
            raise Refusal("policy-off")
    if creating and writer is None:
        try:
            await require_execution(request.app, ref)
        except ExecutionUnavailable as refusal:
            raise Refusal("execution-unavailable", execution_reason=refusal.extra["execution_reason"]) from None
    if writer is not None:
        await _confirm_instance_target(request, owner, agents, writer)
    if getattr(request.app.state, "agent_instances", None) is not agents:
        raise Refusal("unavailable")
    return agents


async def _confirm_instance_target(request, owner, agents, writer, *, first_link=False):
    """Final borrowed account authority after target/owner/capacity reads."""
    from deerflow.agent_instances.contract import AgentDenied
    from deerflow.spaces.contract import PrincipalRef

    await _live(request, first_link=first_link)
    await _require(request, "threads:write", "runs:create", "agents:read")
    if getattr(request.app.state, "agent_instances", None) is not agents:
        raise Refusal("unavailable")
    try:
        await agents._human(PrincipalRef("human", owner), session=writer)
    except AgentDenied:
        raise Refusal("unavailable") from None
    if getattr(request.app.state, "agent_instances", None) is not agents:
        raise Refusal("unavailable")


@router.get("")
async def list_bots(request: Request, owner: str = Depends(_caller)) -> dict:
    config = _config(request)
    try:
        links = _links(request)
    except Refusal:
        links = None  # No database: nothing is kept, and the answer says so.
    rows = await links.list_for_owner(owner) if links is not None else []
    policies = await _visible_instance_settings(request, owner, links) if links is not None else []
    switch = await _switch(request)
    return {
        "switched_on": switch is None or switch.switched_on,
        "bots": [await _bot(request, row) for row in rows],
        "limits": {"per_person": config.max_bots_per_person, "used": len(rows)},
        "settings": _settings(await links.settings.get(owner)) if links is not None else None,
        "quick_setup": {"available": False, "manager_link_id": None, "manager_username": None},
        "pending_creation": None,
        "removed_bots": await await_drained(links.removed_for_owner(owner)) if links is not None else [],
        "policies": policies,
        # Only the person in it and the synth read a Telegram conversation.
        "read_by_others": [],
    }


@router.post("/removed/{event_id}/seen", status_code=204)
async def removed_seen(event_id: str, request: Request, owner: str = Depends(_caller)) -> None:
    if not await await_drained(_links(request).mark_seen(owner, event_id)):
        raise Refusal("not-found")


async def _visible_instance_settings(request, owner, links):
    from app.telegram_bots.policy import InstancePolicy
    from deerflow.spaces.contract import PrincipalRef

    agents = getattr(request.app.state, "agent_instances", None)
    if agents is None:
        return []
    try:
        await _require(request, "agents:read")
    except Refusal:
        return []
    policies, offset = [], 0
    policy = InstancePolicy(links.session_factory)
    while True:
        views = await await_drained(agents.list(actor=PrincipalRef("human", owner), limit=500, offset=offset, include_provisioning=False))
        for view in views:
            if (value := await policy.get(view.id)) != "allowed":
                policies.append({"instance_id": view.id, "policy": value})
        if len(views) < 500:
            return policies
        offset += len(views)


@router.post("/disconnect-all")
async def disconnect_all(request: Request, owner: str = Depends(_caller)) -> dict:
    count = await _links(request).disconnect_all(owner, actor_id=owner)
    supervisor = _supervisor(request)
    if supervisor is not None:
        supervisor.reconcile_soon()
    return {"disconnected": count}


async def _policy_reader(request: Request, owner: str, instance_id: str, *, writer=None):
    """The synth and this person's relation to it; without access it answers as an unknown one."""
    from deerflow.access import synths as agent_access
    from deerflow.agent_instances.contract import AgentDenied
    from deerflow.persistence.agent_instances.model import AgentInstanceRow
    from deerflow.spaces.contract import PrincipalRef

    agents = getattr(request.app.state, "agent_instances", None)
    if agents is None:
        raise Refusal("unavailable")
    try:
        actor = PrincipalRef("human", owner)
        if writer is None:
            view = await await_drained(agents.get(actor=actor, instance_id=instance_id))
            held = view.access
        else:
            # Match the instance lifecycle/grant writer's row lock. Do not open
            # a second session while the policy writer owns the connection.
            bind = agents.directory.session_factory.kw.get("bind")
            if bind is None or writer.get_bind() is not getattr(bind, "sync_engine", bind) or not callable(getattr(agents.directory.human, "in_session", None)):
                raise Refusal("unavailable")
            view = await writer.scalar(select(AgentInstanceRow).where(AgentInstanceRow.id == instance_id).with_for_update())
            held = await agent_access.access(writer, instance_id, owner)
            await agents._human(actor, session=writer)
    except AgentDenied:
        raise Refusal("unavailable") from None
    if not agent_access.meets(held):
        raise Refusal("unavailable")
    return view, held


async def _policy_owner(request: Request, owner: str, instance_id: str, *, writer=None):
    from app.telegram_bots.authority import get_local_provider
    from deerflow.access import synths as agent_access

    view, held = await _policy_reader(request, owner, instance_id, writer=writer)
    if agent_access.manages(held):
        return
    if view.owner_id is None:
        raise Refusal("ownerless", words={"name": view.name})
    person = await await_drained(get_local_provider().get_user(view.owner_id)) if writer is None else None
    who = f"{person.email}, who owns {view.name}," if person is not None else f"the person who owns {view.name}"
    raise Refusal("not-owner", words={"who": who}, owner_id=view.owner_id)


async def _policy_response(policy, instance_id):
    value = await policy.get(instance_id)
    people, connected = await policy.counts(instance_id)
    return {"policy": value, "people": people, "connected": connected}


@router.get("/instances/{instance_id}/policy")
async def read_policy(instance_id: str, request: Request, owner: str = Depends(_caller)) -> dict:
    from app.telegram_bots.policy import InstancePolicy
    from deerflow.access import synths as agent_access

    await _require(request, "agents:read")
    _view, held = await _policy_reader(request, owner, instance_id)
    policy = InstancePolicy(_links(request).session_factory)
    if not agent_access.manages(held):
        return {"policy": await policy.get(instance_id)}
    return await _policy_response(policy, instance_id)


class _PolicyChange(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    policy: Literal["allowed", "protected", "off"]


@router.put("/instances/{instance_id}/policy")
async def write_policy(instance_id: str, body: _PolicyChange, request: Request, owner: str = Depends(_caller)) -> dict:
    from app.telegram_bots.policy import InstancePolicy

    await _require(request, "agents:read", "agents:write")
    await _policy_owner(request, owner, instance_id)
    policy = InstancePolicy(_links(request).session_factory)

    async def check_current(writer):
        await _policy_owner(request, owner, instance_id, writer=writer)

    await policy.set(instance_id, body.policy, updated_by=owner, check_current=check_current)
    supervisor = _supervisor(request)
    if supervisor is not None:
        supervisor.reconcile_soon()
    return await _policy_response(policy, instance_id)


@router.get("/settings")
async def read_settings(request: Request, owner: str = Depends(_caller)) -> dict | None:
    return _settings(await _links(request).settings.get(owner))


class _SettingsChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    timezone: object = None
    locale: object = None
    quiet_enabled: object = None
    quiet_start: object = None
    quiet_end: object = None
    notify: object = None
    summary_enabled: object = None
    summary_time: object = None


@router.put("/settings")
async def write_settings(request: Request, change: _SettingsChange, owner: str = Depends(_caller)) -> dict | None:
    links = _links(request)
    current = await links.settings.get(owner)
    if current is None:
        raise Refusal("not-found")
    sent, columns = change.model_dump(exclude_unset=True), {}
    if "timezone" in sent:
        columns["timezone"] = await _zone(sent["timezone"])
    if "locale" in sent:
        columns["locale"] = _locale(sent["locale"])
    if "notify" in sent:
        if sent["notify"] not in ("all", "questions", "none"):
            raise Refusal("invalid-notify")
        columns["notify"] = sent["notify"]
    for name, column in (("quiet_start", "quiet_start_minute"), ("quiet_end", "quiet_end_minute"), ("summary_time", "summary_minute")):
        if name in sent:
            columns[column] = _minute(sent[name])
    for name in ("quiet_enabled", "summary_enabled"):
        if name in sent:
            if type(sent[name]) is not bool:
                raise Refusal("invalid-request")
            columns[name] = sent[name]
    if columns.get("quiet_start_minute", current.quiet_start_minute) == columns.get("quiet_end_minute", current.quiet_end_minute):
        raise Refusal("invalid-time")
    changed = columns.get("locale", current.locale) != current.locale
    saved = await links.save_settings(owner, columns, language_changed=changed)
    supervisor = _supervisor(request)
    if changed and supervisor is not None and supervisor.profile_sync is not None:
        supervisor.push_profiles(owner)
    return _settings(saved)


class SwitchChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    switched_on: StrictBool


@router.put("/admin/switch")
async def switch_bots(request: Request, change: SwitchChange, _owner: str = Depends(_caller)) -> dict:
    from deerflow.persistence.channel_runtime_configs.switches import set_switch

    actor = await require_admin_user(request, detail="Only administrators may change Telegram availability.")
    supervisor = _supervisor(request)
    if supervisor is None or supervisor.session_factory is None or supervisor.reason() == "off":
        raise Refusal("telegram-off")

    async def apply():
        state = await set_switch(supervisor.session_factory, "telegram", change.switched_on, str(actor.id))
        try:
            await supervisor.refresh_switch()
        except Exception as error:
            # Stored already: the next read, seconds from now, follows it.
            logger.warning("telegram_bots company_switch_deferred error=%s", type(error).__name__)
        return {"switched_on": state is None or state.switched_on}

    return await await_drained(apply())


@router.get("/admin/summary")
async def admin_summary(request: Request, _owner: str = Depends(_caller)) -> dict:
    await require_admin_user(request, detail="Telegram counts are for administrators.")
    supervisor = _supervisor(request)
    config = await await_drained(asyncio.to_thread(get_app_config))
    settings = load_config(config)
    feature = telegram_feature(request.app, config)
    if supervisor is not None and supervisor.reason() is None:
        counts = supervisor.status()
    else:
        rows = await _links(request).list_all()
        held = sum(row.state == "held" for row in rows)
        failing = sum(row.state != "held" and row.health != "ok" for row in rows)
        counts = {"bots": len(rows), "people": len({row.owner_user_id for row in rows}), "polling": 0, "failing": failing, "held": held}
    switch = await _switch(request)
    if switch and not switch.switched_on:
        counts = {**counts, "polling": 0}
    return {
        "switched_on": switch is None or switch.switched_on,
        **({"switched_by": switch.actor, "switched_at": switch.changed_at} if switch else {}),
        "enabled": settings.enabled,
        "reason": None if feature is None else feature.reason,
        **{name: counts[name] for name in ("bots", "people", "polling", "failing", "held")},
        "limits": {"per_person": settings.max_bots_per_person, "deployment": settings.max_bots},
        "voice": "unavailable" if feature is None else feature.voice,
        "voice_provider": None if feature is None else feature.voice_provider,
    }


@router.post("", status_code=201)
async def add_bot(request: Request, owner: str = Depends(_caller)) -> dict:
    body = await _body(request, required={"token", "agent_kind", "agent_ref"}, optional={"timezone", "locale", "take_over_webhook"})
    kind, ref, takeover = body["agent_kind"], body["agent_ref"], body.get("take_over_webhook", False)
    if type(kind) is not str or type(ref) is not str:
        raise Refusal("invalid-request")
    await _require(request, "threads:write", "runs:create", *(("agents:read",) if kind == "instance" else ()))
    supervisor = await _live(request, first_link=True)
    target_service = await await_drained(_target(request, owner, kind, ref))
    timezone, locale = None, None
    if await supervisor.settings.get(owner) is None:
        if "timezone" not in body:
            raise Refusal("timezone-required")
        timezone = await _zone(body["timezone"])
        locale = _locale(body.get("locale", "en-US"))
    first_link = getattr(supervisor, "awaiting_first_link", False)
    if first_link:
        state = await supervisor.copy_guard.first_link_state()
        if state is not None and state != "running":
            raise Refusal(state.replace("_", "-"))
    # Read only the submitted credential, outside the database-wide SQLite writer.
    token, bot_id, username = await _inspect(supervisor, body["token"], takeover=takeover)
    encrypted = await supervisor.encrypt_token(bot_id, token)
    if kind == "instance":
        await _require(request, "threads:write", "runs:create", "agents:read")
        await _live(request, first_link=True)
        await await_drained(_target(request, owner, kind, ref, expected_service=target_service))
    links = supervisor.links

    async def admit(session):
        await _live(request, first_link=True)
        if kind == "instance":
            await _require(request, "threads:write", "runs:create", "agents:read")
            await await_drained(_target(request, owner, kind, ref, writer=session, expected_service=target_service))
        if first_link:
            await supervisor.copy_guard.bind_first_link(session)

    async def confirm(session):
        await await_drained(_confirm_instance_target(request, owner, target_service, session, first_link=True))

    # Keep startup behind an explicitly requested webhook removal, including
    # a periodic first-link check that runs after SQL commits.
    async with supervisor.first_link_handoff if first_link else nullcontext():
        try:
            async with links.capacity_writer(owner, timezone=timezone, locale=locale, admit=admit if first_link or kind == "instance" else None, confirm=confirm if kind == "instance" else None) as session:
                link = await links.add(owner_user_id=owner, agent_kind=kind, agent_ref=ref, bot_id=bot_id, bot_username=username, encrypted_token=encrypted, actor_id=owner, session=session)
                connect = await links.mint_code(link, session=session)
        except GuardRefused as refused:
            raise Refusal(refused.reason) from None
        except BotLinked as refusal:
            raise _bot_linked(refusal, await _linked_name(request, bot_id)) from None
        except AgentLinked:
            existing = next((row for row in await links.list_for_owner(owner) if (row.agent_kind, row.agent_ref) == (kind, ref)), None)
            raise Refusal("agent-linked", link_id=existing.id if existing is not None else None) from None
        except LimitPerson:
            raise Refusal("limit-person") from None
        except LimitDeployment:
            raise Refusal("limit-deployment") from None
        except TooManyCodes:
            raise Refusal("too-many-codes") from None
        if takeover:
            await await_drained(_settled(supervisor.clear_webhook(token)))
        if first_link:
            supervisor.first_link_written()
    await _settled(supervisor.add(link, token))
    return {"bot": await _bot(request, await links.get(link.id) or link), "connect": _connect(connect)}


@router.post("/{link_id}/token")
async def replace_token(link_id: str, request: Request, owner: str = Depends(_caller)) -> dict:
    body = await _body(request, required={"token", "operation_id"}, optional={"take_over_webhook"})
    operation, takeover = body["operation_id"], body.get("take_over_webhook", False)
    if type(operation) is not str or _OPERATION.match(operation) is None:
        raise Refusal("invalid-request")
    await _require(request, "threads:write", "runs:create")
    supervisor = await _live(request)
    match = _TOKEN.search(body["token"])
    if match is None:
        raise Refusal("token-invalid")
    digest = hashlib.sha256(f"{link_id}:{match.group(0)}".encode()).hexdigest()
    links = supervisor.links
    async with supervisor.token_operation(link_id):
        try:
            receipt = await links.replacement_receipt(owner, operation, digest)
        except ValueError:
            raise Refusal("operation-mismatch") from None
        token = match.group(0)
        if receipt is None:
            current = await _own(request, link_id, owner)
            target_service = await await_drained(_target(request, owner, current.agent_kind, current.agent_ref, creating=False))
            token, bot_id, username = await _inspect(supervisor, body["token"], takeover=takeover)
            comparison = {}
            if bot_id == current.bot_id:
                same = await supervisor.token_matches(current, token)
                if same is True and current.health not in {"token_rejected", "secret_unreadable"}:
                    raise Refusal("token-same")
                comparison = {"token_changed": same is False, "expected_token_revision": current.token_revision} if same is not None else {}
            encrypted = await supervisor.encrypt_token(bot_id, token)
            creating = bot_id != current.bot_id
            if current.agent_kind == "instance":
                await _require(request, "threads:write", "runs:create", "agents:read")
                await _live(request)
                await await_drained(_target(request, owner, current.agent_kind, current.agent_ref, expected_service=target_service, creating=creating))

            async def admit(session):
                await _live(request)
                await _require(request, "threads:write", "runs:create", "agents:read")
                await await_drained(_target(request, owner, current.agent_kind, current.agent_ref, writer=session, expected_service=target_service, creating=creating))

            async def confirm(session):
                await await_drained(_confirm_instance_target(request, owner, target_service, session))

            try:
                receipt = await links.replace_from_token(
                    owner_user_id=owner,
                    old_link_id=link_id,
                    operation_id=operation,
                    request_digest=digest,
                    validated_bot={"id": bot_id, "username": username, "take_over_webhook": takeover, **comparison},
                    encrypted_token=encrypted,
                    **({"check_current": admit, "check_final": confirm} if current.agent_kind == "instance" else {}),
                )
            except BotLinked as refusal:
                raise _bot_linked(refusal, await _linked_name(request, bot_id)) from None
            except TooManyCodes:
                raise Refusal("too-many-codes") from None
            except ValueError as error:
                if str(error) == "link-not-found":
                    raise Refusal("not-found") from None
                raise
        successor = await links.get(receipt["new_link_id"])
        if successor is None or successor.owner_user_id != owner:
            raise Refusal("replacement-gone", replacement_committed=True, new_link_id=receipt["new_link_id"])
        if successor.token_revision != receipt["token_revision"]:
            return {"bot": await _bot(request, successor), "managed_replaced": receipt["managed_replaced"], "replacement_status": "superseded"}
        if not supervisor.is_running(successor):
            if receipt.get("takeover", {}).get("owed"):
                await _settled(supervisor.clear_webhook(token))
            await _settled(supervisor.adopt_token(successor, token, old_link_id=receipt["old_link_id"]))
        answer = {"bot": await _bot(request, await links.get(successor.id) or successor), "managed_replaced": receipt["managed_replaced"], "replacement_status": "committed"}
        if successor.id != receipt["old_link_id"] and successor.state == "waiting_connect":
            try:
                answer["connect"] = _connect(await links.mint_code(successor))
            except (TelegramPaused, TooManyCodes, ValueError):
                pass  # The replacement stands; route 5 obtains its address.
        return answer


@router.post("/{link_id}/connect")
async def connect(link_id: str, request: Request, owner: str = Depends(_caller)) -> dict:
    supervisor = await _live(request)
    link = await _own(request, link_id, owner)
    links = supervisor.links
    if link.state == "held":
        if await links.codes_waiting(owner, except_link_id=link.id) >= CONNECT_CODES_MAX:
            raise Refusal("too-many-codes")
        link = await links.unbind(link, actor_id=owner, action="release")
        await supervisor.resume_held(link.id)
        link = await links.get(link.id)
    elif link.state != "waiting_connect" or link.bind_mode != "code":
        raise Refusal("already-connected")
    try:
        return _connect(await links.mint_code(link))
    except TooManyCodes:
        raise Refusal("too-many-codes") from None


@router.post("/{link_id}/disconnect")
async def disconnect(link_id: str, request: Request, owner: str = Depends(_caller)) -> dict:
    link = await _own(request, link_id, owner)
    if link.state not in {"connected", "blocked"}:
        raise Refusal("not-connected")
    links = _links(request)
    state = await _switch(request)
    paused = state is not None and not state.switched_on
    if not paused and await links.codes_waiting(owner, except_link_id=link.id) >= CONNECT_CODES_MAX:
        raise Refusal("too-many-codes")
    link = await links.unbind(link, actor_id=owner)
    try:
        fresh = None if paused else await links.mint_code(link)
    except TelegramPaused:
        fresh = None
    supervisor = _supervisor(request)
    if supervisor is not None:
        supervisor.reconcile_soon()
    return {"bot": await _bot(request, await links.get(link.id) or link), "connect": _connect(fresh) if fresh else None}


@router.post("/{link_id}/acknowledge-conflict")
async def acknowledge_conflict(link_id: str, request: Request, owner: str = Depends(_caller)) -> dict:
    link = await _own(request, link_id, owner)
    if link.acts_paused_since is None:
        raise Refusal("no-conflict")
    links = _links(request)
    saved = await links.update(link.id, acts_paused_since=None)
    await links.event(saved, "conflict_acknowledged", actor_id=owner)
    return {"bot": await _bot(request, saved)}


class _Retry(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    take_over_webhook: bool = False


@router.post("/{link_id}/retry")
async def retry(link_id: str, request: Request, change: _Retry | None = None, owner: str = Depends(_caller)) -> dict:
    supervisor = await _live(request)
    link = await _own(request, link_id, owner)
    try:
        saved = await supervisor.retry(link.id, take_over_webhook=change is not None and change.take_over_webhook)
    except TelegramError:
        raise Refusal("telegram-unreachable") from None
    await supervisor.links.event(saved, "retry", actor_id=owner)
    return {"bot": await _bot(request, saved)}


@router.post("/{link_id}/profile")
async def apply_profile(link_id: str, request: Request, owner: str = Depends(_caller)) -> dict:
    supervisor = await _live(request)
    link = await _own(request, link_id, owner)
    if not await supervisor.profile_sync.push(link):
        raise Refusal("telegram-unreachable")
    return {"bot": await _bot(request, await supervisor.links.get(link.id) or link)}


@router.delete("/{link_id}", status_code=204)
async def remove_bot(link_id: str, request: Request, owner: str = Depends(_caller)) -> None:
    link = await _own(request, link_id, owner)
    supervisor = _supervisor(request)
    if supervisor is not None and supervisor.links is not None:
        await supervisor.remove(link.id, actor_id=owner)
    else:
        await _links(request).remove(link.id, actor_id=owner)
