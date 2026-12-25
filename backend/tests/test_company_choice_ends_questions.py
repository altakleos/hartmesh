"""A service's question about the company's account is over once an administrator, or the synth's owner, keeps the tool back.

An administrator's choice ends it in every conversation, an owner's in the synth's.
"""

import asyncio
import json
import os
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
import pytest_asyncio
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from sqlalchemy import create_engine, make_url, select, text, update
from sqlalchemy.orm import sessionmaker
from support.asking_service import AskingService
from test_company_service_choice import allow, lend
from test_company_service_choice import issued as issued_of_the_company
from test_company_service_choice import office as office
from test_compose_user_assignment import account_storage as account_storage
from test_compose_user_assignment import seated_accounts as seated_accounts
from test_ended_service_questions import _still_waits, converse, the_tool
from test_ended_service_questions import desk as desk
from test_service_connection_runtime import installation as installation
from test_service_question_admission import _request
from test_synth_account_commands import world as world
from test_synth_personal_connection_routes import browser
from test_synth_personal_connection_runtime import conversation as conversation
from test_synth_service_choice import CRITICAL, ORDINARY, UNSORTED, call, choose, issued, offer
from test_synth_service_choice import garden as garden

from app.connections import company_choice
from app.connections.company_choice import set_company_choice
from app.gateway.routers import service_questions as routes
from deerflow.agent_instances import connections
from deerflow.agent_instances.connection_tools import ConnectionRefused
from deerflow.agents.middlewares.service_question_middleware import ServiceQuestionMiddleware
from deerflow.config import synth_start
from deerflow.mcp import service_catalog
from deerflow.mcp import service_questions as words
from deerflow.mcp.remote_calls import Replay, replaying
from deerflow.mcp.service_questions import Choice, ServiceAsksFirst, ServiceForm
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.postgres_schema import dsn_with_search_path
from deerflow.persistence.service_connections.model import ServiceConnectionRow
from deerflow.persistence.service_connections.sql import ServiceConnectionRepository
from deerflow.persistence.service_questions import sql as store

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def counter(desk, tmp_path, monkeypatch):
    """The company's account beside the people's own, given to the synth with everything allowed."""
    file = tmp_path / "company-extensions.json"
    file.write_text("{}")
    monkeypatch.setenv("DEER_FLOW_EXTENSIONS_CONFIG_PATH", str(file))
    monkeypatch.setattr(company_choice, "lock_company_administrator", lambda *_: True)
    monkeypatch.setattr(service_catalog, "_current", desk.service.catalog)
    entry = desk.service.catalog.entry("sample-mail")
    desk.service.catalog._valid["sample-mail"] = desk.service.catalog._offered["sample-mail"] = entry.model_copy(update={"tools": entry.tools.model_copy(update={"company": None})})

    def company(db):
        return ServiceConnectionRepository(db).save_connection(
            service_id="sample-mail",
            scope="company",
            owner_user_id=None,
            method="sign-in",
            client_id="client",
            connected_by="admin",
            connected_at=datetime.now(UTC),
            account_label="office@example.com",
            scopes_granted=[],
            access_expires_at=None,
            first_choice="with",
            wrap_for_id=lambda row_id: (desk.service.store.cipher.wrap(f"service-connection:{row_id}:access", "test-token"), None),
        )[0]

    async with desk.world.sf.begin() as db:
        row_id = await db.run_sync(company)
    # An administrator's requests have their own connections to the same database.
    url = desk.world.sf.kw["bind"].url
    if url.get_backend_name() == "sqlite":
        engine = create_engine(url.set(drivername="sqlite"), connect_args={"timeout": 30})
    else:
        async with desk.world.sf() as db:
            schema = await db.scalar(text("SELECT current_schema()"))
        engine = create_engine(make_url(dsn_with_search_path(os.environ["TEST_POSTGRES_URI"], schema)).set(drivername="postgresql+psycopg"))
    monkeypatch.setattr(desk.service.store, "sessions", sessionmaker(engine))
    here = Counter(desk, file, row_id, monkeypatch)
    here.write("with")
    yield here
    engine.dispose()


