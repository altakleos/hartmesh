"""What a message costs the database, from the update to the run's request at the Gateway.

A limit here is the count of today. If a change needs more, say in its pull request what the person gets for it.
Fewer is always right: lower the limit then.
"""

import pytest
from _telegram_message_path import counted
from _telegram_repository_test_support import db as db
from test_telegram_open_questions import chat as chat
from test_telegram_work_source_delivery import work_delivery as work_delivery
from test_work_attention_pages import work_pages as work_pages

pytestmark = pytest.mark.asyncio

TO_THE_SIGN = {"postgresql": 43, "sqlite": 50}
TO_THE_RUN = {"postgresql": 568, "sqlite": 611}


async def test_an_ordinary_message_to_a_synth_costs_no_more_statements(chat, monkeypatch):
    show, start, at = chat.e.channel.live_request, chat.gateway.start, {}
    await chat.say(8000, "The first makes the conversation")
    await chat.finish()
    async with counted(chat.e.db.engine) as statements:

        def sign(*args, **kwargs):
            at.setdefault("sign", len(statements))
            return show(*args, **kwargs)

        def run(*args, **kwargs):
            at.setdefault("run", len(statements))
            return start(*args, **kwargs)

        monkeypatch.setattr(chat.e.channel, "live_request", sign)
        monkeypatch.setattr(chat.gateway, "start", run)
        await chat.say(8001, "Good morning")
    dialect = chat.e.db.engine.dialect.name
    assert at["sign"] <= TO_THE_SIGN[dialect], "the first sign waits for more reads than before"
    assert at["run"] <= TO_THE_RUN[dialect], "an ordinary message costs more statements than before"
