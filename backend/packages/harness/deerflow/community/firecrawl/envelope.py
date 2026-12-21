"""Response checks shared by Firecrawl-compatible searches and scrapes."""

import httpx
from firecrawl import AsyncFirecrawlApp

from deerflow.community.search_signs import current_check, inspect_sdk_error


async def _validate_envelope(response: httpx.Response) -> None:
    await inspect_sdk_error(response)
    if response.status_code == 200:
        await response.aread()
        body = response.json()
        if not isinstance(body, dict) or not isinstance(body.get("success"), bool):
            raise ValueError("Missing Firecrawl success flag")
        if not body["success"] and (check := current_check.get()):
            check.match(response.status_code, body)


def check_envelopes(client: AsyncFirecrawlApp) -> AsyncFirecrawlApp:
    # The SDK collapses a missing flag and an explicit refusal into the same
    # bare exception. Inspect the envelope while that distinction still exists.
    pool = getattr(getattr(client, "_v2_client", None), "async_http_client", None)
    check = current_check.get()
    if pool is not None and check is not None and check.probe:
        pool.max_retries = 1
    hooks = getattr(getattr(pool, "_client", None), "event_hooks", None)
    if isinstance(hooks, dict):
        hooks.setdefault("response", []).append(_validate_envelope)
    return client
