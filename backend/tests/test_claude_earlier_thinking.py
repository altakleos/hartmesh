"""Chats go on when something before Claude's earlier thinking changed.

``FakeClaude`` answers as the documentation of preserved thinking says the
service does: a thinking block's signature records the system prompt, the
tools, the messages before it and the previous thinking block. A checking model
refuses a request in which one of them differs, unless it is asked to drop the
blocks that no longer fit.
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import re

import anthropic
import httpx
import pytest
from langchain.agents import create_agent
from langchain_core.language_models.fake_chat_models import FakeListChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver

from deerflow.agents.middlewares.durable_context_middleware import DurableContextMiddleware
from deerflow.agents.middlewares.summarization_middleware import DeerFlowSummarizationMiddleware
from deerflow.agents.thread_state import ThreadState
from deerflow.models.anthropic import FilteredChatAnthropic
from deerflow.models.claude_provider import ApiKeyClaudeChatModel, ClaudeChatModel
from deerflow.projects.context import build_project_context_message

BETA = "thinking-binding-controls-2026-08-01"
CHECKING = ("claude-fable-5-2", "claude-opus-5-6", "claude-opus-5-5", "claude-sonnet-5-6", "claude-sonnet-5-5", "claude-haiku-5-5")
NOT_CHECKING = ("claude-opus-5", "claude-sonnet-5", "claude-sonnet-4-6", "claude-opus-4-8")
ADAPTERS = [FilteredChatAnthropic, ApiKeyClaudeChatModel, ClaudeChatModel]
GATEWAY = "https://models.example.com"
THINKING = ("thinking", "redacted_thinking")

READ_FILE = {"name": "read_file", "description": "Read a file.", "input_schema": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}}
SEARCH = {"name": "search", "description": "Search the archive.", "input_schema": {"type": "object", "properties": {}}}


class Refused(Exception):
    pass


def _plain(value):
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items() if key != "cache_control"}
    return [_plain(item) for item in value] if isinstance(value, list) else value


def _blocks(content) -> list[dict]:
    return [{"type": "text", "text": content}] if isinstance(content, str) else _plain(content)


class FakeClaude:
    def __init__(self, *, takes_beta: bool = True) -> None:
        self.takes_beta = takes_beta
        self.thinks = True
        self.other_changes: list[dict] = []
        self.requests: list[dict] = []
        self.headers: list[httpx.Headers] = []
        self.dropped: list[int] = []
        self.refusals: list[str] = []
        self.replies: list[dict] = []

    def _fingerprint(self, body: dict, before: list, previous: str | None) -> str:
        record = [_blocks(body.get("system") or ""), _plain(body.get("tools") or []), before, previous]
        return hashlib.sha256(json.dumps(record, sort_keys=True).encode()).hexdigest()[:24]

    def _check(self, body: dict, betas: list[str]) -> str:
        """Refuse a request as documented; return the fingerprint for the next thinking block."""
        model, thinking = body["model"], body.get("thinking") or {"type": "adaptive"}
        if BETA in betas and not self.takes_beta:
            raise Refused(f"Unexpected value(s) `{BETA}` for the `anthropic-beta` header.")
        behavior = (thinking.get("block_binding") or {}).get("prefix_mismatch_behavior")
        if "block_binding" in thinking and (BETA not in betas or thinking["type"] not in ("adaptive", "enabled")):
            raise Refused("thinking.block_binding: Extra inputs are not permitted")
        if thinking["type"] == "disabled" and model in CHECKING and model != "claude-haiku-5-5":
            raise Refused('"thinking.type.disabled" is not supported for this model.')

        before: list = []
        previous, dropped, open_calls = None, 0, set()
        self.changes = []
        for position, message in enumerate(body["messages"]):
            content = _blocks(message["content"])
            if not content:
                raise Refused(f"messages.{position}: all messages must have non-empty content")
            results = {block["tool_use_id"] for block in content if block["type"] == "tool_result"}
            if results != open_calls:
                raise Refused(f"messages.{position}: `tool_use` and `tool_result` blocks do not match")
            open_calls = {block["id"] for block in content if block["type"] == "tool_use"}
            for block in content:
                if block["type"] not in THINKING:
                    before.append([message["role"], block])
                    continue
                writer, fingerprint = (block.get("signature") or block.get("data")).split("|")
                # A block this model cannot read is dropped without an error; no other rule covers it.
                if writer != model:
                    self.changes.append({"type": "thinking_dropped", "path": f"messages.{position}", "reason": "model_binding_mismatch"})
                    continue
                if model in CHECKING and fingerprint != self._fingerprint(body, before, previous):
                    if behavior != "drop_block":
                        raise Refused("Invalid `signature` in `thinking` block. The block is bound to a different conversation.")
                    dropped += 1
                    self.changes.append({"type": "thinking_dropped", "path": f"messages.{position}", "reason": "prefix_binding_mismatch"})
                previous = fingerprint
        self.dropped.append(dropped)
        return f"{model}|{self._fingerprint(body, before, previous)}"

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.requests.append(body)
        self.headers.append(request.headers)
        try:
            signature = self._check(body, [beta.strip() for beta in request.headers.get("anthropic-beta", "").split(",") if beta.strip()])
        except Refused as refusal:
            self.refusals.append(str(refusal))
            return httpx.Response(400, json={"type": "error", "error": {"type": "invalid_request_error", "message": str(refusal)}})
        answer = self.replies.pop(0) if self.replies else {"type": "text", "text": "Done."}
        content = [{"type": "thinking", "thinking": "Let me see.", "signature": signature}, answer] if self.thinks else [answer]
        message = {
            "id": f"msg_{len(self.requests)}",
            "type": "message",
            "role": "assistant",
            "model": body["model"],
            "content": content,
            "stop_reason": "tool_use" if answer["type"] == "tool_use" else "end_turn",
            "stop_sequence": None,
            "usage": {"input_tokens": 10, "output_tokens": 5},
        }
        if BETA in request.headers.get("anthropic-beta", ""):
            message["input_transformations"] = [*self.changes, *self.other_changes]
        if not body.get("stream"):
            return httpx.Response(200, json=message)
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, text=_events(message))


def _events(message: dict) -> str:
    events = [{"type": "message_start", "message": {**message, "content": [], "stop_reason": None}}]
    for index, block in enumerate(message["content"]):
        if block["type"] == "thinking":
            start = {**block, "thinking": "", "signature": ""}
            deltas = [{"type": "thinking_delta", "thinking": block["thinking"]}, {"type": "signature_delta", "signature": block["signature"]}]
        elif block["type"] == "tool_use":
            start, deltas = {**block, "input": {}}, [{"type": "input_json_delta", "partial_json": json.dumps(block["input"])}]
        else:
            start, deltas = {**block, "text": ""}, [{"type": "text_delta", "text": block["text"]}]
        events.append({"type": "content_block_start", "index": index, "content_block": start})
        events += [{"type": "content_block_delta", "index": index, "delta": delta} for delta in deltas]
        events.append({"type": "content_block_stop", "index": index})
    events.append({"type": "message_delta", "delta": {"stop_reason": message["stop_reason"], "stop_sequence": None}, "usage": {"output_tokens": 5}})
    events.append({"type": "message_stop"})
    return "".join(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n" for event in events)


def _model(adapter, service: FakeClaude, model: str = "claude-opus-5-5", **settings):
    client = adapter(model=model, api_key="sk-ant-offline", max_tokens=4096, max_retries=0, **{"base_url": "https://api.anthropic.com", **settings})
    params = client._client_params
    client.__dict__["_client"] = anthropic.Anthropic(**{**params, "http_client": httpx.Client(transport=httpx.MockTransport(service))})
    client.__dict__["_async_client"] = anthropic.AsyncAnthropic(**{**params, "http_client": httpx.AsyncClient(transport=httpx.MockTransport(service))})
    return client


def _ask(model, messages, *, mode: str = "invoke", tools=(READ_FILE,), **kwargs):
    bound = model.bind_tools(list(tools)) if tools else model
    if mode == "invoke":
        return bound.invoke(messages, **kwargs)
    if mode == "ainvoke":
        return asyncio.run(bound.ainvoke(messages, **kwargs))

    async def gather():
        return [chunk async for chunk in bound.astream(messages, **kwargs)]

    chunks = list(bound.stream(messages, **kwargs)) if mode == "stream" else asyncio.run(gather())
    whole = chunks[0]
    for chunk in chunks[1:]:
        whole += chunk
    return AIMessage(content=whole.content, tool_calls=whole.tool_calls)


def _call(number: int, path: str = "notes.md") -> dict:
    return {"type": "tool_use", "id": f"toolu_{number}", "name": "read_file", "input": {"path": path}}


SYSTEM = SystemMessage(content="You are helpful. Today is 2026-03-01.")


def _chat(model, service: FakeClaude, mode: str = "invoke", *, open_loop: bool = False) -> list:
    """One answered question and a second one that read a file; its result is the last message."""
    messages = [SYSTEM, HumanMessage(content="Hello")]
    messages.append(_ask(model, messages, mode=mode))
    messages.append(HumanMessage(content="Summarise my notes"))
    for number in range(2):
        service.replies.append(_call(number))
        messages.append(_ask(model, messages, mode=mode))
        messages.append(ToolMessage(content="Buy bread.", tool_call_id=f"toolu_{number}"))
    if not open_loop:
        messages.append(_ask(model, messages, mode=mode))
        messages.append(HumanMessage(content="And now?"))
    assert service.refusals == []
    return messages


def _compacted(messages):
    # The first exchange and the question went into a summary; the loop's last round stays.
    return [SYSTEM, HumanMessage(content="Summary: the person asked for a summary of their notes."), *messages[-2:]]


def _durable(messages):
    return [messages[0], HumanMessage(content="<durable_context_data>\nfile: notes.md\n</durable_context_data>"), *messages[1:]]


def _project_moved(messages):
    # Each request puts the note before the newest question; earlier thinking saw it elsewhere.
    return [*messages[:-1], build_project_context_message("<project>Bakery</project>", "run-2"), messages[-1]]


def _new_date(messages):
    return [SystemMessage(content=SYSTEM.content.replace("03-01", "03-02")), *messages[1:]]


def _notice_gone(messages):
    return [message for message in messages if message.content != "Hello"]


CHANGES = {
    "compaction_in_a_tool_loop": (_compacted, True, (READ_FILE,)),
    "durable_context_after_a_tool_result": (_durable, True, (READ_FILE,)),
    "second_turn_with_a_new_date": (_new_date, False, (READ_FILE,)),
    "changed_tool_list": (list, False, (READ_FILE, SEARCH)),
    "changed_tool_list_in_a_tool_loop": (list, True, (READ_FILE, SEARCH)),
    "one_call_notice_gone": (_notice_gone, False, (READ_FILE,)),
}


def _thinking_in(body: dict) -> list[dict]:
    return [block for message in body["messages"] if isinstance(message["content"], list) for block in message["content"] if block["type"] in THINKING]


@pytest.mark.parametrize("mode", ["invoke", "stream", "ainvoke", "astream"])
@pytest.mark.parametrize("change", CHANGES)
@pytest.mark.parametrize("adapter", ADAPTERS)
def test_a_chat_goes_on_after_a_change(adapter, change, mode):
    edit, open_loop, tools = CHANGES[change]
    service = FakeClaude()
    model = _model(adapter, service)
    chat = edit(_chat(model, service, mode, open_loop=open_loop))
    saved = [message.model_dump() for message in chat]

    answer = _ask(model, chat, mode=mode, tools=tools)

    assert service.refusals == []
    assert service.dropped[-1] > 0
    assert any(block.get("text") == "Done." for block in answer.content)
    assert [message.model_dump() for message in chat] == saved
    # The thinking that follows the change is kept: only the old blocks are dropped again.
    dropped = service.dropped[-1]
    result = [ToolMessage(content="Milk.", tool_call_id="toolu_9")]
    service.replies.append(_call(9))
    chat += [answer, HumanMessage(content="Go on")]
    chat += [_ask(model, chat, mode=mode, tools=tools), *result]
    _ask(model, chat, mode=mode, tools=tools)
    assert service.refusals == []
    assert service.dropped[-1] == dropped


@pytest.mark.parametrize("adapter", ADAPTERS)
def test_a_project_note_that_moves_to_the_newest_question(adapter):
    service = FakeClaude()
    model = _model(adapter, service)
    history = [SYSTEM, HumanMessage(content="What do we sell?")]
    for question in ("And on Sunday?", "And at night?"):
        answer = _ask(model, _project_moved(history))
        history += [answer, HumanMessage(content=question)]
    _ask(model, _project_moved(history))
    assert service.refusals == []
    assert service.dropped == [0, 1, 2]


@pytest.mark.parametrize("adapter", ADAPTERS)
def test_a_chat_refused_before_goes_on(adapter):
    """The refusal left nothing in the chat but the person's repeated questions."""
    service = FakeClaude()
    model = _model(adapter, service)
    chat = _new_date(_chat(model, service))
    chat += [HumanMessage(content="Hello?"), HumanMessage(content="Are you there?")]
    _ask(model, chat)
    assert service.refusals == []


