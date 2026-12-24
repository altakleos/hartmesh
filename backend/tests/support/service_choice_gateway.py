"""The product's own routes for a synth's connections, served for a browser with ``synth_start`` open.

pytest runs it, because the installation behind the routes is made of the fixtures
of the backend tests. It collects this file only when it is named::

    python -m pytest -q -p no:cacheprovider tests/support/service_choice_gateway.py

``GET /fixture`` says which synth there is. The service on it is invented, and the
owner's own account is connected and not switched on.
"""

import os

import pytest
import uvicorn
from test_compose_user_assignment import account_storage as account_storage
from test_compose_user_assignment import seated_accounts as seated_accounts
from test_synth_account_commands import world as world
from test_synth_personal_connection_routes import browser
from test_synth_service_choice import opened as opened
from test_synth_service_choice import switched


@pytest.mark.asyncio
async def test_serve(world, monkeypatch, opened):
    service, agent, _path = await switched(world, monkeypatch)
    async with browser(world, monkeypatch, world.owner, service) as http:
        app = http._transport.app

    @app.get("/health")
    async def fixture():
        return {"synth": agent.id, "service": "sample-mail"}

    await uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=int(os.environ.get("SERVICE_CHOICE_FIXTURE_PORT", "3916")), access_log=False)).serve()
