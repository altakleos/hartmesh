"""Match a failed response before an SDK replaces its status or body."""

from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Literal

import httpx

type Sign = Literal["limit_reached", "key_refused"]
type Classify = Callable[[int, dict, str], Sign | None]


@dataclass
class ResponseCheck:
    classify: Classify | None
    probe: bool
    status: int | None = None
    sign: Sign | None = None

    def match(self, status: int, body: dict) -> None:
        self.status = status
        self.sign = None
        if self.classify is None:
            return
        detail = body.get("error")
        message = body.get("message")
        if message is None and isinstance(detail, dict):
            message = detail.get("message")
        try:
            sign = self.classify(status, body, message if isinstance(message, str) else "")
            if sign in ("limit_reached", "key_refused"):
                self.sign = sign
        except Exception:
            # A classification problem must never prevent fallback.
            pass


current_check: ContextVar[ResponseCheck | None] = ContextVar("search_response_check", default=None)


def inspect_error(response: httpx.Response) -> None:
    check = current_check.get()
    if check is None:
        return
    try:
        body = response.json() if check.classify else None
    except (ValueError, RecursionError, httpx.ResponseNotRead):
        body = None
    check.match(response.status_code, body if isinstance(body, dict) else {})


async def inspect_sdk_error(response: httpx.Response) -> None:
    check = current_check.get()
    if check is None or response.status_code < 400:
        return
    if check.classify:
        await response.aread()
    inspect_error(response)
