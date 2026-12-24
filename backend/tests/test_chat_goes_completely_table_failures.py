"""Each table a conversation is in fails once, and the same deletion call finishes it."""

from __future__ import annotations

import asyncio

import pytest
from test_agent_instances import instances as instances
from test_chat_goes_completely import _interrupted, _tables_of
from test_chat_goes_completely import copies as copies
from test_chat_goes_completely import lived_in_postgres as lived_in_postgres
from test_chat_goes_completely import lived_in_sqlite as lived_in_sqlite
from test_synth_conversation_folders import surface as surface

pytestmark = pytest.mark.no_auto_user


@pytest.mark.parametrize(("chat", "part"), [(chat, part) for chat in ("t-ann", "t-own") for part in range(4)])
def test_each_table_fails_once_and_the_same_call_finishes(copies, tmp_path, monkeypatch, chat, part):
    asyncio.run(_interrupted(copies, tmp_path, monkeypatch, chat, _tables_of(chat)[part::4]))
