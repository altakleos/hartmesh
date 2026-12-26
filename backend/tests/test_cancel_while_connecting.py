"""A Stop or a time limit that arrives while a connection is being made still ends the work.

Every httpx client connects through anyio. Before 4.16.0 anyio took a cancel for
its own when it arrived in the step in which the connection had just been made,
and the work went on. Each test here cancels at every step from the start of the
request to the reading of its answer, so it depends on no timing.
"""

from __future__ import annotations

import asyncio
import ssl
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from langchain.agents import create_agent
from langchain.tools import tool
from langchain_core.messages import HumanMessage
from langchain_openai import ChatOpenAI
from support.search_standin import DRIP, STALL, SearchStandIn

from deerflow.community import search_guard
from deerflow.community.search_guard import SEARCH_UNAVAILABLE_MESSAGE, guard_search_tool
from deerflow.config.app_config import AppConfig
from deerflow.runtime import RunManager, RunStatus
from deerflow.runtime.runs.worker import RunContext, run_agent

pytestmark = pytest.mark.anyio

# The answer is being read after about ten.
STEPS = 40


async def _steps(count: int) -> None:
    for _ in range(count):
        await asyncio.sleep(0)


async def _ends(task: asyncio.Task) -> bool:
    """Whether the task ends by itself. One that does not is ended here, so that a failure does not hang."""
    await asyncio.wait({task}, timeout=5)
    ended = task.done()
    while not task.done():
        task.cancel()
        await asyncio.wait({task}, timeout=0.2)
    return ended


async def test_the_limit_of_a_search_ends_it_at_every_step():
    trust = ssl.create_default_context()
    async with SearchStandIn() as standin:
        standin.answer = DRIP
        for steps in range(STEPS):
            expiry = []

            async def search(query: str) -> str:
                async with httpx.AsyncClient(timeout=30, verify=trust) as client:
                    deadline, _limit = search_guard._CALL.get()

                    async def expire() -> None:
                        await _steps(steps)
                        deadline.reschedule(asyncio.get_running_loop().time())

                    expiry.append(asyncio.create_task(expire()))
                    return (await client.post(standin.base, data={"q": query})).text

            guarded = guard_search_tool(tool("web_search", description="Search the web.")(search), "deerflow.community.searxng.tools:web_search_tool", {"timeout": 60})
            call = asyncio.create_task(guarded.ainvoke({"query": "x"}))
            assert await _ends(call), f"the search went on when its limit passed after {steps} steps"
            assert call.result() == SEARCH_UNAVAILABLE_MESSAGE


async def test_stop_ends_a_run_at_every_step_of_its_request_to_the_model(monkeypatch):
    requested = asyncio.Event()
    send = httpx.AsyncClient.send

    async def announced(self, *args, **kwargs):
        requested.set()
        return await send(self, *args, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "send", announced)
    trust = ssl.create_default_context()
    config = AppConfig(models=[], sandbox={"use": "deerflow.sandbox.local:LocalSandboxProvider"})
    async with SearchStandIn() as standin:
        standin.answer = STALL
        for steps in range(STEPS):
            requested.clear()
            async with httpx.AsyncClient(timeout=60, verify=trust) as client:
                model = ChatOpenAI(model="m", api_key="x", base_url=standin.base, http_async_client=client, max_retries=0, streaming=True)
                manager = RunManager()
                record = await manager.create_or_reject(uuid4().hex, "lead_agent")
                record.task = asyncio.create_task(
                    run_agent(
                        SimpleNamespace(publish=AsyncMock(), publish_end=AsyncMock(), cleanup=AsyncMock()),
                        manager,
                        record,
                        ctx=RunContext(checkpointer=None, event_store=None, app_config=config),
                        agent_factory=lambda *, config, model=model: create_agent(model, tools=[]),
                        graph_input={"messages": [HumanMessage("Hello")]},
                        config={"configurable": {"thread_id": record.thread_id}},
                    )
                )
                async with asyncio.timeout(30):
                    await requested.wait()
                await _steps(steps)
                await manager.cancel(record.run_id)
                assert await _ends(record.task), f"the run went on when it was stopped after {steps} steps"
                assert record.status == RunStatus.interrupted