@pytest.mark.parametrize("adapter", ADAPTERS)
@pytest.mark.parametrize("other", ["claude-sonnet-5-6", "claude-sonnet-5"])
def test_switching_the_model_and_back(adapter, other):
    service = FakeClaude()
    first, second = _model(adapter, service), _model(adapter, service, other)
    chat = _chat(first, service)
    chat += [_ask(second, chat), HumanMessage(content="Back again")]
    _ask(first, chat)
    assert service.dropped[-1] == 0
    _ask(first, _new_date(chat))
    assert service.refusals == []
    assert service.dropped[-1] == 4


@pytest.mark.parametrize("adapter", ADAPTERS)
def test_unchanged_chat_keeps_its_thinking_and_its_beginning(adapter):
    service = FakeClaude()
    model = _model(adapter, service)
    _chat(model, service)
    assert service.dropped == [0, 0, 0, 0]
    first, *later = service.requests
    assert "thinking" not in first and BETA not in service.headers[0].get("anthropic-beta", "")
    for before, after in zip(later, later[1:]):
        # What a prompt cache compares: the same settings, and the earlier messages first.
        assert before["thinking"] == after["thinking"] == {"type": "adaptive", "block_binding": {"prefix_mismatch_behavior": "drop_block"}}
        assert (_plain(before["system"]), _plain(before["tools"])) == (_plain(after["system"]), _plain(after["tools"]))
        earlier = [[message["role"], _blocks(message["content"])] for message in before["messages"]]
        assert [[message["role"], _blocks(message["content"])] for message in after["messages"]][: len(earlier)] == earlier
    assert len(_thinking_in(later[-1])) == 3


