"""Who may show a page the Gateway draws itself in a frame.

The product's pages come from the web app, which says it in ``next.config.js``.
The Gateway's own, the API documentation among them, reach the browser past it.
"""

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send


class PageFramingMiddleware:
    """Only this origin, unless the answer already carries a policy of its own.

    A download is no page and is left alone: the web app may fetch one through
    a hidden frame from another origin.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        async def framed(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                if headers.get("content-type", "").startswith("text/html") and "content-security-policy" not in headers and not headers.get("content-disposition", "").startswith("attachment"):
                    headers["Content-Security-Policy"] = "frame-ancestors 'self'"
                    headers["X-Frame-Options"] = "SAMEORIGIN"
            await send(message)

        await self.app(scope, receive, framed if scope["type"] == "http" else send)
