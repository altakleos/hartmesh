"""Who sent each message of a synth's conversation, and that only they change or repeat it."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from _conversation_people_test_support import CAROL, people_case
from _storage_spaces_test_support import ALICE, BOB, operation
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langgraph.checkpoint.base import uuid6
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore
from support.run_config import run_config
from test_agent_instances import instances as instances
from test_threads_router import _write_checkpoint

from app.gateway.message_senders import message_sender, stamp_senders
from deerflow.config.app_config import reset_app_config, set_app_config
from deerflow.runtime.checkpoint_state import build_state_mutation_graph
from deerflow.runtime.runs.inputs import RunInputs
from deerflow.runtime.runs.schemas import RunStatus

NOT_YOURS = {"detail": "Only the person who sent that message can change or repeat it.", "reason": "not-your-message"}


def stamp(person):
    return {"sender_id": person.subject_id, "sender_name": f"{person.subject_id}@example.com"}


@pytest.fixture
def one(instances):
    if instances[2].kw["bind"].dialect.name != "sqlite":
        pytest.skip("Nothing here depends on the database")
    return instances


@pytest_asyncio.fixture
async def case(one, monkeypatch):
    from app.gateway import services

    case = await people_case(one, monkeypatch)
    state = case.app.state
    state.checkpointer, state.store, state.checkpoint_channel_mode = InMemorySaver(), InMemoryStore(), "full"
    state.stream_bridge, state.run_events_config, state.scheduled_task_service = SimpleNamespace(), None, None
    case.inputs = []

    async def run_agent(bridge, manager, record, *, graph_input, **options):
        case.inputs.append(graph_input)
        await manager.set_status(record.run_id, RunStatus.success)

    graph = build_state_mutation_graph("test", "full")
    monkeypatch.setattr(services, "run_agent", run_agent)
    monkeypatch.setattr(services, "resolve_agent_factory", lambda *_: lambda **_options: graph)
    config = run_config()
    monkeypatch.setattr("app.gateway.deps.get_config", lambda: config)
    set_app_config(config)
    yield case
    reset_app_config()


async def send(case, person, thread_id, body):
    async with case.client(person) as client:
        answer = await client.post(f"/api/threads/{thread_id}/runs", json=body)
    if answer.status_code == 200:
        record = await case.app.state.run_manager.get(answer.json()["run_id"])
        await record.task
    return answer


async def refuses(case, person, thread_id, body):
    count = len(case.inputs)
    answer = await send(case, person, thread_id, body)
    assert (answer.status_code, answer.json()) == (403, NOT_YOURS)
    assert len(case.inputs) == count


async def turn(case, thread_id, person, number, *, stamped=True, parent=None, before=(), run_id=None):
    """One person's message and its answer, as a finished run leaves them."""
    human = HumanMessage(id=f"human-{number}", content=f"question {number}", additional_kwargs=stamp(person) if stamped else {})
    answer = AIMessage(id=f"answer-{number}", content=f"answer {number}")
    run_id = run_id or f"run-{number}"
    await case.app.state.run_store.put(run_id, thread_id=thread_id, user_id=person.subject_id, status="success")
    for event, message in (("llm.human.input", human), ("llm.ai.response", answer)):
        await case.app.state.run_event_store.put(thread_id=thread_id, run_id=run_id, category="message", event_type=event, content=message.model_dump())
    saver, step = case.app.state.checkpointer, 2 * number
    first = await _write_checkpoint(saver, thread_id, str(uuid6()), [*before, human], step=step, parent_config=parent)
    last = await _write_checkpoint(saver, thread_id, str(uuid6()), [*before, human, answer], step=step + 1, parent_config=first)
    return last, [*before, human, answer]


async def two_people(case):
    """Bob asked and was answered, then Carol."""
    chat = await case.conversation(BOB)
    await case.add(BOB, chat, CAROL)
    root = await _write_checkpoint(case.app.state.checkpointer, chat, str(uuid6()), [], step=1)
    after_bob, messages = await turn(case, chat, BOB, 1, parent=root)
    await turn(case, chat, CAROL, 2, parent=after_bob, before=messages)
    return chat, after_bob["configurable"]["checkpoint_id"], root["configurable"]["checkpoint_id"]


# -- the stamp ----------------------------------------------------------------


