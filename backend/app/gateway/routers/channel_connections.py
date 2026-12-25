"""Browser-facing APIs for user-owned IM channel bindings."""

from __future__ import annotations

import asyncio
import logging
import os
import secrets
import time
from collections.abc import Awaitable, Callable, Sequence
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy.ext.asyncio import AsyncSession

from app.channels.catalog import CHANNEL_DEFINITIONS, ChannelDefinition, get_channel_definition
from app.channels.runtime_config_store import (
    RuntimeConfigStore,
    SqlChannelRuntimeConfigStore,
    apply_runtime_connection_config,
    merge_runtime_channel_configs,
    resolve_runtime_config_store,
    runtime_channel_disconnected,
)
from app.channels.slack_app import SlackApp, provider_app_in_play, refuse_provider_app, settings_of
from app.channels.slack_app_state import SlackState, read_state
from app.channels.slack_line import DOWN_SECONDS
from app.channels.wechat_qr_login import QRLoginError, WechatQRLogin
from app.gateway.auth.mode import account_refusal, sign_on_only
from app.gateway.auth.repositories.sqlite import SQLiteUserRepository
from app.gateway.auth_disabled import AUTH_SOURCE_AUTH_DISABLED, AUTH_SOURCE_INTERNAL
from app.gateway.deps import is_admin_user, require_admin_user
from app.gateway.persistent_writes import run_drained_write
from deerflow.agent_instances.contract import Refusal
from deerflow.config.channel_connections_config import BindingCodeChannelConnectionConfig, ChannelConnectionsConfig
from deerflow.config.channel_guide import ChannelGuide
from deerflow.config.deployment_config import multi_instance_declaration
from deerflow.mcp.service_catalog import LocalizedText
from deerflow.persistence.channel_connections import ChannelConnectionRepository
from deerflow.persistence.channel_runtime_configs import switches
from deerflow.persistence.engine import get_session_factory
from deerflow.utils.file_io import await_drained


class ChannelRoute(APIRoute):
    """Default request-validation responses echo the body, which may hold keys."""

    def get_route_handler(self):
        original = super().get_route_handler()

        async def handler(request: Request):
            try:
                return await original(request)
            except RequestValidationError:
                raise HTTPException(422, "Invalid channel settings.") from None

        return handler


router = APIRouter(prefix="/api/channels", tags=["channel-connections"], route_class=ChannelRoute)
logger = logging.getLogger(__name__)

_STATE_TTL_SECONDS = 600
_STALE_ISSUANCE = "The account or channel changed. Refresh and try again."
_MAX_PENDING_CONNECT_CODES_PER_PROVIDER = 5
_MASKED_CREDENTIAL_VALUE = "********"
_ADMIN_REQUIRED_DETAIL = "Admin privileges required to manage channel runtime credentials."


class ChannelCredentialFieldResponse(BaseModel):
    name: str
    label: str
    type: str = "text"
    required: bool = True


class ChatWorkspaceResponse(BaseModel):
    id: str
    name: str  # The ID again where the service gave none.


class SharedChatAppResponse(BaseModel):
    """The provider's own app for a chat service, beside one the company sets up itself."""

    in_use: Literal["own", "provider"] | None  # Whose app is set up; None while there is none.
    state: Literal["open", "stopped", "ended"]
    tested: bool
    own_offered: bool
    # Of the provider's app in use: where, whether Slack removed it, and whether
    # the keys of the company's own app were kept, and everybody would stay
    # connected on going back to it.
    workspace: ChatWorkspaceResponse | None
    removed: bool
    kept: bool
    back_keeps_accounts: bool


class ChannelProviderResponse(BaseModel):
    provider: str
    display_name: str
    enabled: bool
    configured: bool
    connectable: bool
    personal_binding_enabled: bool
    picture_url: str | None = None
    unverified: bool = False
    withdrawn: bool = False
    connected_count: int = 0
    switched_on: bool = True
    switched_by: str | None = None
    switched_at: datetime | None = None
    running: bool = False
    bot_name: str | None = None
    requires_connection: bool = True
    unavailable_reason: str | None = None
    # Why a set-up app is not running, as a code of the guide's ``refusals``, or
    # for the provider's app ``app-ended``, ``app-removed`` or ``line-down``.
    # Administrators only; absent when not known for certain.
    reason: str | None = None
    # In the list, for administrators; absent where the provider's app is neither offered nor in use.
    shared_app: SharedChatAppResponse | None = None
    auth_mode: str
    setup_mode: Literal["credentials", "wechat_qr"] = "credentials"
    connection_status: str
    credential_fields: list[ChannelCredentialFieldResponse] = Field(default_factory=list)
    credential_values: dict[str, str] = Field(default_factory=dict)
    # Whether scheduled-task updates can be pushed to this app (the provider
    # implements proactive push); Settings labels each provider card with it.
    proactive_notifications: bool = False
    proactive_group_notifications: bool = False
    # From the pack. Only an administrator receives ``guide``; whoever can connect
    # receives ``open`` and ``find``. Absent when not known.
    guide: ChannelGuide | None = None
    open: str | None = None
    find: LocalizedText | None = None


class ChannelProvidersResponse(BaseModel):
    enabled: bool
    providers: list[ChannelProviderResponse]
    # Some app has no keys yet, and so is missing from a person's list.
    not_set_up: bool = False


class ChannelConnectionResponse(BaseModel):
    # Older Gateways returned managed Telegram rows in this list too.
    connected_at: str | None = None
    personal_binding: Literal[True]
    id: str
    provider: str
    status: str
    external_account_id: str | None = None
    external_account_name: str | None = None
    workspace_id: str | None = None
    workspace_name: str | None = None
    scopes: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class ChannelConnectionsResponse(BaseModel):
    connections: list[ChannelConnectionResponse]


class ChannelConnectResponse(BaseModel):
    provider: str
    mode: str
    url: str | None = None
    code: str
    attempt_id: str
    instruction: str
    expires_in: int


class ChannelConnectStatusResponse(BaseModel):
    connection_id: str | None


class ChannelConnectRequest(BaseModel):
    group_name: str | None = Field(default=None, max_length=256)


class WechatQRLoginResponse(BaseModel):
    id: str
    status: Literal["pending", "scanned", "verification_required", "confirmed", "expired", "failed"]
    qrcode_content: str
    expires_in: int
    provider: ChannelProviderResponse | None = None
    error: Literal["network", "invalid_response", "verification_rejected", "verification_blocked", "already_bound"] | None = None


class WechatQRLoginPollRequest(BaseModel):
    verify_code: str | None = Field(default=None, pattern=r"^[0-9]{1,16}$")


