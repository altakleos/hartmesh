"""Closing a saved Start and refreshing a stale one keep the event loop clear."""

import asyncio
from zoneinfo import ZoneInfo

import pytest
import pytest_asyncio
from _telegram_repository_test_support import db as db
from test_telegram_saved_starts import test_a_saved_second_conversation_is_closed_with_its_start as second
from test_telegram_saved_starts import test_a_saved_start_is_closed_without_being_sent_and_starting_again_works as closed
from test_telegram_start_execution_refresh import test_actual_generation_race_gets_one_fresh_execution_with_the_same_body as execution
from test_telegram_start_execution_refresh import test_execution_refresh_cannot_commit_after_its_last_owner_wait as owner_wait
from test_telegram_work_actions import actions as actions
from test_telegram_work_start import startable as startable


@pytest_asyncio.fixture(autouse=True)
async def fixture_timezone():
    await asyncio.to_thread(ZoneInfo, "America/New_York")


@pytest.mark.asyncio
async def test_saved_start(startable, monkeypatch):
    await closed(startable, monkeypatch, "waiting", 1, "worker")


@pytest.mark.asyncio
async def test_saved_second_conversation(startable):
    await second(startable)


@pytest.mark.asyncio
@pytest.mark.parametrize("repeated", [False, True])
async def test_execution_refresh(startable, monkeypatch, repeated):
    await execution(startable, monkeypatch, repeated)


@pytest.mark.asyncio
@pytest.mark.parametrize("retire", ["owner", "deadline"])
async def test_final_owner(startable, monkeypatch, retire):
    await owner_wait(startable, monkeypatch, retire)