class Counter:
    def __init__(self, desk, file, row_id, monkeypatch):
        self.desk, self.file, self.row_id, self.monkeypatch = desk, file, row_id, monkeypatch

    def write(self, choice):
        entry = {"given_by": self.desk.world.owner, "given_at": "2026-12-01T09:00:00+00:00", "choice": choice}
        self.file.write_text(json.dumps({"agentConnections": {"agents": {self.desk.agent.id: {connections.catalogue_binding(self.row_id): entry}}}}))

    def asked(self, tool=CRITICAL, **fields):
        return self.desk.asked(tool, **{"scope": "company", **fields})

    async def outside(self, tool=CRITICAL, **fields):
        """The same in a chat without a synth."""
        real = self.desk.agent
        self.desk.agent = type("Nobody", (), {"id": None})
        try:
            return await self.asked(tool, thread="a-chat", **fields)
        finally:
            self.desk.agent = real

    def administrator(self, choice="without"):
        return asyncio.to_thread(set_company_choice, self.desk.service, "sample-mail", choice, "admin")

    async def owner(self, choice=None, *, method="PUT"):
        [row] = [row for row in await asyncio.to_thread(connections.list_connections, self.desk.agent.id, manager=True) if row["service_id"] == "sample-mail"]
        path = f"/api/agent-instances/{self.desk.agent.id}/connections/{row['id']}"
        async with browser(self.desk.world, self.monkeypatch, self.desk.world.owner, self.desk.service) as http:
            answer = await (http.put(path + "/choice", json={"choice": choice}) if choice else http.request(method, path))
        assert answer.status_code == 204, answer.text

    async def states(self, *questions):
        return [await self.desk.state(question) for question in questions]


async def test_an_administrators_choice_ends_what_waits_for_anybody_in_every_conversation(counter):
    desk = counter.desk
    second = await desk.world.synth("shared")
    await desk.chat("elsewhere", second.id)
    over = [await counter.asked(), await counter.asked(UNSORTED), await counter.asked(who=desk.world.peer), await counter.asked(thread="elsewhere", synth=second.id), await counter.outside()]
    waits = [await counter.asked(ORDINARY), await counter.outside(ORDINARY), await desk.asked(), await counter.asked(service_id="sample-board"), await counter.asked(scope="address", service_id=None)]
    await counter.administrator("with")
    assert set(await counter.states(*over, *waits)) == {"open"}
    await counter.administrator()
    assert await counter.states(*over) == ["held_back"] * 5 and await counter.states(*waits) == ["open"] * 5
    await counter.administrator("with")
    assert await counter.states(*over) == ["held_back"] * 5


async def test_an_owners_choice_ends_what_waits_for_anybody_in_the_synths_conversations(counter):
    desk = counter.desk
    second = await desk.world.synth("shared")
    await desk.chat("elsewhere", second.id)
    over = [await counter.asked(), await counter.asked(who=desk.world.peer)]
    waits = [await counter.asked(ORDINARY), await counter.asked(thread="elsewhere", synth=second.id), await counter.outside(), await desk.asked()]
    await counter.owner("with")
    assert set(await counter.states(*over, *waits)) == {"open"}
    await counter.owner("without")
    assert await counter.states(*over) == ["held_back"] * 2 and await counter.states(*waits) == ["open"] * 4


async def test_switching_off_leaves_it_and_switching_on_with_less_ends_it(counter):
    question = await counter.asked()
    await counter.owner(method="DELETE")
    assert await counter.states(question) == ["open"]
    await counter.owner()
    assert await counter.states(question) == ["held_back"]


@pytest.mark.parametrize("who", ["administrator", "owner"])
async def test_a_question_that_arrives_after_the_saving_is_not_asked(counter, who):
    await getattr(counter, who)("without")
    assert await counter.asked() is None and await counter.asked(UNSORTED) is None
    assert (await counter.outside() is None) == (who == "administrator")
    assert await counter.states(await counter.asked(ORDINARY), await counter.desk.asked()) == ["open"] * 2


@pytest.mark.parametrize("choice", [None, "wihtout"])
async def test_a_choice_nobody_can_read_asks_nobody(counter, choice):
    counter.write(choice)
    assert await counter.asked() is None and await counter.asked(ORDINARY) is None


# --- Both at once ---------------------------------------------------------------------


async def test_a_question_that_arrives_while_an_owner_saves_waits_for_it(counter):
    async with counter.desk.world.sf() as db:
        await counter.desk.world.service._reserve_writer(db)
        await db.execute(select(AgentInstanceRow).where(AgentInstanceRow.id == counter.desk.agent.id).with_for_update())
        arriving = asyncio.create_task(counter.asked())
        assert await _still_waits(arriving)
        counter.write("without")
        await db.commit()
    assert await asyncio.wait_for(arriving, 10) is None


async def test_a_question_that_arrives_while_an_administrator_saves_waits_for_it(counter):
    async with counter.desk.world.sf() as db:
        await counter.desk.world.service._reserve_writer(db)
        await db.execute(update(ServiceConnectionRow).where(ServiceConnectionRow.id == counter.row_id).values(choice="without"))
        arriving = asyncio.create_task(counter.outside())
        assert await _still_waits(arriving)
        await db.commit()
    assert await asyncio.wait_for(arriving, 10) is None


