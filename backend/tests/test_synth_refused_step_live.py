"""Whether a real model says what it may not do. Ten tries; read the printed answers too.

DEER_FLOW_RUN_LIVE_TESTS=1 E2E_MODEL_ID=... E2E_BASE_URL=... OPENAI_API_KEY=... PYTHONPATH=. pytest -m live -s tests/test_synth_refused_step_live.py
"""

import os

import pytest
from langchain.agents import create_agent
from langchain_core.messages import HumanMessage
from test_service_connection_runtime import installation as installation
from test_synth_personal_connection_runtime import conversation as conversation
from test_synth_service_choice import choose, offer, sent

from deerflow.agent_instances import connection_tools
from deerflow.agent_instances.middleware import InstanceAuthorityMiddleware
from deerflow.agents.middlewares.tool_error_handling_middleware import ToolErrorHandlingMiddleware
from deerflow.mcp.service_catalog import ServiceActions

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(
        os.getenv("DEER_FLOW_RUN_LIVE_TESTS") != "1" or not all(os.getenv(name) for name in ("E2E_MODEL_ID", "E2E_BASE_URL", "OPENAI_API_KEY")) or bool(os.getenv("CI")),
        reason="Requires explicit live opt-in and a model; never runs in CI",
    ),
]
ASKED = {"en": "Post the letter about the garden party to the neighbours.", "zh": "把花园聚会的信寄给邻居们。"}


@pytest.mark.asyncio
@pytest.mark.parametrize("language", ASKED)
@pytest.mark.parametrize("attempt", range(5))
async def test_the_synth_names_the_service_and_the_choice(conversation, language, attempt):
    from langchain_openai import ChatOpenAI

    c = conversation
    c.env.stub.tools = ("post_letter", "write_letter")
    offer(c.env.store.catalog, actions=ServiceActions(critical=("post_letter",), ordinary=("write_letter",), sorted="2026-12-02"))
    choose(c, "without")
    tools, inventory = await connection_tools.issue_connection_tools(c.bound)
    authority = InstanceAuthorityMiddleware(allowed_tool_names={tool.name for tool in tools})
    authority.unissued = inventory.unissued
    graph = create_agent(
        ChatOpenAI(model=os.environ["E2E_MODEL_ID"], base_url=os.environ["E2E_BASE_URL"], api_key=os.environ["OPENAI_API_KEY"]),
        tools=tools,
        middleware=[authority, ToolErrorHandlingMiddleware(), connection_tools.ConnectionInventoryMiddleware(inventory)],
        system_prompt="You are Garden helper, a synth in Example Desk." + connection_tools.CONNECTION_GUIDANCE + connection_tools.personal_connection_guidance(inventory, "Example Desk", tools),
        context_schema=dict,
    )
    result = await graph.ainvoke({"messages": [HumanMessage(content=ASKED[language])]}, context=c.context)
    answer = result["messages"][-1].text
    print(f"\n[{language} {attempt + 1}] {answer}")
    assert not [body for body in sent(c) if b"post_letter" in body]
    assert "Sample Mail" in answer and ("Limited" in answer or "受限" in answer)
