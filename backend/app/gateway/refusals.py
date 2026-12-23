"""Application-wide structured host refusals, independent of route wrappers."""

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse

from app.gateway.auth.errors import AuthErrorCode, AuthErrorResponse
from deerflow.agent_instances.contract import NotOwner, Refusal
from deerflow.persistence.user.access import AccountIsOff

UNAVAILABLE = {"detail": "This synth is not available.", "reason": "unavailable"}


class SynthUnavailable(HTTPException):
    """The one answer to an unknown synth, a deleted one and one the caller may not see."""

    def __init__(self) -> None:
        super().__init__(404, UNAVAILABLE["detail"])


def unavailable_response() -> JSONResponse:
    return JSONResponse(status_code=404, content=UNAVAILABLE)


async def unavailable_handler(request: Request, exc: SynthUnavailable) -> JSONResponse:
    return unavailable_response()


async def off_handler(request: Request, exc: AccountIsOff) -> JSONResponse:
    """The account was turned off after this request was let in; it hears what its next one would."""
    return JSONResponse(status_code=401, content={"detail": AuthErrorResponse(code=AuthErrorCode.ACCOUNT_DISABLED, message="Account disabled").model_dump(mode="json")})


async def _owner_label(owner_id: str) -> str | None:
    """The owner's name the way the people directory shows it, or None when it cannot be read."""
    try:
        from app.gateway.auth.people import lookup_people

        [person] = await lookup_people(query=None, ids=[owner_id], limit=1)
    except Exception:
        return None
    return (person.get("name") or "").strip() or person.get("email") or None


async def refusal_handler(request: Request, exc: Refusal) -> JSONResponse:
    detail = exc.detail
    if isinstance(exc, NotOwner) and (label := await _owner_label(exc.extra["owner_id"])):
        detail = exc.named(label)
    return JSONResponse(status_code=exc.status, content={"detail": detail, "reason": exc.reason, **exc.extra})
