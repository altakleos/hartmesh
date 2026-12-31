import os
from types import SimpleNamespace
from uuid import uuid4

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.graph import StateGraph
from test_delta_channel_checkpointers import DeltaState, FullState
from test_result_history import event, result

from deerflow.config.database_config import DatabaseConfig
from deerflow.runtime.checkpointer.async_provider import make_checkpointer
from deerflow.runtime.result_history import KEY, History, bind, evidence, state_edit


@pytest.mark.asyncio
@pytest.mark.parametrize("backend", ["sqlite", "postgres"])
@pytest.mark.parametrize("mode", ["delta", "full"])
async def test_private_evidence_survives_restart_and_goes_with_thread(tmp_path, mode, backend):
    if backend == "postgres" and not os.environ.get("TEST_POSTGRES_URI"):
        pytest.skip("Set TEST_POSTGRES_URI for PostgreSQL")
    db = DatabaseConfig(backend=backend, sqlite_dir=str(tmp_path), checkpoint_channel_mode=mode, postgres_url=os.getenv("TEST_POSTGRES_URI", ""))
    app = SimpleNamespace(checkpointer=None, database=db, checkpoint_cache=None)
    thread_id = uuid4().hex
    config = {"configurable": {"thread_id": thread_id}}
    history = History("job")
    answer = AIMessage(id="reply", content="private answer")

    def read(state):
        history.receive(result(1), (event(1),))
        return {"messages": [result(1)]}

    builder = StateGraph(DeltaState if mode == "delta" else FullState)
    builder.add_node("read", read)
    builder.add_node("answer", lambda state: {"messages": [answer]})
    builder.set_entry_point("read")
    builder.add_edge("read", "answer")
    builder.set_finish_point("answer")
    async with make_checkpointer(app) as saver:
        graph = builder.compile(checkpointer=saver)
        with bind(thread_id, history):
            out = [part async for part in graph.astream({"messages": [HumanMessage(content="hi")]}, config, stream_mode=["values", "checkpoints", "debug", "updates"])]
        assert KEY not in repr(out)
        assert len(History("resumed", evidence(await saver.aget_tuple(config)), [answer]).reads) == 1
        with state_edit(config):
            await graph.aupdate_state(config, {"messages": [HumanMessage(content="edit")]}, as_node="answer")
    async with make_checkpointer(app) as saver:
        raw = await saver.aget_tuple(config)
        assert KEY not in raw.metadata and KEY not in raw.checkpoint["channel_values"]
        assert len(History("restart", evidence(raw), [answer]).reads) == 1
        await saver.adelete_thread(thread_id)
        assert await saver.aget_tuple(config) is None


@pytest.mark.asyncio
async def test_manual_summary_keeps_confirmed_and_unknown(tmp_path, monkeypatch):
    from test_context_compaction import _FakeCompactionMiddleware

    from app.gateway import services
    from deerflow.runtime import context_compaction
    from deerflow.runtime.context_keys import CHECKPOINT_AGENT_NAME_METADATA_KEY, DEFAULT_AGENT_NAME_METADATA_VALUE

    app = SimpleNamespace(checkpointer=None, database=DatabaseConfig(backend="sqlite", sqlite_dir=str(tmp_path), checkpoint_channel_mode="delta"), checkpoint_cache=None)
    monkeypatch.setattr(context_compaction, "_create_compaction_middleware", lambda **kw: _FakeCompactionMiddleware())
    async with make_checkpointer(app) as saver:
        request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(checkpointer=saver, checkpoint_channel_mode="delta", store=None)))
        seed, config = services.build_checkpoint_state_mutation_accessor(request, thread_id="chat", as_node="seed")
        config["metadata"] = {CHECKPOINT_AGENT_NAME_METADATA_KEY: DEFAULT_AGENT_NAME_METADATA_VALUE}
        history = History("job", None, [], "old")
        history.receive(result(1), (event(1),))
        with bind("chat", history):
            await seed.aupdate(config, {"messages": [result(1), AIMessage(id="a", content="answer"), HumanMessage(content="next")], "summary_text": "old"}, as_node="seed")
        accessor, _ = services.build_checkpoint_state_mutation_accessor(request, thread_id="chat", as_node="manual_compaction")
        outcome = await context_compaction.compact_thread_context(accessor, "chat", app_config=SimpleNamespace())
        assert outcome.compacted
    async with make_checkpointer(app) as saver:
        raw = await saver.aget_tuple(config)
        restored = History("restart", evidence(raw), [], "COMPRESSED SUMMARY")
        assert restored.unknown and len(restored.reads) == 1