@pytest.mark.parametrize("adapter", ADAPTERS)
@pytest.mark.parametrize("model_name", NOT_CHECKING)
def test_models_that_do_not_check_get_the_same_request(adapter, model_name, monkeypatch):
    service = FakeClaude()
    model = _model(adapter, service, model_name, thinking={"type": "adaptive"}, betas=["context-management-2025-06-27"])
    chat = _new_date(_chat(model, service))
    _ask(model, chat)
    monkeypatch.setattr("deerflow.models.preserved_thinking.allow_changed_beginning", lambda payload, **_: None)
    _ask(model, chat)
    assert service.requests[-1] == service.requests[-2]
    assert service.headers[-1].get("anthropic-beta") == service.headers[-2].get("anthropic-beta") == "context-management-2025-06-27"


@pytest.mark.parametrize("adapter", ADAPTERS)
@pytest.mark.parametrize("change", ["compaction_in_a_tool_loop", "durable_context_after_a_tool_result", "second_turn_with_a_new_date"])
def test_with_thinking_off_the_request_carries_no_earlier_thinking(adapter, change):
    edit, open_loop, tools = CHANGES[change]
    service = FakeClaude()
    chat = edit(_chat(_model(adapter, service, "claude-haiku-5-5"), service, open_loop=open_loop))
    saved = [message.model_dump() for message in chat]
    _ask(_model(adapter, service, "claude-haiku-5-5", thinking={"type": "disabled"}), chat, tools=tools)
    body = service.requests[-1]
    assert service.refusals == []
    assert body["thinking"] == {"type": "disabled"}
    assert _thinking_in(body) == []
    calls = [block["id"] for message in body["messages"] for block in _blocks(message["content"]) if block["type"] == "tool_use"]
    assert calls == [call["id"] for message in chat if isinstance(message, AIMessage) for call in message.tool_calls]
    assert [message.model_dump() for message in chat] == saved