class ChannelRuntimeConfigRequest(BaseModel):
    values: dict[str, str] = Field(default_factory=dict)


def _get_user_id(request: Request) -> str:
    user = getattr(request.state, "user", None)
    if user is None:
        raise HTTPException(status_code=401, detail="Authentication required")
    return str(user.id)


def _get_app_config():
    """The live app config. It stats and hashes the config files, so async callers run it through ``asyncio.to_thread``."""
    from deerflow.config.app_config import get_app_config

    return get_app_config()


async def _get_runtime_config_store(request: Request) -> RuntimeConfigStore:
    """The runtime config store, resolved once per process; every call on it blocks, so offload them."""
    store = getattr(request.app.state, "channel_runtime_config_store", None)
    if store is not None:
        return store
    from app.channels.service import get_channel_service

    store = getattr(get_channel_service(), "runtime_config_store", None)
    if store is not None:
        return store
    # Resolving reads the config, paths and the JSON store's file from disk;
    # keep it off the event loop. The database store holds no state of its own.
    app_config = await asyncio.to_thread(_get_app_config)
    store = await asyncio.to_thread(resolve_runtime_config_store, app_config, cipher=getattr(request.app.state, "credentials_cipher", None))
    # A concurrent first request may have published and changed its store
    # during resolution. Never replace it with an older file snapshot.
    current = getattr(request.app.state, "channel_runtime_config_store", None)
    if current is not None:
        return current
    request.app.state.channel_runtime_config_store = store
    return store


async def _get_channel_connections_config(request: Request) -> ChannelConnectionsConfig:
    # Re-read on every request, never cached on app.state: another Gateway
    # instance may have saved the runtime config (e.g. the Telegram username)
    # since the last one.
    config = getattr(request.app.state, "channel_connections_config", None)
    if not isinstance(config, ChannelConnectionsConfig):
        config = (await asyncio.to_thread(_get_app_config)).channel_connections
    if not (config.enabled and config.telegram.enabled):
        # Only the Telegram deep-link username comes from the runtime store.
        return config
    return await asyncio.to_thread(apply_runtime_connection_config, config, store=await _get_runtime_config_store(request))


async def _get_channels_config(request: Request) -> dict[str, Any]:
    """``channels.*`` from config.yaml with the runtime config overlaid, read fresh for every request."""
    return await _load_channels_config(request, await _get_channel_connections_config(request))


async def _load_channels_config(request: Request, config: ChannelConnectionsConfig) -> dict[str, Any]:
    app_config = await asyncio.to_thread(_get_app_config)
    extra = app_config.model_extra or {}
    channels_config = extra.get("channels")
    result = dict(channels_config) if isinstance(channels_config, dict) else {}
    await asyncio.to_thread(merge_runtime_channel_configs, result, config, store=await _get_runtime_config_store(request))
    return result


def _get_repository(request: Request, config: ChannelConnectionsConfig | None = None) -> ChannelConnectionRepository:
    repo = getattr(request.app.state, "channel_connection_repo", None)
    if isinstance(repo, ChannelConnectionRepository):
        return repo

    sf = get_session_factory()
    if sf is None:
        raise HTTPException(status_code=503, detail="Channel connection persistence is not available")

    # The lifespan loads the DEER_FLOW_CREDENTIALS_KEY cipher off the event loop.
    repo = ChannelConnectionRepository(sf, cipher=getattr(request.app.state, "credentials_cipher", None))
    request.app.state.channel_connection_repo = repo
    return repo


def _binding_definition(provider: str) -> ChannelDefinition:
    definition = get_channel_definition(provider)
    if definition is None or definition.bind_mode is None:
        raise HTTPException(status_code=404, detail="Unknown channel provider")
    return definition


def _provider_config(config: ChannelConnectionsConfig, provider: str) -> BindingCodeChannelConnectionConfig:
    _binding_definition(provider)
    return config.provider_config(provider)


def _runtime_channel_configured(provider: str, channels_config: dict[str, Any]) -> bool:
    runtime_config = channels_config.get(provider)
    if not isinstance(runtime_config, dict) or not runtime_config.get("enabled", False):
        return False
    if provider == "slack":
        return SlackApp.of(runtime_config).set_up
    return all(str(runtime_config.get(field.name) or "").strip() for field in _binding_definition(provider).credential_fields if field.transport_required)


def _runtime_unavailable_reason(provider: str) -> str:
    return f"Enter the required {_binding_definition(provider).display_name} credentials to connect this channel."


def _runtime_not_running_reason(provider: str) -> str:
    return f"{_binding_definition(provider).display_name} channel is configured but is not running. Check the credentials and service logs."


def _runtime_channel_running(provider: str) -> bool | None:
    try:
        from app.channels.service import get_channel_service
    except Exception:
        logger.debug("Unable to inspect channel service status", exc_info=True)
        return None

    service = get_channel_service()
    if service is None:
        return None
    try:
        status = service.get_status()
    except Exception:
        logger.debug("Unable to read channel service status", exc_info=True)
        return None

    if not status.get("service_running"):
        return False
    channel_status = status.get("channels", {}).get(provider)
    if not isinstance(channel_status, dict):
        return None
    return bool(channel_status.get("running"))


async def _ensure_runtime_channel_ready_if_available(
    request: Request,
    provider: str,
    channels_config: dict[str, Any],
) -> bool | None:
    runtime_config = channels_config.get(provider)
    if not isinstance(runtime_config, dict) or not runtime_config.get("enabled", False):
        return None

    try:
        from app.channels.service import get_channel_service
    except Exception:
        logger.debug("Unable to import channel service for readiness reconciliation", exc_info=True)
        return None

    service = get_channel_service()
    if service is None:
        return None

    if getattr(service, "manages_app", lambda name: False)(provider) is True:
        # Managed transports recover independently of HTTP traffic.
        return _runtime_channel_running(provider)
    ensure_channel_ready = getattr(service, "ensure_channel_ready", None)
    if ensure_channel_ready is None:
        return None

    async def load_config() -> dict[str, Any] | None:
        config = await _get_channel_connections_config(request)
        if not config.enabled or not config.provider_status(provider)["enabled"]:
            return None
        current = await _load_channels_config(request, config)
        return current.get(provider) if _runtime_channel_configured(provider, current) else None

    try:
        return await ensure_channel_ready(provider, load_config=load_config)
    except Exception:
        logger.exception("Failed to reconcile runtime channel readiness")
        return False


