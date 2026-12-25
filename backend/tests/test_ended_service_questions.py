"""A service's question about something the person has just kept from the synth is over.

The service, its tools and the people are invented. What was done is read from
the calls the tool received, never from what the synth was told.
"""

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio
from fastapi import HTTPException
from langchain.agents import create_agent
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import StructuredTool
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import delete, update
from support.asking_service import AskingService
from test_compose_user_assignment import account_storage as account_storage
from test_compose_user_assignment import seated_accounts as seated_accounts
from test_service_connection_runtime import installation as installation
from test_service_question_admission import CHOICES, _admit, _request
from test_service_question_flow import SEEN, Scripted
from test_synth_account_commands import world as world
from test_synth_personal_connection_routes import browser
from test_synth_personal_connection_runtime import conversation as conversation
from test_synth_service_choice import ACTIONS, CRITICAL, ORDINARY, UNSORTED, call, choose, issued, offer, switched
from test_synth_service_choice import garden as garden

from app.connections.personal_grants import change_personal_grant, choose_for_personal_grant
from app.gateway.routers import service_questions as routes
from deerflow.agent_instances.connection_tools import ConnectionRefused
from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY
from deerflow.agents.middlewares.service_question_middleware import ASKER_KEY, ServiceQuestionMiddleware
from deerflow.agents.middlewares.tool_error_handling_middleware import ToolErrorHandlingMiddleware
from deerflow.config import synth_start
from deerflow.mcp import remote_calls
from deerflow.mcp import service_questions as words
from deerflow.mcp.remote_calls import replaying
from deerflow.mcp.service_connections import set_connection_store
from deerflow.mcp.service_questions import Choice, ServiceAsksFirst, ServiceForm
from deerflow.persistence import engine as persistence_engine
from deerflow.persistence.agent_instances.model import AgentConversationRow
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.service_connections.model import SynthConnectionGrantRow
from deerflow.persistence.service_questions import ServiceQuestionRepository, claim_in_admission
from deerflow.persistence.service_questions import sql as store
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.runtime.runs.manager import ConflictError
from deerflow.spaces.contract import PrincipalRef

pytestmark = pytest.mark.asyncio
FORM = {"key": "approval", "field": "decision", "title": "t", "message": "m", "choices": CHOICES}


def _status(code):
    request = httpx.Request("POST", "https://records.example.com/mcp")
    return httpx.HTTPStatusError(str(code), request=request, response=httpx.Response(code, request=request))


@pytest_asyncio.fixture
async def desk(world, monkeypatch):
    """A synth of two people, each with an account of their own at the service and everything allowed."""
    monkeypatch.setattr(synth_start, "SYNTH_START_READY", True)
    service, agent, path = await switched(world, monkeypatch)
    previous = set_connection_store(service.store)
    monkeypatch.setattr(persistence_engine, "_session_factory", world.sf)

    async def nobody(_):
        return False

    monkeypatch.setattr("app.gateway.deps.is_admin_user", nobody)
    SEEN.clear()
    async with world.sf.kw["bind"].begin() as connection:
        await connection.run_sync(RunRow.__table__.create, checkfirst=True)
    here = Desk(world, service, agent, path)
    await here.chat("chat", agent.id)
    for who in (world.owner, world.peer):
        await here.switch(who, choice="with")
    yield here
    set_connection_store(previous)