@pytest.mark.parametrize("adapter", ADAPTERS)
def test_an_address_that_may_not_take_the_beta(adapter):
    service = FakeClaude(takes_beta=False)
    model = _model(adapter, service, base_url=GATEWAY)
    _ask(model, _new_date(_chat(model, service)))
    assert service.refusals == []
    assert all(_thinking_in(body) == [] and "thinking" not in body for body in service.requests)


@pytest.mark.parametrize("adapter", ADAPTERS)
def test_an_operator_can_say_that_the_address_takes_the_beta(adapter):
    service = FakeClaude()
    model = _model(adapter, service, base_url=GATEWAY, betas=[BETA])
    _ask(model, _new_date(_chat(model, service)))
    assert service.refusals == []
    assert service.dropped[-1] == 4


@pytest.mark.parametrize(
    "address, asked",
    [
        ("https://api.anthropic.com/", True),
        ("https://acme.services.ai.azure.com/anthropic", True),
        ("https://aws-external-anthropic.us-west-2.api.aws", True),
        ("https://bedrock-mantle.eu-west-1.api.aws/anthropic", True),
        ("https://api.anthropic.com.example.com", False),
        ("http://localhost:4000", False),
    ],
)
def test_which_addresses_are_asked_to_drop(address, asked):
    service = FakeClaude()
    model = _model(FilteredChatAnthropic, service, base_url=address)
    _ask(model, _chat(model, service))
    assert ("block_binding" in service.requests[-1].get("thinking", {})) is asked
    assert bool(_thinking_in(service.requests[-1])) is asked


