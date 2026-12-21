"""Successful HTTP transport alone does not establish a successful search."""

import logging

import pytest
from support.search_standin import Answer, SearchStandIn
from test_search_failures_read_the_same import CASES, IDS, _call, _content, _install

from deerflow.community.search_guard import UNAVAILABLE_MESSAGES


@pytest.mark.anyio
@pytest.mark.parametrize(("row", "tool"), CASES, ids=IDS)
@pytest.mark.parametrize("payload", [{"error": "bad"}, {"message": "bad", "statusCode": 400}, {}])
async def test_unrecognized_response_is_not_an_empty_search(monkeypatch, caplog, row, tool, payload):
    async with SearchStandIn() as standin:
        guarded = _install(monkeypatch, row, tool, standin.base)
        standin.answer = Answer(200, payload)
        message, _ = await _call(guarded, row, tool)
        assert standin.requests
    assert _content(message) == UNAVAILABLE_MESSAGES[tool]
    warnings = [record for record in caplog.records if record.levelno >= logging.WARNING]
    assert len(warnings) == 1
    assert "unreadable" in warnings[0].getMessage()
