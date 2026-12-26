"""A refusal the pack recognises as the company administrator's block reads as one.

The client entry's ``blocked`` rule recognises an error result by how its text
begins, or an error response by its code. The model's text then keeps what
the service said, adds the product's sentence and closes with the sentence for
whoever asked; the conversation shows a block card (``service_notice`` of kind
``blocked``).
Anything else keeps the released behaviour.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from langchain_core.tools import ToolException
from langgraph.prebuilt.tool_node import ToolCallRequest
from support.service_examples import example_catalogue
from support.service_installation import service_installation  # noqa: F401 - fixture

from deerflow.agents.middlewares.tool_error_handling_middleware import ToolErrorHandlingMiddleware
from deerflow.config.ui_config import UiConfig
from deerflow.mcp import service_connections as runtime
from deerflow.mcp.service_answers import ASK_ADMIN_IT, ServiceBlocked
from deerflow.mcp.service_catalog import ServiceClientDisplay
from deerflow.mcp.tool_call import McpError

VENDOR = "Sample Suite"
REFUSAL = "Request refused: apps are turned off for this account. Contact the account's owner."
PRODUCT_SENTENCE = f"Your company's {VENDOR} administrator does not let Example Desk do this, so nothing was done."
ADMIN = f"An administrator can allow this in the {VENDOR} console, under Security and App access."


@pytest.fixture(autouse=True)
def product(monkeypatch):
    monkeypatch.setattr("deerflow.config.app_config.get_app_config", lambda: SimpleNamespace(ui=UiConfig(product_name="Example Desk")))


@pytest.fixture
def as_person(monkeypatch):
    """The person in the conversation, as the request's signed-in user resolves."""
    return lambda user_id: monkeypatch.setattr("deerflow.runtime.user_context.get_effective_user_id", lambda: user_id)


async def _tool(env, name="send_message"):
    definition = runtime.stored_definitions()["sample-mail"]
    found = await runtime.discover_service_connection("sample-mail", expected_definition=definition)
    (chosen,) = [item for item in found.tools if item.name.endswith(name)]
    return chosen


def _company_with_send(service_installation, **kwargs):  # noqa: F811
    entry = example_catalogue().entry("sample-mail")
    tools = entry.tools.model_copy(update={"company": (*entry.tools.company, "send_message")})
    return service_installation("sample-mail", entry_changes={"tools": tools}, **kwargs)


async def _fail(tool):
    with pytest.raises(Exception) as caught:
        await tool.ainvoke({"type": "tool_call", "id": "call-1", "name": tool.name, "args": {}})
    return caught.value


def _as_model_sees(tool, error):
    request = ToolCallRequest(tool_call={"name": tool.name, "id": "call-1", "args": {}}, tool=tool, state={}, runtime=None)
    return ToolErrorHandlingMiddleware().build_error_message(request, error)


@pytest.mark.asyncio
async def test_a_matching_error_text_becomes_a_block_for_a_member(service_installation, as_person):  # noqa: F811
    env = _company_with_send(service_installation)
    as_person("member")
    env.stub.tool_answers["send_message"] = {"result": {"content": [{"type": "text", "text": REFUSAL}], "isError": True}}
    tool = await _tool(env)
    error = await _fail(tool)
    assert isinstance(error, ServiceBlocked)
    message = _as_model_sees(tool, error)
    assert message.content == f"Error: Tool '{tool.name}' failed: {REFUSAL} {PRODUCT_SENTENCE} {ASK_ADMIN_IT}"
    assert message.artifact == {"service_notice": {"kind": "blocked", "service_id": "sample-mail", "vendor": VENDOR, "lines": [], "admin": {"en": ADMIN, "zh": f"管理员可在 {VENDOR} 控制台的 Security 与 App access 中允许此操作。"}}}


@pytest.mark.asyncio
async def test_leading_whitespace_before_the_refusal_still_matches(service_installation, as_person):  # noqa: F811
    env = _company_with_send(service_installation)
    as_person("member")
    env.stub.tool_answers["send_message"] = {"result": {"content": [{"type": "text", "text": f"\n  {REFUSAL}"}], "isError": True}}
    tool = await _tool(env)
    error = await _fail(tool)
    assert isinstance(error, ServiceBlocked)
    assert _as_model_sees(tool, error).content.endswith(f"failed: {REFUSAL} {PRODUCT_SENTENCE} {ASK_ADMIN_IT}")