def test_without_an_address_the_sdk_s_own_variable_counts(monkeypatch):
    from deerflow.models.preserved_thinking import allow_changed_beginning

    def asked() -> bool:
        payload = {"model": "claude-opus-5-5", "messages": [{"role": "assistant", "content": [{"type": "thinking"}, {"type": "text"}]}]}
        allow_changed_beginning(payload, address=None, default_headers=None)
        return "extra_body" in payload

    monkeypatch.delenv("ANTHROPIC_BASE_URL", raising=False)
    assert asked()
    monkeypatch.setenv("ANTHROPIC_BASE_URL", GATEWAY)
    assert not asked()


@pytest.mark.parametrize("adapter", ADAPTERS)
@pytest.mark.parametrize(
    "settings, call, betas",
    [
        ({"betas": ["one-2026-01-01"]}, {}, ["one-2026-01-01", BETA]),
        ({"default_headers": {"anthropic-beta": "two-2026-01-01, one-2026-01-01"}}, {}, ["two-2026-01-01", "one-2026-01-01", BETA]),
        ({"betas": ["one-2026-01-01"]}, {"extra_headers": {"anthropic-beta": "three-2026-01-01"}}, ["three-2026-01-01", BETA]),
        ({"betas": [BETA]}, {}, [BETA]),
    ],
)
def test_the_operator_s_betas_and_thinking_settings_stay(adapter, settings, call, betas):
    service = FakeClaude()
    thinking = {"type": "adaptive", "display": "summarized"}
    model = _model(adapter, service, thinking=thinking, **settings)
    given = copy.deepcopy((model.betas, model.default_headers, call))
    _ask(model, _new_date(_chat(model, service)), **call)
    assert service.refusals == []
    assert service.headers[-1]["anthropic-beta"].split(",") == betas
    assert service.requests[-1]["thinking"] == {**thinking, "block_binding": {"prefix_mismatch_behavior": "drop_block"}}
    assert (model.betas, model.default_headers, call) == given
    assert model.thinking == {"type": "adaptive", "display": "summarized"}


@pytest.mark.parametrize("adapter", ADAPTERS)
def test_an_operator_who_wants_the_refusal_gets_it(adapter):
    service = FakeClaude()
    model = _model(adapter, service, betas=[BETA], thinking={"type": "adaptive", "block_binding": {"prefix_mismatch_behavior": "error"}})
    chat = _new_date(_chat(model, service))
    with pytest.raises(anthropic.BadRequestError, match="bound to a different conversation"):
        _ask(model, chat)


def test_thinking_given_in_the_extra_body_carries_the_setting():
    service = FakeClaude()
    extra = {"thinking": {"type": "adaptive"}}
    model = _model(FilteredChatAnthropic, service, model_kwargs={"extra_body": extra})
    _ask(model, _new_date(_chat(model, service)))
    assert service.refusals == []
    assert service.dropped[-1] == 4
    assert extra == {"thinking": {"type": "adaptive"}}


def test_a_beta_header_taken_out_for_one_call_means_no_earlier_thinking():
    service = FakeClaude()
    model = _model(FilteredChatAnthropic, service)
    _ask(model, _new_date(_chat(model, service)), extra_headers={"anthropic-beta": anthropic.Omit()})
    assert service.refusals == []
    assert _thinking_in(service.requests[-1]) == []


