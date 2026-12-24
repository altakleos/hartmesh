"""What a request that waits for its run is told when the Gateway stops meanwhile.

The server cancels such a request once its time for open connections is over. By
itself it then answers a bare 500, the same as for a request that never began a
run, so nobody could tell whether sending it again begins a second one.
"""

import asyncio

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

#: In the ``detail`` of the 503. Callers go by this code, never by the text.
GATEWAY_STOPPING = "gateway_stopping"
#: For the ``responses`` of a route whose request ``waits_for`` a run.
CUT_WAIT_RESPONSE = {
    503: {
        "description": f"With `detail.code` `{GATEWAY_STOPPING}` the Gateway is stopping and the run was already started; `detail.run_id` and `Content-Location` name it. "
        "Read that run instead of repeating the request: without the same `Idempotency-Key` on a route that takes one, a repetition starts a second run."
    }
}
_STATE_KEY = "run_waited_for"


def waits_for(request: Request, thread_id: str, run_id: str) -> None:
    """From here on the run exists, and *request* only waits for it."""
    setattr(request.state, _STATE_KEY, (thread_id, run_id))


class AnswersCutWaits:
    """Has to be outside of every ``BaseHTTPMiddleware``: inside, an answer to a cancelled request is lost."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        state = scope.setdefault("state", {})
        begun = False

        async def note(message: Message) -> None:
            nonlocal begun
            begun = True
            await send(message)

        try:
            await self.app(scope, receive, note)
        except asyncio.CancelledError:
            if not begun and (run := state.get(_STATE_KEY)) is not None:
                await _answer(*run)(scope, receive, send)
            raise


def _answer(thread_id: str, run_id: str) -> JSONResponse:
    return JSONResponse(
        {"detail": {"code": GATEWAY_STOPPING, "message": "The Gateway is stopping. The run was started; read its state before you send this again.", "thread_id": thread_id, "run_id": run_id}},
        status_code=503,
        headers={"Content-Location": f"/api/threads/{thread_id}/runs/{run_id}"},
    )
