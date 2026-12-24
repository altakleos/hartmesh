"""What names no conversation is not found, on a Gateway that was really started.

Whose conversation an address names is asked before any route is reached, and only
a started Gateway asks it.
"""

import asyncio
from types import SimpleNamespace

import pytest
from support.real_gateway import real_gateway as real_gateway
from test_text_that_cannot_be_stored import failing, routes

pytestmark = pytest.mark.no_auto_user


def test_no_address_of_a_conversation_fails(real_gateway):
    async def request(*args, **options):
        return real_gateway.request(*args, **options)

    asked = real_gateway.get("/api/threads/o%00ne/goal")
    # SQLite can look for it, and then the route's own rule for the ID answers.
    assert asked.status_code in (404, 422) and asked.json()["detail"], asked.text

    of = [route for route in routes(real_gateway.app.routes) if route.path.startswith("/api/threads/{thread_id}")]
    failed, tried = asyncio.run(failing(SimpleNamespace(request=request), of, {}))

    assert (failed, tried > 60) == ({}, True)
