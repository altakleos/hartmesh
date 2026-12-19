"""Every search the bundle offers fails the same way, says when it found nothing, and ends.

Each company in ``support/search_rows`` is called through the guard that tool
assembly puts around it, against a local stand-in that refuses, reaches a limit,
fails, answers what no search answers, stalls or drips without end. What the AI
reads, the stored message, the run's events and every log record are checked for
what the company wrote and for the question.
"""

from __future__ import annotations

import asyncio
import importlib
import json
import logging
import sys
import threading
import time
from types import SimpleNamespace
from urllib.parse import quote, quote_plus

import pytest
from support.search_rows import QUESTION, Row, rows
from support.search_standin import DRIP, LEAK, STALL, Answer, SearchStandIn, failure_body

from deerflow.community.search_guard import UNAVAILABLE_MESSAGES, guard_search_tool
from deerflow.config.tool_config import ToolConfig
from deerflow.logging_config import UrlRedactionFilter
from deerflow.reflection import resolve_variable

ROWS = rows()
CASES = [case for row in ROWS for case in row.cases]
IDS = [f"{row.provider}-{tool}" for row, tool in CASES]

pytestmark = pytest.mark.anyio


def _install(monkeypatch, row: Row, tool: str, base: str, **extra):
    if row.address_field:
        extra = {row.address_field: base, **extra}
    entries = {name: ToolConfig(name=name, group="web", use=use, **{**row.extra, **extra}) for name, use in row.tools.items()}
    config = SimpleNamespace(get_tool_config=entries.get, tools=list(entries.values()))
    module = importlib.import_module(row.tools[tool].split(":", 1)[0])
    for target in {module, importlib.import_module("deerflow.config")}:
        if hasattr(target, "get_app_config"):
            monkeypatch.setattr(target, "get_app_config", lambda: config)
    row.point(monkeypatch, base)
    use = row.tools[tool]
    return guard_search_tool(resolve_variable(use, object), use, entries[tool].model_extra)


async def _call(guarded, row: Row, tool: str):
    call = {"type": "tool_call", "name": tool, "args": row.args(tool), "id": "call-standin"}
    events = [event async for event in guarded.astream_events(call, version="v2")]
    (end,) = [event for event in events if event["event"] == "on_tool_end"]
    return end["data"]["output"], events


def _text_of(records: list[logging.LogRecord]) -> str:
    parts = []
    for record in records:
        parts.append(record.getMessage())
        if record.exc_info:
            parts.append(logging.Formatter().formatException(record.exc_info))
    return "\n".join(parts)


def _assert_nothing_leaked(message, events, records) -> None:
    seen = {"message": message.model_dump_json(), "events": json.dumps(events, default=str), "log": _text_of(records)}
    for where, text in seen.items():
        for secret in LEAK:
            assert secret not in text, f"{secret!r} reached the {where}"
    for form in (QUESTION, quote(QUESTION), quote_plus(QUESTION)):
        assert form not in seen["log"], f"the question reached the log as {form!r}"


@pytest.fixture(autouse=True)
def _gateway_log_redaction():
    """httpx logs each request line at INFO; the Gateway's own filter keeps a GET's question out of it."""
    redaction = UrlRedactionFilter()
    logging.getLogger("httpx").addFilter(redaction)
    yield
    logging.getLogger("httpx").removeFilter(redaction)


def _content(message) -> str:
    return message.content if isinstance(message.content, str) else json.dumps(message.content)


FAILURES = {
    "refused": lambda row: Answer(401, failure_body()),
    "limit": lambda row: Answer(row.limit_status, failure_body()),
    "server": lambda row: Answer(500, failure_body()),
    "unreadable": lambda row: Answer(200, f"<html>{LEAK[0]} {LEAK[1]} {LEAK[2]}</html>".encode(), "text/html"),
}


@pytest.mark.parametrize("failure", sorted(FAILURES))
@pytest.mark.parametrize(("row", "tool"), CASES, ids=IDS)
async def test_a_failure_reads_the_fixed_sentence(monkeypatch, caplog, row, tool, failure):
    caplog.set_level(logging.DEBUG)
    async with SearchStandIn() as standin:
        guarded = _install(monkeypatch, row, tool, standin.base)
        standin.answer = FAILURES[failure](row)
        message, events = await _call(guarded, row, tool)
        assert standin.requests, "the stand-in was not asked"
    assert _content(message) == UNAVAILABLE_MESSAGES[tool]
    _assert_nothing_leaked(message, events, caplog.records)
    lines = [record for record in caplog.records if record.levelno >= logging.WARNING]
    assert len(lines) == 1, [record.getMessage() for record in lines]
    assert lines[0].name == "deerflow.community.search_guard" and f"{tool} (" in lines[0].getMessage()


