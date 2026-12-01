"""Application-wide structured host refusals, independent of route wrappers."""

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse

from deerflow.agent_instances.contract import Refusal

UNAVAILABLE = {"detail": "This synth is not available.", "reason": "unavailable"}


class SynthUnavailable(HTTPException):
    """The one answer to an unknown synth, a deleted one and one the caller may not see."""

    def __init__(self) -> None:
        super().__init__(404, UNAVAILABLE["detail"])


def unavailable_response() -> JSONResponse:
    return JSONResponse(status_code=404, content=UNAVAILABLE)


async def unavailable_handler(request: Request, exc: SynthUnavailable) -> JSONResponse:
    return unavailable_response()


async def refusal_handler(request: Request, exc: Refusal) -> JSONResponse:
    return JSONResponse(status_code=exc.status, content={"detail": exc.detail, "reason": exc.reason, **exc.extra})
