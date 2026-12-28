"""Authentication endpoints."""

import asyncio
import logging
import os
import re
import socket
import time
import urllib.parse
from ipaddress import ip_address, ip_network

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request, Response, status
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy.exc import SQLAlchemyError
from starlette.responses import RedirectResponse

from app.gateway.auth import (
    UserResponse,
    create_access_token,
    people_page,
)
from app.gateway.auth.config import get_auth_config
from app.gateway.auth.errors import AuthErrorCode, AuthErrorResponse
from app.gateway.auth.login_throttle import (
    LoginThrottleUnavailable,
    ThrottlePolicy,
    account_key,
    close_login_throttle_store,
    get_login_throttle_store,
    normalize_account,
    one_try_at_a_time,
    views_as_payload,
)
from app.gateway.auth.mode import require_live_account, sign_on_only, sign_on_required
from app.gateway.auth.oidc import OIDCError, OIDCService
from app.gateway.auth.oidc_state import (
    OIDCStatePayload,
    compute_code_challenge,
    delete_state_cookie,
    generate_code_verifier,
    generate_nonce,
    generate_oidc_state,
    get_state_cookie,
    set_state_cookie,
)
from app.gateway.auth.password import equalize_password_timing
from app.gateway.auth.pat import PAT_MAX_NAME_LENGTH
from app.gateway.auth.people import UserIdentifier, lookup_people
from app.gateway.auth.repositories.sqlite import NoSeatLeft
from app.gateway.auth.session_cookie import ACCESS_TOKEN_COOKIE_NAME, SESSION_PERSISTENCE_COOKIE_NAME, set_session_cookie
from app.gateway.auth.session_cookie_state import SKIP_AUTH_CSRF_COOKIE_STATE_ATTR
from app.gateway.auth.user_provisioning import get_or_provision_oidc_user
from app.gateway.csrf_middleware import CSRF_COOKIE_NAME, _request_origin, auth_csrf_cookie_settings, generate_csrf_token, is_secure_request
from app.gateway.deps import get_current_user_from_request, get_local_provider, require_admin_user
from app.gateway.open_streams import session_replaced
from app.gateway.storable_text import storable_text
from app.gateway.storage_spaces import assign_created_account
from app.gateway.utils import constant_time_equals, sanitize_log_param
from deerflow.config.auth_config import OIDCAuthConfig, OIDCProviderConfig

logger = logging.getLogger(__name__)


def _no_seats_error(exc: NoSeatLeft, code: int) -> HTTPException:
    return HTTPException(code, AuthErrorResponse(code=AuthErrorCode.NO_SEATS_LEFT, message=str(exc)).model_dump())


router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

_LOCKOUT_ADMIN_DETAIL = "Admin role required to manage login lockouts"


# ── Request/Response Models ──────────────────────────────────────────────


class LoginResponse(BaseModel):
    """Response model for login — token only lives in HttpOnly cookie."""

    expires_in: int  # seconds
    needs_setup: bool = False


# Top common-password blocklist. Drawn from the public SecLists "10k worst
# passwords" set, lowercased + length>=8 only (shorter ones already fail
# the min_length check). Kept tight on purpose: this is the **lower bound**
# defense, not a full HIBP / passlib check, and runs in-process per request.
_COMMON_PASSWORDS: frozenset[str] = frozenset(
    {
        "password",
        "password1",
        "password12",
        "password123",
        "password1234",
        "12345678",
        "123456789",
        "1234567890",
        "qwerty12",
        "qwertyui",
        "qwerty123",
        "abc12345",
        "abcd1234",
        "iloveyou",
        "letmein1",
        "welcome1",
        "welcome123",
        "admin123",
        "administrator",
        "passw0rd",
        "p@ssw0rd",
        "monkey12",
        "trustno1",
        "sunshine",
        "princess",
        "football",
        "baseball",
        "superman",
        "batman123",
        "starwars",
        "dragon123",
        "master123",
        "shadow12",
        "michael1",
        "jennifer",
        "computer",
    }
)


def _password_is_common(password: str) -> bool:
    """Case-insensitive blocklist check.

    Lowercases the input so trivial mutations like ``Password`` /
    ``PASSWORD`` are also rejected. Does not normalize digit substitutions
    (``p@ssw0rd`` is included as a literal entry instead) — keeping the
    rule cheap and predictable.
    """
    return password.lower() in _COMMON_PASSWORDS


def _validate_strong_password(value: str) -> str:
    """Pydantic field-validator body shared by Register + ChangePassword.

    Constraint = function, not type-level mixin. The two request models
    have no "is-a" relationship; they only share the password-strength
    rule. Lifting it into a free function lets each model bind it via
    ``@field_validator(field_name)`` without inheritance gymnastics.
    """
    if _password_is_common(value):
        raise ValueError("Password is too common; choose a stronger password.")
    return value


class RegisterRequest(BaseModel):
    """Request model for user registration."""

    email: EmailStr
    password: str = Field(..., min_length=8)
    remember_me: bool = True

    _strong_password = field_validator("password")(classmethod(lambda cls, v: _validate_strong_password(v)))


class ChangePasswordRequest(BaseModel):
    """Request model for password change (also handles setup flow)."""

    current_password: str
    new_password: str = Field(..., min_length=8)
    new_email: EmailStr | None = None
    remember_me: bool | None = None

    _strong_password = field_validator("new_password")(classmethod(lambda cls, v: _validate_strong_password(v)))


class MessageResponse(BaseModel):
    """Generic message response."""

    message: str


# ── Helpers ───────────────────────────────────────────────────────────────


def _set_session_cookie(response: Response, token: str, request: Request, *, remember_me: bool | None = None) -> None:
    """Set the access_token HttpOnly cookie on the response."""
    set_session_cookie(response, request, token, remember_me=remember_me)


# ── Login throttling ─────────────────────────────────────────────────────
# Two limits, and the important one is keyed on the **account**:
#
#   * ``auth.local.account_max_attempts`` failures against one submitted email
#     address lock that address for ``auth.local.account_lockout_seconds``.
#     Keying this on the client address (as it was until this change) locked a
#     whole company out of its own deployment: every member of a five-to-twenty
#     person office shares one NAT address, and with no ``AUTH_TRUSTED_PROXIES``
#     set they shared the reverse proxy's container address instead, remote
#     staff included. The account is what an attacker guesses; the building is
#     not.
#   * A much looser per-source guard still catches untargeted spraying across
#     many accounts from one address, which the per-account limit cannot see.
#
# Both live in ``app.gateway.auth.login_throttle``; the store is per process by
# default and shared through Redis when ``auth.local.lockout_store: redis``,
# which is what lets an administrator's unlock outlive a rollout. A store
# outage fails this path closed (503).
#
# Policy is read live per login (matching ``_local_registration_enabled``), so
# a config reload applies to the next attempt without a Gateway restart, and
# resolution runs off the event loop because ``get_app_config`` re-hashes
# config.yaml on every call and this endpoint is unauthenticated.


