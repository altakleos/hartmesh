"""Asks whoever is signed in for their own password once more, before a change that needs it."""

from __future__ import annotations

import asyncio
import logging

from fastapi import HTTPException, Request

from app.gateway.auth.login_throttle import LoginThrottleUnavailable, one_try_at_a_time, own_key
from app.gateway.auth.mode import sign_on_only
from app.gateway.auth.models import User
from app.gateway.auth.password import verify_password_async
from app.gateway.routers import auth

logger = logging.getLogger(__name__)

WRONG = "own_password_wrong"

#: The page has its own words for each code; these are for whoever reads the answer itself.
_REFUSALS = {
    WRONG: (403, "That is not your password."),
    "too_many_tries": (429, "Too many tries. Wait a few minutes, then try again."),
    "busy": (503, "This can't be done right now. Try again shortly."),
}


def _refused(code: str) -> HTTPException:
    status, message = _REFUSALS[code]
    return HTTPException(status, detail={"code": code, "message": message})


async def confirm_own_password(request: Request, user: User, password: str | None) -> str | None:
    """Return the hash *password* was verified against, or refuse; ``None`` for somebody who can't use a password here.

    Tries have the limits of the sign-in and a count of their own: failed
    sign-ins, which anybody can cause, don't close this door, and wrong tries
    here don't close the sign-in or this session. Call it before any transaction, for the check takes long, and everything can change meanwhile.
    So under the accounts' lock compare the hash with the stored one again, and
    for an administrator's act ask ``account_rules.require_acting_administrator``
    too: an unchanged password says nothing about the role or the session.

    ``None`` does not mean that no hash is stored: where only the company
    account signs in, one can be left over. Compare nothing then.
    """
    if user.password_hash is None or await asyncio.to_thread(sign_on_only):
        return None
    account = str(user.id)
    policy, store = await auth._resolve_throttle(request)
    try:
        async with one_try_at_a_time(own_key(account)):
            if await store.own_locked(account, policy):
                raise _refused("too_many_tries")
            if not await verify_password_async(password or "", user.password_hash):
                if await store.record_own_failure(account, policy):
                    logger.warning("Asking %s for the own password is locked after %d failed attempts for %.0fs", user.email, policy.account_max_attempts, policy.account_lockout_seconds)
                raise _refused(WRONG)
    except LoginThrottleUnavailable:
        raise _refused("busy") from None
    try:
        await store.clear_own(account)
    except LoginThrottleUnavailable:
        logger.warning("Could not clear the count of wrong tries for %s: throttle store unavailable", user.email)
    return user.password_hash
