"""Response checks shared by Firecrawl-compatible searches and scrapes."""

import httpx
from firecrawl import AsyncFirecrawlApp


async def _validate_envelope(response: httpx.Response) -> None:
    if response.status_code == 200:
        await response.aread()
        body = response.json()
        if not isinstance(body, dict) or not isinstance(body.get("success"), bool):
            raise ValueError("Missing Firecrawl success flag")


def check_envelopes(client: AsyncFirecrawlApp) -> AsyncFirecrawlApp:
    # The SDK collapses a missing flag and an explicit refusal into the same
    # bare exception. Inspect the envelope while that distinction still exists.
    pool = getattr(getattr(client, "_v2_client", None), "async_http_client", None)
    hooks = getattr(getattr(pool, "_client", None), "event_hooks", None)
    if isinstance(hooks, dict):
        hooks.setdefault("response", []).append(_validate_envelope)
    return client