# The client address is still resolved, for the per-source spray guard only.
# ``AUTH_TRUSTED_PROXIES`` keeps its exact meaning and remains worth setting:
# without it every request carries the reverse proxy's address, and the spray
# guard then sees one source for the whole world. It no longer decides whether
# a company can log in, because the lock that matters is keyed on the account.


# Hostname entries (e.g. the compose service ``nginx``) are re-resolved at most
# this often: a restarted proxy container comes back on a new address, and
# nginx's own resolver uses the same validity (docker/nginx/nginx.conf).
_TRUSTED_PROXY_HOST_TTL_SECONDS = 10.0
_HOSTNAME_LABEL = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?")
# hostname -> (monotonic expiry, resolved addresses). Failed lookups are cached
# as an empty set too, so unauthenticated requests cannot drive a lookup storm.
_trusted_proxy_host_cache: dict[str, tuple[float, frozenset]] = {}
# hostname -> the lookup in progress. Concurrent cache misses (a burst of
# setup-status / login requests when the entry expires) join it, so a refresh
# costs one resolver call however many requests arrive while DNS is slow.
_trusted_proxy_host_inflight: dict[str, asyncio.Task[frozenset]] = {}


def _is_hostname(entry: str) -> bool:
    """RFC 1123 hostname whose last label is not numeric (so ``10.0.0`` is not one)."""
    labels = entry.split(".")
    return len(entry) <= 253 and all(_HOSTNAME_LABEL.fullmatch(label) for label in labels) and not labels[-1].isdigit()


def _trusted_proxies() -> tuple[list, list[str]]:
    """Parse ``AUTH_TRUSTED_PROXIES`` into (ip_network objects, hostnames).

    Comma-separated CIDR, single-IP or hostname entries. Empty / unset = no
    proxy is trusted (direct mode). A hostname stands for every address it
    resolves to, so a proxy without a fixed address (the compose ``nginx``
    service) can still be named. Invalid entries are skipped with a logger
    warning. The variable is read live so env-var overrides take effect
    immediately and tests can ``monkeypatch.setenv``; only the addresses a
    hostname resolves to are cached (``_trusted_proxy_host_addresses``).
    """
    raw = os.getenv("AUTH_TRUSTED_PROXIES", "").strip()
    if not raw:
        return [], []
    nets = []
    hostnames = []
    for entry in raw.split(","):
        entry = entry.strip()
        if not entry:
            continue
        try:
            nets.append(ip_network(entry, strict=False))
        except ValueError:
            if _is_hostname(entry):
                hostnames.append(entry)
            else:
                logger.warning("AUTH_TRUSTED_PROXIES: ignoring invalid entry %r", entry)
    return nets, hostnames


async def _resolve_trusted_proxy_host(hostname: str) -> frozenset:
    """Resolve ``hostname`` in the loop's executor and cache the result (or the failure)."""
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(hostname, None, type=socket.SOCK_STREAM)
        addresses = frozenset(ip_address(info[4][0]) for info in infos)
    except (OSError, ValueError) as exc:
        logger.warning("AUTH_TRUSTED_PROXIES: could not resolve %r (%s); not trusting it for %.0fs", hostname, exc, _TRUSTED_PROXY_HOST_TTL_SECONDS)
        addresses = frozenset()
    _trusted_proxy_host_cache[hostname] = (time.monotonic() + _TRUSTED_PROXY_HOST_TTL_SECONDS, addresses)
    return addresses


async def _trusted_proxy_host_addresses(hostname: str) -> frozenset:
    """Addresses ``hostname`` resolves to, cached for ``_TRUSTED_PROXY_HOST_TTL_SECONDS``.

    The lookup runs in the loop's executor (``getaddrinfo`` blocks). A failed
    lookup trusts nothing until the entry expires, which is the direct-mode
    behavior, not an error for the request. One lookup per hostname runs at a
    time: the cache check and the in-flight registration happen without a
    yield in between, and later callers join that task. Callers wait through
    ``asyncio.shield``, so one cancelled request (a client disconnect) cannot
    cancel the lookup the others joined; the task caches its own result, so
    it is kept even if every caller went away.
    """
    cached = _trusted_proxy_host_cache.get(hostname)
    if cached is not None and time.monotonic() < cached[0]:
        return cached[1]
    task = _trusted_proxy_host_inflight.get(hostname)
    if task is None:
        task = asyncio.get_running_loop().create_task(_resolve_trusted_proxy_host(hostname))
        _trusted_proxy_host_inflight[hostname] = task

        def _release(done: asyncio.Task[frozenset]) -> None:
            if _trusted_proxy_host_inflight.get(hostname) is done:
                del _trusted_proxy_host_inflight[hostname]

        task.add_done_callback(_release)
    return await asyncio.shield(task)


async def _is_trusted_proxy(peer_ip) -> bool:
    nets, hostnames = _trusted_proxies()
    if any(peer_ip in net for net in nets):
        return True
    for hostname in hostnames:
        if peer_ip in await _trusted_proxy_host_addresses(hostname):
            return True
    return False


async def _get_client_ip(request: Request) -> str:
    """Extract the real client IP for rate limiting.

    Trust model:

    - The TCP peer (``request.client.host``) is always the baseline. It is
      whatever the kernel reports as the connecting socket — unforgeable
      by the client itself.
    - ``X-Real-IP`` is **only** honored if the TCP peer is in the
      ``AUTH_TRUSTED_PROXIES`` allowlist (set via env var, comma-separated
      CIDR, single IPs or hostnames). When set, the gateway is assumed to be
      behind a reverse proxy (nginx, Cloudflare, ALB, …) that overwrites
      ``X-Real-IP`` with the original client address. The compose files
      name their bundled ``nginx`` service here by default.
    - With no ``AUTH_TRUSTED_PROXIES`` set, ``X-Real-IP`` is silently
      ignored — closing the bypass where any client could rotate the
      header to dodge per-IP rate limits in dev / direct-gateway mode.

    ``X-Forwarded-For`` is intentionally NOT used because it is naturally
    client-controlled at the *first* hop and the trust chain is harder to
    audit per-request. A request without ``X-Real-IP`` never resolves a
    hostname entry.
    """
    peer_host = request.client.host if request.client else None
    real_ip = request.headers.get("x-real-ip", "").strip()

    if peer_host and real_ip:
        try:
            peer_ip = ip_address(peer_host)
        except ValueError:
            # peer_host wasn't a parseable IP (e.g. "unknown") — fall through
            peer_ip = None
        if peer_ip is not None and await _is_trusted_proxy(peer_ip):
            return real_ip

    return peer_host or "unknown"


def _login_local_config():
    """The live ``auth.local`` config, or the model defaults without a file.

    Only ``FileNotFoundError`` falls back: ``config.yaml`` is absent in
    bare-app contexts that never load one (tests build the Gateway without it),
    and the throttle must keep working there. A malformed config propagates,
    like every other config consumer, so an operator who tightened the policy
    never silently gets the more permissive defaults.
    """
    from deerflow.config.app_config import get_app_config
    from deerflow.config.auth_config import LocalAuthConfig

    try:
        return get_app_config().auth.local
    except FileNotFoundError:
        return LocalAuthConfig()


