"""A served Gateway whose model calls a remote MCP tool that asks first. Only inference is synthetic.

``AskModel`` calls the first bound tool whose name ends with ``echo`` when the
person's latest visible message contains ``ASK``, and otherwise answers with
the last tool result's text. Every message list it is given is kept in
``SEEN``.
"""

from __future__ import annotations

import json
from contextlib import contextmanager

import yaml
from _turn_phase_probe_model import ProbeStreamingChatModel
from langchain_core.messages import AIMessageChunk, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGenerationChunk
from test_turn_phase_gateway_stream_e2e import _MINIMAL_CONFIG_YAML, _run_body, serve_gateway

ASK = "Send the reply to the supplier."
SEEN: list[list] = []
BOUND: list[str] = []


class AskModel(ProbeStreamingChatModel):
    def bind_tools(self, tools, *, tool_choice=None, **kwargs):
        BOUND[:] = [str(getattr(tool, "name", None) or tool.get("name")) for tool in tools or []]
        return self

    async def _astream(self, messages, *args, **kwargs):
        SEEN.append(list(messages))
        visible = [message for message in messages if isinstance(message, HumanMessage) and not message.additional_kwargs.get("hide_from_ui")]
        last = messages[-1]
        if visible and ASK in visible[-1].text and isinstance(last, HumanMessage) and last is visible[-1]:
            name = next(name for name in BOUND if name.endswith("echo"))
            call = {"name": name, "id": f"ask-{len(SEEN)}", "index": 0, "args": json.dumps({"text": "send it"})}
            yield ChatGenerationChunk(message=AIMessageChunk(content="", tool_call_chunks=[call]))
            return
        reply = last.text if isinstance(last, ToolMessage) else "Noted."
        yield ChatGenerationChunk(message=AIMessageChunk(content=f"Result: {reply}"))


@contextmanager
def serve_asking_gateway(home, stub):
    config = yaml.safe_load(_MINIMAL_CONFIG_YAML)
    config["models"][0]["use"] = "_service_question_gateway:AskModel"
    config["run_events"] = {"backend": "db"}
    extensions = {"mcpServers": {"records": {"type": "http", "url": stub.url("/mcp"), "enabled": True}}, "skills": {}}
    with serve_gateway(home, config_yaml=yaml.safe_dump(config), extensions_json=json.dumps(extensions)) as gateway:
        yield gateway


def answer_body(request_id, value, *, text=None):
    response = {"version": 1, "kind": "human_input_response", "source": "service_question", "request_id": request_id, "response_kind": "option", "option_id": value, "value": value}
    body = _run_body(text if text is not None else f"My answer is: {value}")
    body["input"]["messages"][0]["additional_kwargs"] = {"hide_from_ui": True, "human_input_response": response}
    return body