@pytest.mark.asyncio
async def test_instance_admission_strips_bootstrap_before_selecting_the_agent(case, monkeypatch):
    from app.gateway import services

    chat = await case.conversation(BOB)
    run = AsyncMock(wraps=services.run_agent)
    monkeypatch.setattr(services, "run_agent", run)
    response = await send(
        case,
        BOB,
        chat,
        {
            "input": {"messages": [{"type": "human", "content": "hello"}]},
            "context": {"is_bootstrap": True},
            "config": {"configurable": {"is_bootstrap": True, "agent_name": "other"}},
        },
    )
    assert response.status_code == 200, response.text
    config = run.await_args.kwargs["config"]
    instance = run.await_args.kwargs["ctx"].agent_execution
    assert instance.instance.id == case.agent.id
    for section in ("configurable", "context"):
        assert "is_bootstrap" not in config[section]
        assert config[section]["agent_name"] == instance.definition.config["name"]


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["conversation", "telegram"])
async def test_the_gateway_says_who_sent_a_message_and_nobody_else_can(case, kind):
    chat = await case.conversation(BOB, kind=kind)
    forged = {"sender_id": "alice", "sender_name": "Alice"}
    body = {
        "input": {
            "messages": [
                {"type": "human", "content": "hello", "additional_kwargs": {**forged, "files": ["kept"]}},
                {"type": "human", "content": "context", "additional_kwargs": {**forged, "hide_from_ui": True}},
            ]
        }
    }
    assert (await send(case, BOB, chat, body)).status_code == 200
    [given] = case.inputs
    sent, hidden = given["messages"]
    assert sent.additional_kwargs == {"files": ["kept"], "accepted_at": sent.additional_kwargs["accepted_at"], "sender_kind": "person", **stamp(BOB)}
    # Hidden context a participant sends is theirs as well, and says so.
    assert {key: hidden.additional_kwargs.get(key) for key in ("hide_from_ui", "sender_id", "sender_name")} == {"hide_from_ui": True, **stamp(BOB)}
    record = (await case.app.state.run_store.list_by_thread(chat, user_id=None))[0]
    assert record["kwargs"]["input"]["messages"][0]["additional_kwargs"]["sender_id"] == "bob"


@pytest.mark.asyncio
async def test_a_trusted_channels_message_is_stamped_too_and_brings_no_stamp_of_its_own(monkeypatch):
    async def directory(*, query, ids, limit):
        return [{"id": "bob", "email": "bob@example.com", "name": " Bob B. ", "active": True}]

    monkeypatch.setattr("app.gateway.auth.people.lookup_people", directory)
    request = SimpleNamespace(state=SimpleNamespace(user=SimpleNamespace(id="default", email=None)))
    given = {"messages": [HumanMessage("hi", additional_kwargs={"sender_id": "alice", "sender_name": "Alice"}), HumanMessage("h", additional_kwargs={"hide_from_ui": True, "sender_id": "alice"}), AIMessage("ai")]}
    sent, hidden, answer = (await stamp_senders(request, given, "bob"))["messages"]
    assert sent.additional_kwargs == {"sender_id": "bob", "sender_name": "Bob B."}
    assert hidden.additional_kwargs == {"hide_from_ui": True, "sender_id": "bob", "sender_name": "Bob B."} and answer.additional_kwargs == {}


@pytest.mark.asyncio
async def test_where_the_directory_names_nobody_the_message_is_still_stamped(monkeypatch):
    monkeypatch.setattr("app.gateway.auth.people.lookup_people", AsyncMock(side_effect=RuntimeError("no directory")))
    request = SimpleNamespace(state=SimpleNamespace(user=SimpleNamespace(id="bob", email="bob@example.com")))
    [own] = (await stamp_senders(request, {"messages": [HumanMessage("hi")]}, "bob"))["messages"]
    [other] = (await stamp_senders(request, {"messages": [HumanMessage("hi")]}, "carol"))["messages"]
    assert own.additional_kwargs == {"sender_id": "bob", "sender_name": "bob@example.com"}
    assert other.additional_kwargs == {"sender_id": "carol", "sender_name": "carol"}


def test_an_ordinary_chats_message_carries_no_stamp():
    from app.gateway.services import normalize_input

    [message] = normalize_input({"messages": [{"role": "user", "content": "hi", "additional_kwargs": stamp(ALICE)}]})["messages"]
    assert message.additional_kwargs == {}


