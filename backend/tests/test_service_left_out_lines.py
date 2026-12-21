"""Counts of held-back items that a catalogue service reports reach the model and the conversation.

The pack's ``omitted`` rule points at the list of counts in the answer. The
model's text gains an English sentence for each reason, keeping the list's
order, and closes with "Ask an administrator if you need them." (an
administrator reads the entry's ``admin`` sentence there). The artifact holds
those lines in both languages for the conversation (``service_notice``).
"""

from __future__ import annotations

import json

import pytest
from langchain_core.messages import ToolMessage
from support.service_installation import service_installation  # noqa: F401 - fixture

from deerflow.mcp import service_connections as runtime
from deerflow.mcp.service_answers import ASK_ADMIN_THEM, left_out_counts
from deerflow.mcp.service_catalog import CountedText, LocalizedText, ServiceOmitted

VENDOR = "Sample Suite"
POLICY_TWO = f"{VENDOR} held back 2 messages under a company policy."
POLICY_ONE = f"{VENDOR} held back 1 message under a company policy."
FLAGGED_THREE = f"Messages {VENDOR} flagged as unwanted and held back: 3."
OTHER_FOUR = f"{VENDOR} held back 4 messages."
ADMIN = f"An administrator changes that policy in the {VENDOR} console."


@pytest.fixture
def as_person(monkeypatch):
    """The person in the conversation, as the request's signed-in user resolves."""
    return lambda user_id: monkeypatch.setattr("deerflow.runtime.user_context.get_effective_user_id", lambda: user_id)


async def _call(env, answer, tool="search_messages"):
    env.stub.tool_answers[tool] = {"result": answer}
    definition = runtime.stored_definitions()["sample-mail"]
    found = await runtime.discover_service_connection("sample-mail", expected_definition=definition)
    (chosen,) = [item for item in found.tools if item.name.endswith(tool)]
    return await chosen.ainvoke({"type": "tool_call", "id": "call-1", "name": chosen.name, "args": {}})


def _text(message: ToolMessage) -> str:
    return "\n".join(block["text"] for block in message.content if block.get("type") == "text")


def _skipped(*pairs):
    return {"messages": [], "skipped": {"reasonCounts": [{"reason": reason, "count": count} for reason, count in pairs]}}


@pytest.mark.asyncio
async def test_a_member_reads_each_reason_then_the_request_to_ask(service_installation, as_person):  # noqa: F811
    env = service_installation("sample-mail")
    as_person("member")
    structured = _skipped(("POLICY", 2), ("FLAGGED", 3), ("SOMETHING_NEW", 4))
    message = await _call(env, {"content": [{"type": "text", "text": "Found 0 messages."}], "structuredContent": structured})
    assert _text(message).endswith(f"{POLICY_TWO} {FLAGGED_THREE} {OTHER_FOUR} {ASK_ADMIN_THEM}")
    assert _text(message).startswith("Found 0 messages.\n" + json.dumps(structured, ensure_ascii=False))
    notice = message.artifact["service_notice"]
    assert notice["kind"] == "left_out" and notice["service_id"] == "sample-mail" and notice["vendor"] == VENDOR
    assert [line["en"] for line in notice["lines"]] == [POLICY_TWO, FLAGGED_THREE, OTHER_FOUR]
    assert notice["lines"][0]["zh"] == f"{VENDOR} 按公司策略保留了 2 封邮件，未提供。"
    assert notice["admin"] == {"en": ADMIN, "zh": f"管理员可在 {VENDOR} 控制台中更改该策略。"}
    assert message.artifact["structured_content"] == structured


@pytest.mark.asyncio
async def test_an_administrator_reads_the_entrys_own_sentence(service_installation, as_person):  # noqa: F811
    env = service_installation("sample-mail")
    as_person("admin")
    message = await _call(env, {"content": [], "structuredContent": _skipped(("POLICY", 1))})
    assert _text(message).endswith(f"{POLICY_ONE} {ADMIN}")
    assert ASK_ADMIN_THEM not in _text(message)


@pytest.mark.asyncio
async def test_without_structure_the_first_text_block_is_read(service_installation, as_person):  # noqa: F811
    env = service_installation("sample-mail")
    as_person("member")
    message = await _call(env, {"content": [{"type": "text", "text": json.dumps(_skipped(("POLICY", 2)))}, {"type": "text", "text": "More."}]})
    assert _text(message).endswith(f"{POLICY_TWO} {ASK_ADMIN_THEM}")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "answer",
    [
        {"content": [{"type": "text", "text": "Nothing was left out."}], "structuredContent": {"messages": []}},
        {"content": [], "structuredContent": _skipped(("POLICY", 0), ("FLAGGED", "3"), ("POLICY", 2.5), ("POLICY", True), ("POLICY", -1))},
        {"content": [{"type": "text", "text": "not json"}]},
    ],
    ids=["no-list", "zero-and-non-integer-counts", "plain-text"],
)
async def test_nothing_to_say_adds_nothing(service_installation, as_person, answer):  # noqa: F811
    env = service_installation("sample-mail")
    as_person("member")
    message = await _call(env, answer)
    assert ASK_ADMIN_THEM not in _text(message)
    assert "service_notice" not in (message.artifact or {})


