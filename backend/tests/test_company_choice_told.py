"""What a chat and a synth are told of a choice that limits the company's connection, and of who can change it."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime

import pytest
from langchain_core.messages import ToolMessage
from sqlalchemy import update
from support.provider_app import ADMINISTRATOR
from support.provider_app_company import company as company
from support.provider_app_company import database as database
from test_company_choice_saved import opened as opened
from test_company_choice_saved import sort_tools
from test_company_service_choice import allow, issued, lend
from test_company_service_choice import office as office
from test_provider_app_ended import _chat
from test_service_connection_runtime import installation as installation
from test_synth_personal_connection_runtime import conversation as conversation
from test_synth_refused_step import answer, notes, wants
from test_synth_service_choice import CRITICAL, ORDINARY, UNSORTED, call, sent
from test_synth_service_choice import garden as garden

from deerflow.agent_instances import connection_tools
from deerflow.agent_instances.contract import PrincipalRef
from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY, ConnectionOrigin
from deerflow.mcp import service_choice_notes, service_connections
from deerflow.mcp.service_tools import get_service_connection_tools, keep_unreached
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.user.model import UserRow

pytestmark = pytest.mark.asyncio
HEAD = "<company_connections_with_a_setting>"


def _change(c, row, **values):
    with c.env.store.transaction(write=True) as db:
        db.execute(update(row).values(**values))


def _from(c, person, **changes):
    return replace(c.bound, requester=PrincipalRef("human", person), **changes)


async def _note(c, bound=None):
    return notes((await issued(c, bound))[1])["sample-mail"]


# --- A synth --------------------------------------------------------------------------


async def test_a_synth_is_told_who_chose_and_who_can_change_it(office):
    c = office
    with c.env.store.transaction(write=True) as db:
        db.get(UserRow, "ana").display_name = "Ana Reed"
        db.get(UserRow, "ben").system_role = "admin"
    alone = _from(c, "ana", connection_origin=ConnectionOrigin("assignment"))

    lend(c, "without")
    for bound, who in ((_from(c, "ana"), "is your owner and can change it in your settings"), (_from(c, "ben"), "Your owner, Ana Reed, can change it"), (alone, "Your owner, Ana Reed, can change it")):
        note = await _note(c, bound)
        assert note.startswith("The company's Sample Mail connection is set to") and " for you." in note and who in note
        assert '"Limited"' in note and "受限" in note and CRITICAL in note and "something newer" in note
        assert UNSORTED not in note and ORDINARY not in note and "Your page" not in note

    # Where both hold it back, the company's is named.
    allow(c, "without")
    assert "for everybody" in await _note(c) and (await _note(c)).endswith("An administrator can change it.")
    assert "can change it in Settings, Connections, under Company connections" in await _note(c, _from(c, "ben"))
    assert (await _note(c, _from(c, "ben", connection_origin=ConnectionOrigin("assignment")))).endswith(" An administrator can change it.")
    lend(c, "with")
    assert "for everybody" in await _note(c)


async def test_a_synth_without_an_owner_says_that_one_can_be_assigned(office):
    lend(office, "without")
    _change(office, AgentInstanceRow, owner_id=None, previous_owner_id="ana", ownerless_since=datetime.now(UTC), ownerless_reason="account-off")
    assert "An administrator can assign one" in await _note(office, _from(office, "ben"))


@pytest.mark.parametrize("name", [None, " ", "ana@example.test", "someone-else@example.test"])
async def test_no_address_goes_to_the_model_for_an_owner_without_a_name(office, name):
    lend(office, "without")
    _change(office, UserRow, display_name=name)
    note = await _note(office, _from(office, "ben"))
    # Whoever asks can still find out whom to ask.
    assert note.endswith(" Your owner can change it in your settings. Your page says who owns you, and you may say so.") and "@" not in note


async def test_with_everything_a_synth_is_told_nothing_more(office):
    _, inventory = await issued(office)
    assert notes(inventory)["sample-mail"] is None and connection_tools.company_choice_guidance(inventory) == ""
    allow(office, "without")
    _, inventory = await issued(office)
    assert service_choice_notes.GUIDANCE in connection_tools.company_choice_guidance(inventory)


@pytest.mark.parametrize("who", ["the company", "the owner"])
async def test_a_step_that_was_refused_says_whose_choice_it_was_and_the_answer_goes_on(office, who):
    c = office
    (allow if who == "the company" else lend)(c, "without")
    messages, _ = await answer(c, wants("sample-mail_" + CRITICAL))
    [told] = [message for message in messages if isinstance(message, ToolMessage)]
    assert messages[-1].content == "That is all." and sent(c) == []
    assert "the company's connection is on a setting that leaves this action out" in told.content and "belongs to" not in told.content
    # Everybody in the conversation can read it, so it does not name the setting.
    assert "Limited" not in str(messages) + str(c.events)
    [event] = c.events
    assert (event["outcome"], event["reason"], event["scope"], event["held_by"]) == ("refused", "held-back", "company", "synth" if who == "the owner" else "company")


async def test_work_without_a_person_goes_on_after_a_refused_step(office):
    office.bound = _from(office, "ana", connection_origin=ConnectionOrigin("assignment"))
    office.context[AGENT_EXECUTION_CONTEXT_KEY] = office.bound
    allow(office, "without")
    messages, _ = await answer(office, wants("sample-mail_" + CRITICAL))
    assert messages[-1].content == "That is all." and [event["outcome"] for event in office.events] == ["refused"] and sent(office) == []


async def test_a_choice_saved_during_the_answer_is_in_the_note_from_then_on(office):
    tools, inventory = await issued(office)
    allow(office, "without")
    with pytest.raises(connection_tools.ConnectionRefused):
        await call(tools[CRITICAL])
    assert "for everybody" in notes(inventory)["sample-mail"]


@pytest.mark.parametrize("moment", ["the last check", "the service asks"])
@pytest.mark.parametrize("who", ["the company", "the owner"])
async def test_a_choice_saved_as_the_last_thing_before_sending_is_in_the_note_the_refusal_names(office, monkeypatch, who, moment):
    from support.asking_service import AskingService

    from deerflow.mcp import service_credentials

    c = office
    tools, inventory = await issued(c)

    def choose():
        (allow if who == "the company" else lend)(c, "without")

    if moment == "the last check":
        real = connection_tools._dispatch

        async def dispatch(*args, **kwargs):
            choose()
            return await real(*args, **kwargs)

        monkeypatch.setattr(connection_tools, "_dispatch", dispatch)
    else:
        asking = AskingService()

        def ask(params):
            choose()
            return asking(params)

        c.env.stub.tool_answers[CRITICAL] = ask
    with pytest.raises(connection_tools.ConnectionRefused) as refused:
        await call(tools[CRITICAL])
    note = notes(inventory)["sample-mail"]
    assert refused.value.reason == "held-back" and "note of this connection" in str(refused.value)
    assert '"Limited"' in note and CRITICAL in note and ("for everybody" if who == "the company" else " for you.") in note and "can change it" in note
    assert service_credentials.calling_synth.get() is None


async def test_a_refusal_names_no_note_that_could_not_be_written(office, monkeypatch):
    tools, inventory = await issued(office)
    allow(office, "without")

    async def none(*_args):
        return None

    monkeypatch.setattr(connection_tools, "_note_of_a_choice", none)
    with pytest.raises(connection_tools.ConnectionRefused) as refused:
        await call(tools[CRITICAL])
    assert notes(inventory)["sample-mail"] is None and "note" not in str(refused.value)


# --- A chat without a synth -----------------------------------------------------------


@pytest.fixture
def chats(company, opened):
    async def make(choice="without"):
        here = company()
        sort_tools(here)
        entry = here.service.catalog.entry(here.slug)
        here.service.catalog._valid[here.slug] = here.service.catalog._offered[here.slug] = entry.model_copy(update={"tools": entry.tools.model_copy(update={"company": None})})
        here.vendor.tools = ("water_beds", "count_leaves", "paint_fence")
        await here.connect(ADMINISTRATOR, scope="company")
        here.change(choice=choice)
        await here.connect("ana")
        service_connections._cache.clear()
        return here

    return make


async def test_a_chat_is_told_the_setting_and_who_can_change_it(chats):
    here = await chats()
    tools, told = await asyncio.to_thread(_chat, "ana")
    assert "fern-mail_count_leaves" in tools and "fern-mail_water_beds" not in tools and "my_fern-mail_water_beds" in tools
    assert told.count(HEAD) == 1 and '- Fern Mail: "Limited" (in Chinese: "受限"). So you do not have: water_beds. Fern Mail also offers something newer' in told
    assert "An administrator can change it; the person cannot." in told and "paint_fence" not in told and "example.test" not in told
    _, told = await asyncio.to_thread(_chat, ADMINISTRATOR)
    assert "The person can change it in Settings, Connections, under Company connections." in told
    here.change(choice="with")
    assert HEAD not in (await asyncio.to_thread(_chat, "ana"))[1]


async def test_an_agent_is_told_only_of_connections_it_has(chats):
    from support.provider_app_company import as_person

    from deerflow.agents.lead_agent.agent import _reconnect_prompt

    await chats()

    def told(names):
        with as_person("ana"):
            get_service_connection_tools("ana", set())
            keep_unreached(names)
            return _reconnect_prompt("ana"), _reconnect_prompt("ana")

    first, again = await asyncio.to_thread(told, {"fern-mail"})
    assert HEAD in first and again == ""
    assert await asyncio.to_thread(told, {"my_fern-mail"}) == ("", "")


async def test_a_chat_whose_tool_was_taken_away_meanwhile_reads_who_can_change_it(chats):
    here = await chats("with")
    definition = service_connections.stored_definitions()["fern-mail"]
    found = await service_connections.discover_service_connection("fern-mail", expected_definition=definition)
    [tool] = [tool for tool in found.tools if tool.name == "fern-mail_water_beds"]
    here.change(choice="without")
    refused = await here.use(tool, "ana")
    assert refused.reason == "held-back" and "the company's connection is on a setting" in str(refused) and str(refused).endswith("An administrator can change it.")