class Desk:
    def __init__(self, world, service, agent, path):
        self.world, self.service, self.agent, self.path = world, service, agent, path
        self.questions = ServiceQuestionRepository(world.sf)

    async def chat(self, thread, synth, requester=None):
        async with self.world.sf.begin() as db:
            db.add(ThreadMetaRow(thread_id=thread, incarnation="incarnation-1"))
            db.add(AgentConversationRow(thread_id=thread, instance_id=synth, requester_id=requester or self.world.owner, creation_id=thread.ljust(32, "0"), kind="conversation"))

    async def switch(self, who, *, give=True, choice=None, synth=None):
        await change_personal_grant(self.world.service, self.service, PrincipalRef("human", who), synth or self.agent.id, "sample-mail", give=give, choice=choice)

    async def choose(self, choice="without", who=None):
        await choose_for_personal_grant(self.world.service, self.service, PrincipalRef("human", who or self.world.owner), self.agent.id, "sample-mail", choice=choice)

    async def asked(self, tool=CRITICAL, *, who=None, thread="chat", synth=None, **fields):
        about = dict(service_id="sample-mail", scope="personal")
        return await self.questions.create(
            synth_id=synth or self.agent.id,
            thread_id=thread,
            run_id="run-1",
            requester_id=who or self.world.owner,
            origin="web",
            server="my_sample-mail",
            connection_binding="binding",
            vendor="Sample Mail",
            tool="my_sample-mail_" + tool,
            remote_tool=tool,
            tool_call_id="call-1",
            arguments={},
            request_state="opaque",
            form=FORM,
            round=1,
            **{**about, **fields},
        )

    async def answer(self, question, value="ALLOW_THIS_TIME", run="run-2", status="running"):
        claim, message = await _admit(question, value=value, request=_request(self.world.owner))
        async with self.world.sf.begin() as db:
            db.add(RunRow(run_id=run, thread_id="chat", status=status))
            await db.flush()
            await claim_in_admission(db, claim, run)
        return message

    async def state(self, question):
        row = await self.questions.get(question)
        return row["state"]

    async def ended(self, run, status="error"):
        async with self.world.sf.begin() as db:
            await db.execute(update(RunRow).where(RunRow.run_id == run).values(status=status))

    async def view(self, question, who=None):
        return await routes.read_service_question.__wrapped__("chat", question, _request(who or self.world.owner))

    async def shown(self, question):
        return (await self.view(question))["state"]


# --- What saving the choice ends ----------------------------------------------------


async def test_saving_the_choice_ends_the_waiting_questions_it_concerns_and_no_other(desk):
    second = await desk.world.synth("shared")
    await desk.chat("elsewhere", second.id)
    await desk.switch(desk.world.owner, choice="with", synth=second.id)
    await desk.chat("another", desk.agent.id)
    over = [await desk.asked(), await desk.asked(UNSORTED), await desk.asked(thread="another")]
    waits = [
        await desk.asked(ORDINARY),
        await desk.asked(who=desk.world.peer),
        await desk.asked(thread="elsewhere", synth=second.id),
        await desk.asked(scope="company"),
        await desk.asked(service_id="sample-board"),
    ]
    await desk.choose("with")
    assert {await desk.state(question) for question in over + waits} == {"open"}
    await desk.choose()
    assert [await desk.state(question) for question in over] == ["held_back"] * 3
    assert [await desk.state(question) for question in waits] == ["open"] * 5
    row = await desk.questions.get(over[0])
    assert (row["form"], row["request_state"]) == (None, None) and row["answered_at"]
    # Allowing everything again brings no question back.
    await desk.choose("with")
    assert await desk.state(over[0]) == "held_back"


@pytest.mark.parametrize("named", ["without", None])
async def test_switching_on_with_the_smaller_choice_ends_them_too(desk, named):
    question = await desk.asked()
    if named is None:
        await desk.switch(desk.world.owner, give=False)
        assert await desk.state(question) == "open"  # As before: the answer would be refused, and it waits.
    await desk.switch(desk.world.owner, choice=named)
    assert await desk.state(question) == "held_back"


async def test_switching_on_again_with_everything_ends_nothing(desk):
    question = await desk.asked()
    await desk.switch(desk.world.owner)
    offer(desk.service.catalog, actions=None)
    await desk.switch(desk.world.owner, give=False)
    await desk.switch(desk.world.owner)
    assert await desk.state(question) == "open"


async def test_a_question_that_arrives_after_the_saving_is_not_asked(desk):
    await desk.choose()
    assert await desk.asked() is None and await desk.asked(UNSORTED) is None
    assert await desk.questions.states("chat") == {}
    assert await desk.state(await desk.asked(ORDINARY)) == "open"
    assert await desk.state(await desk.asked(who=desk.world.peer)) == "open"
    assert await desk.state(await desk.asked(scope="company")) == "open"


# --- Both at once ---------------------------------------------------------------------


async def _still_waits(task):
    done, _ = await asyncio.wait({task}, timeout=0.3)
    return not done


