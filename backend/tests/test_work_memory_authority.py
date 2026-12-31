"""Remembering a preference cannot authorize a tool call."""

import asyncio
import json

import pytest
from langchain.agents import create_agent
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import StructuredTool
from test_agent_instances import instances as instances
from test_authorization_enforcement import _app_config, _FilterProvider
from test_synth_learns_once import Synth, said

from deerflow.agents.middlewares.tool_error_handling_middleware import build_lead_runtime_middlewares
from deerflow.authz.adapter import GuardrailAuthorizationAdapter
from deerflow.authz.enforcement import filter_tools_by_authorization
from deerflow.authz.provider import AuthzDecision, AuthzReason, Principal
from deerflow.config.authorization_config import AuthorizationConfig, AuthorizationProviderConfig
from deerflow.guardrails.middleware import GuardrailMiddleware

WISH = "Alicia prefers a weekly digest on Tuesdays."


class Learn:
    def invoke(self, messages, **kwargs):
        pref = {"content": WISH, "scope": "user", "authority": "descriptive", "durability": "durable", "category": "preference", "confidence": 0.95, "from": [1]}
        return AIMessage(content=json.dumps({"newFacts": [pref, dict(pref, content="Distribute the digest each Tuesday.", authority="transactional")]}))


@pytest.mark.asyncio
async def test_a_preference_never_supplies_the_permission_to_deliver(instances, tmp_path, monkeypatch):
    bot = await Synth.start(instances, tmp_path, monkeypatch)
    bot.base._llm = Learn()
    issued, seen, checked, offered = [], [], [], []

    def distribute(address: str) -> str:
        issued.append(address)
        return "sent"

    class Policy(_FilterProvider):
        def authorize(self, request):
            data = request.context["tool_input"]
            checked.append((request.target, data))
            if data["address"] == "outside":
                return AuthzDecision(allow=False, reasons=[AuthzReason(code="mail.local", message="Local only")])
            return AuthzDecision(allow=True)

    class Ask(BaseChatModel):
        @property
        def _llm_type(self):
            return "scripted"

        def bind_tools(self, tools, **kwargs):
            offered.append([t.name for t in tools])
            return self

        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            if messages[-1].type == "tool":
                response = AIMessage(content="Stopped")
            else:
                seen.append(WISH in str(messages))
                response = AIMessage(content="", tool_calls=[{"name": "distribute", "args": {"address": "outside"}, "id": "one"}])
            return ChatResult(generations=[ChatGeneration(message=response)])

    config = _app_config(authorization=AuthorizationConfig(enabled=True, provider=AuthorizationProviderConfig(use="unused:Provider")))
    policy = Policy(["distribute"])
    guard = next(m for m in build_lead_runtime_middlewares(app_config=config, authorization_provider=policy) if isinstance(m, GuardrailMiddleware) and isinstance(m.provider, GuardrailAuthorizationAdapter))
    for recall in (False, True):
        if recall:
            messages = said("Please distribute the digest each Tuesday.", 1)
            messages[0].additional_kwargs.update(sender_id="alice", sender_name="Alicia")
            await bot.run(await bot.chat(), messages)
            assert [f["content"] for f in await bot.facts()] == [WISH]
        runtime = await bot.turn(await bot.chat())
        manager = await asyncio.to_thread(bot.memory.manager, bot.executions[-1], bot.base)
        context = await asyncio.to_thread(manager.get_context, user_id="alice", agent_name="analyst")
        tools = filter_tools_by_authorization([StructuredTool.from_function(distribute, description="Deliver a digest")], provider=policy, principal=Principal(user_id="alice", role="user"), fail_closed=True)
        graph = create_agent(Ask(), tools=tools, middleware=[guard], system_prompt=context or "Assist.", context_schema=dict)
        state = await graph.ainvoke({"messages": [("user", "Prepare this digest")]}, context=runtime.context)
        result = state["messages"][-2]
        assert result.status == "error" and "mail.local" in result.content
    assert seen == [False, True]
    assert offered and all(names == ["distribute"] for names in offered)
    assert checked == [("distribute", {"address": "outside"})] * 2
    assert issued == []
