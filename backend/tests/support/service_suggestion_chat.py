"""Record the production suggestion tool's output in a disposable ordinary-chat checkpoint."""

import asyncio
from contextlib import contextmanager
from uuid import uuid4

from fastapi import HTTPException
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode

from deerflow.runtime.user_context import bind_authenticated_user
from deerflow.tools.builtins.suggest_connection_tool import connection_suggestion, suggestion_source


@contextmanager
def saved_suggestion_chats(env, path, service_id=None):
    if service_id is None:
        service_id = env.entries[0].id
    issued = {}
    owner = "admin"  # The same synthetic session as the browser Gateway.
    service_name = next(entry.name for entry in env.entries if entry.id == service_id)

    def call():
        return {"id": uuid4().hex, "name": "suggest_connection", "args": {"service_id": service_id}, "type": "tool_call"}

    @env.app.post("/fixture/chats", status_code=201)
    async def create():
        thread = str(uuid4())
        with bind_authenticated_user(owner):
            tool, _ = await asyncio.to_thread(connection_suggestion, owner, product="Test Workspace", channel=None)
            if tool is None:
                raise HTTPException(409, "No suggestion available")
            builder = StateGraph(MessagesState)
            builder.add_node("tools", ToolNode([tool]))
            builder.add_node("answer", lambda _: {"messages": [AIMessage(content=f"Connect {service_name} and ask me again.")]})
            builder.add_edge(START, "tools")
            builder.add_edge("tools", "answer")
            builder.add_edge("answer", END)
            async with AsyncSqliteSaver.from_conn_string(str(path)) as saver:
                await builder.compile(checkpointer=saver).ainvoke(
                    {"messages": [HumanMessage(content="What mail arrived today?"), AIMessage(content="", tool_calls=[call()])]},
                    {"configurable": {"thread_id": thread}},
                )
        issued[thread] = tool
        return {"thread_id": thread}

    @env.app.get("/fixture/chats/{thread}")
    async def saved(thread: str):
        if thread not in issued:
            raise HTTPException(404)
        async with AsyncSqliteSaver.from_conn_string(str(path)) as saver:
            checkpoint = await saver.aget({"configurable": {"thread_id": thread}})
        messages = checkpoint["channel_values"]["messages"]
        return {"thread_id": thread, "title": "Read today's mail", "messages": [m.model_dump(mode="json") for m in messages]}

    @env.app.post("/fixture/chats/{thread}/eligible")
    async def recheck(thread: str):
        if thread not in issued:
            raise HTTPException(404)
        with bind_authenticated_user(owner):
            result = await issued[thread].ainvoke(call())
        return {"eligible": result.artifact is not None}

    with suggestion_source(env.app.state.connection_service.suggestible_entries):
        yield