def _login_throttle_policy() -> ThrottlePolicy:
    """Resolve the live throttle policy (blocking; call via ``to_thread``)."""
    return ThrottlePolicy.from_local_config(_login_local_config())


def _throttle_store(request: Request):
    """The process-wide throttle store, keyed to the live configuration."""
    return get_login_throttle_store(
        _login_local_config(),
        tenant_namespace=getattr(request.app.state, "redis_tenant_namespace", None),
    )


async def _resolve_throttle(request: Request) -> tuple[ThrottlePolicy, object]:
    """Resolve policy and store together, off the event loop."""
    return await asyncio.to_thread(lambda: (_login_throttle_policy(), _throttle_store(request)))


async def _count_wrong_password(store, policy: ThrottlePolicy, *, source: str, account: str) -> None:
    """Count one wrong password against the account and its source, and say when that locks either."""
    locked_now = await store.record_account_failure(account, policy)
    source_locked_now = await store.record_source_failure(source, account, policy)
    if locked_now:
        logger.warning(
            "Login lockout: account %s locked after %d failed attempts for %.0fs (last source %s)",
            account,
            policy.account_max_attempts,
            policy.account_lockout_seconds,
            source,
        )
    if source_locked_now:
        logger.warning(
            "Login lockout: source %s locked for %.0fs after spraying within %.0fs (limits: %d accounts, %d failures)",
            source,
            policy.source_lockout_seconds,
            policy.source_window_seconds,
            policy.source_max_distinct_accounts,
            policy.source_max_failures,
        )


_STORE_UNAVAILABLE_DETAIL = "Login is temporarily unavailable. Try again shortly."


def _store_unavailable() -> HTTPException:
    """Fail closed: no counter, no login.

    Failing open would hand an attacker unlimited guesses during exactly the
    window nobody is watching. The response says nothing about any account, so
    it leaks nothing an unauthenticated caller could enumerate with.
    """
    return HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=_STORE_UNAVAILABLE_DETAIL)


def _source_locked_error() -> HTTPException:
    """The per-source spray guard tripped. Not account-specific, so it may say so."""
    return HTTPException(status_code=429, detail="Too many login attempts. Try again later.")


def _invalid_credentials_error() -> HTTPException:
    """One response for a wrong password, an unknown account and a locked one.

    A locked account must be indistinguishable from an account that does not
    exist, or the lockout becomes an account-enumeration oracle: an attacker
    would learn which addresses are real by watching which ones lock. The
    caller pairs this with an equal-cost password verification so the timing
    matches too.
    """
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=AuthErrorResponse(code=AuthErrorCode.INVALID_CREDENTIALS, message="Incorrect email or password").model_dump(),
    )


# ── Endpoints ─────────────────────────────────────────────────────────────


@router.post("/login/local", response_model=LoginResponse)
async def login_local(
    request: Request,
    response: Response,
    form_data: OAuth2PasswordRequestForm = Depends(),
    remember_me: bool = Form(default=True),
):
    """Local email/password login."""
    if await asyncio.to_thread(sign_on_only):
        # Before the throttle store and before any account is read: the
        # answer is the mode, not the credentials. Off the loop like the
        # throttle policy read below, for the same reason.
        raise sign_on_required()
    client_ip = await _get_client_ip(request)
    account = normalize_account(form_data.username)
    policy, store = await _resolve_throttle(request)

    try:
        if await store.source_locked(client_ip, policy):
            raise _source_locked_error()
        async with one_try_at_a_time(account_key(account)):
            account_locked = await store.account_locked(account, policy)
            user = None if account_locked else await get_local_provider().authenticate({"email": form_data.username, "password": form_data.password})
            if user is None and not account_locked:
                await _count_wrong_password(store, policy, source=client_ip, account=account)
    except LoginThrottleUnavailable:
        raise _store_unavailable() from None

    if account_locked:
        # Do not verify the password: that is what the lock is for. Burn one
        # equivalent verification anyway so a locked account cannot be told
        # from an unknown one by response time, then answer exactly as a wrong
        # password does. The attempt still counts against the source guard —
        # hammering a locked account is volume from that address.
        await equalize_password_timing()
        try:
            await store.record_source_failure(client_ip, account, policy)
        except LoginThrottleUnavailable:
            raise _store_unavailable() from None
        raise _invalid_credentials_error()

    if user is None:
        raise _invalid_credentials_error()

    # Setup-pending accounts may sign in to choose their password. Disabled or
    # released accounts must be refused before any new cookie is issued.
    await asyncio.to_thread(require_live_account, user, completing_setup=True)
    try:
        await store.clear_account(account)
    except LoginThrottleUnavailable:
        # The credentials were correct and the session is about to be issued;
        # a store that failed on the way out must not turn a good login into an
        # error. The counter expires on its own.
        logger.warning("Could not clear the login failure counter for %s: throttle store unavailable", account)
    # Recorded before the session is given. Whoever is known to have signed in
    # before gets in without the record too.
    try:
        recorded = await get_local_provider().record_local_sign_in(user)
    except (SQLAlchemyError, OSError) as exc:
        try:
            stored = await get_local_provider().let_in_unrecorded(user, exc)
        except (SQLAlchemyError, OSError):
            stored = None
        if stored is None:
            raise _store_unavailable() from None
        await asyncio.to_thread(require_live_account, stored, completing_setup=True)
        recorded = stored.token_version == user.token_version
    if not recorded:
        # Turned off, deleted or given another password since it was read.
        current = await get_local_provider().get_user(str(user.id))
        if current is not None:
            await asyncio.to_thread(require_live_account, current, completing_setup=True)
        raise _invalid_credentials_error()
    token = create_access_token(str(user.id), token_version=user.token_version)
    _set_session_cookie(response, token, request, remember_me=remember_me)

    return LoginResponse(
        expires_in=get_auth_config().token_expiry_days * 24 * 3600,
        needs_setup=user.needs_setup,
    )


def _local_registration_enabled() -> bool:
    """Whether visitors may self-register a local account.

    Local registration bypasses the OIDC provisioning policy entirely
    (allowed_email_domains, require_verified_email, auto_create_users are only
    enforced in the SSO callback), so SSO-provisioned deployments need a way to
    close this path.

    ``config.yaml`` is absent in bare-app contexts that never load it (tests build the
    gateway without one). Registration was unconditionally open before this gate existed,
    so an absent config file falls back to that same default rather than turning these two
    endpoints into a hard dependency on the file. Only ``FileNotFoundError`` is caught:
    a malformed config must not silently re-open a closed deployment, so it propagates.

    ``/register`` reads this fresh on every request (``get_app_config`` reloads on file
    change); ``/setup-status`` may serve it up to 60s stale via its per-IP result cache.
    The one reading lives in ``app.gateway.auth.mode``, which ``/health`` shares.
    Both are unauthenticated and ``get_app_config`` stats and re-hashes the config
    files on every call, so they run this through ``asyncio.to_thread``.
    """
    from app.gateway.auth.mode import local_registration_open

    return local_registration_open()