@pytest.mark.asyncio
async def test_a_steer_and_a_queued_input_keep_the_name_their_sender_had_when_they_were_accepted(case, monkeypatch):
    from app.gateway import run_inputs
    from deerflow.runtime.runs.input_control import RunInputControl

    chat = await case.conversation(BOB)
    await case.add(BOB, chat, CAROL)
    store = case.app.state.run_store
    await store.put("working", thread_id=chat, user_id="bob", status="running", owner_worker_id="worker")
    await RunInputs(store, "working", "bob", "worker").reopen()
    monkeypatch.setattr(run_inputs, "get_agent_runs", lambda request: object())
    url = f"/api/threads/{chat}/runs/working/inputs"
    async with case.client(BOB) as client:
        for mode in ("steer", "queue"):
            accepted = await client.post(url, json={"request_id": mode, "text": f"{mode} text", "mode": mode})
            assert accepted.status_code == 200, accepted.text
            assert {key: accepted.json()[key] for key in ("sender_id", "sender_name")} == stamp(BOB)

        async def renamed(*, query, ids, limit):
            return [{"id": "bob", "email": "bob@new.example.com", "name": None, "active": True}]

        monkeypatch.setattr("app.gateway.auth.people.lookup_people", renamed)
        # A retry under another name is the same input.
        again = await client.post(url, json={"request_id": "steer", "text": "steer text", "mode": "steer"})
        assert again.status_code == 200 and again.json()["sender_name"] == "bob@example.com"
    async with case.client(CAROL) as client:
        for method, suffix, body in (("POST", "", {"request_id": "c", "text": "t", "mode": "steer"}), ("POST", "", {"request_id": "c", "text": "t", "mode": "queue"}), ("DELETE", "/queue", None), ("POST", "/queue/retry", None)):
            refused = await client.request(method, url + suffix, **({} if body is None else {"json": body}))
            assert (refused.status_code, refused.json()) == (403, NOT_YOURS), (method, suffix)
        assert (await client.post(f"/api/threads/{chat}/runs/unknown/inputs", json={"request_id": "c", "text": "t", "mode": "steer"})).status_code == 404

    control = RunInputControl(RunInputs(store, "working", "bob", "worker"), agent_runs=None, thread_id=chat, checkpointer=None)
    [steered] = (await control.deliver({"messages": []}))["messages"]
    assert {key: steered.additional_kwargs[key] for key in ("sender_id", "sender_name")} == stamp(BOB)

    await store.update_status("working", "success")
    with_request = SimpleNamespace(state=SimpleNamespace(), app=case.app)
    started = AsyncMock(return_value=SimpleNamespace(run_id="next", status="pending", assistant_id=None, stop_reason=None))
    monkeypatch.setattr("app.gateway.routers.thread_runs.create_run", started)
    monkeypatch.setattr("app.gateway.services.resolve_thread_assistant_id", AsyncMock(return_value=None))
    monkeypatch.setattr(run_inputs, "get_current_user", AsyncMock(return_value="bob"))
    await run_inputs.dispatch_one_input(chat, "working", "queue", with_request, host_delivery=True)
    assert with_request.state.queued_sender == stamp(BOB)
    body = started.await_args.args[1]
    from app.gateway.services import normalize_input

    [queued] = (await stamp_senders(with_request, normalize_input(body.input), "bob"))["messages"]
    assert {key: queued.additional_kwargs[key] for key in ("sender_id", "sender_name")} == stamp(BOB)


@pytest.mark.asyncio
async def test_an_extensions_input_carries_no_stamp():
    from deerflow.runtime.runs.input_control import RunInputControl
    from deerflow.runtime.runs.store.memory import MemoryRunStore

    store = MemoryRunStore()
    await store.put("run", thread_id="thread", user_id="bob", status="running", owner_worker_id="worker")
    inputs = RunInputs(store, "run", "bob", "worker")
    entry = await inputs.submit("x", "from a package", "steer", source="extension", sender=stamp(BOB))
    assert "sender_id" not in entry
    [message] = (await RunInputControl(inputs, agent_runs=None, thread_id="thread", checkpointer=None).deliver({"messages": []}))["messages"]
    assert not {"sender_id", "sender_name"} & message.additional_kwargs.keys()


# -- who sent a message -------------------------------------------------------