async def test_a_question_that_arrives_while_the_choice_is_saved(desk):
    async with desk.world.sf() as db:
        await desk.world.service._reserve_writer(db)
        await db.execute(update(SynthConnectionGrantRow).where(SynthConnectionGrantRow.user_id == desk.world.owner).values(choice="without"))
        arriving = asyncio.create_task(desk.asked())
        assert await _still_waits(arriving)
        await db.commit()
    assert await asyncio.wait_for(arriving, 10) is None


async def test_a_choice_that_is_saved_while_a_question_arrives(desk, monkeypatch):
    checked, go_on = asyncio.Event(), asyncio.Event()
    real = store._held_back

    async def held(*args, **kwargs):
        result = await real(*args, **kwargs)
        checked.set()
        await go_on.wait()
        return result

    monkeypatch.setattr(store, "_held_back", held)
    arriving = asyncio.create_task(desk.asked())
    await asyncio.wait_for(checked.wait(), 10)
    saving = asyncio.create_task(desk.choose())
    assert await _still_waits(saving)
    go_on.set()
    question = await asyncio.wait_for(arriving, 10)
    await asyncio.wait_for(saving, 10)
    assert await desk.state(question) == "held_back"


async def test_an_answer_and_the_choice_each_first(desk):
    first, second = await desk.asked(), await desk.asked()
    claim, _ = await _admit(second, request=_request(desk.world.owner))
    await desk.answer(first)
    await desk.choose()
    assert await desk.shown(first) == "sending"
    # The other answer was read as open before the saving, and comes to be sent after it.
    with pytest.raises(ConflictError):
        async with desk.world.sf.begin() as db:
            await claim_in_admission(db, claim, "run-3")
    # Nothing opens it again: not the run that held it, nor the look at one whose run is gone.
    assert await desk.questions.release(first, "run-2", sent=False) == "held_back"
    await desk.ended("run-2")
    assert await desk.shown(first) == await desk.shown(second) == "held_back"
    assert not await desk.questions.finish(first, "run-2", "answered")


async def test_an_answer_that_went_out_before_the_saving_is_shown_as_what_it_was(desk):
    question = await desk.asked()
    await desk.answer(question)
    await desk.choose()
    # Until its run knows, every device goes on asking.
    view = await desk.view(question)
    assert view["state"] == "sending" and view["title"] == "t" and "held_back" not in view
    assert (await desk.view(question, desk.world.peer))["state"] == "waiting"
    assert not await desk.questions.finish(question, "run-3", "answered")
    assert await desk.questions.finish(question, "run-2", "answered")
    assert await desk.state(question) == "answered"


@pytest.mark.parametrize("meanwhile", ["the answer's run let go", "the answer's run gave up", "an answer was admitted"])
async def test_a_question_that_changes_while_the_choice_ends_the_waiting_ones_is_not_missed(desk, monkeypatch, meanwhile):
    """The other change is forced in after each statement of the choice, as far as the database lets it."""
    question = await desk.asked()
    if meanwhile != "an answer was admitted":
        await desk.answer(question)

    async def change():
        if meanwhile == "the answer's run let go":
            await desk.questions.release(question, "run-2", sent=False)
        elif meanwhile == "the answer's run gave up":
            await desk.questions.finish(question, "run-2", "not_done")
        else:
            await desk.answer(question)

    waiting = []
    real = store.end_held_back

    async def end(session, *args):
        execute = session.execute

        async def then_the_other(statement, *values, **options):
            result = await execute(statement, *values, **options)
            if getattr(statement, "is_update", False) and not waiting:
                waiting.append(asyncio.create_task(change()))
                await asyncio.sleep(0.5)
            return result

        monkeypatch.setattr(session, "execute", then_the_other)
        await real(session, *args)

    monkeypatch.setattr("app.connections.personal_grants.end_held_back", end)
    await desk.choose()
    await asyncio.gather(*waiting, return_exceptions=True)
    assert waiting and await desk.shown(question) == "held_back"