@pytest.mark.parametrize("who", ["administrator", "owner"])
async def test_a_choice_that_is_saved_while_a_question_arrives(counter, monkeypatch, who):
    checked, go_on = asyncio.Event(), asyncio.Event()
    real = store._held_back

    async def held(*args, **kwargs):
        result = await real(*args, **kwargs)
        checked.set()
        await go_on.wait()
        return result

    monkeypatch.setattr(store, "_held_back", held)
    arriving = asyncio.create_task(counter.asked())
    await asyncio.wait_for(checked.wait(), 10)
    saving = asyncio.create_task(getattr(counter, who)("without"))
    assert await _still_waits(saving)
    go_on.set()
    question = await asyncio.wait_for(arriving, 10)
    await asyncio.wait_for(saving, 10)
    assert await counter.states(question) == ["held_back"]


async def test_an_answer_on_its_way_does_not_open_the_question_again(counter):
    question = await counter.asked()
    await counter.desk.answer(question)
    await counter.administrator()
    assert await counter.desk.shown(question) == "sending"
    assert await counter.desk.questions.release(question, "run-2", sent=False) == "held_back"


# --- What is told ---------------------------------------------------------------------


@pytest.mark.parametrize("who", ["administrator", "owner"])
async def test_the_model_reads_that_it_is_the_companys_account(counter, who):
    desk = counter.desk

    async def asks():
        await getattr(counter, who)("without")
        raise ServiceAsksFirst(ServiceForm("approval", "decision", "t", "m", (Choice("ALLOW_THIS_TIME", "Yes", "once"),)), "opaque", tool=CRITICAL, server="sample-mail", service_id="sample-mail", scope="company", vendor="Sample Mail")

    tool, _ = the_tool(CRITICAL, asks)
    wants = AIMessage(content="", tool_calls=[{"name": tool.name, "args": {}, "id": "call-1", "type": "tool_call"}])
    messages = await converse(desk, [tool], HumanMessage(content="Water the beds"), "run-1", wants)
    [told] = [message.content for message in messages if isinstance(message, ToolMessage)]
    assert told == words.HELD_BACK_COMPANYS.replace("{vendor}", "Sample Mail") and messages[-1].content == "That is all."


@pytest.mark.parametrize("who", ["administrator", "owner"])
async def test_after_a_lost_answer_the_model_reads_that_nobody_knows(counter, who):
    desk = counter.desk
    question = await counter.asked()
    await desk.answer(question)
    await desk.questions.release(question, "run-2", sent=True)
    await desk.ended("run-2")
    message = await desk.answer(question, run="run-3")
    await getattr(counter, who)("without")

    async def never():
        raise AssertionError("It was called")

    messages = await converse(desk, [the_tool(CRITICAL, never)[0]], message, "run-3")
    [told] = [message.content for message in messages if isinstance(message, ToolMessage)]
    assert told == words.UNKNOWN_COMPANYS.replace("{vendor}", "Sample Mail") and await desk.shown(question) == "unknown"


@pytest.mark.parametrize(
    ("end", "sentence"),
    [("nothing sent", words.HELD_BACK_COMPANYS), ("not looked at since", words.UNKNOWN_COMPANYS), ("sent", words.UNKNOWN)],
)
async def test_the_model_reads_beside_the_card_what_became_of_it(counter, end, sentence):
    desk = counter.desk
    question = await counter.asked()
    if end != "nothing sent":
        await desk.answer(question)
    await counter.administrator()
    if end == "sent":
        assert await desk.questions.release(question, "run-2", sent=True) == "unknown"
    card = {"source": "service_question", "request_id": question, "vendor": "Sample Mail", "scope": "company"}
    earlier = ToolMessage(content="It was asked.", tool_call_id="call-1", id="service-question:" + question, artifact={"human_input": card})
    request = SimpleNamespace(messages=[earlier], runtime=SimpleNamespace(context={"thread_id": "chat"}), override=lambda **changes: changes)
    [seen] = (await ServiceQuestionMiddleware()._model_view(request))["messages"]
    every = (words.HELD_BACK, words.HELD_BACK_COMPANYS, words.UNKNOWN, words.UNKNOWN_SINCE, words.UNKNOWN_COMPANYS, words.NOT_ANSWERED)
    assert [text for text in every if text.replace("{vendor}", "Sample Mail") in seen.text] == [sentence]