@pytest.mark.asyncio
async def test_an_administrator_reads_the_clients_own_sentence(service_installation, as_person):  # noqa: F811
    env = _company_with_send(service_installation)
    as_person("admin")
    env.stub.tool_answers["send_message"] = {"result": {"content": [{"type": "text", "text": REFUSAL}], "isError": True}}
    tool = await _tool(env)
    assert _as_model_sees(tool, await _fail(tool)).content.endswith(f"{PRODUCT_SENTENCE} {ADMIN}")


@pytest.mark.asyncio
async def test_an_error_response_with_a_listed_code_is_a_block(service_installation, as_person):  # noqa: F811
    env = _company_with_send(service_installation)
    as_person("member")
    env.stub.approval_tool = "send_message"
    tool = await _tool(env)
    error = await _fail(tool)
    assert isinstance(error, ServiceBlocked)
    assert _as_model_sees(tool, error).content == f"Error: Tool '{tool.name}' failed: MissingRequiredClientCapability {PRODUCT_SENTENCE} {ASK_ADMIN_IT}"


@pytest.mark.asyncio
async def test_without_a_rule_the_same_code_reaches_the_model_as_released(service_installation, as_person):  # noqa: F811
    client = example_catalogue().client_display("sample-suite").model_copy(update={"blocked": None})
    env = _company_with_send(service_installation, client=client)
    as_person("member")
    env.stub.approval_tool = "send_message"
    tool = await _tool(env)
    error = await _fail(tool)
    assert isinstance(error, McpError) and not isinstance(error, ServiceBlocked)
    assert error.error.code == -32021


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("answer", "kind"),
    [
        ({"error": {"code": -32000, "message": "Request refused: apps are turned off for this account."}}, McpError),
        ({"result": {"content": [{"type": "text", "text": "Mailbox is full."}], "isError": True}}, ToolException),
        ({"result": {"content": [{"type": "text", "text": "Something first. " + REFUSAL}], "isError": True}}, ToolException),
    ],
    ids=["other-code", "other-text", "prefix-not-at-start"],
)
async def test_other_failures_keep_their_own_text(service_installation, as_person, answer, kind):  # noqa: F811
    env = _company_with_send(service_installation)
    as_person("member")
    env.stub.tool_answers["send_message"] = answer
    tool = await _tool(env)
    error = await _fail(tool)
    assert type(error) is kind


@pytest.mark.asyncio
async def test_a_successful_answer_starting_like_a_refusal_is_not_a_block(service_installation, as_person):  # noqa: F811
    env = _company_with_send(service_installation)
    as_person("member")
    env.stub.tool_answers["send_message"] = {"result": {"content": [{"type": "text", "text": REFUSAL}]}}
    tool = await _tool(env)
    message = await tool.ainvoke({"type": "tool_call", "id": "call-1", "name": tool.name, "args": {}})
    assert message.status == "success" and "service_notice" not in (message.artifact or {})


@pytest.mark.asyncio
async def test_the_service_text_is_bounded_and_inline_data_is_redacted(service_installation, as_person):  # noqa: F811
    env = _company_with_send(service_installation)
    as_person("member")
    env.stub.tool_answers["send_message"] = {"result": {"content": [{"type": "text", "text": REFUSAL + " data:image/png;base64," + "A" * 4000}], "isError": True}}
    tool = await _tool(env)
    content = _as_model_sees(tool, await _fail(tool)).content
    assert "AAAA" not in content and content.endswith(f"{PRODUCT_SENTENCE} {ASK_ADMIN_IT}")


def test_a_client_without_a_vendor_names_the_service(monkeypatch):
    from deerflow.mcp.service_answers import _rules

    catalogue = example_catalogue()
    entry = catalogue.entry("sample-mail")
    store = SimpleNamespace(catalog=SimpleNamespace(entry=lambda _id: entry, client_display=lambda _key: ServiceClientDisplay()))
    definition = SimpleNamespace(store_for_use=lambda: store, service_connection={"service_id": "sample-mail"})
    assert _rules(definition)[3] == entry.name