@pytest.mark.parametrize(("row", "tool"), CASES, ids=IDS)
async def test_nothing_found_is_not_a_failure(monkeypatch, caplog, row, tool):
    caplog.set_level(logging.DEBUG)
    async with SearchStandIn() as standin:
        guarded = _install(monkeypatch, row, tool, standin.base)
        standin.answer = Answer(200, row.empty(tool))
        message, events = await _call(guarded, row, tool)
    content = _content(message)
    assert content != UNAVAILABLE_MESSAGES[tool]
    if tool != "web_fetch":
        data = json.loads(content)
        results = data if isinstance(data, list) else data["results"]
        assert results == [] and not (isinstance(data, dict) and "error" in data)
    assert getattr(message, "status", "success") == "success"
    assert not [record for record in caplog.records if record.levelno >= logging.WARNING]


@pytest.mark.parametrize(("row", "tool"), CASES, ids=IDS)
async def test_working_results_pass_unchanged(monkeypatch, row, tool):
    async with SearchStandIn() as standin:
        guarded = _install(monkeypatch, row, tool, standin.base)
        standin.answer = Answer(200, row.results(tool))
        message, _ = await _call(guarded, row, tool)
        use = row.tools[tool]
        raw = resolve_variable(use, object)
        direct = await raw.ainvoke(row.args(tool)) if raw.coroutine else await asyncio.to_thread(raw.invoke, row.args(tool))
    assert _content(message) == direct and direct != UNAVAILABLE_MESSAGES[tool]


def _threads_in(provider: str) -> list[str]:
    marker = f"deerflow/community/{provider}/"
    busy = []
    for ident, frame in sys._current_frames().items():
        if ident == threading.get_ident():
            continue
        while frame is not None:
            if marker in frame.f_code.co_filename.replace("\\", "/"):
                busy.append(str(ident))
                break
            frame = frame.f_back
    return busy


@pytest.mark.parametrize("hang", [STALL, DRIP])
@pytest.mark.parametrize(("row", "tool"), CASES, ids=IDS)
async def test_a_call_ends_at_its_limit_and_leaves_nothing(monkeypatch, caplog, row, tool, hang):
    caplog.set_level(logging.DEBUG)
    async with SearchStandIn() as standin:
        guarded = _install(monkeypatch, row, tool, standin.base, timeout=1)
        standin.answer = hang
        # Ten at once, as a research turn might ask them: each ends at the
        # limit, and after all ten nothing of theirs is left.
        started = time.monotonic()
        calls = await asyncio.gather(*(_call(guarded, row, tool) for _ in range(10)))
        elapsed = time.monotonic() - started
        assert await standin.settled() == 0, "a connection stayed open"
    for message, events in calls:
        assert _content(message) == UNAVAILABLE_MESSAGES[tool]
        _assert_nothing_leaked(message, events, caplog.records)
    # A search that runs only so many at once takes one limit per wave of them.
    waves = -(-10 // row.places) if row.places else 1
    assert 0.9 * waves <= elapsed < waves + 1.5, elapsed
    assert not _threads_in(row.provider), "a thread of the search runs on"


async def test_a_retry_wait_past_the_limit_is_logged_as_the_limit(monkeypatch, caplog):
    """Serper asked to wait longer than the call has left gives up at once, and says why."""
    (row,) = [row for row in ROWS if row.provider == "serper"]
    caplog.set_level(logging.ERROR, logger="deerflow.community.search_guard")
    async with SearchStandIn() as standin:
        guarded = _install(monkeypatch, row, "web_search", standin.base, timeout=2, max_retries=1)
        standin.answer = Answer(429, failure_body(), headers=(("Retry-After", "5"),))
        started = time.monotonic()
        message, _ = await _call(guarded, row, "web_search")
        elapsed = time.monotonic() - started
    assert _content(message) == UNAVAILABLE_MESSAGES["web_search"]
    assert elapsed < 1.5, elapsed
    assert [record.getMessage() for record in caplog.records] == ["web_search (serper) failed: limit 429"]