def test_an_answer_of_thinking_alone_leaves_no_empty_message():
    service = FakeClaude()
    model = _model(FilteredChatAnthropic, service, base_url=GATEWAY)
    chat = [HumanMessage(content="Hi"), AIMessage(content=[{"type": "redacted_thinking", "data": "claude-opus-5-5|x"}]), HumanMessage(content="Still there?")]
    _ask(model, chat)
    assert service.refusals == []
    assert [message["role"] for message in service.requests[-1]["messages"]] == ["user", "user"]


@pytest.mark.parametrize(
    "name, checks",
    [
        *((name, True) for name in CHECKING),
        *((name, False) for name in NOT_CHECKING),
        ("claude-4.5-sonnet", False),
        ("claude-4-sonnet", False),
        ("claude-4-sonnet-20250514", False),
        ("claude-3-5-sonnet-20241022", False),
        ("claude-5.5-sonnet", True),
        ("claude-opus-4-7-1m", False),
        ("claude-opus-5-1m", False),
        ("claude-opus-5-5-1m", True),
        ("claude-opus-5[1m]", False),
        ("claude-sonnet-4-6-preview", False),
        ("claude-gw/claude-sonnet-4-6", False),
        ("claude-gw/claude-opus-5-6", True),
        ("claude-opus-5-5-gw/claude-sonnet-4-6", False),
        ("claude_opus_4_8", False),
        ("claude_opus_5_5", True),
        ("claude-fable-5-1", True),
        ("claude-mythos-5-2", True),
        ("claude-fable-5", False),
        ("claude-mythos-preview", False),
        ("claude-opus-5-20260601", False),
        ("claude-opus-5-5-20260901", True),
        ("claude-sonnet-4-5-20250929", False),
        ("claude-opus-4-5@20251101", False),
        ("claude-3-7-sonnet-latest", False),
        ("us.anthropic.claude-haiku-4-5-20251001-v1:0", False),
        ("global.anthropic.claude-opus-5-6", True),
        ("anthropic/claude-sonnet-4.6", False),
        ("anthropic/claude-sonnet-5.5", True),
        # The name does not tell: a later model, or a deployment's own name.
        ("claude-opus-6", None),
        ("claude-opus-5-10", None),
        ("claude-nova-1", None),
        ("claude-sonnet", None),
        ("claude-prod", None),
        ("my-claude-deployment", None),
        ("other-model", False),
        (None, False),
    ],
)
def test_which_models_check(name, checks):
    from deerflow.models.preserved_thinking import checks_earlier_thinking

    assert checks_earlier_thinking(name) is checks


@pytest.mark.parametrize("adapter", ADAPTERS)
@pytest.mark.parametrize("name", ["claude-prod", "my-claude-deployment", "claude-opus-6"])
def test_a_name_that_does_not_tell_the_model(adapter, name):
    service = FakeClaude()
    model = _model(adapter, service, name)
    _ask(model, _new_date(_chat(model, service)))
    # The model behind it may not take adaptive thinking, so nothing about thinking is added.
    assert all("thinking" not in body and _thinking_in(body) == [] for body in service.requests)
    # An operator who set it said that the model takes it.
    model = _model(adapter, service, name, thinking={"type": "adaptive"})
    _ask(model, _new_date(_chat(model, service)))
    assert service.requests[-1]["thinking"]["block_binding"] == {"prefix_mismatch_behavior": "drop_block"}
    assert len(_thinking_in(service.requests[-1])) == 4


@pytest.mark.parametrize("adapter", ADAPTERS)
@pytest.mark.parametrize("mode", ["stream", "astream"])
def test_a_streamed_answer_without_tools_keeps_its_shape(adapter, mode, monkeypatch):
    service = FakeClaude()
    model = _model(adapter, service)
    chat = [SYSTEM, HumanMessage(content="Hello"), _ask(model, [SYSTEM, HumanMessage(content="Hello")], tools=()), HumanMessage(content="Go on")]
    thought = _ask(model, chat, mode=mode, tools=())
    service.thinks = False
    assert _ask(model, chat, mode=mode, tools=()).content == "Done."
    assert service.requests[-1]["thinking"]["block_binding"] == {"prefix_mismatch_behavior": "drop_block"}
    service.thinks = True
    monkeypatch.setattr("deerflow.models.preserved_thinking.allow_changed_beginning", lambda payload, **_: None)
    assert _ask(model, chat, mode=mode, tools=()).content == thought.content
    assert "thinking" not in service.requests[-1]


