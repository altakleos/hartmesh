"""A call to a tool the person kept from a synth is refused as one step, and the synth knows what it may do.

The service, its tools and the people are invented. Whether a call went out is
read from what the test server received, never from what the synth was told.
"""

import asyncio
import json
import logging
from dataclasses import replace
from types import SimpleNamespace

import pytest
from langchain.agents import create_agent
from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from sqlalchemy import delete
from test_service_connection_runtime import installation as installation
from test_service_question_flow import SEEN, Scripted
from test_synth_personal_connection_runtime import conversation as conversation
from test_synth_service_choice import ACTIONS, BOTH, CRITICAL, ORDINARY, UNSORTED, choose, issued, offer, sent
from test_synth_service_choice import garden as garden

from deerflow.agent_instances import connection_tools
from deerflow.agent_instances.contract import AgentDenied
from deerflow.agent_instances.middleware import InstanceAuthorityMiddleware
from deerflow.agents.middlewares.tool_error_handling_middleware import ToolErrorHandlingMiddleware
from deerflow.mcp import service_connections
from deerflow.mcp.service_catalog import ChoiceWords, LocalizedText, ServiceChoices
from deerflow.persistence.service_connections.model import SynthConnectionGrantRow

OURS = "my_sample-mail_"
WORDS = ServiceChoices(
    without=ChoiceWords(name=LocalizedText(en="Hands off {service}", zh="别碰 {service}"), text=LocalizedText(en="It looks.", zh="它只看。")),
    with_=ChoiceWords(name=LocalizedText(en="Go ahead", zh="放手做"), text=LocalizedText(en="It does.", zh="它会做。")),
)


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(service_connections, "_shown", {})
    SEEN.clear()


class Approval(AgentMiddleware):
    """Asks somebody before a tool runs."""

    def __init__(self):
        super().__init__()
        self.asked = []

    async def awrap_tool_call(self, request, handler):
        self.asked.append(request.tool_call["name"])
        return await handler(request)


def wants(*names):
    return AIMessage(content="", tool_calls=[{"name": name, "args": {}, "id": f"call-{name}", "type": "tool_call"} for name in names])


async def answer(c, *script):
    """What the conversation holds once a model has said this."""
    tools, inventory = await connection_tools.issue_connection_tools(c.bound)
    authority = InstanceAuthorityMiddleware(allowed_tool_names={tool.name for tool in tools})
    authority.unissued = inventory.unissued
    approval = Approval()
    middleware = [authority, ToolErrorHandlingMiddleware(), approval, connection_tools.ConnectionInventoryMiddleware(inventory)]
    graph = create_agent(Scripted(responses=[*script, AIMessage(content="That is all.")]), tools=tools, middleware=middleware, context_schema=dict)
    result = await graph.ainvoke({"messages": [HumanMessage(content="Water the beds")]}, context=c.context)
    return result["messages"], approval.asked


# --- The step ---------------------------------------------------------------------


@pytest.mark.asyncio
@BOTH
async def test_a_call_past_the_listing_is_one_refused_step_and_the_answer_goes_on(garden):
    c = garden
    choose(c, "without")
    await issued(c)
    c.env.stub.tools = (*c.env.stub.tools, "hang_lamps")  # A minute ago; the list is still the old one.
    held = [OURS + name for name in (CRITICAL, UNSORTED, "hang_lamps")]
    for name in held:
        c.events.clear()
        messages, asked = await answer(c, wants(name), wants(OURS + ORDINARY))
        (refused, done) = [message for message in messages if isinstance(message, ToolMessage)]
        assert (refused.name, refused.tool_call_id, refused.status, done.status) == (name, "call-" + name, "error", "success")
        assert messages[-1].content == "That is all."
        # Nobody was asked to approve what would be refused anyway.
        assert asked == [OURS + ORDINARY]
        assert [(event["call_id"], event["outcome"], event["reason"]) for event in c.events][0] == ("call-" + name, "refused", "held-back")
        assert [event["outcome"] for event in c.events] == ["refused", "sending", "made"]
        assert (c.events[0]["owner_user_id"], c.events[0]["service_name"], c.events[0]["scope"]) == ("ana", "Sample Mail", "personal")
    assert len(sent(c)) == len(held) and all(ORDINARY.encode() in body for body in sent(c))