@router.post("/register", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
async def register(request: Request, response: Response, body: RegisterRequest):
    """Register a new user account (always 'user' role).

    The first admin is created explicitly through /initialize. This endpoint creates regular users.
    Auto-login by setting the session cookie.

    Returns 403 when ``auth.local.allow_registration`` is false, and in
    sign-on-only mode, where a local account is no way in at all.
    """
    if await asyncio.to_thread(sign_on_only):
        raise sign_on_required()
    if not await asyncio.to_thread(_local_registration_enabled):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=AuthErrorResponse(code=AuthErrorCode.REGISTRATION_DISABLED, message="Self-registration is disabled on this deployment").model_dump(),
        )

    try:
        user = await get_local_provider().create_user(email=body.email, password=body.password, system_role="user", signing_in=True)
    except NoSeatLeft as exc:
        raise _no_seats_error(exc, status.HTTP_403_FORBIDDEN) from None
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=AuthErrorResponse(code=AuthErrorCode.EMAIL_ALREADY_EXISTS, message="Email already registered").model_dump(),
        )
    except (SQLAlchemyError, OSError) as exc:
        logger.error("A registration was refused: it could not be stored (%s)", type(exc).__name__)
        raise _store_unavailable() from None

    await assign_created_account(request.app, user)
    token = create_access_token(str(user.id), token_version=user.token_version)
    _set_session_cookie(response, token, request, remember_me=body.remember_me)

    return UserResponse(id=str(user.id), email=user.email, system_role=user.system_role, oauth_provider=user.oauth_provider)


@router.post("/logout", response_model=MessageResponse)
async def logout(request: Request, response: Response):
    """Logout current user by clearing the cookie."""
    is_https = is_secure_request(request)
    response.delete_cookie(key=ACCESS_TOKEN_COOKIE_NAME, secure=is_https, samesite="lax")
    response.delete_cookie(key=CSRF_COOKIE_NAME, secure=is_https, samesite="strict")
    response.delete_cookie(key=SESSION_PERSISTENCE_COOKIE_NAME, secure=is_https, samesite="lax")
    setattr(request.state, SKIP_AUTH_CSRF_COOKIE_STATE_ATTR, True)
    return MessageResponse(message="Successfully logged out")


@router.post("/change-password", response_model=MessageResponse)
async def change_password(request: Request, response: Response, body: ChangePasswordRequest):
    """Change password for the currently authenticated user.

    Also handles the first-boot setup flow:
    - If new_email is provided, updates email (checks uniqueness)
    - If user.needs_setup is True and new_email is given, clears needs_setup
    - Always increments token_version to invalidate old sessions
    - Re-issues session cookie with new token_version
    """
    from app.gateway.auth.own_password import WRONG, confirm_own_password
    from app.gateway.auth.password import hash_password_async
    from app.gateway.auth_disabled import AUTH_SOURCE_AUTH_DISABLED, AUTH_SOURCE_PAT

    if sign_on_only():
        # A local password opens nothing here, so neither does changing one --
        # including the first-boot setup flow this route also completes.
        # 401 rather than 403: the caller's session, if any, belongs to an
        # account this mode does not honour, and the page should send them
        # to the provider's sign-in.
        raise sign_on_required(401)
    user = await get_current_user_from_request(request)

    if getattr(request.state, "auth_source", None) in {AUTH_SOURCE_PAT, AUTH_SOURCE_AUTH_DISABLED}:
        # PAT-authenticated callers must not alter auth state (#4849 point 6);
        # auth-disabled mode has no passwords to change.
        if getattr(request.state, "auth_source", None) == AUTH_SOURCE_PAT:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Password changes require interactive session authentication",
            )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=AuthErrorResponse(
                code=AuthErrorCode.INVALID_CREDENTIALS,
                message="Password changes are not available when DEER_FLOW_AUTH_DISABLED=1.",
            ).model_dump(),
        )

    if user.password_hash is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=AuthErrorResponse(code=AuthErrorCode.INVALID_CREDENTIALS, message="OAuth users cannot change password").model_dump())

    try:
        verified = await confirm_own_password(request, user, body.current_password)
    except HTTPException as refused:
        if refused.detail["code"] != WRONG:
            raise
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=AuthErrorResponse(code=AuthErrorCode.INVALID_CREDENTIALS, message="Current password is incorrect").model_dump()) from None
    if verified is None:
        # The deployment became sign-on only since the question above.
        raise sign_on_required(401)

    provider = get_local_provider()

    # Update email if provided
    if body.new_email is not None:
        existing = await provider.get_user_by_email(body.new_email)
        if existing and str(existing.id) != str(user.id):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=AuthErrorResponse(code=AuthErrorCode.EMAIL_ALREADY_EXISTS, message="Email already in use").model_dump())
    new_hash = await hash_password_async(body.new_password)
    # This browser gets a new session below, so the answers it is reading go on; those of every other session end.
    with session_replaced(request.cookies.get("access_token"), user.token_version + 1) as replaced:
        try:
            updated = await provider.replace_password(user, new_hash, new_email=body.new_email)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=AuthErrorResponse(code=AuthErrorCode.EMAIL_ALREADY_EXISTS, message="Email already in use").model_dump()) from exc
        if updated is None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=AuthErrorResponse(code=AuthErrorCode.INVALID_CREDENTIALS, message="Credentials changed during this request. Sign in again before retrying.").model_dump())
        # Re-issue cookie with new token_version
        token = create_access_token(str(updated.id), token_version=updated.token_version)
        replaced(token)
    _set_session_cookie(response, token, request, remember_me=body.remember_me)
    _set_csrf_cookie(response, request)

    return MessageResponse(message="Password changed successfully")


@router.get("/me", response_model=UserResponse)
async def get_me(request: Request):
    """Get current authenticated user info, including effective permissions."""
    user = await get_current_user_from_request(request)
    auth = getattr(getattr(request, "state", None), "auth", None)
    if auth is not None:
        # AuthMiddleware already resolved the per-request permission set (with
        # PAT-scope intersection and internal-caller semantics applied) — reuse
        # it instead of evaluating the provider a second time.
        permissions: list[str] = list(auth.permissions)
    else:
        # Middleware-less composition: resolve exactly as _authenticate does.
        from app.gateway.authz import resolve_route_permissions_for_request

        permissions = await resolve_route_permissions_for_request(request, user)
    return UserResponse(
        id=str(user.id),
        email=user.email,
        name=getattr(user, "display_name", None),
        system_role=user.system_role,
        needs_setup=user.needs_setup,
        oauth_provider=user.oauth_provider,
        permissions=permissions,
    )


# ── Personal Access Tokens (#4849) ────────────────────────────────────────