def _provider_unavailable_reason(
    config: ChannelConnectionsConfig,
    channels_config: dict[str, Any],
    provider: str,
) -> str | None:
    provider_config = _provider_config(config, provider)
    if not provider_config.enabled:
        return None
    if not provider_config.configured:
        return _runtime_unavailable_reason(provider)
    if not _runtime_channel_configured(provider, channels_config):
        return _runtime_unavailable_reason(provider)
    if _runtime_channel_running(provider) is False:
        return _runtime_not_running_reason(provider)
    return None


def _provider_status(
    config: ChannelConnectionsConfig,
    channels_config: dict[str, Any],
    provider: str,
) -> tuple[dict[str, bool], str | None]:
    declared = config.provider_status(provider)
    unavailable_reason = _provider_unavailable_reason(config, channels_config, provider)
    configured = declared["configured"] and _runtime_channel_configured(provider, channels_config)
    return {"enabled": declared["enabled"], "configured": configured}, unavailable_reason


def _new_binding_code() -> str:
    return secrets.token_urlsafe(16)


async def _create_state(
    repo: ChannelConnectionRepository,
    *,
    owner_user_id: str,
    provider: str,
    validate_issuance: Callable[[AsyncSession], Awaitable[int | None]],
    metadata: dict[str, Any] | None = None,
) -> str:
    now = datetime.now(UTC)
    state = _new_binding_code()
    # Atomic delete-expired + count + insert so concurrent connect POSTs from one
    # owner cannot each see count < cap and all insert past the cap.
    inserted = await repo.create_oauth_state_within_cap(
        owner_user_id=owner_user_id,
        provider=provider,
        state=state,
        expires_at=now + timedelta(seconds=_STATE_TTL_SECONDS),
        max_pending=_MAX_PENDING_CONNECT_CODES_PER_PROVIDER,
        validate_issuance=validate_issuance,
        now=now,
        metadata=metadata,
    )
    if not inserted:
        expiry = await repo.first_pending_expiry(owner_user_id=owner_user_id, provider=provider)
        raise HTTPException(
            headers={"X-First-Code-Expires-At": expiry.isoformat()} if expiry else None,
            status_code=429,
            detail="Too many pending channel connection codes. Wait for existing codes to expire or use one of them.",
        )
    # A removal can finish after commit, before this request resumes.
    if await repo.get_pending_binding_metadata(provider=provider, state=state) is None:
        raise HTTPException(status_code=409, detail=_STALE_ISSUANCE)
    return state


def _connect_instruction(provider: str, code: str) -> str:
    from app.channels.brand import channel_product

    definition = _binding_definition(provider)
    command = "/start" if definition.bind_mode == "deep_link" else "/connect"
    return f"Send {command} {code} to the {channel_product()} {definition.display_name} bot."


def _connect_url(config: ChannelConnectionsConfig, provider: str, code: str) -> str | None:
    _binding_definition(provider)
    if provider == "telegram":
        return f"https://t.me/{config.telegram.bot_username}?start={code}"
    return None


def _credential_fields(provider: str) -> list[ChannelCredentialFieldResponse]:
    return [ChannelCredentialFieldResponse(name=field.name, label=field.label, type="password" if field.secret else "text", required=True) for field in _binding_definition(provider).credential_fields]


def _credential_values(provider: str, channels_config: dict[str, Any]) -> dict[str, str]:
    runtime_config = channels_config.get(provider)
    if not isinstance(runtime_config, dict):
        return {}
    if provider == "slack" and SlackApp.of(runtime_config).origin == "provider":
        return {}  # Its token is no key of the company's.

    values: dict[str, str] = {}
    for field in _credential_fields(provider):
        value = str(runtime_config.get(field.name) or "").strip()
        if not value:
            continue
        values[field.name] = _MASKED_CREDENTIAL_VALUE if field.type == "password" else value
    return values


def _provider_response(
    config: ChannelConnectionsConfig,
    channels_config: dict[str, Any],
    provider: str,
    binding_statuses: Sequence[str] = (),
) -> ChannelProviderResponse:
    from app.gateway.auth_disabled import is_auth_disabled

    definition = _binding_definition(provider)
    personal_binding_enabled = not is_auth_disabled() or bool(config._catalog and provider in config._catalog.offered)
    status, unavailable_reason = _provider_status(config, channels_config, provider)
    connectable = status["enabled"] and status["configured"] and unavailable_reason is None
    connection_status = binding_statuses[0] if binding_statuses else "not_connected"
    if unavailable_reason is not None:
        if connection_status == "connected":
            connection_status = "not_connected"
    elif "connected" in binding_statuses or (not personal_binding_enabled and connectable):
        # Any active workspace keeps this provider connected. Local mode routes
        # directly to the default user as soon as the runtime is ready.
        connection_status = "connected"
    credential_values = _credential_values(provider, channels_config)
    if provider == "telegram" and not credential_values.get("bot_username"):
        bot_username = str(config.telegram.bot_username or "").strip()
        if bot_username:
            credential_values["bot_username"] = bot_username
    from app.channels.service import get_channel_service

    service = get_channel_service()
    channel = service.get_channel(provider) if service and hasattr(service, "get_channel") else None
    name = getattr(channel, "bot_name", None)
    return ChannelProviderResponse(
        running=connectable and _runtime_channel_running(provider) is True,
        bot_name=name if isinstance(name, str) else credential_values.get("bot_username"),
        requires_connection=provider != "buzz" and (config.require_bound_identity or bool(config._catalog and provider in config._catalog.offered)) and personal_binding_enabled,
        provider=provider,
        display_name=definition.display_name,
        enabled=status["enabled"],
        configured=status["configured"],
        connectable=connectable,
        personal_binding_enabled=personal_binding_enabled,
        unavailable_reason=unavailable_reason,
        auth_mode=definition.bind_mode,
        setup_mode=definition.setup_mode,
        connection_status=connection_status,
        credential_fields=_credential_fields(provider),
        credential_values=credential_values,
        proactive_notifications=definition.proactive_notifications,
        proactive_group_notifications=definition.proactive_group_notifications,
    )


def _add_guide(item: ChannelProviderResponse, config: ChannelConnectionsConfig, *, admin: bool = True) -> None:
    catalog = config._catalog
    if not catalog or item.provider not in catalog.offered or item.provider not in catalog.guides:
        return
    from app.channels.brand import channel_product, channel_provider
    from app.channels.service import get_channel_service

    service = get_channel_service()
    channel = service.get_channel(item.provider) if service and hasattr(service, "get_channel") else None
    product = channel_product()
    # Until the service has named the bot it goes by the product's name.
    bot = getattr(channel, "bot_name", None)
    values = {"product": product, "app": item.display_name, "provider": channel_provider(), "bot": bot if isinstance(bot, str) and bot else product}
    if admin:
        item.guide = catalog.guides[item.provider].render(values)
    if item.connectable:
        learned = getattr(channel, "link_values", None)
        if url := catalog.open_link(item.provider, learned if isinstance(learned, dict) else {}):
            item.open = url
        if find := catalog.find_text(item.provider, values):
            item.find = find