@pytest.mark.asyncio
async def test_several_in_one_message_are_a_step_each_and_the_ordinary_one_works(garden):
    choose(garden, "without")
    messages, _ = await answer(garden, wants(OURS + CRITICAL, OURS + ORDINARY, OURS + UNSORTED))
    assert [message.status for message in messages if isinstance(message, ToolMessage)] == ["error", "success", "error"]
    assert len(sent(garden)) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["water_beds", OURS, "my_sample-mail", "my_sample-mailbox_water_beds", "sample-mail_water_beds", "my_other_water_beds", "", None])
async def test_a_name_from_anywhere_else_still_stops_the_run(garden, name):
    choose(garden, "without")
    _, inventory = await issued(garden)
    await _ends(garden, inventory, name)


@pytest.mark.asyncio
async def test_with_everything_a_made_up_name_still_stops_the_run(garden):
    _, inventory = await issued(garden)
    await _ends(garden, inventory, OURS + "hang_lamps")


async def _ends(c, inventory, name):
    authority = InstanceAuthorityMiddleware()
    authority.unissued = inventory.unissued

    async def handler(_):
        raise AssertionError("It ran")

    request = SimpleNamespace(runtime=SimpleNamespace(context=c.context), tool=None, tool_call={"name": name, "args": {}, "id": "call"})
    with pytest.raises(AgentDenied, match="unavailable in the current instance run"):
        await authority.awrap_tool_call(request, handler)
    assert c.events == [] and sent(c) == []


@pytest.mark.asyncio
async def test_the_longest_connection_that_fits_decides(garden):
    choose(garden, "without")
    _, inventory = await issued(garden)
    limited = inventory.limited["my_sample-mail"]
    inventory.append(("my_sample-mail_two", True))
    assert inventory.unissued("my_sample-mail_two_steps") is None
    assert inventory.unissued("my_sample-mail_twosteps").remote_name == "twosteps"
    inventory.limited["my_sample-mail_two"] = limited
    assert inventory.unissued("my_sample-mail_two_steps").remote_name == "steps"


@pytest.mark.asyncio
async def test_a_synchronous_call_is_refused_the_same_way(garden, monkeypatch):
    c = garden
    choose(c, "without")
    c.context[connection_tools.AGENT_EXECUTION_CONTEXT_KEY] = bound = replace(c.bound, owner_loop=asyncio.get_running_loop())
    monkeypatch.setattr(type(bound), "validate_sync", lambda *_: None)
    _, inventory = await issued(c, bound)
    authority = InstanceAuthorityMiddleware()
    authority.unissued = inventory.unissued
    request = SimpleNamespace(runtime=SimpleNamespace(context=c.context), tool=None, tool_call={"name": OURS + CRITICAL, "args": {}, "id": "call"})
    message = await asyncio.to_thread(authority.wrap_tool_call, request, None)
    assert message.status == "error" and [event["reason"] for event in c.events] == ["held-back"] and sent(c) == []


@pytest.mark.asyncio
async def test_what_changed_since_the_list_decides_the_reason_and_nothing_is_sent(garden):
    c = garden
    choose(c, "without")
    _, inventory = await issued(c)

    async def reason(name):
        with pytest.raises(connection_tools.ConnectionRefused) as refused:
            await inventory.unissued(OURS + name).ainvoke({"id": "call", "name": OURS + name, "args": {}, "type": "tool_call"})
        assert refused.value.reason == c.events[-1]["reason"]
        return refused.value.reason

    # Everything is allowed from the next message on, not in this one.
    choose(c, "with")
    assert await reason(CRITICAL) == "held-back"
    choose(c, "without")
    offer(c.env.store.catalog, limit=(ORDINARY,))
    assert await reason(CRITICAL) == "tool-not-offered"
    offer(c.env.store.catalog, actions=None)
    assert await reason(CRITICAL) == "choice-without-lists"
    with c.env.store.transaction(write=True) as db:
        db.execute(delete(SynthConnectionGrantRow))
    assert await reason(CRITICAL) == "not-granted"
    assert sent(c) == []


@pytest.mark.asyncio
async def test_nothing_hangs_on_the_wording(garden, monkeypatch):
    for module in (connection_tools, service_connections):
        monkeypatch.setattr(module, "_GUIDANCE", dict.fromkeys(module._GUIDANCE, "bla"))
    for text in ("_CHOSEN", "_NOT_YOURS", "_NEWER", "_CHOICE_GUIDANCE"):
        monkeypatch.setattr(connection_tools, text, "bla")
    choose(garden, "without")
    messages, _ = await answer(garden, wants(OURS + CRITICAL), wants(OURS + ORDINARY))
    assert [message.status for message in messages if isinstance(message, ToolMessage)] == ["error", "success"]
    assert [event["reason"] for event in garden.events] == ["held-back", None, None] and len(sent(garden)) == 1


