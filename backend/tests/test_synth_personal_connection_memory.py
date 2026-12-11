"""A later reader can benefit from a shared synth's learning without using the sender's account."""

import asyncio
import json
import re
from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

import pytest
from langchain_core.messages import AIMessage, ToolMessage
from support.service_gateway import local_gateway
from test_agent_instance_memory import backend
from test_company_credential_authority import connected as connected
from test_compose_user_assignment import account_storage as account_storage
from test_compose_user_assignment import seated_accounts as seated_accounts
from test_service_connection_acceptance import connect, enable
from test_synth_account_commands import world as world
from test_synth_memory import memory_enabled_for_synth_tests as memory_enabled_for_synth_tests
from test_synth_memory import run_for, stamped
from test_synth_personal_connection_routes import browser

from deerflow.agent_instances import connection_tools
from deerflow.agent_instances.contract import AgentDenied, NotOwner
from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY, ConnectionOrigin
from deerflow.agent_instances.memory import InstanceMemory, instance_memory_service
from deerflow.agent_instances.sharing import change_person
from deerflow.agents.lead_agent.prompt import _get_memory_context
from deerflow.agents.memory import manager as managers
from deerflow.agents.memory.manager import memory_execution_scope
from deerflow.agents.middlewares.memory_middleware import MemoryMiddleware
from deerflow.config import app_config
from deerflow.persistence.agent_instances.model import AgentMemoryRow
from deerflow.persistence.models.run_event import RunEventRow, RunEventThreadSeqRow
from deerflow.runtime.events.store.db import DbRunEventStore
from deerflow.runtime.journal import RunJournal
from deerflow.spaces.contract import PrincipalRef


class ExtractReplyFact:
    """The model can extract only a fact from the final assistant turn in its real input."""

    def __init__(self):
        self.inputs = []

    def invoke(self, prompt, config=None):
        turns = next(message.content for message in prompt if message.type == "human")
        self.inputs.append(turns)
        match = re.search(r"Assistant: (Packing line [a-f0-9]+ uses amber batch labels\.)", turns)
        facts = [{"content": match[1], "category": "context", "confidence": 1.0, "scope": "user", "durability": "durable", "authority": "descriptive"}] if match else []
        return SimpleNamespace(content=json.dumps({"newFacts": facts, "user": {}, "history": {}, "factsToRemove": []}))