@pytest.mark.asyncio
async def test_without_a_stamp_the_requester_of_its_run_sent_it_and_a_copied_message_nobody_did(case):
    chat = await case.conversation(BOB)
    request = SimpleNamespace(app=case.app, state=SimpleNamespace())
    await turn(case, chat, CAROL, 1, stamped=False)
    await turn(case, chat, BOB, 2, stamped=False, run_id="branch-seed-x-1")
    await case.app.state.run_event_store.put(thread_id=chat, run_id="gone", category="message", event_type="llm.human.input", content=HumanMessage(id="copied", content="c").model_dump())
    await case.app.state.run_store.put("elsewhere", thread_id="other", user_id="bob", status="success")
    await case.app.state.run_event_store.put(thread_id=chat, run_id="elsewhere", category="message", event_type="llm.human.input", content=HumanMessage(id="moved", content="c").model_dump())
    assert await message_sender(request, chat, HumanMessage(id="human-1", content="x")) == "carol"
    # The first message of a conversation is stored under another id once its reminder takes its own.
    assert await message_sender(request, chat, HumanMessage(id="human-1__user", content="x")) == "carol"
    assert await message_sender(request, chat, HumanMessage(id="human-1", content="x", additional_kwargs=stamp(ALICE))) == "alice"
    for nobody in ("copied", "moved", "never-seen"):
        assert await message_sender(request, chat, HumanMessage(id=nobody, content="x")) is None
    assert await message_sender(request, chat, HumanMessage(content="x")) is None


# -- changing and repeating ---------------------------------------------------


@pytest.mark.asyncio
async def test_a_shared_network_card_stays_open_for_its_owner_after_a_participant_is_refused(case, monkeypatch):
    import asyncio
    from unittest.mock import Mock

    from _edited_approval_gateway import answer_body
    from langgraph.checkpoint.base import empty_checkpoint
    from test_agent_network_policy import agent_context, blocked_tool

    chat = await case.conversation(ALICE)
    assert (await case.add(ALICE, chat, BOB)).is_success
    assert (await case.add(ALICE, chat, CAROL)).is_success
    _, _, result = blocked_tool(agent_context())
    notice = result.update["messages"][-1]
    card = notice.artifact["human_input"]
    # The actual instance middleware issued the owner's two-option card.
    checkpoint = empty_checkpoint()
    checkpoint["channel_values"] = {"messages": [HumanMessage(content="Check the itinerary", additional_kwargs=stamp(ALICE)), notice], "sandbox": {"sandbox_id": "original"}}
    checkpoint["channel_versions"] = {"messages": 1, "sandbox": 1}
    await case.app.state.checkpointer.aput({"configurable": {"thread_id": chat, "checkpoint_ns": ""}}, checkpoint, {"step": 1, "source": "loop", "parents": {}}, checkpoint["channel_versions"])
    original = AsyncMock()
    monkeypatch.setattr("deerflow.agent_instances.network_answers.require_original", original)
    relay = Mock(return_value="pending")
    registry = Mock(admit=AsyncMock(), take_slot=AsyncMock())
    registry.entry.return_value.lock = asyncio.Lock()
    registry.in_flight.return_value = set()
    registry.provider.resident_network_decision = relay
    monkeypatch.setattr(case.agents, "residents", registry)
    monkeypatch.setattr(case.agents.files, "quota", AsyncMock(return_value={"available_bytes": 128 << 20, "available_inodes": 1024}))
    assert (await case.leave(CAROL, chat)).is_success
    grant = answer_body(card, "allow_temporary")
    assert (await send(case, CAROL, chat, grant)).status_code == 404
    refused = await send(case, BOB, chat, grant)
    assert (refused.status_code, refused.json().get("reason")) == (403, "not-owner")
    assert case.inputs == []
    # These are two independent admission checks: the recording worker leaves
    # its checkpoint intact. The served suite covers the actual first-writer effect.
    denial = await send(case, BOB, chat, answer_body(card, "deny"))
    assert denial.status_code == 200, (denial.text, original.await_count, relay.call_args_list)
    assert (await send(case, ALICE, chat, grant)).status_code == 200
    assert [item["messages"][0].additional_kwargs["sender_id"] for item in case.inputs] == ["bob", "alice"]
    assert original.await_args_list and all(call.args[1] == "original" for call in original.await_args_list)
    assert {call.args for call in relay.call_args_list} == {("original", card["request_id"], option) for option in ("deny", "allow_temporary")}
    assert all(call.kwargs == {"action": "inspect"} for call in relay.call_args_list)