def test_the_agent_is_built_with_it(monkeypatch):
    from test_agent_execution_runtime import execution
    from test_instance_middleware_tools import build_graph

    inventory = connection_tools.IssuedConnectionInventory()
    monkeypatch.setattr(connection_tools, "build_connection_inventory", lambda _: ([], inventory))
    _, chain = build_graph(monkeypatch, bound=replace(execution(), connection_origin=connection_tools.ConnectionOrigin("message")))
    assert chain[0].unissued == inventory.unissued


# --- What the synth is told ----------------------------------------------------------


def notes(inventory):
    return {item["name"]: item.get("note") for item in json.loads(connection_tools.ConnectionInventoryMiddleware(inventory).inventory)}


@pytest.mark.asyncio
async def test_the_synth_is_told_the_choice_and_what_it_lacks(garden):
    c = garden
    entry = c.env.store.catalog.entry("sample-mail")
    named = entry.model_copy(update={"display": entry.display.model_copy(update={"choices": WORDS})})
    c.env.store.catalog._offered["sample-mail"] = named
    choose(c, "without")
    tools, inventory = await issued(c)
    note = notes(inventory)["my_sample-mail"]
    assert "Sample Mail" in note and "Hands off Sample Mail" in note and "别碰 Sample Mail" in note
    assert CRITICAL in note and "something newer" in note
    assert UNSORTED not in note and ORDINARY not in note
    prompt = connection_tools.personal_connection_guidance(inventory, "Example Desk", list(tools.values()))
    assert connection_tools._CHOICE_GUIDANCE in prompt and "Hands off" not in prompt

    # The model sees the setting. What is kept, and others in the conversation can read, does not name it.
    messages, _ = await answer(c, wants(OURS + CRITICAL))
    assert any("Hands off" in str(message.content) for message in SEEN[-1])
    assert "Hands off" not in str(messages) + str(c.events)


@pytest.mark.asyncio
async def test_a_choice_saved_during_the_answer_is_told_from_the_refusal_on(garden):
    c = garden

    class Chooses(Scripted):
        def _generate(self, messages, *args, **kwargs):
            choose(c, "without")
            return super()._generate(messages, *args, **kwargs)

    tools, inventory = await connection_tools.issue_connection_tools(c.bound)
    model = Chooses(responses=[wants(OURS + CRITICAL), AIMessage(content="That is all.")])
    graph = create_agent(model, tools=tools, middleware=[ToolErrorHandlingMiddleware(), connection_tools.ConnectionInventoryMiddleware(inventory)], context_schema=dict)
    messages = (await graph.ainvoke({"messages": [HumanMessage(content="Water the beds")]}, context=c.context))["messages"]
    before, after = (str([message.content for message in seen]) for seen in SEEN)
    assert "Limited" not in before and "Limited" in after and CRITICAL in after
    assert "Limited" not in str(messages) + str(c.events) and sent(c) == []


@pytest.mark.asyncio
async def test_only_what_the_service_offers_here_is_said_to_be_missing(garden):
    c = garden
    choose(c, "without")
    offer(c.env.store.catalog, limit=(ORDINARY, UNSORTED))
    note = notes((await issued(c))[1])["my_sample-mail"]
    assert CRITICAL not in note and "something newer" in note
    offer(c.env.store.catalog)
    c.env.stub.tools = (ORDINARY,)
    service_connections._cache.clear()
    note = notes((await issued(c))[1])["my_sample-mail"]
    assert "Limited" in note and "do not have" not in note and "newer" not in note


@pytest.mark.asyncio
async def test_a_connection_that_leaves_nothing_is_still_the_persons(garden):
    choose(garden, "without")
    garden.env.stub.tools = (CRITICAL,)
    tools, inventory = await issued(garden)
    assert tools == {} and inventory.personal_names == ["my_sample-mail"]
    assert "my_sample-mail" in connection_tools.personal_connection_guidance(inventory, "Example Desk", [])


@pytest.mark.asyncio
async def test_with_everything_nothing_more_is_said(garden):
    tools, inventory = await issued(garden)
    assert notes(inventory) == {"my_sample-mail": None} and inventory.limited == {}
    assert connection_tools._CHOICE_GUIDANCE not in connection_tools.personal_connection_guidance(inventory, "Example Desk", list(tools.values()))


# --- For the provider -----------------------------------------------------------------


def lines(caplog):
    told = [record.getMessage() for record in caplog.records if "tools that the pack" in record.getMessage()]
    caplog.clear()
    return told