def require_session_source(request: Request) -> None:
    """Reject non-session credentials from auth-state-altering routes.

    PAT-authenticated callers must not manage PATs or change passwords
    (#4849 point 6): a leaked automation token could otherwise mint fresh
    long-lived credentials or lock out the human owner.
    """
    from app.gateway.auth_disabled import AUTH_SOURCE_SESSION

    if getattr(request.state, "auth_source", None) != AUTH_SOURCE_SESSION:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This endpoint requires interactive session authentication")


# ── Adding a person (local passwords) ────────────────────────────────────


class AddUserRequest(BaseModel):
    """An administrator adds a person by address; the role is always ``user``."""

    email: EmailStr


class AddedUserResponse(BaseModel):
    """The new account, and the one-time password that opens its setup -- shown here once and never again."""

    id: str
    email: str
    system_role: str
    needs_setup: bool
    one_time_password: str


_ADD_USER_ADMIN_DETAIL = "Admin role required to add people"


@router.get("/users", dependencies=[Depends(require_session_source)])
async def list_people(request: Request, response: Response, query: str | None = Query(None, min_length=2, max_length=320), ids: list[UserIdentifier] | None = Query(None), limit: int = Query(20, ge=1, le=50)):
    await get_current_user_from_request(request)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    try:
        return {"users": await lookup_people(query=query, ids=ids, limit=limit)}
    except HTTPException:
        raise
    except Exception as error:
        logger.warning("Directory lookup failed (%s)", type(error).__name__)
        raise HTTPException(503, "Directory lookup unavailable") from None


# With the page "People" another route answers here, and the description must not name this one.
@router.post("/users", response_model=AddedUserResponse, status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_session_source)], include_in_schema=not people_page.PEOPLE_PAGE_READY)
async def add_user(request: Request, response: Response, body: AddUserRequest):
    """Add a local-password account for someone, whether or not self-registration is open.

    An administrator's interactive session only, as for the lockout routes:
    a personal access token cannot add people. Refused in sign-on-only mode,
    where the identity provider decides who has an account. The new account
    has role ``user`` and a one-time password that opens nothing but its
    setup (``app.gateway.auth.local_accounts``). No cookie is set: the
    administrator stays signed in as themselves.
    """
    from app.gateway.auth.account_acts import administrator
    from app.gateway.auth.account_rules import require_acting_administrator
    from app.gateway.auth.local_accounts import AddAccountRefused, add_local_account

    admin = await require_admin_user(request, detail=_ADD_USER_ADMIN_DETAIL)
    try:
        added = await add_local_account(get_local_provider(), body.email, added_by=administrator(admin.id), admit=lambda session: require_acting_administrator(request, session))
    except NoSeatLeft as exc:
        raise _no_seats_error(exc, status.HTTP_409_CONFLICT) from None
    except AddAccountRefused as refused:
        if refused.code == AuthErrorCode.SIGN_ON_REQUIRED:
            raise sign_on_required() from None
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=AuthErrorResponse(code=refused.code, message=refused.message).model_dump()) from None
    # The only response that carries the password: nothing between here and
    # the administrator's page may keep a copy.
    await assign_created_account(request.app, added.user)
    response.headers["Cache-Control"] = "no-store"
    logger.info("Local account added: %s (role user, setup pending) by %s", added.user.email, getattr(admin, "email", "admin"))
    return AddedUserResponse(
        id=str(added.user.id),
        email=added.user.email,
        system_role=added.user.system_role,
        needs_setup=added.user.needs_setup,
        one_time_password=added.one_time_password,
    )


class PATCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=PAT_MAX_NAME_LENGTH)
    scopes: list[str] = Field(min_length=1)
    expires_in_days: int | None = Field(default=None, ge=1, le=365)  # None = never expires

    @field_validator("name")
    @classmethod
    def _strip_and_require_non_empty_name(cls, value: str) -> str:
        # A whitespace-only name passes min_length but would persist as an
        # empty label; the trimmed value is what gets stored and shown.
        stripped = value.strip()
        if not stripped:
            raise ValueError("PAT name must contain at least one non-whitespace character")
        return stripped


class PATCreatedResponse(BaseModel):
    """Create response — ``token`` is the raw show-once credential."""

    id: str
    name: str
    scopes: list[str]
    expires_at: str | None
    created_at: str
    token: str


class PATSummaryResponse(BaseModel):
    id: str
    name: str
    scopes: list[str]
    expires_at: str | None
    last_used_at: str | None
    created_at: str
    revoked_at: str | None


def _pat_summary(record: dict) -> PATSummaryResponse:
    return PATSummaryResponse(
        id=str(record["id"]),
        name=str(record["name"]),
        scopes=list(record.get("scopes") or []),
        expires_at=str(record["expires_at"]) if record.get("expires_at") else None,
        last_used_at=str(record["last_used_at"]) if record.get("last_used_at") else None,
        created_at=str(record["created_at"]),
        revoked_at=str(record["revoked_at"]) if record.get("revoked_at") else None,
    )


@router.post("/pats", status_code=status.HTTP_201_CREATED, response_model=PATCreatedResponse, dependencies=[Depends(require_session_source), Depends(storable_text("name"))])
async def create_pat(request: Request, body: PATCreateRequest):
    """Create a personal access token for the session user.

    The raw token is returned exactly once and cannot be retrieved again;
    only its SHA-256 digest is persisted.
    """
    from datetime import UTC, datetime, timedelta

    from app.gateway.auth.pat import generate_pat_token, pat_token_digest, validate_scopes
    from app.gateway.deps import get_pat_repo, get_user_repo, resolve_session_cookie

    user = await get_current_user_from_request(request)
    users = get_user_repo()

    async def still_signed_in(session) -> None:
        # A token outlives the session that asked for it. Whatever ends the
        # session waits for the token to be stored, or is seen here.
        if users is not None:
            await users.hold_account(session, str(user.id))
        await resolve_session_cookie(request, session=session)

    try:
        scopes = validate_scopes(body.scopes)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    token = generate_pat_token()
    expires_at = datetime.now(UTC) + timedelta(days=body.expires_in_days) if body.expires_in_days is not None else None
    record = await get_pat_repo(request).create(
        user_id=str(user.id),
        name=body.name.strip(),
        scopes=scopes,
        token_digest=pat_token_digest(token),
        expires_at=expires_at,
        admit=still_signed_in,
    )
    return PATCreatedResponse(
        id=str(record["id"]),
        name=str(record["name"]),
        scopes=list(record.get("scopes") or []),
        expires_at=str(record["expires_at"]) if record.get("expires_at") else None,
        created_at=str(record["created_at"]),
        token=token,
    )


@router.get("/pats", response_model=list[PATSummaryResponse], dependencies=[Depends(require_session_source)])
async def list_pats(request: Request):
    """List the session user's tokens. Never returns digests or raw tokens."""
    from app.gateway.deps import get_pat_repo

    user = await get_current_user_from_request(request)
    records = await get_pat_repo(request).list_for_user(str(user.id))
    return [_pat_summary(record) for record in records]