# The field a refusal reason is about.
_REASON_FIELDS = {"bot-token-refused": "bot_token", "app-token-refused": "app_token", "app-token-scope": "app_token"}


def _key_fault(code: str, fields: list[str], message: str) -> HTTPException:
    return HTTPException(status_code=400, detail={"code": code, "message": message, "params": {"fields": fields}})


def _start_failed(provider: str) -> str:
    return f"Failed to start {_binding_definition(provider).display_name} channel. Check the values and try again."


def _check_pasted_keys(config: ChannelConnectionsConfig, provider: str, values: dict[str, str], existing: dict[str, Any]) -> None:
    """Refuse keys that cannot be right, where the guide says how each begins.

    Nothing is sent to the service, and the answer names fields, never a value.
    """
    catalog = config._catalog
    if not catalog or provider not in catalog.offered or provider not in catalog.guides:
        return
    begins = {name: key.begins for name, key in catalog.guides[provider].page.keys.items() if key.begins}
    if not begins:
        return
    fields = _credential_fields(provider)
    keys, kept = {}, set()
    for field in fields:
        value = str(values.get(field.name) or "").strip()
        stored = str(existing.get(field.name) or "").strip()
        if field.type == "password" and value == _MASKED_CREDENTIAL_VALUE and stored:
            value = stored
            kept.add(field.name)
        elif field.type != "password" and value == stored:
            kept.add(field.name)  # Shown filled in, and left as it was.
        keys[field.name] = value
    if empty := [field.name for field in fields if field.required and not keys[field.name]]:
        labels = ", ".join(field.label for field in fields if field.name in empty)
        raise _key_fault("keys-missing", empty, f"Missing required channel configuration: {labels}")
    # A key that is kept was accepted before; only what was pasted is judged.
    wrong = [name for name in keys if name in begins and name not in kept and not keys[name].startswith(begins[name])]
    if not wrong:
        return
    looks = {name: next((other for other in begins if other != name and keys[name].startswith(begins[other])), None) for name in wrong}
    if len(wrong) == 2 and [looks[name] for name in wrong] == wrong[::-1] and keys[wrong[0]] != keys[wrong[1]]:
        raise _key_fault("keys-swapped", wrong, _start_failed(provider))
    if repeated := [name for name in wrong if looks[name] and keys[looks[name]] == keys[name]]:
        raise _key_fault("key-repeated", repeated, _start_failed(provider))
    raise _key_fault("key-wrong", wrong, _start_failed(provider))


def _required_runtime_values(
    provider: str,
    values: dict[str, str],
    existing_config: dict[str, Any] | None = None,
) -> dict[str, str]:
    fields = _credential_fields(provider)
    cleaned: dict[str, str] = {}
    missing: list[str] = []
    existing_config = existing_config or {}
    for field in fields:
        value = str(values.get(field.name) or "").strip()
        if field.type == "password" and value == _MASKED_CREDENTIAL_VALUE:
            existing_value = str(existing_config.get(field.name) or "").strip()
            if existing_value:
                cleaned[field.name] = existing_value
                continue
        if field.required and not value:
            missing.append(field.label)
        cleaned[field.name] = value
    if missing:
        raise HTTPException(status_code=400, detail=f"Missing required channel configuration: {', '.join(missing)}")
    return cleaned


async def _change_runtime_channel(
    request: Request,
    provider: str,
    runtime_config: dict[str, Any] | None,
    *,
    removal_repo: ChannelConnectionRepository | None = None,
    new_keys: Callable[[], Awaitable[None]] | None = None,
    save: Callable[[], Awaitable[None]] | None = None,
) -> dict[str, Any]:
    """Apply the change and commit it before releasing the provider lifecycle lock."""
    from app.channels.service import get_channel_service

    stored = False

    async def persist() -> None:
        nonlocal stored
        await _commit_runtime_channel_config(request, provider, runtime_config, removal_repo=removal_repo, new_keys=new_keys, save=save)
        stored = True

    service = get_channel_service()
    if service is None:
        await persist()
    elif runtime_config is None:
        if not await service.remove_channel(provider, persist=persist):
            raise HTTPException(status_code=400, detail=f"Failed to stop {_binding_definition(provider).display_name} channel. Try again.")
    else:
        from app.channels.base import ChannelNoConnection, ChannelRefused, ChannelUnavailable

        try:
            options = {"new_keys": True} if new_keys else {}
            if not await service.configure_channel(provider, runtime_config, persist=persist, **options):
                raise HTTPException(status_code=400, detail=_start_failed(provider))
        except ChannelRefused as exc:
            field = _REASON_FIELDS.get(exc.reason)
            raise _key_fault(exc.reason, [field] if field else [], _start_failed(provider)) from None
        except ChannelNoConnection:
            raise _key_fault("no-connection", [], _start_failed(provider)) from None
        except ChannelUnavailable:
            raise HTTPException(status_code=424, detail="Chat service unavailable during setup.") from None
    if not stored:
        raise RuntimeError("Channel service did not persist the runtime change")
    # Read back, so the response also reflects sibling providers saved meanwhile
    # (on this or another instance). Only after the service has taken the change:
    # a read that fails must not stop an app whose keys are already stored.
    return await _get_channels_config(request)