@pytest.mark.parametrize("how", ["stopped", "restarted"])
async def test_nobody_knows_what_an_answer_did_whose_run_is_gone(desk, how, monkeypatch):
    """The person pressed Stop, or the Gateway went down, after the choice was saved and before the service replied."""
    question = await desk.asked()
    await desk.answer(question)
    await desk.choose()
    await desk.ended("run-2", "interrupted" if how == "stopped" else "error")
    view = await desk.view(question)
    assert (view["state"], view["held_back"]["synth"]) == ("unknown", desk.agent.name) and view["outcome"] is None and "choices" not in view
    assert (await desk.view(question, desk.world.peer)) == {"state": "ended"}
    row = await desk.questions.get(question)
    assert (row["form"], row["request_state"]) == (None, None)
    with pytest.raises(HTTPException):
        await desk.answer(question, run="run-3")
    # A lost answer reads so without any choice, too, and then the view is the released one.
    monkeypatch.setattr("deerflow.config.synth_start.SYNTH_START_READY", False)
    assert "held_back" not in await desk.view(question)


@pytest.mark.parametrize("how", ["no reply", "stopped"])
async def test_an_answer_that_may_have_arrived_is_not_forgotten_when_the_question_opens_again(desk, how):
    question = await desk.asked()
    await desk.answer(question)
    if how == "no reply":
        assert await desk.questions.release(question, "run-2", sent=True) == "open"
    await desk.ended("run-2")
    assert await desk.shown(question) == "open"
    # As the release says it: the person has not answered yet.
    (exported,) = [row for row in await desk.questions.for_requester(desk.world.owner) if row["id"] == question]
    assert exported["answered_at"] is None
    # A later attempt that never left does not make the first one undone.
    await desk.answer(question, run="run-3")
    assert await desk.questions.release(question, "run-3", sent=False) == "open"
    await desk.choose()
    assert await desk.shown(question) == "unknown"


async def test_an_answer_that_never_left_ends_as_not_used(desk):
    question = await desk.asked()
    await desk.answer(question)
    assert await desk.questions.release(question, "run-2", sent=False) == "open"
    await desk.choose()
    assert await desk.shown(question) == "held_back"


@pytest.mark.parametrize(("end", "then"), [("answered", "answered"), ("expired", "expired"), ("not_done", "held_back")])
async def test_what_the_service_replied_is_what_the_card_says(desk, end, then):
    question = await desk.asked()
    await desk.answer(question)
    await desk.choose()
    assert await desk.questions.finish(question, "run-2", end)
    assert await desk.shown(question) == then


# --- The card -------------------------------------------------------------------------


@pytest.mark.parametrize("value", ["ALLOW_THIS_TIME", "DENY_REQUEST"])
async def test_an_old_page_cannot_answer_any_more(desk, value):
    question = await desk.asked()
    await desk.choose()
    with pytest.raises(HTTPException) as refused:
        await desk.answer(question, value)
    assert refused.value.status_code == 409


async def test_the_person_reads_why_and_others_only_that_it_is_over(desk):
    question = await desk.asked()
    await desk.choose()
    read = routes.read_service_question.__wrapped__
    mine = await read("chat", question, _request(desk.world.owner))
    assert mine["state"] == "held_back" and mine["outcome"] is None and not {"title", "message", "choices"} & mine.keys()
    assert mine["held_back"] == {"synth": desk.agent.name, "choice": {"en": "Limited", "zh": "受限"}}
    assert await read("chat", question, _request(desk.world.peer)) == {"state": "ended"}
    waiting = await desk.asked(ORDINARY)
    assert "held_back" not in await read("chat", waiting, _request(desk.world.owner))


# --- The run that carries the answer --------------------------------------------------


def the_tool(name, then):
    calls = []

    async def run():
        calls.append(name)
        return await then()

    tool = StructuredTool.from_function(coroutine=run, name="my_sample-mail_" + name, description="It does it.", metadata={"service_question_target": {"server": "my_sample-mail", "tool": name, "service_id": "sample-mail"}})
    return tool, calls


async def converse(desk, tools, message, run, *script):
    middleware = [ToolErrorHandlingMiddleware(), ServiceQuestionMiddleware()]
    graph = create_agent(Scripted(responses=[*script, AIMessage(content="That is all.")]), tools=tools, middleware=middleware, checkpointer=InMemorySaver(), context_schema=dict)
    owner = desk.world.owner
    execution = SimpleNamespace(instance=SimpleNamespace(id=desk.agent.id))
    context = {"thread_id": "chat", "run_id": run, "user_id": owner, ASKER_KEY: {"user_id": owner, "origin": "web"}, AGENT_EXECUTION_CONTEXT_KEY: execution}
    result = await graph.ainvoke({"messages": [message]}, config={"configurable": {"thread_id": "chat"}}, context=context)
    return result["messages"]