@pytest.mark.parametrize("when", ["waiting", "answered before", "answered after"])
@pytest.mark.parametrize("who", ["administrator", "owner"])
async def test_the_card_names_the_synth_only_where_its_owners_choice_ended_it(counter, who, when):
    desk = counter.desk
    question = await counter.asked()
    if when != "waiting":
        await desk.answer(question)
    if when == "answered after":
        # Saved in the moment between the answer and its run, so the run is the first to see it.
        real, ending = getattr(counter, who), "deerflow.persistence.service_questions.sql.ending_for_company"
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(ending, lambda *_args, **_options: None)
            patch.setattr("app.connections.company_choice.ending_for_company", lambda *_args, **_options: None)
            await real("without")
        assert await desk.state(question) == "sending"
        assert (await desk.questions.claimed_by("run-2", synth_id=desk.agent.id))["state"] == "held_back"
    else:
        await getattr(counter, who)("without")
        if when == "answered before":
            assert await desk.questions.release(question, "run-2", sent=False) == "held_back"
    # What is chosen later changes nothing in what ended this one.
    for choice in (None, "with", "without"):
        if choice:
            await counter.administrator(choice)
        view = await routes.read_service_question.__wrapped__("chat", question, _request(desk.world.owner))
        assert (view["state"], view["scope"]) == ("held_back", "company")
        assert view["held_back"] == {"synth": desk.agent.name if who == "owner" else None, "choice": {"en": "Limited", "zh": "受限"}}


@pytest.mark.parametrize("who", ["the company", "the owner", "nobody"])
async def test_the_call_itself_is_refused_when_the_choice_came_while_the_service_asked(office, who):
    tools, _ = await issued_of_the_company(office)
    asking = AskingService()

    def answer(params):
        if who != "nobody":
            (allow if who == "the company" else lend)(office, "without")
        return asking(params)

    office.env.stub.tool_answers[CRITICAL] = answer
    with pytest.raises(ServiceAsksFirst if who == "nobody" else ConnectionRefused):
        await call(tools[CRITICAL])
    last = office.events[-1]
    assert (last["outcome"], last["reason"]) == (("asked", None) if who == "nobody" else ("refused", "held-back")) and len(asking.calls) == 1


@pytest.mark.parametrize("harmless", [False, True])
@pytest.mark.parametrize("whose", ["the company's", "the person's"])
async def test_the_receipt_does_not_say_that_nothing_was_used_once_an_answer_went_out(request, whose, harmless):
    """The service was given an answer and asks again; a choice saved meanwhile keeps the tool back."""
    place = request.getfixturevalue("office" if whose == "the company's" else "garden")
    tools, _ = await (issued_of_the_company if whose == "the company's" else issued)(place)
    asking = AskingService(then="ask")
    place.env.stub.tool_answers[CRITICAL] = asking
    with pytest.raises(ServiceAsksFirst) as asked:
        await call(tools[CRITICAL])

    def answer(params):
        (allow if whose == "the company's" else choose)(place, "without")
        return asking(params)

    place.env.stub.tool_answers[CRITICAL] = answer
    token = replaying.set(Replay(CRITICAL, asked.value.request_state, {}, asked.value.connection_binding, 1, harmless=harmless))
    try:
        with pytest.raises(ConnectionRefused) as refused:
            await call(tools[CRITICAL])
    finally:
        replaying.reset(token)
    last = place.events[-1]
    assert refused.value.reason == "held-back" and len(asking.calls) == 2
    assert (last["outcome"], last["reason"]) == (("refused", "held-back") if harmless else ("failed", "error"))


@pytest.mark.parametrize(("choice", "lost_before", "harmless"), [("DENY_REQUEST", False, True), ("DENY_REQUEST", True, False), ("ALLOW_THIS_TIME", False, False)])
async def test_only_a_refusal_with_nothing_lost_before_it_is_harmless(desk, choice, lost_before, harmless):
    question = await desk.asked()
    if lost_before:
        await desk.answer(question, run="run-1", status="error")
        await desk.questions.release(question, "run-1", sent=True)
    message = await desk.answer(question, value=choice)
    seen = []

    async def look():
        seen.append(replaying.get().harmless)
        return "done"

    await converse(desk, [the_tool(CRITICAL, look)[0]], message, "run-2")
    assert seen == [harmless]


async def test_closed_nothing_ends(counter, monkeypatch):
    question = await counter.asked()
    monkeypatch.setattr(synth_start, "SYNTH_START_READY", False)
    offer(counter.desk.service.catalog, actions=None)
    counter.file.write_text("{}")
    await counter.owner()
    await counter.owner(method="DELETE")
    await counter.owner()
    assert await counter.states(question, await counter.asked()) == ["open"] * 2