@pytest.mark.asyncio
async def test_only_the_person_who_sent_a_message_prepares_its_edit_or_another_answer_to_it(case):
    chat, _base, _root = await two_people(case)
    prepared = {}
    for person in (BOB, CAROL, ALICE):
        if person == ALICE:
            await case.add(BOB, chat, ALICE)
        async with case.client(person) as client:
            for name, suffix, body in (
                ("edit", "edit-regenerate", {"human_message_id": "human-2", "replacement_text": "other"}),
                ("again", "regenerate", {"message_id": "answer-2"}),
                ("edit-earlier", "edit-regenerate", {"human_message_id": "human-1", "replacement_text": "other"}),
                ("again-earlier", "regenerate", {"message_id": "answer-1"}),
            ):
                answer = await client.post(f"/api/threads/{chat}/runs/{suffix}/prepare", json=body)
                prepared[person.subject_id, name] = answer.status_code
                if answer.status_code == 403:
                    assert answer.json() == NOT_YOURS
    # Carol's is the last turn. Bob's own earlier one cannot be taken back: hers would go with it.
    assert prepared == {
        **{("bob", name): 403 for name in ("edit", "again", "edit-earlier", "again-earlier")},
        **{("carol", "edit"): 200, ("carol", "again"): 200, ("carol", "edit-earlier"): 403, ("carol", "again-earlier"): 403},
        **{("alice", name): 403 for name in ("edit", "again", "edit-earlier", "again-earlier")},
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("stamped_run", [False, True])
async def test_shared_turn_needs_more_than_another_participants_matching_summary(case, stamped_run):
    chat = await case.conversation(BOB)
    await case.add(BOB, chat, CAROL)
    state = case.app.state
    await state.run_store.put("carol-run", thread_id=chat, user_id=CAROL.subject_id, status="running")
    await state.run_store.update_run_progress("carol-run", last_ai_message="OK")
    await state.run_store.update_status("carol-run", "success")
    sender = stamp(BOB)
    if stamped_run:
        await state.run_store.put("bob-run", thread_id=chat, user_id=BOB.subject_id, status="success")
        sender["run_id"] = "bob-run"
    human = HumanMessage(id="human", content="Check this", additional_kwargs=sender)
    answer = AIMessage(id="answer", content="OK")
    root = await _write_checkpoint(state.checkpointer, chat, str(uuid6()), [], step=1)
    await _write_checkpoint(state.checkpointer, chat, str(uuid6()), [human, answer], step=2, parent_config=root)
    async with case.client(BOB) as client:
        for suffix, body in (("edit-regenerate", {"human_message_id": human.id, "replacement_text": "Recheck this"}), ("regenerate", {"message_id": answer.id})):
            prepared = await client.post(f"/api/threads/{chat}/runs/{suffix}/prepare", json=body)
            if stamped_run:
                assert prepared.status_code == 200, prepared.text
                assert prepared.json()["target_run_id"] == "bob-run"
            else:
                assert prepared.status_code == 409, prepared.text


@pytest.mark.asyncio
async def test_a_message_without_a_sender_is_edited_and_answered_again_by_nobody(case):
    chat = await case.conversation(BOB)
    root = await _write_checkpoint(case.app.state.checkpointer, chat, str(uuid6()), [], step=1)
    copied = HumanMessage(id="human-1", content="from a published conversation")
    await _write_checkpoint(case.app.state.checkpointer, chat, str(uuid6()), [copied, AIMessage(id="answer-1", content="a")], step=2, parent_config=root)
    async with case.client(BOB) as client:
        for suffix, body in (("edit-regenerate", {"human_message_id": "human-1", "replacement_text": "mine"}), ("regenerate", {"message_id": "answer-1"})):
            answer = await client.post(f"/api/threads/{chat}/runs/{suffix}/prepare", json=body)
            assert (answer.status_code, answer.json()) == (403, NOT_YOURS)


@pytest.mark.asyncio
@pytest.mark.parametrize("form", ["edit", "again"])
async def test_the_sender_replays_their_last_message_and_its_run_says_who_sent_it(case, form):
    chat, _base, _root = await two_people(case)
    suffix, body = ("edit-regenerate", {"human_message_id": "human-2", "replacement_text": "better"}) if form == "edit" else ("regenerate", {"message_id": "answer-2"})
    async with case.client(CAROL) as client:
        prepared = (await client.post(f"/api/threads/{chat}/runs/{suffix}/prepare", json=body)).json()
    run = {key: prepared[key] for key in ("input", "checkpoint", "metadata")}
    await refuses(case, BOB, chat, run)
    async with case.client(CAROL) as client:
        answer = await client.post(f"/api/threads/{chat}/runs", json=run, headers={"Idempotency-Key": "replay"})
        assert answer.status_code == 200, answer.text
        await (await case.app.state.run_manager.get(answer.json()["run_id"])).task
        # This worker leaves the old checkpoint intact. Once superseded,
        # the same turn cannot be replaced by a second independent run.
        stale = await client.post(f"/api/threads/{chat}/runs", json=run, headers={"Idempotency-Key": "another-replay"})
        assert stale.status_code == 409, stale.text
        # The turn it replaced is gone from the head by now, and a retry is the same run.
        await _write_checkpoint(case.app.state.checkpointer, chat, str(uuid6()), [HumanMessage(id="later", content="x", additional_kwargs=stamp(BOB)), AIMessage(id="z", content="z")], step=9)
        again = await client.post(f"/api/threads/{chat}/runs", json=run, headers={"Idempotency-Key": "replay"})
        assert (again.status_code, again.json()["run_id"]) == (200, answer.json()["run_id"])
    assert len(case.inputs) == 1
    [message] = case.inputs[-1]["messages"]
    assert {key: message.additional_kwargs[key] for key in ("sender_id", "sender_name")} == stamp(CAROL)


@pytest.mark.asyncio
async def test_a_run_that_skips_the_preparation_changes_nothing_of_another_persons(case):
    """A run carries its checkpoint, its message ids and what it replaces itself."""
    chat, base, root = await two_people(case)
    hello = {"messages": [{"role": "user", "content": "mine"}]}
    replaces_carols = {"regenerate_from_message_id": "answer-2", "regenerate_from_run_id": "run-2", "regenerate_checkpoint_id": base}
    for body in (
        {"input": hello, "checkpoint": {"checkpoint_id": base}, "metadata": replaces_carols},
        {"input": hello, "checkpoint_id": base, "metadata": replaces_carols},
        {"input": hello, "metadata": replaces_carols},
        {"input": hello, "checkpoint_id": base, "metadata": {"replay_kind": "edit", "edit_from_message_id": "human-2", "regenerate_from_run_id": "run-2"}},
        {"input": hello, "checkpoint_id": root, "metadata": {"regenerate_from_message_id": "answer-1", "regenerate_from_run_id": "run-1"}},
        {"input": {"messages": [{"type": "human", "id": "human-2", "content": "in Carol's place"}]}},
        {"input": {"messages": [{"type": "human", "id": "answer-2", "content": "in the synth's place"}]}},
        {"input": {"messages": [{"type": "remove", "id": "human-2", "content": ""}]}},
        {"input": hello, "multitask_strategy": "rollback"},
        {"input": None},
    ):
        answer = await send(case, BOB, chat, body)
        assert (answer.status_code, answer.json()) == (403, NOT_YOURS), (body, answer.text)
        assert case.inputs == []
    for body, status in (
        ({"input": hello, "checkpoint": {"checkpoint_id": base, "checkpoint_ns": "tools:x"}}, 404),
        # Not a form the product sends: the history is not continued from an earlier point.
        ({"input": hello, "checkpoint_id": base}, 501),
        ({"input": hello, "metadata": {"regenerate_from_run_id": "run-2"}}, 501),
        ({"input": {**hello, "summary_text": "what they said"}}, 501),
        ({"input": {"messages": [{"role": "assistant", "content": "what the synth said"}]}}, 400),
    ):
        answer = await send(case, BOB, chat, body)
        assert answer.status_code == status, (body, answer.text)
        assert case.inputs == []
    # Their own new message goes through, also with an id of their own or at the head they read.
    head = (await case.app.state.checkpointer.aget_tuple({"configurable": {"thread_id": chat, "checkpoint_ns": ""}})).config["configurable"]["checkpoint_id"]
    for body in ({"input": hello}, {"input": {"messages": [{"type": "human", "id": operation(), "content": "mine"}]}}, {"input": hello, "checkpoint_id": head}):
        answer = await send(case, BOB, chat, body)
        assert answer.status_code == 200, answer.text


@pytest.mark.asyncio
async def test_what_the_host_put_beside_a_message_is_replaced_by_nobody(case):
    chat = await case.conversation(BOB)
    reminder = SystemMessage(id="first", content="reminder", additional_kwargs={"dynamic_context_reminder": True, "hide_from_ui": True})
    memory = HumanMessage(id="first__memory", content="memory", additional_kwargs={"dynamic_context_reminder": True, "hide_from_ui": True})
    own = HumanMessage(id="first__user", content="hi", additional_kwargs=stamp(BOB))
    root = await _write_checkpoint(case.app.state.checkpointer, chat, str(uuid6()), [], step=1)
    await _write_checkpoint(case.app.state.checkpointer, chat, str(uuid6()), [reminder, memory, own, AIMessage(id="answer", content="a")], step=2, parent_config=root)
    for identity in ("first", "first__memory"):
        await refuses(case, BOB, chat, {"input": {"messages": [{"type": "human", "id": identity, "content": "other memory"}]}})


@pytest.mark.asyncio
async def test_somebody_elses_turn_that_came_while_a_replay_was_admitted_is_kept(case, monkeypatch):
    """What was asked of the history before the run's turn came is asked again in it."""
    from app.gateway import agent_conversations

    chat = await case.conversation(BOB)
    await case.add(BOB, chat, CAROL)
    root = await _write_checkpoint(case.app.state.checkpointer, chat, str(uuid6()), [], step=1)
    after, messages = await turn(case, chat, BOB, 1, parent=root)
    async with case.client(BOB) as client:
        prepared = (await client.post(f"/api/threads/{chat}/runs/regenerate/prepare", json={"message_id": "answer-1"})).json()
    admission = agent_conversations.resident_run_admission

    def late(*args, **options):
        manager = admission(*args, **options)

        class Late:
            async def __aenter__(self):
                await turn(case, chat, CAROL, 2, parent=after, before=messages)
                return await manager.__aenter__()

            async def __aexit__(self, *error):
                return await manager.__aexit__(*error)

        return Late()

    monkeypatch.setattr(agent_conversations, "resident_run_admission", late)
    await refuses(case, BOB, chat, {key: prepared[key] for key in ("input", "checkpoint", "metadata")})


@pytest.mark.asyncio
async def test_a_reply_is_stopped_by_anyone_in_it_and_taken_back_only_by_the_person_it_answers(case):
    chat = await case.conversation(BOB)
    await case.add(BOB, chat, CAROL)
    manager = case.app.state.run_manager
    for person, status in ((CAROL, 403), (BOB, 202)):
        run = await manager.create(chat, user_id="bob")
        async with case.client(person) as client:
            url = f"/api/threads/{chat}/runs/{run.run_id}"
            for suffix in ("/stream", "/cancel") if status == 403 else ("/cancel",):
                answer = await client.post(url + suffix, params={"action": "rollback"})
                assert answer.status_code == status, answer.text
            if status == 403:
                assert answer.json() == NOT_YOURS
                assert (await client.post(f"/api/threads/{chat}/runs/{run.run_id}/cancel")).status_code in (202, 204)
        await manager.discard_thread_runs(chat)


@pytest.mark.asyncio
async def test_the_one_person_ever_in_a_conversation_still_takes_back_a_running_reply(case):
    chat = await case.conversation(BOB)
    answer = await send(case, BOB, chat, {"input": {"messages": [{"role": "user", "content": "instead"}]}, "multitask_strategy": "rollback"})
    assert answer.status_code == 200, answer.text


# -- references ---------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_synths_run_reads_no_other_conversation(case, monkeypatch):
    chat = await case.conversation(BOB)
    ordinary = await case.threads.create(operation(), user_id="bob")
    monkeypatch.setattr("app.gateway.conversation_access.conversation_references_enabled", lambda config: True)
    for body in ({"conversation_references": [ordinary["thread_id"]]}, {"context": {"conversation_references": [ordinary["thread_id"]]}}):
        answer = await send(case, BOB, chat, {"input": {"messages": [{"role": "user", "content": "read it"}]}, **body})
        assert (answer.status_code, answer.json()) == (400, {"detail": "read_conversation is not enabled"})
    assert case.inputs == []