@pytest.mark.parametrize("value", ["ALLOW_THIS_TIME", "DENY_REQUEST"])
@pytest.mark.parametrize("given", [True, False], ids=["the tool is there", "the tool is gone"])
async def test_a_question_that_ended_before_its_answer_was_sent_ends_normally(desk, value, given):
    question = await desk.asked()
    message = await desk.answer(question, value)
    await desk.choose()

    async def never():
        raise AssertionError("It was called")

    tool, calls = the_tool(CRITICAL, never)
    messages = await converse(desk, [tool] if given else [the_tool(ORDINARY, never)[0]], message, "run-2")
    assert calls == [] and messages[-1].content == "That is all."
    (told,) = [message for message in messages if isinstance(message, ToolMessage)]
    assert told.content == words.HELD_BACK.replace("{vendor}", "Sample Mail") and told.artifact == {"service_question_outcome": {"request_id": question}}
    assert "Limited" not in str(messages) and await desk.state(question) == "held_back"


async def test_lists_that_changed_since_the_question_end_it_before_the_answer_is_sent(desk):
    offer(desk.service.catalog, actions=ACTIONS.model_copy(update={"critical": (UNSORTED,), "ordinary": (CRITICAL,)}))
    await desk.choose()
    question = await desk.asked()
    message = await desk.answer(question)
    offer(desk.service.catalog)

    async def never():
        raise AssertionError("It was called")

    messages = await converse(desk, [the_tool(CRITICAL, never)[0]], message, "run-2")
    assert messages[-1].content == "That is all." and await desk.state(question) == "held_back"


@pytest.mark.parametrize("value", ["ALLOW_THIS_TIME", "DENY_REQUEST"])
@pytest.mark.parametrize("refusal", ["held-back", "changed"])
async def test_a_choice_saved_during_the_call_is_no_failed_answer(desk, value, refusal):
    question = await desk.asked()
    message = await desk.answer(question, value)

    async def refused():
        await desk.choose()
        raise ConnectionRefused(refusal)

    tool, calls = the_tool(CRITICAL, refused)
    again = AIMessage(content="", tool_calls=[{"name": tool.name, "args": {}, "id": "again", "type": "tool_call"}])
    messages = await converse(desk, [tool], message, "run-2", *([again] if value == "DENY_REQUEST" else []))
    told = [message for message in messages if isinstance(message, ToolMessage)]
    assert told[0].content == words.HELD_BACK.replace("{vendor}", "Sample Mail") and messages[-1].content == "That is all."
    # Who said no is not asked for more in this answer.
    assert calls == [CRITICAL] and [message.content for message in told[1:]] == ([words.REFUSED_IN_RUN] if value == "DENY_REQUEST" else [])
    assert await desk.state(question) == "held_back"


@pytest.mark.parametrize("reason", ["timed-out", "unreachable", "error", "changed"])
async def test_an_answer_whose_end_nobody_knows_is_not_told_as_not_done(desk, reason):
    question = await desk.asked()
    message = await desk.answer(question)

    async def lost():
        replaying.get().sent.append(True)
        await desk.choose()
        assert await desk.shown(question) == "sending"
        raise ConnectionRefused(reason)

    messages = await converse(desk, [the_tool(CRITICAL, lost)[0]], message, "run-2")
    (told,) = [message for message in messages if isinstance(message, ToolMessage)]
    assert told.content == words.UNKNOWN_SINCE.replace("{vendor}", "Sample Mail") and messages[-1].content == "That is all."
    assert await desk.shown(question) == "unknown"


async def test_a_refusal_without_a_reply_did_nothing_when_the_choice_ends_the_question(desk):
    question = await desk.asked()
    message = await desk.answer(question, "DENY_REQUEST")

    async def lost():
        replaying.get().sent.append(True)
        await desk.choose()
        raise ConnectionRefused("timed-out")

    messages = await converse(desk, [the_tool(CRITICAL, lost)[0]], message, "run-2")
    (told,) = [message for message in messages if isinstance(message, ToolMessage)]
    assert told.content == words.HELD_BACK.replace("{vendor}", "Sample Mail") and await desk.shown(question) == "held_back"