@pytest.mark.asyncio
async def test_structure_wins_over_text_when_both_are_there(service_installation, as_person):  # noqa: F811
    env = service_installation("sample-mail")
    as_person("member")
    message = await _call(env, {"content": [{"type": "text", "text": json.dumps(_skipped(("FLAGGED", 3)))}], "structuredContent": _skipped(("POLICY", 2))})
    assert [line["en"] for line in message.artifact["service_notice"]["lines"]] == [POLICY_TWO]


@pytest.mark.asyncio
async def test_a_service_without_the_rule_reads_as_before(service_installation, as_person):  # noqa: F811
    env = service_installation("sample-mail", entry_changes={"omitted": None})
    as_person("member")
    message = await _call(env, {"content": [], "structuredContent": _skipped(("POLICY", 2))})
    assert _text(message) == json.dumps(_skipped(("POLICY", 2)), ensure_ascii=False)
    assert message.artifact == {"structured_content": _skipped(("POLICY", 2))}


@pytest.mark.asyncio
async def test_a_tool_node_run_speaks_for_the_runs_own_person(service_installation, as_person, monkeypatch):  # noqa: F811
    """A graph's tool node hands the call its run; the run's person, not the ambient one, is asked for."""
    from langchain_core.messages import AIMessage
    from langgraph.graph import END, START, MessagesState, StateGraph
    from langgraph.prebuilt import ToolNode

    from deerflow.runtime import user_context

    env = service_installation("sample-mail")
    as_person("member")  # The ambient person; a scheduled or chat-channel run has none of its own.
    env.stub.tool_answers["search_messages"] = {"result": {"content": [], "structuredContent": _skipped(("POLICY", 2))}}
    resolve = user_context.resolve_runtime_user_id
    seen = []

    def recording(runtime):
        seen.append((runtime is not None, resolve(runtime)))
        return seen[-1][1]

    monkeypatch.setattr(user_context, "resolve_runtime_user_id", recording)
    definition = runtime.stored_definitions()["sample-mail"]
    found = await runtime.discover_service_connection("sample-mail", expected_definition=definition)
    (chosen,) = [item for item in found.tools if item.name.endswith("search_messages")]
    graph = StateGraph(MessagesState, context_schema=dict)
    graph.add_node("tools", ToolNode([chosen]))
    graph.add_edge(START, "tools")
    graph.add_edge("tools", END)
    call = {"name": chosen.name, "args": {}, "id": "node-call", "type": "tool_call"}
    answer = await graph.compile().ainvoke({"messages": [AIMessage(content="", tool_calls=[call])]}, context={"user_id": "admin"})
    message = answer["messages"][-1]
    assert seen and all(seen_runtime and user == "admin" for seen_runtime, user in seen)
    assert _text(message).endswith(f"{POLICY_TWO} {ADMIN}")


@pytest.mark.asyncio
async def test_a_failed_role_read_after_the_call_still_returns_the_answer(service_installation, as_person, monkeypatch, caplog):  # noqa: F811
    """The call happened: a failed administrator check falls back to the member's sentence."""
    env = service_installation("sample-mail")
    as_person("admin")

    def unreadable(store, user_id):
        raise RuntimeError("role table unreadable for admin@example.test")

    monkeypatch.setattr("deerflow.mcp.service_answers._administrator", unreadable)
    message = await _call(env, {"content": [], "structuredContent": _skipped(("POLICY", 2))})
    assert message.status != "error" and _text(message).endswith(f"{POLICY_TWO} {ASK_ADMIN_THEM}")
    logged = [record.getMessage() for record in caplog.records if record.name == "deerflow.mcp.service_answers"]
    assert logged and all("RuntimeError" in line and "admin@example.test" not in line for line in logged)


@pytest.mark.asyncio
async def test_a_catalogue_tool_declares_runtime_for_injection(service_installation):  # noqa: F811
    from langgraph.prebuilt.tool_node import _get_all_injected_args

    service_installation("sample-mail")
    definition = runtime.stored_definitions()["sample-mail"]
    found = await runtime.discover_service_connection("sample-mail", expected_definition=definition)
    for tool in found.tools:
        assert _get_all_injected_args(tool).runtime == "runtime", tool.name


RULE = ServiceOmitted(field="skipped.reasonCounts", reason="reason", count="count", reasons={}, other=CountedText(other=LocalizedText(en="{n}", zh="{n}")))


@pytest.mark.parametrize(
    ("structured", "expected"),
    [
        ({"skipped": {"reasonCounts": "a text"}}, []),
        ({"skipped": {"reasonCounts": [1, "two", None, [3]]}}, []),
        ({"skipped": {}}, []),
        ({"skipped": "a text"}, []),
        ({"skipped": {"reasonCounts": [{"reason": 7, "count": 2}]}}, [(None, 2)]),
        ({"skipped": {"reasonCounts": [{"reason": "POLICY", "count": 1}] * 10_000}}, [("POLICY", 1)] * 32),
    ],
    ids=["string", "non-objects", "missing", "not-an-object", "reason-not-text", "ten-thousand"],
)
def test_odd_shapes_never_crash_and_stop_at_32_lines(structured, expected):
    assert left_out_counts(RULE, structured, None) == expected