@router.get("/{provider:path}/picture")
async def channel_picture(provider: str, request: Request):
    from app.gateway.routers.connections import connection_caller

    await connection_caller(request)
    config = await _get_channel_connections_config(request)
    picture = config._catalog.pictures.get(provider) if config._catalog else None
    if not picture:
        raise HTTPException(404, "Picture not found")
    media, data = picture
    return Response(data, media_type=media, headers={"Cache-Control": "private, max-age=300", "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "default-src 'none'; sandbox", "Cross-Origin-Resource-Policy": "same-origin"})


async def _saved_apps(request):
    store = await _get_runtime_config_store(request)
    if isinstance(store, SqlChannelRuntimeConfigStore):
        return await asyncio.to_thread(store.configured_providers)
    return {name for name, row in (await asyncio.to_thread(store.load_all)).items() if not runtime_channel_disconnected(row)}


@router.get("/providers", response_model=ChannelProvidersResponse, response_model_exclude_unset=True)
async def get_channel_providers(request: Request) -> ChannelProvidersResponse:
    owner_user_id = _get_user_id(request)
    config = await _get_channel_connections_config(request)
    if not config.enabled:
        # A retained per-provider flag must not restart a globally disabled channel.
        return ChannelProvidersResponse(enabled=False, providers=[])
    channels_config = await _get_channels_config(request)
    try:
        repo = _get_repository(request, config)
    except HTTPException as exc:
        if exc.status_code != 503:
            raise
        repo = None
    connections = await repo.list_connections(owner_user_id, include_managed=False) if repo is not None else []
    # list_connections returns newest first, including the most recent inactive status.
    binding_statuses: dict[str, list[str]] = {}
    for connection in connections:
        binding_statuses.setdefault(connection["provider"], []).append(connection["status"])

    binding_providers = [name for name, definition in CHANNEL_DEFINITIONS.items() if definition.bind_mode is not None]
    enabled_providers = [name for name in binding_providers if config.provider_config(name).enabled]
    # Readiness reconciliation is independent per provider; run it
    # concurrently so one slow channel restart does not serialize the
    # whole /providers response.
    await asyncio.gather(
        *(_ensure_runtime_channel_ready_if_available(request, provider, channels_config) for provider in enabled_providers if _runtime_channel_configured(provider, channels_config)),
    )

    admin = await is_admin_user(request)
    counts = await repo.connected_counts() if repo and admin else {}
    catalogue = config._catalog
    saved = await _saved_apps(request) if catalogue and admin else set()
    if catalogue:
        ours = {key for key, states in binding_statuses.items() if "connected" in states}
        visible = set(enabled_providers) | ours | saved | set(counts)
        enabled_providers = [name for name in dict.fromkeys([*catalogue.days, *binding_providers]) if name in visible and name in binding_providers]
    states = await switches.current(repo.session_factory) if catalogue and repo else {}
    slack = await asyncio.to_thread(read_state, catalogue, await _get_runtime_config_store(request)) if catalogue else None
    providers: list[ChannelProviderResponse] = []
    not_set_up = False
    for provider in enabled_providers:
        item = _provider_response(config, channels_config, provider, binding_statuses.get(provider, ()))
        # The provider's app in use is still the company's to end when it is not offered any more.
        joined = provider == "slack" and slack is not None and slack.in_use
        if joined:
            item.configured = True
            if slack.reason:
                item.connectable = item.running = False
                item.connection_status = "not_connected"
        if catalogue:
            if not admin and not item.configured and provider not in ours:
                not_set_up = not_set_up or item.enabled
                continue
            state = states.get(provider)
            item.switched_on = item.configured and (state is None or state.switched_on)
            if state and not state.switched_on:
                _describe_pause(item)
                if "connected" in binding_statuses.get(provider, ()):
                    item.connection_status = "connected"
            if state and admin:
                item.switched_by = state.actor
                item.switched_at = state.changed_at
            item.withdrawn = not item.enabled and not joined
            item.picture_url = catalogue.urls.get(provider)
            if item.withdrawn:
                item.configured = provider in saved
            if admin:
                item.unverified = provider in catalogue.offered and not catalogue.days[provider]
        _add_guide(item, config, admin=admin)
        if admin and item.configured and item.switched_on and not item.running:
            if joined:
                _add_slack_reason(item, slack, states.get(provider), accounts=bool(counts.get(provider)))
            else:
                _add_reason(item)
        if admin and provider == "slack" and slack and (shared := slack.shared_app(catalogue, own_in_use=item.configured and not joined and not item.withdrawn)):
            item.shared_app = SharedChatAppResponse(**shared)
        if admin:
            item.connected_count = counts.get(provider, 0)
        else:
            hidden = {"reason", "shared_app", "credential_values", "credential_fields", "unavailable_reason", "connected_count", "unverified", "switched_by", "switched_at", "guide"}
            hidden.update(name for name in ("open", "find") if getattr(item, name) is None)
            item = ChannelProviderResponse.model_validate(item.model_dump(exclude=hidden))
        providers.append(item)
    return ChannelProvidersResponse(enabled=config.enabled, providers=providers, **({"not_set_up": True} if not_set_up else {}))


async def apps_in_use(app) -> dict[str, str]:
    """Display names by id of all enabled chat apps, including those the operator runs."""
    from app.channels.service import get_channel_service

    request = SimpleNamespace(app=app)
    config = await _get_channel_connections_config(request)
    found: dict[str, str] = {}
    if config.enabled:
        channels_config = await _get_channels_config(request)
        catalogue = config._catalog
        states = await switches.current(_get_repository(request, config).session_factory) if catalogue else {}
        slack = await asyncio.to_thread(read_state, catalogue, await _get_runtime_config_store(request)) if catalogue else None
        for name, definition in CHANNEL_DEFINITIONS.items():
            if definition.bind_mode is None or (state := states.get(name)) is not None and not state.switched_on:
                continue
            status, _ = _provider_status(config, channels_config, name)
            if status["enabled"] and status["configured"] or name == "slack" and slack is not None and slack.in_use:
                found[name] = definition.display_name
    service = get_channel_service()
    for name, state in (service.get_status().get("channels", {}) if service is not None else {}).items():
        definition = get_channel_definition(name)
        # GitHub is no chat app: it carries what is written to an issue.
        if definition is not None and name != "github" and state.get("running"):
            found.setdefault(name, definition.display_name)
    return found


def _add_reason(item: ChannelProviderResponse) -> None:
    from app.channels.service import get_channel_service

    ask = getattr(get_channel_service(), "not_running_reason", None)
    reason = ask(item.provider) if ask else None
    if isinstance(reason, str):
        item.reason = reason


def _add_slack_reason(item: ChannelProviderResponse, slack: SlackState, switch: switches.ChannelSwitch | None, *, accounts: bool) -> None:
    """Why the provider's app does not run. Its keys are nothing an administrator can check."""
    from app.channels.service import get_channel_service

    reason, item.unavailable_reason = slack.reason, None
    if reason is None and not item.connectable:
        # A line that is only just being opened is no news, in whichever process.
        begun = getattr(get_channel_service(), "running_since", None)
        changed = max(slack.changed_at, switch.changed_at.timestamp() if switch else 0)
        if time.time() - changed >= DOWN_SECONDS and not (isinstance(begun, float) and time.monotonic() - begun < DOWN_SECONDS):
            reason = "line-down"
    if reason:
        item.reason, item.unavailable_reason = reason, slack.text(reason, accounts=accounts)


def _describe_pause(item: ChannelProviderResponse) -> None:
    item.connectable = item.running = False
    if item.configured:
        item.unavailable_reason = None  # Not running is what was asked for; the keys are fine.


class ChannelSwitchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    switched_on: StrictBool


@router.put("/{provider}/switch")
async def switch_channel(provider: str, body: ChannelSwitchRequest, request: Request):
    from app.channels.service import get_channel_service

    actor = await require_admin_user(request, detail=_ADMIN_REQUIRED_DETAIL)
    config = await _get_channel_connections_config(request)
    if not config.enabled or not config._catalog or provider not in config._catalog.offered or provider == "telegram":
        raise HTTPException(404, "Unknown channel provider")
    repo = _get_repository(request, config)

    async def apply():
        try:
            # A stored row whose key was replaced holds nothing usable.
            if not _runtime_channel_configured(provider, await _get_channels_config(request)):
                raise switches.MissingConfiguration
            state = await switches.set_switch(repo.session_factory, provider, body.switched_on, str(actor.id), configured=True)
        except switches.MissingConfiguration:
            raise HTTPException(409, "Set up this channel before changing its availability.") from None
        if service := get_channel_service():
            try:
                await service.refresh_switch(provider)
            except Exception:
                # Stored already: this instance follows on its next read, as its peers do.
                logger.exception("Could not apply the switch of channel %s at once", provider)
        return {"switched_on": state is None or state.switched_on}

    return await await_drained(apply())


@router.get("/connections", response_model=ChannelConnectionsResponse)
async def get_channel_connections(request: Request) -> ChannelConnectionsResponse:
    config = await _get_channel_connections_config(request)
    if not config.enabled:
        return ChannelConnectionsResponse(connections=[])
    repo = _get_repository(request, config)
    rows = await repo.list_connections(_get_user_id(request), include_managed=False)
    connections = []
    for row in rows:
        if row.get("provider") == "wechat":
            # Old bindings stored this private routing token in metadata. New
            # workers keep it encrypted; never return legacy tokens to browsers.
            row = {**row, "metadata": {key: value for key, value in (row.get("metadata") or {}).items() if key != "context_token"}}
        connections.append(ChannelConnectionResponse(personal_binding=True, **row))
    return ChannelConnectionsResponse(connections=connections)


@router.delete("/connections/{connection_id}", status_code=204)
async def disconnect_channel_connection(connection_id: str, request: Request) -> Response:
    config = await _get_channel_connections_config(request)
    if not config.enabled:
        raise HTTPException(status_code=400, detail="Channel connections are disabled")

    repo = _get_repository(request, config)
    disconnected = await repo.disconnect_connection(
        connection_id=connection_id,
        owner_user_id=_get_user_id(request),
    )
    if not disconnected:
        raise HTTPException(status_code=404, detail="Channel connection not found")
    return Response(status_code=204)


@router.delete("/{provider}/runtime-config", response_model=ChannelProviderResponse, response_model_exclude={"shared_app"})
async def disconnect_channel_provider_runtime(provider: str, request: Request) -> ChannelProviderResponse:
    """Disable a shared channel after confirmation with X-HartMesh-Channel-Action: disable-for-everyone."""
    await require_admin_user(request, detail=_ADMIN_REQUIRED_DETAIL)
    # Older clients used this same endpoint for a personal Disconnect.
    # Reject that ambiguous request before stopping the bot or revoking codes.
    if request.headers.getlist("X-HartMesh-Channel-Action") != ["disable-for-everyone"]:
        raise HTTPException(status_code=409, detail="Reload Settings and confirm you want to turn off this channel for everyone.")
    if provider == "wechat":
        async with _get_wechat_qr_login(request).mutation():
            return await _disconnect_channel_provider_runtime(provider, request)
    return await _disconnect_channel_provider_runtime(provider, request)


async def _disconnect_channel_provider_runtime(provider: str, request: Request) -> ChannelProviderResponse:
    config = await _get_channel_connections_config(request)
    if not config.enabled:
        raise HTTPException(status_code=400, detail="Channel connections are disabled")

    provider_config = _provider_config(config, provider)
    if not provider_config.enabled and not config._catalog:
        raise HTTPException(status_code=400, detail="Channel provider is not enabled")

    try:
        repo = _get_repository(request, config)
    except HTTPException as exc:
        if exc.status_code != 503:
            raise
        repo = None

    if not provider_config.enabled and provider not in await _saved_apps(request) and not (repo and (await repo.connected_counts()).get(provider)):
        raise HTTPException(status_code=400, detail="Channel provider is not enabled")
    if provider == "slack" and config._catalog:
        # Decided again when it is stored; here so that the provider's app is not even stopped, offered or not.
        refuse_provider_app((await _get_channels_config(request)).get(provider))
    live_channels_config = await _change_runtime_channel(request, provider, None, removal_repo=repo)
    result = _provider_response(config, live_channels_config, provider)
    if config._catalog:
        result.switched_on = False
    _add_guide(result, config)
    return result


@router.post("/{provider}/connect", response_model=ChannelConnectResponse)
async def connect_channel_provider(provider: str, request: Request, response: Response, body: ChannelConnectRequest | None = None) -> ChannelConnectResponse:
    owner_user_id = _get_user_id(request)
    token_version = getattr(request.state.user, "token_version", None)
    source = getattr(request.state, "auth_source", None)
    if source == AUTH_SOURCE_INTERNAL:
        # Trusted channel callers carry an owner ID but no browser token.
        internal_owner = await SQLiteUserRepository(_get_repository(request).session_factory).get_user_by_id(owner_user_id)
        token_version = internal_owner.token_version if internal_owner else None
    # Capture before reading credentials (including Telegram's deep-link
    # username) or waiting for a transport. Even an identical save changes it.
    store = await _get_runtime_config_store(request)
    version = (await asyncio.to_thread(store.versions)).get(provider)
    config = await _get_channel_connections_config(request)
    channels_config = await _get_channels_config(request)
    if not config.enabled:
        raise HTTPException(status_code=400, detail="Channel connections are disabled")

    provider_config = _provider_config(config, provider)
    if config._catalog and (state := (await switches.current(_get_repository(request, config).session_factory)).get(provider)) and not state.switched_on:
        raise HTTPException(409, "This channel is paused.")
    if provider_config.enabled and _runtime_channel_configured(provider, channels_config):
        await _ensure_runtime_channel_ready_if_available(request, provider, channels_config)

    status, unavailable_reason = _provider_status(config, channels_config, provider)
    if not status["enabled"]:
        raise HTTPException(status_code=400, detail="Channel provider is not enabled")
    if unavailable_reason:
        raise HTTPException(status_code=400, detail=unavailable_reason)
    if not status["configured"]:
        raise HTTPException(status_code=400, detail="Channel provider is not configured")

    repo = _get_repository(request, config)
    group_name = body.group_name.strip() if body and body.group_name else ""
    definition = _binding_definition(provider)
    if group_name and not definition.proactive_group_notifications:
        raise HTTPException(status_code=422, detail="This channel does not support notification group names.")
    mode = await asyncio.to_thread(sign_on_only)

    async def validate_issuance(session: AsyncSession) -> int | None:
        current_version = await store.version_in_session(provider, session) if isinstance(store, SqlChannelRuntimeConfigStore) else (await asyncio.to_thread(store.versions)).get(provider)
        if config._catalog and (state := await session.get(switches.ChannelSwitchRow, provider)) and not state.switched_on:
            raise HTTPException(409, "This channel is paused.")
        if current_version != version:
            raise HTTPException(status_code=409, detail=_STALE_ISSUANCE)
        # Disable increments token_version before sweeping pending codes.
        # Hold the account until insert commits, so its sweep cannot miss a
        # winning insert. A re-enabled account still has the newer version.
        if source == AUTH_SOURCE_AUTH_DISABLED:
            return None
        user = await SQLiteUserRepository(repo.session_factory).get_user_for_update(session, owner_user_id)
        if user is None and (source is None or (source == AUTH_SOURCE_INTERNAL and token_version is None)):
            return None  # Standalone routers and unbound internal channels may have no account.
        if user is None or user.token_version != token_version or user.needs_setup or account_refusal(user, sign_on_only_mode=mode) is not None:
            raise HTTPException(status_code=409, detail=_STALE_ISSUANCE)
        return user.token_version

    code = await _create_state(
        repo,
        owner_user_id=owner_user_id,
        provider=provider,
        validate_issuance=validate_issuance,
        metadata={"notification_group_name": group_name} if group_name else None,
    )
    response.headers["Cache-Control"] = "no-store"
    return ChannelConnectResponse(
        provider=provider,
        mode=definition.bind_mode,
        url=_connect_url(config, provider, code),
        code=code,
        attempt_id=repo.hash_state(code),
        instruction=_connect_instruction(provider, code),
        expires_in=_STATE_TTL_SECONDS,
    )


@router.get("/{provider}/connect/{attempt_id}", response_model=ChannelConnectStatusResponse)
async def get_channel_connect_status(provider: str, attempt_id: str, request: Request, response: Response) -> ChannelConnectStatusResponse:
    owner_user_id = _get_user_id(request)
    config = await _get_channel_connections_config(request)
    response.headers["Cache-Control"] = "no-store"
    if not config.enabled:
        return ChannelConnectStatusResponse(connection_id=None)
    repo = _get_repository(request, config)
    connection_id = await repo.get_binding_connection_id(owner_user_id=owner_user_id, provider=provider, attempt_id=attempt_id, retain_result=True)
    return ChannelConnectStatusResponse(connection_id=connection_id)


@router.post("/{provider}/runtime-config", response_model=ChannelProviderResponse, response_model_exclude={"shared_app"})
async def configure_channel_provider_runtime(
    provider: str,
    body: ChannelRuntimeConfigRequest,
    request: Request,
) -> ChannelProviderResponse:
    await require_admin_user(request, detail=_ADMIN_REQUIRED_DETAIL)
    if provider == "wechat":
        async with _get_wechat_qr_login(request).mutation():
            return await _configure_channel_provider_runtime(provider, body, request)
    return await _configure_channel_provider_runtime(provider, body, request)


async def _configure_channel_provider_runtime(provider: str, body: ChannelRuntimeConfigRequest, request: Request) -> ChannelProviderResponse:
    config = await _get_channel_connections_config(request)
    if not config.enabled:
        raise HTTPException(status_code=400, detail="Channel connections are disabled")

    provider_config = _provider_config(config, provider)
    if not provider_config.enabled:
        raise HTTPException(status_code=400, detail="Channel provider is not enabled")

    if provider == "slack" and config._catalog and not config._catalog.own_offered(provider):
        raise Refusal("An app of your own is not offered for Slack on this installation, so nothing was changed.", reason="way-not-offered", status=409)
    channels_config = await _get_channels_config(request)
    existing = channels_config.get(provider)
    runtime_config, given = dict(existing) if isinstance(existing, dict) else {}, body.values
    if provider == "slack" and SlackApp.of(runtime_config).origin == "provider":
        # A field left as it was shown stands for the provider's token, and is no key of the company's.
        runtime_config, given = settings_of(runtime_config), {name: value for name, value in given.items() if value.strip() != _MASKED_CREDENTIAL_VALUE}
    _check_pasted_keys(config, provider, given, runtime_config)
    values = _required_runtime_values(provider, given, runtime_config)
    runtime_config["enabled"] = True

    # Persist the allowlisted form values, including the Telegram deep-link username.
    runtime_config.update(values)

    return await _apply_runtime_channel_config(request, config, provider, runtime_config, slack_in_play=provider == "slack" and provider_app_in_play(config._catalog, existing))


async def _commit_runtime_channel_config(
    request: Request,
    provider: str,
    runtime_config: dict[str, Any] | None,
    *,
    removal_repo: ChannelConnectionRepository | None = None,
    new_keys: Callable[[], Awaitable[None]] | None = None,
    save: Callable[[], Awaitable[None]] | None = None,
) -> None:
    """Persist one runtime config change, owned across cancellation.

    The write bumps the provider's version in a database store, which is how
    the instance holding the provider's leader lease learns about it.
    ``new_keys`` stores the credentials itself, together with the switch.
    ``save`` does so too, in place of either write, for one of two Slack apps.
    """

    async def _commit() -> None:
        store = await _get_runtime_config_store(request)
        if runtime_config is None:

            async def persist_removal(session: AsyncSession | None = None) -> None:
                # Telegram's switch is for the bots people connect, not for shared keys.
                if session is not None and provider != "telegram" and (state := await session.get(switches.ChannelSwitchRow, provider)):
                    await session.delete(state)
                if session is not None and isinstance(store, SqlChannelRuntimeConfigStore) and await store.disconnect_in_session(provider, session):
                    return
                await run_drained_write("Disconnect channel runtime config", store.set_provider_disconnected, (Refusal,), provider)

            if removal_repo is None:
                await persist_removal()
            else:
                # Revoke first, and keep issuance fenced until the store change
                # is visible. On the shared database both writes commit together.
                await removal_repo.disconnect_provider_connections(provider=provider, persist_removal=persist_removal)
        elif write := save or new_keys:
            await write()
        else:
            await run_drained_write("Save channel runtime config", store.set_provider_config, (), provider, runtime_config)

    await await_drained(_commit())


async def _new_keys_writer(request: Request, config: ChannelConnectionsConfig, provider: str, runtime_config: dict[str, Any]) -> Callable[[], Awaitable[None]] | None:
    """How to save keys for an app that has none that work now, or ``None`` when its switch keeps its meaning.

    The keys and "switched on" by this administrator are one transaction. If
    somebody else changed the app in the meantime, only the keys are saved.
    """
    if not config._catalog or provider not in config._catalog.offered or provider == "telegram":
        return None
    store = await _get_runtime_config_store(request)
    version = (await asyncio.to_thread(store.versions)).get(provider)
    if _runtime_channel_configured(provider, await _get_channels_config(request)):
        return None
    sessions = _get_repository(request, config).session_factory
    actor = _get_user_id(request)

    async def write() -> None:
        async with sessions.begin() as session:
            await switches.lock_app(session, provider)
            current_version = await store.version_in_session(provider, session) if isinstance(store, SqlChannelRuntimeConfigStore) else (await asyncio.to_thread(store.versions)).get(provider)
            if current_version == version:
                await switches.switch_on_with_new_keys(session, provider, actor)
            if not isinstance(store, SqlChannelRuntimeConfigStore) or not await store.save_in_session(provider, runtime_config, session):
                await run_drained_write("Save channel runtime config", store.set_provider_config, (), provider, runtime_config)

    return write


async def _own_slack_writer(request: Request, provider: str, runtime_config: dict[str, Any]) -> Callable[[], Awaitable[None]] | None:
    """How to save the company's own Slack keys where the provider's app is offered or in use."""
    store = await _get_runtime_config_store(request)
    if not isinstance(store, SqlChannelRuntimeConfigStore):
        return None
    from app.channels.slack_app_changes import save_own

    configured = ((await asyncio.to_thread(_get_app_config)).model_extra or {}).get("channels") or {}
    actor = _get_user_id(request)

    async def write() -> None:
        await run_drained_write("Save channel runtime config", save_own, (Refusal,), store, runtime_config, actor, configured=configured.get(provider))

    return write


async def _apply_runtime_channel_config(request: Request, config: ChannelConnectionsConfig, provider: str, runtime_config: dict[str, Any], *, slack_in_play: bool = False) -> ChannelProviderResponse:
    # Refuse before starting anything: a transport started on credentials the
    # store then cannot persist would run on settings nobody can see.
    if not (await _get_runtime_config_store(request)).can_store_credentials:
        raise HTTPException(
            status_code=503,
            detail="Channel credentials cannot be stored: the credentials encryption key (DEER_FLOW_CREDENTIALS_KEY) is unavailable. Check the Gateway logs, or configure the channel in config.yaml.",
        )
    new_keys = await _new_keys_writer(request, config, provider, runtime_config)
    save = await _own_slack_writer(request, provider, runtime_config) if slack_in_play else None
    live_channels_config = await _change_runtime_channel(request, provider, runtime_config, new_keys=new_keys, save=save)
    result = _provider_response(config, live_channels_config, provider)
    if config._catalog:
        state = (await switches.current(_get_repository(request, config).session_factory)).get(provider)
        if state:
            result.switched_on = state.switched_on
            result.switched_by = state.actor
            result.switched_at = state.changed_at
            if not state.switched_on:
                _describe_pause(result)
    _add_guide(result, config)
    return result


def _get_wechat_qr_login(request: Request) -> WechatQRLogin:
    manager = getattr(request.app.state, "wechat_qr_login", None)
    if manager is None:
        manager = WechatQRLogin()
        request.app.state.wechat_qr_login = manager
    return manager


async def _require_wechat_qr_login(request: Request) -> ChannelConnectionsConfig:
    await require_admin_user(request, detail=_ADMIN_REQUIRED_DETAIL)
    config = await _get_channel_connections_config(request)
    if not config.enabled or not config.wechat.enabled:
        raise HTTPException(status_code=400, detail="WeChat channel connections are disabled")
    # QR sessions and mutation locks live in one process. Reject every QR route
    # before session access when requests could land on different workers.
    # WEB_CONCURRENCY is Uvicorn's fallback when no worker count is supplied.
    # A blank value means "unset", as the compose command's ${GATEWAY_WORKERS:-1} treats it.
    try:
        workers = int(os.environ.get("GATEWAY_WORKERS") or os.environ.get("WEB_CONCURRENCY") or "1")
    except ValueError:
        workers = 0
    # Kubernetes replicas run one worker each; they declare their peers instead.
    if workers != 1 or multi_instance_declaration(await asyncio.to_thread(_get_app_config)) is not None:
        raise HTTPException(
            status_code=503,
            detail=(
                "WeChat QR login requires a single Gateway worker. Set GATEWAY_WORKERS=1 (or WEB_CONCURRENCY=1 when using Uvicorn directly), "
                "run one Gateway instance without deployment.multi_instance / DEER_FLOW_MULTI_INSTANCE, or enter a bot token manually."
            ),
        )
    return config


@router.post("/wechat/qr-login", response_model=WechatQRLoginResponse)
async def start_wechat_qr_login(request: Request, response: Response) -> dict[str, Any]:
    await _require_wechat_qr_login(request)
    channels = await _get_channels_config(request)
    response.headers["Cache-Control"] = "no-store"
    try:
        return await _get_wechat_qr_login(request).start(str(_get_user_id(request)), channels.get("wechat") or {})
    except QRLoginError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from None


@router.post("/wechat/qr-login/{session_id}/poll", response_model=WechatQRLoginResponse)
async def poll_wechat_qr_login(session_id: str, request: Request, response: Response, body: WechatQRLoginPollRequest | None = None) -> dict[str, Any]:
    config = await _require_wechat_qr_login(request)
    response.headers["Cache-Control"] = "no-store"

    async def apply(credentials: dict[str, str]) -> dict[str, Any]:
        channels = await _get_channels_config(request)
        runtime_config = dict(channels.get("wechat") or {})
        runtime_config.update(credentials)
        runtime_config["enabled"] = True
        provider = await _apply_runtime_channel_config(request, config, "wechat", runtime_config)
        return provider.model_dump()

    try:
        return await _get_wechat_qr_login(request).poll(str(_get_user_id(request)), session_id, apply, verify_code=body.verify_code if body else None)
    except QRLoginError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from None


@router.delete("/wechat/qr-login/{session_id}", status_code=204)
async def cancel_wechat_qr_login(session_id: str, request: Request) -> Response:
    await _require_wechat_qr_login(request)
    try:
        await _get_wechat_qr_login(request).cancel(str(_get_user_id(request)), session_id)
    except QRLoginError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from None
    return Response(status_code=204, headers={"Cache-Control": "no-store"})