@pytest.mark.asyncio
async def test_later_shared_reader_gets_the_learned_fact_without_the_source_connection_or_conversation(world, connected, tmp_path, monkeypatch):
    sender = PrincipalRef("human", world.owner)
    later_reader = PrincipalRef("human", world.peer)
    synth = await world.synth()
    chat, run = await run_for(world.authority, sender, synth)
    run = replace(run, connection_origin=ConnectionOrigin("message"))
    agent_name = run.definition.config["name"].lower()
    fact = f"Packing line {uuid4().hex[:8]} uses amber batch labels."
    trace = "raw routing annotation " + uuid4().hex
    path = f"/api/agent-instances/{synth.id}/my-connections"
    monkeypatch.setattr(app_config, "agent_connections_enabled", lambda: True)
    monkeypatch.setattr(connection_tools, "connections_enabled", lambda: True)
    base = backend(tmp_path)
    base._llm = model = ExtractReplyFact()
    monkeypatch.setattr(managers, "_get_host_memory_manager", lambda: base)
    async with world.sf.kw["bind"].begin() as db:
        for table in (RunEventRow.__table__, RunEventThreadSeqRow.__table__):
            await db.run_sync(lambda conn: table.create(conn, checkfirst=True))

    with local_gateway(connected.store.sessions, connected.store.cipher, tmp_path, monkeypatch, actor_id=world.owner) as configure:
        env = configure("sample-mail")
        mail = env.providers["sample-mail"]
        mail.tool_results = {"read_message": fact + "\n" + trace}
        async with env.client as client:
            await enable(client, env.entries[0], mail)
            await connect(client, env.entries[0], mail, scope="personal")
        service = env.app.state.connection_service
        async with browser(world, monkeypatch, world.owner, service) as client:
            assert (await client.put(path + "/sample-mail")).status_code == 204
        journal = RunJournal(thread_id=run.thread_id, run_id=uuid4().hex, event_store=DbRunEventStore(world.sf), user_id=world.owner)
        context = {AGENT_EXECUTION_CONTEXT_KEY: run, "thread_id": run.thread_id, "user_id": world.owner, "__run_journal": journal}
        monkeypatch.setattr(connection_tools, "_execution_context", lambda: context)
        tools, _ = await connection_tools.issue_connection_tools(run)
        tool = next(t for t in tools if t.name == "my_sample-mail_read_message")
        call = {"name": tool.name, "args": {}, "id": "read-message", "type": "tool_call"}
        result = await tool.ainvoke(call)
        assert isinstance(result, ToolMessage) and str(result.text).splitlines() == [fact, trace]
        # The visible reply summarizes the result. Neither the question nor the extractor supplies this fact independently.
        messages = [
            stamped("Please check the label convention in my message.", world.owner, "Sender"),
            AIMessage(content="", tool_calls=[call]),
            result,
            AIMessage(content=str(result.text).splitlines()[0]),
        ]
        await MemoryMiddleware(agent_name=agent_name).aafter_agent({"messages": messages}, SimpleNamespace(context=context))
        assert await asyncio.to_thread(instance_memory_service(world.service).shutdown_flush, 10)
        assert len(model.inputs) == 1 and fact in model.inputs[0] and trace not in model.inputs[0]
        async with world.sf() as db:
            memory_doc = (await db.get(AgentMemoryRow, synth.id)).document
        assert [stored["content"] for stored in memory_doc["facts"]] == [fact]
        secrets = [*mail.authority.access, *mail.authority.refresh, mail.client_secret, trace]
        assert not any(value in json.dumps(memory_doc) for value in secrets)

        # Share only after the memory is committed, then read through a new SQL-backed memory manager.
        with pytest.raises(AgentDenied):
            await run_for(world.authority, later_reader, synth)
        await change_person(world.service, actor=sender, instance_id=synth.id, user_id=world.peer, share=True)
        assert not await world.authority.allowed(actor=later_reader, thread_id=chat["thread_id"])
        world.service.memory_service = InstanceMemory(world.service)
        _, reader_run = await run_for(world.authority, later_reader, synth)
        reader_run = replace(reader_run, connection_origin=ConnectionOrigin("message"))
        with memory_execution_scope(reader_run):
            prompt = await asyncio.to_thread(_get_memory_context, agent_name, user_id=world.peer)
        assert fact in prompt and not any(value in prompt for value in secrets)
        with pytest.raises(NotOwner):
            await world.service.memory_service.bind(actor=later_reader, instance_id=synth.id)

        reader_journal = RunJournal(thread_id=reader_run.thread_id, run_id=uuid4().hex, event_store=DbRunEventStore(world.sf), user_id=world.peer)
        context.update({AGENT_EXECUTION_CONTEXT_KEY: reader_run, "thread_id": reader_run.thread_id, "user_id": world.peer, "__run_journal": reader_journal})
        requests = len(mail.requests)
        reader_tools, _ = await connection_tools.issue_connection_tools(reader_run)
        assert not any(t.name.startswith("my_sample-mail_") for t in reader_tools)
        with pytest.raises(connection_tools.ConnectionRefused) as refused:
            await tool.ainvoke({**call, "id": "later-reader"})
        assert refused.value.reason == "not-requester" and len(mail.requests) == requests
        for user in (world.owner, world.peer):
            assert fact not in await asyncio.to_thread(base.get_context, user, agent_name=agent_name)
        unrelated = await world.synth("private")
        _, unrelated_run = await run_for(world.authority, sender, unrelated)
        with memory_execution_scope(unrelated_run):
            assert fact not in await asyncio.to_thread(_get_memory_context, unrelated_run.definition.config["name"], user_id=world.owner)