@pytest.mark.parametrize("mode", ["invoke", "stream", "ainvoke", "astream"])
def test_the_log_says_how_many_blocks_were_left_out(mode, caplog):
    service = FakeClaude()
    model = _model(FilteredChatAnthropic, service)
    chat = _chat(model, service)
    with caplog.at_level("DEBUG", logger="deerflow.models.preserved_thinking"):
        _ask(model, chat, mode=mode)
        assert caplog.messages == []
        answer = _ask(model, _new_date(chat), mode=mode)
    assert caplog.messages == ["claude-opus-5-5 left out 4 earlier thinking blocks"]
    assert "input_transformations" not in answer.response_metadata


def test_the_log_counts_only_blocks_that_were_left_out(caplog):
    service = FakeClaude()
    model = _model(FilteredChatAnthropic, service)
    chat = _new_date(_chat(model, service))
    service.other_changes = [{"type": "thinking_mismatch_allowed", "path": "messages.1.content.0", "reason": "prefix_binding_mismatch"}, {"type": "added_later"}]
    with caplog.at_level("DEBUG", logger="deerflow.models.preserved_thinking"):
        _ask(model, chat)
    assert caplog.messages == ["claude-opus-5-5 left out 4 earlier thinking blocks"]


def test_other_settings_of_the_block_binding_stay():
    service = FakeClaude()
    thinking = {"type": "adaptive", "block_binding": {"another_setting": "kept"}}
    model = _model(FilteredChatAnthropic, service, thinking=thinking, betas=[BETA])
    _ask(model, _new_date(_chat(model, service)))
    assert service.requests[-1]["thinking"]["block_binding"] == {"another_setting": "kept", "prefix_mismatch_behavior": "drop_block"}
    assert model.thinking == {"type": "adaptive", "block_binding": {"another_setting": "kept"}}


def test_oauth_betas_stay_first():
    service = FakeClaude()
    model = ClaudeChatModel(model="claude-opus-5-5", api_key="sk-ant-oat-offline", max_tokens=4096, base_url="https://api.anthropic.com")
    messages = [HumanMessage(content="Hi"), AIMessage(content=[{"type": "thinking", "thinking": "", "signature": "claude-opus-5-5|x"}, {"type": "text", "text": "Hi"}]), HumanMessage(content="Go on")]
    payload = model._get_request_payload(messages)
    assert payload["betas"][0].startswith("oauth-")
    assert payload["betas"][-1] == BETA
    assert len(set(payload["betas"])) == len(payload["betas"])
    assert service.requests == []


@tool
def read_file(path: str) -> ToolMessage:
    """Read a file."""
    skill = {"skill_context_entry": {"name": "baking", "path": path, "description": "Bake bread."}} if path.endswith("SKILL.md") else {}
    number = re.sub(r"\D", "", path) or "0"
    return ToolMessage(content="Buy bread.", tool_call_id=f"toolu_{number}", additional_kwargs=skill)


@pytest.mark.parametrize("adapter", ADAPTERS)
def test_an_agent_goes_on_after_its_first_skill_and_a_compaction(adapter):
    service = FakeClaude()
    model = _model(adapter, service)
    agent = create_agent(
        model=model,
        tools=[read_file],
        system_prompt=SYSTEM.content,
        middleware=[
            DurableContextMiddleware(),
            DeerFlowSummarizationMiddleware(model=FakeListChatModel(responses=["The person wants bread."]), trigger=("messages", 6), keep=("messages", 2), token_counter=len),
        ],
        state_schema=ThreadState,
        checkpointer=InMemorySaver(),
    )
    config = {"configurable": {"thread_id": "bakery"}}
    service.replies += [_call(1, "/mnt/skills/public/baking1/SKILL.md"), _call(2, "notes2.md"), _call(3, "notes3.md")]
    state = agent.invoke({"messages": [HumanMessage(content="Bake something")]}, config)
    assert service.refusals == []
    assert "baking1/SKILL.md" in json.dumps(service.requests[1]["messages"][0])
    assert state["summary_text"] == "The person wants bread."
    assert service.dropped[1] == 1 and service.dropped[3] > 0
    agent.invoke({"messages": [HumanMessage(content="Thanks")]}, config)
    assert service.refusals == []