@router.delete("/pats/{pat_id}", response_model=MessageResponse, dependencies=[Depends(require_session_source)])
async def revoke_pat(request: Request, pat_id: str):
    """Revoke one of the session user's tokens. Revocation is immediate."""
    from app.gateway.deps import get_pat_repo

    user = await get_current_user_from_request(request)
    revoked = await get_pat_repo(request).revoke(pat_id, str(user.id))
    if not revoked:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Token not found")
    return MessageResponse(message="Token revoked")


# Per-IP cache: ip → (timestamp, result_dict).
# Returns the cached result within the TTL instead of 429, because
# the answer (whether an admin exists) rarely changes and returning
# 429 breaks multi-tab / post-restart reconnection storms.
_SETUP_STATUS_CACHE: dict[str, tuple[float, dict]] = {}
_SETUP_STATUS_CACHE_TTL_SECONDS = 60
_MAX_TRACKED_SETUP_STATUS_IPS = 10000
_SETUP_STATUS_INFLIGHT: dict[str, asyncio.Task[dict]] = {}
_SETUP_STATUS_INFLIGHT_GUARD = asyncio.Lock()


class LockoutClearRequest(BaseModel):
    """Which lockout an administrator is clearing.

    Exactly one of the two: an account address, or a client address. The
    account travels in the body rather than the path because an email in a URL
    path is a percent-encoding trap for whoever writes the support runbook.
    """

    account: str | None = Field(default=None, max_length=320)
    source: str | None = Field(default=None, max_length=64)

    @field_validator("account", "source")
    @classmethod
    def _strip(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None


class LockoutClearResponse(BaseModel):
    cleared: bool
    kind: str
    label: str


@router.get("/lockouts", dependencies=[Depends(require_session_source)])
async def list_lockouts(request: Request):
    """List the accounts and sources currently locked out of local login.

    Admin-only, and session-only: a leaked automation token must not be able to
    read who is locked or clear a lock. This is the half of the control that
    turns a customer outage into a support answer — before it, a locked-out
    office had no self-service way out and no signal an administrator could
    look at, because the counter was a dict inside one process.
    """
    await require_admin_user(request, detail=_LOCKOUT_ADMIN_DETAIL)
    policy, store = await _resolve_throttle(request)
    try:
        views = await store.lockouts(policy)
    except LoginThrottleUnavailable:
        raise _store_unavailable() from None
    return {"lockouts": views_as_payload(views)}


@router.post("/lockouts/clear", response_model=LockoutClearResponse, dependencies=[Depends(require_session_source)])
async def clear_lockout(request: Request, body: LockoutClearRequest):
    """Clear one account's or one source's lockout without a restart."""
    await require_admin_user(request, detail=_LOCKOUT_ADMIN_DETAIL)
    if (body.account is None) == (body.source is None):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Provide exactly one of account or source")
    policy, store = await _resolve_throttle(request)
    del policy
    try:
        if body.account is not None:
            account = normalize_account(body.account)
            cleared = await store.clear_account(account)
            kind, label = "account", account
        else:
            cleared = await store.clear_source(body.source or "")
            kind, label = "source", body.source or ""
    except LoginThrottleUnavailable:
        raise _store_unavailable() from None
    admin = getattr(request.state, "user", None)
    logger.info("Login lockout cleared: %s %s (existed=%s) by %s", kind, label, cleared, getattr(admin, "email", "admin"))
    return LockoutClearResponse(cleared=cleared, kind=kind, label=label)


@router.get("/setup-status")
async def setup_status(request: Request):
    """Whether the first set-up is open. Returns needs_setup=True while no admin has ever existed.

    In sign-on-only mode the answer is a constant that names the mode and
    nothing else: it does not vary with the admins or with which
    accounts exist, so an unauthenticated caller learns nothing about
    bootstrap, and the frontend (whose own settings are fixed at build time)
    learns to show only the provider's sign-in.
    """
    if await asyncio.to_thread(sign_on_only):
        return {"needs_setup": False, "registration_enabled": False, "sign_on_only": True}
    client_ip = await _get_client_ip(request)
    now = time.time()

    # Return cached result when within TTL — avoids 429 on multi-tab reconnection.
    cached = _SETUP_STATUS_CACHE.get(client_ip)
    if cached is not None:
        cached_time, cached_result = cached
        if now - cached_time < _SETUP_STATUS_CACHE_TTL_SECONDS:
            return cached_result

    async with _SETUP_STATUS_INFLIGHT_GUARD:
        # Recheck cache after waiting for the inflight guard.
        now = time.time()
        cached = _SETUP_STATUS_CACHE.get(client_ip)
        if cached is not None:
            cached_time, cached_result = cached
            if now - cached_time < _SETUP_STATUS_CACHE_TTL_SECONDS:
                return cached_result

        task = _SETUP_STATUS_INFLIGHT.get(client_ip)
        if task is None:
            # Evict stale entries when dict grows too large to bound memory usage.
            if len(_SETUP_STATUS_CACHE) >= _MAX_TRACKED_SETUP_STATUS_IPS:
                cutoff = now - _SETUP_STATUS_CACHE_TTL_SECONDS
                stale = [k for k, (t, _) in _SETUP_STATUS_CACHE.items() if t < cutoff]
                for k in stale:
                    del _SETUP_STATUS_CACHE[k]
                if len(_SETUP_STATUS_CACHE) >= _MAX_TRACKED_SETUP_STATUS_IPS:
                    by_time = sorted(_SETUP_STATUS_CACHE.items(), key=lambda entry: entry[1][0])
                    for k, _ in by_time[: len(by_time) // 2]:
                        del _SETUP_STATUS_CACHE[k]

            async def _compute_setup_status() -> dict:
                closed = await get_local_provider().administrator_has_existed()
                registration_enabled = await asyncio.to_thread(_local_registration_enabled)
                answer = {"needs_setup": not closed, "registration_enabled": registration_enabled, "sign_on_only": False}
                # That module imports this one.
                from app.gateway.routers import password_links

                return {**answer, "password_links": True} if password_links.is_open() else answer

            task = asyncio.create_task(_compute_setup_status())
            _SETUP_STATUS_INFLIGHT[client_ip] = task

    try:
        result = await task
    finally:
        async with _SETUP_STATUS_INFLIGHT_GUARD:
            if _SETUP_STATUS_INFLIGHT.get(client_ip) is task:
                del _SETUP_STATUS_INFLIGHT[client_ip]

    # Cache only the stable "initialized" result to avoid stale setup redirects.
    if result["needs_setup"] is False:
        _SETUP_STATUS_CACHE[client_ip] = (time.time(), result)
    else:
        _SETUP_STATUS_CACHE.pop(client_ip, None)
    return result


class InitializeAdminRequest(BaseModel):
    """Request model for first-boot admin account creation."""

    email: EmailStr
    password: str = Field(..., min_length=8)
    remember_me: bool = True

    _strong_password = field_validator("password")(classmethod(lambda cls, v: _validate_strong_password(v)))


@router.post("/initialize", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
async def initialize_admin(request: Request, response: Response, body: InitializeAdminRequest):
    """Create the first admin account on initial system setup.

    Only callable while no admin has ever existed. Returns 409 Conflict for
    good afterwards, also when every admin is off, limited or deleted, and
    when a concurrent first-boot request won the claim: the account is created
    through an atomic check-and-insert.

    On success, the admin account is created with ``needs_setup=False`` and
    the session cookie is set.

    In sign-on-only mode this refuses whatever has existed: a tenant
    whose owner has not signed in yet must not be claimable by whoever
    reaches this route first. Administrators come from the provider's
    ``admin_emails`` there.
    """
    if sign_on_only():
        raise sign_on_required()
    already_initialized = HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=AuthErrorResponse(code=AuthErrorCode.SYSTEM_ALREADY_INITIALIZED, message="System already initialized").model_dump(),
    )

    # Fast path only: an initialized system answers without hashing a
    # password. The claim below is what actually decides, because a read
    # here cannot exclude a request already in flight.
    if await get_local_provider().administrator_has_existed():
        raise already_initialized

    try:
        user = await get_local_provider().create_first_admin(email=body.email, password=body.password)
    except NoSeatLeft as exc:
        raise _no_seats_error(exc, status.HTTP_409_CONFLICT) from None
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=AuthErrorResponse(code=AuthErrorCode.EMAIL_ALREADY_EXISTS, message="Email already registered").model_dump(),
        )
    except (SQLAlchemyError, OSError) as exc:
        logger.error("The first set-up was refused: it could not be stored (%s)", type(exc).__name__)
        raise _store_unavailable() from None

    if user is None:
        raise already_initialized

    await assign_created_account(request.app, user)
    token = create_access_token(str(user.id), token_version=user.token_version)
    _set_session_cookie(response, token, request, remember_me=body.remember_me)

    return UserResponse(id=str(user.id), email=user.email, system_role=user.system_role, oauth_provider=user.oauth_provider)


# ── OIDC / SSO Endpoints ────────────────────────────────────────────────

_OIDC_PROVIDER_KEY_RE = re.compile(r"^[a-zA-Z0-9_-]+$")


async def close_auth_clients() -> None:
    """Close every client this router owns, at Gateway shutdown.

    The OIDC service and the login throttle store both hold connections; the
    shutdown coordinator has one auth-layer hook, so it closes both.
    """
    try:
        await close_oidc_service()
    finally:
        await close_login_throttle_store()


def _get_oidc_service() -> OIDCService:
    """Get (or create) the singleton OIDC service instance."""
    if not hasattr(_get_oidc_service, "_instance"):
        _get_oidc_service._instance = OIDCService()  # type: ignore[attr-defined]
    return _get_oidc_service._instance  # type: ignore[attr-defined]


async def close_oidc_service() -> None:
    service = getattr(_get_oidc_service, "_instance", None)
    if service is not None:
        await service.close()
        delattr(_get_oidc_service, "_instance")


def _set_csrf_cookie(response: Response, request: Request) -> None:
    """Set the CSRF double-submit cookie (needed for GET-based OIDC callback)."""
    csrf_token = generate_csrf_token()
    secure, max_age = auth_csrf_cookie_settings(request)
    response.set_cookie(
        key=CSRF_COOKIE_NAME,
        value=csrf_token,
        httponly=False,  # Must be JS-readable for Double Submit Cookie pattern
        secure=secure,
        samesite="strict",
        # Persist for the same lifetime as the access_token (see _set_session_cookie)
        # so the double-submit pair is evicted together, never leaving a logged-in
        # session whose csrf_token was dropped (e.g. iOS Safari PWA termination).
        max_age=max_age,
    )


def _live_oidc_config() -> OIDCAuthConfig:
    from deerflow.config.app_config import get_app_config

    return get_app_config().auth.oidc


async def _oidc_config() -> OIDCAuthConfig:
    """The live ``auth.oidc`` config, read off the event loop.

    The SSO routes are unauthenticated, and ``get_app_config`` stats and
    re-hashes the config files on every call.
    """
    return await asyncio.to_thread(_live_oidc_config)


def _resolve_oidc_redirect_uri(request: Request, provider_id: str, provider_config: OIDCProviderConfig) -> str:
    """Resolve the redirect URI for an OIDC provider.

    Prefers the explicitly configured ``redirect_uri``. Falls back to
    constructing one from the request's own base URL for development.
    """
    if provider_config.redirect_uri:
        return provider_config.redirect_uri

    # Development fallback: build from the request's proxy-aware origin (honors
    # Forwarded / X-Forwarded-* the same way CSRF origin checks do) rather than
    # the raw Host header, so a spoofed Host cannot steer the IdP redirect_uri
    # and the scheme reflects the real client-facing protocol behind a proxy.
    origin = _request_origin(request)
    if not origin:
        origin = f"{request.url.scheme}://{request.headers.get('host', 'localhost:8001')}"
    return f"{origin}/api/v1/auth/callback/{provider_id}"


@router.get("/providers")
async def list_auth_providers():
    """List enabled SSO providers for the login page.

    Returns only safe frontend metadata — no secrets, endpoints, or
    internal configuration.
    """
    oidc_config = await _oidc_config()

    if not oidc_config.enabled:
        return {"providers": []}

    providers = []
    for provider_id, provider_cfg in oidc_config.providers.items():
        providers.append(
            {
                "id": provider_id,
                "display_name": provider_cfg.display_name,
                "type": "oidc",
            }
        )
    return {"providers": providers}


@router.get("/oauth/{provider}")
async def oauth_login(
    request: Request,
    provider: str,
    next: str | None = None,  # noqa: A002 (shadowing built-in is intentional — this is the query param name)
    remember_me: bool = True,
    prompt: str | None = None,
):
    """Initiate OIDC login flow.

    Redirects to the OIDC provider's authorization URL with state, nonce,
    and PKCE parameters. The ``next`` query parameter specifies where to
    redirect after successful login (default: /workspace).
    ``prompt=select_account`` asks the provider to let the person choose an
    account; the sign-in page sends it after refusing one, and no other value
    is passed on.
    """
    oidc_config = await _oidc_config()

    if not oidc_config.enabled:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="SSO authentication is not enabled")

    if not _OIDC_PROVIDER_KEY_RE.match(provider):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid provider ID")

    provider_config = oidc_config.providers.get(provider)
    if not provider_config:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Unknown SSO provider: {provider}")

    # Validate `next` / open redirect prevention
    redirect_path = validate_next_param(next) or "/workspace"

    # Resolve redirect URI
    redirect_uri = _resolve_oidc_redirect_uri(request, provider, provider_config)

    # Generate state, nonce, PKCE
    state_value = generate_oidc_state()
    nonce_value = generate_nonce() if provider_config.nonce_enabled else None
    code_verifier = generate_code_verifier() if provider_config.pkce_enabled else None
    code_challenge = compute_code_challenge(code_verifier) if code_verifier else None

    # Get provider metadata via discovery
    overrides = {
        "authorization_endpoint": provider_config.authorization_endpoint,
        "token_endpoint": provider_config.token_endpoint,
        "userinfo_endpoint": provider_config.userinfo_endpoint,
        "jwks_uri": provider_config.jwks_uri,
    }
    service = _get_oidc_service()
    try:
        metadata = await service.discover(provider_config.issuer, overrides)
    except OIDCError as exc:
        logger.error("OIDC discovery failed for provider %s: %s", provider, exc)
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Failed to connect to SSO provider")

    auth_url = service.build_authorization_url(
        metadata=metadata,
        client_id=provider_config.client_id,
        redirect_uri=redirect_uri,
        scopes=provider_config.scopes,
        state=state_value,
        nonce=nonce_value,
        code_challenge=code_challenge,
        prompt=prompt if prompt == "select_account" else None,
    )

    # Set signed state cookie
    state_payload = OIDCStatePayload(
        provider=provider,
        state=state_value,
        nonce=nonce_value,
        code_verifier=code_verifier,
        next_path=redirect_path,
        remember_me=remember_me,
    )
    redirect_response = RedirectResponse(url=auth_url, status_code=status.HTTP_302_FOUND)
    set_state_cookie(redirect_response, request, state_payload)

    return redirect_response