@pytest.mark.parametrize(("answered", "then"), [("not_done", "unknown"), ("answered", "answered"), ("expired", "unknown")])
async def test_after_a_lost_answer_only_an_accepted_one_ends_a_question_as_known_whatever_was_chosen(desk, answered, then):
    question = await desk.asked()
    await desk.answer(question)
    await desk.questions.release(question, "run-2", sent=True)
    await desk.ended("run-2")
    await desk.answer(question, run="run-3")
    await desk.choose()
    assert await desk.questions.finish(question, "run-3", answered)
    assert await desk.state(question) == then


async def test_an_earlier_answer_that_may_have_arrived_is_told_too(desk):
    question = await desk.asked()
    await desk.answer(question)
    await desk.questions.release(question, "run-2", sent=True)
    await desk.ended("run-2")
    message = await desk.answer(question, run="run-3")
    await desk.choose()

    async def never():
        raise AssertionError("It was called")

    messages = await converse(desk, [the_tool(CRITICAL, never)[0]], message, "run-3")
    (told,) = [message for message in messages if isinstance(message, ToolMessage)]
    assert told.content == words.UNKNOWN_SINCE.replace("{vendor}", "Sample Mail") and await desk.shown(question) == "unknown"


async def test_without_a_change_a_failed_answer_still_opens_the_question_again(desk):
    question = await desk.asked()
    message = await desk.answer(question)

    async def lost():
        raise ConnectionRefused("unreachable")

    messages = await converse(desk, [the_tool(CRITICAL, lost)[0]], message, "run-2")
    assert messages[-1].artifact == {"service_question_attempt": {"request_id": question, "lost": False}} and await desk.state(question) == "open"


async def test_the_synth_is_told_at_once_when_a_question_arrives_too_late(desk):
    async def asks():
        await desk.choose()
        raise ServiceAsksFirst(ServiceForm("approval", "decision", "t", "m", (Choice("ALLOW_THIS_TIME", "Yes", "once"),)), "opaque", tool=CRITICAL, server="my_sample-mail", service_id="sample-mail", scope="personal", vendor="Sample Mail")

    tool, calls = the_tool(CRITICAL, asks)
    wants = AIMessage(content="", tool_calls=[{"name": tool.name, "args": {}, "id": "call-1", "type": "tool_call"}])
    messages = await converse(desk, [tool], HumanMessage(content="Water the beds"), "run-1", wants)
    (told,) = [message for message in messages if isinstance(message, ToolMessage)]
    assert told.content == words.HELD_BACK.replace("{vendor}", "Sample Mail") and told.artifact is None and told.status == "error"
    assert messages[-1].content == "That is all." and calls == [CRITICAL] and await desk.questions.states("chat") == {}


@pytest.mark.parametrize("end", ["nothing sent", "sent", "not looked at since"])
async def test_the_model_reads_later_what_became_of_an_ended_question(desk, end):
    question = await desk.asked()
    if end != "nothing sent":
        await desk.answer(question)
    await desk.choose()
    if end == "sent":
        assert await desk.questions.release(question, "run-2", sent=True) == "unknown"
    card = {"version": 1, "kind": "human_input_request", "source": "service_question", "request_id": question, "vendor": "Sample Mail"}
    earlier = [
        HumanMessage(content="Water the beds"),
        AIMessage(content="", tool_calls=[{"name": "my_sample-mail_" + CRITICAL, "args": {}, "id": "call-1", "type": "tool_call"}]),
        ToolMessage(content="It was asked.", tool_call_id="call-1", id="service-question:" + question, artifact={"human_input": card}),
    ]
    request = SimpleNamespace(messages=[*earlier, HumanMessage(content="And?")], runtime=SimpleNamespace(context={"thread_id": "chat"}), override=lambda **changes: changes)
    seen = (await ServiceQuestionMiddleware()._model_view(request))["messages"]
    said = [text for text in (words.HELD_BACK, words.UNKNOWN, words.UNKNOWN_SINCE, words.NOT_ANSWERED) if text.replace("{vendor}", "Sample Mail") in seen[2].text]
    assert said == [{"nothing sent": words.HELD_BACK, "sent": words.UNKNOWN, "not looked at since": words.UNKNOWN_SINCE}[end]]


