"""The move at Gateway start stays off the event loop."""

from __future__ import annotations

import asyncio
import os
from contextlib import AsyncExitStack
from types import SimpleNamespace

import pytest
from _config_singleton_guard import restore_config_singletons  # noqa: F401 -- autouse fixture
from support.detectors.blocking_io_runtime import detect_blocking_io_strict
from test_move_saved_keys import OTHER, OWN_ADDRESS, SAVED, SEARCH, install  # noqa: F401 -- install is a fixture

from app.gateway.provider_keys.company import load, rewrap
from app.gateway.provider_keys.move import move_saved_keys, reopen_moved_keys
from app.gateway.provider_keys.search_service import register as register_search
from deerflow.config import company_keys
from deerflow.config.app_config import get_app_config
from deerflow.persistence.engine import get_session_factory


# The fixture builds the earlier release's state with blocking calls of its own,
# so the gate is set around the move alone rather than the whole test.
@pytest.mark.allow_blocking_io
def test_the_move_at_start_stays_off_the_loop(install):  # noqa: F811
    install.save_key("deepseek", SAVED)
    install.save_model(name="alpha", provider="openai-compatible", model="example-chat", base_url=OWN_ADDRESS, api_key=OTHER)
    install.stop()
    config = get_app_config()

    async def start() -> None:
        # start_key_stores up to the Provider keys service, whose own start is not part of the move.
        sessions = get_session_factory()
        with detect_blocking_io_strict():
            await rewrap(sessions)
            await reopen_moved_keys(sessions, environ=os.environ)
            assert await move_saved_keys(sessions, config, environ=os.environ)
            await load(sessions, config)

    asyncio.run(start())
    assert not install.catalog().exists()
    assert company_keys.held().keys and company_keys.moved()


@pytest.mark.allow_blocking_io
def test_registering_the_search_stays_off_the_loop(install):  # noqa: F811
    install.save_key("tavily", SEARCH)
    install.stop()
    config = get_app_config()

    async def start() -> None:
        sessions = get_session_factory()
        app = SimpleNamespace(state=SimpleNamespace())
        async with AsyncExitStack() as stack:
            with detect_blocking_io_strict():
                await register_search(app, stack, sessions, config)
            assert (await app.state.search_service.describe())["chosen"] == "company:tavily"

    asyncio.run(start())
