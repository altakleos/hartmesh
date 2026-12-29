"""A synth's conversation is not read into another one, and a branch stays with the people of its source."""

import json
from types import SimpleNamespace

import pytest
from _storage_spaces_test_support import ALICE, BOB, operation
from test_agent_conversations import conversations, join
from test_agent_instances import create
from test_agent_instances import instances as instances
from test_conversation_access import _put, _setup

from app.gateway.conversation_access import prepare_conversation_reader, prepare_scheduled_conversation_reader
from deerflow.agent_instances.contract import AgentDenied
from deerflow.config.app_config import AppConfig

CONFIG = {"sandbox": {"use": "deerflow.sandbox.local:LocalSandboxProvider"}, "tools": [{"name": "read_conversation", "group": "conversation", "use": "deerflow.tools.conversation:read_conversation"}]}


@pytest.mark.asyncio
@pytest.mark.parametrize("reader", ["run", "schedule"])
async def test_an_ordinary_chat_reads_another_one_of_its_person_and_no_synths_conversation(instances, reader):
    """Not even one its person started, and is alone in."""
    agents, authority, threads, sf = await conversations(instances)
    agent = await create(agents, shared_with=BOB)
    own = await authority.create(actor=ALICE, instance_id=agent.id, creation_id=operation())
    other = await authority.create(actor=BOB, instance_id=agent.id, creation_id=operation())
    await join(sf, other, ALICE)
    ordinary = await threads.create(operation(), user_id="alice")
    reading = (await threads.create(operation(), user_id="alice"))["thread_id"]
    _, events, _, manager, request = _setup()
    ids = [row["thread_id"] for row in (ordinary, own, other)]
    for thread_id in ids:
        await _put(events, "what was said", thread=thread_id)
    context, config = SimpleNamespace(event_store=events, thread_store=threads), AppConfig.model_validate(CONFIG)
    if reader == "run":
        read, _ = prepare_conversation_reader(ids, request=request, user_id="alice", run_context=context, run_manager=manager, app_config=config, reading_thread_id=reading)
    else:
        read, _ = prepare_scheduled_conversation_reader(ids, owner_user_id="alice", run_context=context, run_manager=manager, app_config=config, reading_thread_id=reading)
    assert json.loads(await read(thread_id=ids[0], cursor=None, limit=10))["messages"][0]["text"] == "what was said"
    for thread_id in ids[1:]:
        answer = json.loads(await read(thread_id=thread_id, cursor=None, limit=10))
        assert answer["status"] == "unavailable" and answer["messages"] == []
        continued = json.loads(await read(thread_id=thread_id, message_seq=1, offset=0))
        assert continued["status"] == "unavailable"


@pytest.mark.asyncio
async def test_a_branch_of_a_conversation_the_person_is_not_in_is_refused(instances):
    agents, authority, _threads, sf = await conversations(instances)
    agent = await create(agents, custody="company", shared_with=BOB)
    source = await authority.create(actor=BOB, instance_id=agent.id, creation_id=operation())
    with pytest.raises(AgentDenied):
        await authority.create(actor=ALICE, instance_id=agent.id, creation_id=operation(), source_thread_id=source["thread_id"])
    await join(sf, source, ALICE)
    branch = await authority.create(actor=ALICE, instance_id=agent.id, creation_id=operation(), source_thread_id=source["thread_id"])
    assert branch["user_id"] == "alice" and not await authority.allowed(actor=BOB, thread_id=branch["thread_id"])