@pytest.mark.parametrize("change", ["nothing", "without"])
async def test_a_synths_call_tells_whether_its_answer_went_out(garden, change):
    tools, _ = await issued(garden)
    garden.env.stub.tool_answers[CRITICAL] = AskingService()
    with pytest.raises(ServiceAsksFirst) as asked:
        await call(tools[CRITICAL])
    garden.env.stub.tool_answers[CRITICAL] = {"error": {"code": -32000, "message": "It broke"}}
    replay = remote_calls.Replay(CRITICAL, "opaque", {}, asked.value.connection_binding, 1)
    if change == "without":
        choose(garden, "without")
    token = replaying.set(replay)
    try:
        with pytest.raises(ConnectionRefused) as refused:
            await call(tools[CRITICAL])
    finally:
        replaying.reset(token)
    assert (refused.value.reason, bool(replay.sent)) == (("held-back", False) if change == "without" else ("error", True))


@pytest.mark.parametrize(
    ("failure", "sent"),
    [(None, True), (httpx.ReadTimeout("late"), True), (_status(503), True), (_status(401), False), (ExceptionGroup("in the transport", [_status(401)]), False), ("moved", False), ("no session", False)],
    ids=["a reply", "no reply", "503", "401", "401 in a group", "the connection moved", "no session"],
)
async def test_an_answer_counts_as_sent_once_it_is_handed_over_unless_the_service_refused_the_sign_in(monkeypatch, failure, sent):
    connection = {"transport": "streamable_http", "url": "https://records.example.com/mcp", "headers": {}}

    async def handed_over(*_):
        assert replay.sent
        if failure is not None:
            raise failure
        return remote_calls._AnyCallResult(content=[])

    @asynccontextmanager
    async def session(*_args, **_options):
        if failure == "no session":
            raise httpx.ConnectError("nobody there")
        yield SimpleNamespace(call=handed_over, protocol="a", stateless=False)

    monkeypatch.setattr(remote_calls, "_session", session)
    binding = "elsewhere" if failure == "moved" else remote_calls._binding(connection, "records", "company", stateless=False)
    replay = remote_calls.Replay("echo", "opaque", {}, binding, 1)
    token = remote_calls.replaying.set(replay)
    try:
        await remote_calls.call_remote_tool(connection, "echo", {}, server="records")
    except Exception:
        assert failure is not None
    finally:
        remote_calls.replaying.reset(token)
    assert bool(replay.sent) == sent


@pytest.mark.parametrize("change", ["without", "nothing", "switched off"])
async def test_the_call_itself_is_refused_when_the_choice_came_while_the_service_asked(garden, change):
    tools, _ = await issued(garden)
    asking = AskingService()

    def answer(params):
        if change == "without":
            choose(garden, "without")
        elif change == "switched off":
            with garden.env.store.transaction(write=True) as db:
                db.execute(delete(SynthConnectionGrantRow))
        return asking(params)

    garden.env.stub.tool_answers[CRITICAL] = answer
    with pytest.raises(ConnectionRefused if change == "without" else ServiceAsksFirst):
        await call(tools[CRITICAL])
    last = garden.events[-1]
    assert (last["outcome"], last["reason"]) == (("refused", "held-back") if change == "without" else ("asked", None)) and len(asking.calls) == 1


async def test_closed_nothing_ends_and_the_routes_are_as_before(world, monkeypatch):
    service, agent, path = await switched(world, monkeypatch, actions=None)
    monkeypatch.setattr(persistence_engine, "_session_factory", world.sf)
    previous = set_connection_store(service.store)
    try:
        desk = Desk(world, service, agent, path)
        await desk.chat("chat", agent.id)
        async with browser(world, monkeypatch, world.owner, service) as http:
            assert (await http.put(path + "/sample-mail")).status_code == 204
            question = await desk.asked()
            assert (await http.put(path + "/sample-mail")).status_code == 204
            assert (await http.delete(path + "/sample-mail")).status_code == 204
            assert (await http.put(path + "/sample-mail")).status_code == 204
        assert await desk.state(question) == "open"
        async with world.sf.begin() as db:
            await db.execute(delete(SynthConnectionGrantRow))
        assert await desk.state(await desk.asked()) == "open"
    finally:
        set_connection_store(previous)