@pytest.mark.asyncio
async def test_the_log_names_each_difference_once(garden, caplog):
    c = garden
    c.env.stub.tools = (ORDINARY, UNSORTED)
    with caplog.at_level(logging.WARNING):
        await issued(c)
        unsorted, gone = lines(caplog)
        assert "sample-mail" in unsorted and UNSORTED in unsorted and ORDINARY not in unsorted
        # Another account of the same service may still have it.
        assert "one account's list lacks" in gone and "no longer" not in gone
        assert CRITICAL in gone and ORDINARY not in gone and "ana" not in gone + unsorted
        for _ in range(2):
            service_connections._cache.clear()
            await issued(c)
        assert lines(caplog) == []
        c.env.stub.tools = (UNSORTED, "hang_lamps")
        await service_connections.probe_connection(c.ids["ana"])
        unsorted, gone = lines(caplog)
        assert "hang_lamps" in unsorted and UNSORTED not in unsorted and ORDINARY in gone and CRITICAL not in gone


@pytest.mark.asyncio
async def test_the_log_shows_twenty_names_and_a_number(garden, caplog):
    names = [f"lamp_{number:02}" for number in range(25)]
    odd = ["lamp\nERROR forged", "läuft", "x" * 200]
    garden.env.stub.tools = (CRITICAL, ORDINARY, *odd, *names)
    with caplog.at_level(logging.WARNING):
        await issued(garden)
    (told,) = lines(caplog)
    assert "\n" not in told and "forged" not in told and "läuft" not in told and "xxx" not in told
    assert [name for name in names if name in told] == names[:20] and told.endswith(" and 8 more")


@pytest.mark.asyncio
async def test_names_without_end_do_not_fill_the_log_or_the_memory(garden, caplog, monkeypatch):
    monkeypatch.setattr(service_connections, "_SHOWN_MOST", 3)
    with caplog.at_level(logging.WARNING):
        for start in range(0, 8, 2):
            garden.env.stub.tools = (CRITICAL, ORDINARY, f"lamp_{start}", f"lamp_{start + 1}")
            service_connections._cache.clear()
            await issued(garden)
    assert len(lines(caplog)) == 2 and all(len(shown) <= 3 for shown in service_connections._shown.values())


@pytest.mark.asyncio
async def test_a_service_that_sorts_nothing_is_not_compared(garden, caplog):
    offer(garden.env.store.catalog, actions=None)
    with caplog.at_level(logging.WARNING):
        await issued(garden)
        result = await service_connections.probe_connection(garden.ids["ana"], verification=True)
    assert lines(caplog) == [] and result.keys() == {"state", "tool_count", "problem", "tool_names"}


@pytest.mark.asyncio
async def test_the_check_shows_the_provider_what_does_not_fit(garden):
    c = garden
    more = ACTIONS.model_copy(update={"critical": (CRITICAL, "paint_fence", "fly_kite"), "ordinary": (ORDINARY, "read_sign", "open_gate", "sweep_path")})
    offer(c.env.store.catalog, actions=more)
    c.env.stub.tools = (CRITICAL, "paint_fence", ORDINARY, "read_sign", "open_gate", "sweep_path", UNSORTED)
    c.env.stub.marks = {
        CRITICAL: {"readOnlyHint": True},
        "paint_fence": {"readOnlyHint": False, "destructiveHint": False},
        ORDINARY: {"destructiveHint": True},
        "read_sign": {"openWorldHint": True},
        "open_gate": {"readOnlyHint": True, "destructiveHint": False},
        UNSORTED: {"destructiveHint": True},
    }
    result = await service_connections.probe_connection(c.ids["ana"], verification=True)
    assert result["tool_names"] == list(c.env.stub.tools)
    assert result["tools_unsorted"] == [UNSORTED]
    assert result["tools_gone"] == ["fly_kite"]
    assert result["tools_marked_otherwise"] == [CRITICAL, ORDINARY, "read_sign"]
    assert not {"tool_names", "tools_unsorted"} & (await service_connections.probe_connection(c.ids["ana"])).keys()
    # The marks decide nothing.
    choose(c, "without")
    assert set((await issued(c))[0]) == {ORDINARY, "read_sign", "open_gate", "sweep_path"}
    c.env.stub.expire_access("ana-access")
    failed = await service_connections.probe_connection(c.ids["ana"], verification=True)
    assert failed["tool_names"] is None and failed["tools_unsorted"] is None and failed["tools_gone"] is None