@router.get("/callback/{provider}")
async def oauth_callback(
    request: Request,
    provider: str,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    error_description: str | None = None,
):
    """OIDC callback endpoint.

    Handles the OIDC provider's redirect after user authorization.
    Validates the state cookie, exchanges the code for tokens, validates
    the ID token, provisions/links the DeerFlow user, and sets the
    session cookie.
    """
    oidc_config = await _oidc_config()

    # ── Provider error ───────────────────────────────────────────────
    if error:
        # This branch runs before any check, so all three values come straight
        # from an unauthenticated request.
        logger.warning(
            "OIDC provider returned error for %s: %s (description: %s)",
            sanitize_log_param(provider),
            sanitize_log_param(error),
            sanitize_log_param(error_description) if error_description is not None else None,
        )
        redirect = _build_error_redirect(oidc_config.frontend_base_url, "sso_failed")
        return RedirectResponse(url=redirect, status_code=status.HTTP_302_FOUND)

    if not oidc_config.enabled:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="SSO authentication is not enabled")

    if not _OIDC_PROVIDER_KEY_RE.match(provider):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid provider ID")

    provider_config = oidc_config.providers.get(provider)
    if not provider_config:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Unknown SSO provider: {provider}")

    if not code or not state:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing code or state parameter")

    # ── Verify state cookie ──────────────────────────────────────────
    state_payload = get_state_cookie(request, provider)
    if not state_payload:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Missing or expired OIDC state cookie")

    if not constant_time_equals(state_payload.state, state):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="OIDC state mismatch")

    # ── Resolve redirect URI ─────────────────────────────────────────
    redirect_uri = _resolve_oidc_redirect_uri(request, provider, provider_config)

    # ── Get metadata ─────────────────────────────────────────────────
    overrides = {
        "authorization_endpoint": provider_config.authorization_endpoint,
        "token_endpoint": provider_config.token_endpoint,
        "userinfo_endpoint": provider_config.userinfo_endpoint,
        "jwks_uri": provider_config.jwks_uri,
    }
    service = _get_oidc_service()
    try:
        metadata = await service.discover(provider_config.issuer, overrides)
    except OIDCError as exc:
        logger.error("OIDC discovery failed for provider %s during callback: %s", provider, exc)
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Failed to connect to SSO provider")

    # ── Authenticate ─────────────────────────────────────────────────
    try:
        identity = await service.authenticate_callback(
            provider_id=provider,
            metadata=metadata,
            client_id=provider_config.client_id,
            client_secret=provider_config.client_secret,
            code=code,
            redirect_uri=redirect_uri,
            code_verifier=state_payload.code_verifier,
            nonce=state_payload.nonce,
            auth_method=provider_config.token_endpoint_auth_method,
            leeway=oidc_config.clock_skew_leeway_seconds,
        )
    except OIDCError as exc:
        logger.error("OIDC callback authentication failed for %s: %s", provider, exc)
        redirect = _build_error_redirect(oidc_config.frontend_base_url, "sso_failed")
        return RedirectResponse(url=redirect, status_code=status.HTTP_302_FOUND)

    # ── Provision / link user ────────────────────────────────────────
    try:
        result = await get_or_provision_oidc_user(provider, provider_config, identity, get_local_provider(), app=request.app)
    except HTTPException as exc:
        error_map = {
            status.HTTP_403_FORBIDDEN: "sso_not_allowed",
            status.HTTP_409_CONFLICT: "sso_account_exists",
        }
        error_code = getattr(exc, "redirect_code", None) or error_map.get(exc.status_code, "sso_failed")
        logger.warning("OIDC user provisioning failed for %s (%s, subject %s at %s): %s", identity.email, provider, identity.subject, provider_config.issuer, exc.detail)
        redirect = _build_error_redirect(oidc_config.frontend_base_url, error_code)
        return RedirectResponse(url=redirect, status_code=status.HTTP_302_FOUND)

    user = result["user"]

    # ── Issue DeerFlow session ───────────────────────────────────────
    token = create_access_token(str(user.id), token_version=user.token_version)

    # Revalidate as defense-in-depth if future state writers populate this target.
    redirect_target = validate_next_param(state_payload.next_path) or "/workspace"
    frontend_base = oidc_config.frontend_base_url or ""
    callback_redirect = f"{frontend_base}/auth/callback?next={urllib.parse.quote(redirect_target)}"

    redirect_response = RedirectResponse(url=callback_redirect, status_code=status.HTTP_302_FOUND)

    # Set session cookie (reuse existing helper)
    _set_session_cookie(redirect_response, token, request, remember_me=state_payload.remember_me)

    # Set CSRF cookie (callback is a GET, so CSRF middleware won't set it)
    _set_csrf_cookie(redirect_response, request)

    # Delete state cookie
    delete_state_cookie(redirect_response, request, provider)

    return redirect_response


def _build_error_redirect(frontend_base_url: str | None, error_code: str) -> str:
    """Build a frontend redirect URL with an error parameter."""
    base = frontend_base_url or ""
    return f"{base}/login?error={error_code}"


def validate_next_param(next_param: str | None) -> str | None:
    """Validate and sanitize the ``next`` redirect parameter.

    Only allows relative paths starting with ``/``. Rejects protocol-relative
    URLs (``//``), absolute URLs, URLs with embedded protocols, backslashes
    that URL parsers may reinterpret as forward slashes, and control
    characters: browsers delete tab, LF and CR before parsing a URL, so
    ``/\\n//evil.example`` would otherwise reach the frontend as ``//evil.example``.
    """
    if not next_param:
        return None
    if not next_param.startswith("/"):
        return None
    if next_param.startswith("//") or next_param.startswith("http://") or next_param.startswith("https://"):
        return None
    if "\\" in next_param:
        return None
    if ":" in next_param:
        return None
    if any(ord(char) < 0x20 or ord(char) == 0x7F for char in next_param):
        return None
    return next_param
