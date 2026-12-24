"""Adding a colleague to a synth's conversation, leaving it, and what ends it."""

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime

import pytest
from _conversation_people_test_support import ADMIN, CAROL, DAVE, UNAVAILABLE, people_case
from _storage_spaces_test_support import ALICE, BOB, operation
from sqlalchemy import select
from test_agent_conversations import join
from test_agent_instances import instances as instances
from test_agent_instances import owned_by, set_access

from app.gateway import conversation_people as gateway
from app.gateway.conversation_people import delete_abandoned_conversations
from deerflow.agent_instances import conversation_people
from deerflow.agent_instances.contract import AgentDenied
from deerflow.agent_instances.conversation_people import LEFT, PeopleRefusal, ReservedElsewhere
from deerflow.persistence.agent_instances.model import AgentConversationParticipantRow, AgentInstanceGrantRow, AgentInstanceRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.runtime import ThreadOperationKind
from deerflow.runtime.runs.schemas import RunStatus


async def row(case, thread_id, person):
    async with case.sf() as session:
        return await session.get(AgentConversationParticipantRow, (thread_id, person.subject_id))


async def current(case, thread_id):
    async with case.sf() as session:
        return {found.user_id for found in await conversation_people.current(session, thread_id)}


async def exists(case, thread_id):
    async with case.sf() as session:
        return await session.get(ThreadMetaRow, thread_id) is not None


@pytest.mark.asyncio
async def test_a_person_added_reads_it_from_its_start_and_everyone_is_told_who_added_them(instances, monkeypatch):
    case = await people_case(instances, monkeypatch)
    chat = await case.conversation(BOB)
    await case.app.state.run_event_store.put(thread_id=chat, run_id="first", category="message", event_type="llm.ai.response", content={"type": "ai", "id": "a", "content": "from the start"})
    assert await case.listed(CAROL) == []
    added = await case.add(BOB, chat, CAROL)
    assert added.status_code == 201, added.text
    document = added.json()
    assert (document["user_id"], document["added_by"]) == ("carol", "bob") and datetime.fromisoformat(document["added_at"]).tzinfo is not None
    assert await case.listed(CAROL) == [chat]
    async with case.client(CAROL) as client:
        people = (await client.get(case.url(chat))).json()
        assert people == {"participants": [{"user_id": "bob", "added_by": None, "added_at": people["participants"][0]["added_at"]}, document], "kind": "conversation", "requester_id": "bob"}
        messages = (await client.get(f"/api/threads/{chat}/messages")).json()
        assert [message["content"]["content"] for message in messages] == ["from the start"]
        listed = (await client.get(f"/api/agent-instances/{case.agent.id}/conversations")).json()["conversations"]
        assert [(item["thread_id"], item["participant_count"], item["participant_ids"]) for item in listed] == [(chat, 2, ["bob", "carol"])]
    # The people in it are no messages, so the synth is never given them.
    assert len(await case.app.state.run_event_store.list_messages(chat)) == 1


@pytest.mark.asyncio
async def test_adding_somebody_who_left_again_replaces_who_added_them_and_when(instances, monkeypatch):
    case = await people_case(instances, monkeypatch)
    chat = await case.conversation(BOB)
    first = (await case.add(BOB, chat, CAROL)).json()
    assert (await case.add(CAROL, chat, ALICE)).status_code == 201
    assert (await case.leave(CAROL, chat)).status_code == 204
    assert await case.listed(CAROL) == [] and (await row(case, chat, CAROL)).left_at is not None
    again = await case.add(ALICE, chat, CAROL)
    assert again.status_code == 201 and again.json()["added_by"] == "alice" and again.json()["added_at"] != first["added_at"]
    assert await case.listed(CAROL) == [chat]
    async with case.client(BOB) as client:
        people = (await client.get(case.url(chat))).json()["participants"]
    assert {person["user_id"]: person["added_by"] for person in people} == {"bob": None, "alice": "carol", "carol": "alice"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "adder,sentence", [("owner", "Analyst is not shared with dave@example.com. Share Analyst with dave@example.com first."), ("other", "Analyst is not shared with dave@example.com. Ask alice@example.com to share it with them first.")]
)
async def test_a_person_without_access_is_not_added_and_the_adder_reads_what_they_can_do(instances, monkeypatch, adder, sentence):
    case = await people_case(instances, monkeypatch)
    person = ALICE if adder == "owner" else BOB
    chat = await case.conversation(person)
    refused = await case.add(person, chat, DAVE)
    assert (refused.status_code, refused.json()) == (409, {"detail": sentence, "reason": "no-access", "user_id": "dave"})
    assert await row(case, chat, DAVE) is None


@pytest.mark.asyncio
async def test_adding_works_while_the_synth_is_paused_or_has_no_owner(instances, monkeypatch):
    case = await people_case(instances, monkeypatch)
    chat = await case.conversation(BOB)
    await case.change(status="suspended")
    assert (await case.add(BOB, chat, CAROL)).status_code == 201
    await case.ownerless()
    refused = await case.add(BOB, chat, DAVE)
    assert refused.json()["detail"] == "Analyst is not shared with dave@example.com, and nobody can share Analyst until an administrator assigns an owner."
    other = AgentInstanceGrantRow(instance_id=case.agent.id, user_id="dave")
    async with case.sf() as session, session.begin():
        session.add(other)
    assert (await case.add(BOB, chat, DAVE)).status_code == 201


@pytest.mark.asyncio
async def test_each_refusal_of_an_add_names_its_reason(instances, monkeypatch):
    case = await people_case(instances, monkeypatch)
    chat = await case.conversation(BOB)
    case.turned_off.add(CAROL)
    off = await case.add(BOB, chat, CAROL)
    assert (off.status_code, off.json()["reason"], off.json()["user_id"]) == (409, "person-unavailable", "carol")
    case.turned_off.clear()
    again = await case.add(BOB, chat, BOB)
    assert (again.status_code, again.json()) == (409, {"detail": "bob@example.com is already in this conversation.", "reason": "already-participant", "user_id": "bob"})
    telegram = await case.conversation(BOB, kind="telegram")
    refused = await case.add(BOB, telegram, CAROL)
    assert (refused.status_code, refused.json()["reason"]) == (409, "telegram-conversation")
    left = await case.leave(BOB, telegram)
    assert (left.status_code, left.json()["reason"]) == (409, "telegram-conversation")


@pytest.mark.asyncio
@pytest.mark.parametrize("person", [BOB, DAVE, CAROL, ALICE, "no-such-person"])
async def test_nobody_is_added_to_a_conversation_with_a_private_synth(instances, monkeypatch, person):
    """Whoever is named, also nobody: naming a reason would tell the owner to share what cannot be shared."""
    from deerflow.spaces.contract import PrincipalRef

    case = await people_case(instances, monkeypatch, shared_with=(), sharing="private")
    case.turned_off.add(CAROL)
    chat = await case.conversation(ALICE)
    named = PrincipalRef("human", person) if isinstance(person, str) else person
    refused = await case.add(ALICE, chat, named)
    assert (refused.status_code, refused.json()) == (409, {"detail": "A private synth cannot be shared or handed to another person.", "reason": "synth-private"})
    outside = await case.add(BOB, chat, named)
    assert (outside.status_code, outside.content) == (404, UNAVAILABLE)
    assert await current(case, chat) == {"alice"}


@pytest.mark.asyncio
async def test_the_people_routes_know_only_the_conversations_of_their_synth_and_its_people(instances, monkeypatch):
    from test_agent_instances import create

    case = await people_case(instances, monkeypatch)
    chat = await case.conversation(BOB)
    ordinary = await case.threads.create(operation(), user_id="bob")
    other = await create(case.agents, actor=BOB)
    async with case.client(BOB) as client:
        for url in (f"/api/agent-instances/{other.id}/conversations/{chat}/participants", case.url(ordinary["thread_id"]), case.url("no-such-thread")):
            for method, suffix, body in (("GET", "", None), ("POST", "", {"user_id": "carol"}), ("POST", "/leave", {})):
                answer = await client.request(method, url + suffix, **({} if body is None else {"json": body}))
                assert (answer.status_code, answer.content) == (404, UNAVAILABLE), (url, method, suffix)
    for person in (ALICE, CAROL, DAVE, ADMIN):
        async with case.client(person) as client:
            for method, suffix, body in (("GET", "", None), ("POST", "", {"user_id": "carol"}), ("POST", "/leave", {})):
                answer = await client.request(method, case.url(chat) + suffix, **({} if body is None else {"json": body}))
                assert (answer.status_code, answer.content) == (404, UNAVAILABLE), (person, method, suffix)


@pytest.mark.asyncio
async def test_removing_it_from_my_list_keeps_it_for_the_others_until_somebody_adds_me_again(instances, monkeypatch):
    case = await people_case(instances, monkeypatch)
    chat = await case.conversation(BOB)
    await case.add(BOB, chat, CAROL)
    assert (await case.leave(BOB, chat)).status_code == 204
    assert await case.listed(BOB) == [] and await case.listed(CAROL) == [chat]
    async with case.client(BOB) as client:
        assert (await client.get(f"/api/threads/{chat}/runs")).content == UNAVAILABLE
        # The person who started it learns nothing of it by asking for it again.
        retried = await client.post(f"/api/agent-instances/{case.agent.id}/conversations", json={"creation_id": operation()})
        assert retried.status_code == 201 and retried.json()["thread_id"] != chat
    assert (await case.leave(BOB, chat)).content == UNAVAILABLE
    assert (await case.add(CAROL, chat, BOB)).status_code == 201
    assert chat in await case.listed(BOB)


@pytest.mark.asyncio
async def test_asking_again_for_a_conversation_i_left_shows_nothing_of_it(instances, monkeypatch):
    case = await people_case(instances, monkeypatch)
    creation = operation()
    async with case.client(BOB) as client:
        body, url = {"creation_id": creation}, f"/api/agent-instances/{case.agent.id}/conversations"
        chat = (await client.post(url, json=body)).json()["thread_id"]
        assert (await client.post(url, json=body)).json()["thread_id"] == chat
        await case.add(BOB, chat, CAROL)
        await case.leave(BOB, chat)
        assert (await client.post(url, json=body)).content == UNAVAILABLE


@pytest.mark.asyncio
async def test_the_last_persons_removal_deletes_it_and_a_delete_with_others_in_it_is_refused(instances, monkeypatch):
    case = await people_case(instances, monkeypatch)
    chat = await case.conversation(BOB)
    await case.add(BOB, chat, CAROL)
    async with case.client(BOB) as client:
        refused = await client.delete(f"/api/threads/{chat}")
        assert (refused.status_code, refused.json()) == (
            409,
            {"detail": "Other people are in this conversation, so it cannot be deleted. Remove it from your list instead.", "reason": "not-alone", "participant_count": 2},
        )
    # Nor does someone who was added and did not start it delete it for the others.
    async with case.client(CAROL) as client:
        assert (await client.delete(f"/api/threads/{chat}")).json()["reason"] == "not-alone"
    assert await exists(case, chat) and (await row(case, chat, BOB)).left_at is None
    assert (await case.leave(CAROL, chat)).status_code == 204
    assert (await case.leave(BOB, chat)).status_code == 204
    assert not await exists(case, chat)
    # Its rows stay, and they say that nobody is in it: what a deleted account has in it waits for that.
    assert await case.authority.binding(chat) == case.agent.id and (await row(case, chat, BOB)).left_at is not None
    # Once the one who started it has left, the one left deletes it.
    second = await case.conversation(BOB)
    await case.add(BOB, second, CAROL)
    assert (await case.leave(BOB, second)).status_code == 204
    async with case.client(CAROL) as client:
        assert (await client.delete(f"/api/threads/{second}")).status_code == 200
    assert not await exists(case, second) and (await row(case, second, CAROL)).left_at is not None
    telegram = await case.conversation(BOB, kind="telegram")
    async with case.client(BOB) as client:
        assert (await client.delete(f"/api/threads/{telegram}")).status_code == 200
    assert not await exists(case, telegram)


PIN, ARCHIVE = "deerflow_pinned", "deerflow_archived"


@pytest.mark.asyncio
async def test_pin_and_archive_are_each_persons_own_and_every_other_key_is_everyones(instances, monkeypatch):
    from langgraph.checkpoint.memory import InMemorySaver

    case = await people_case(instances, monkeypatch)
    case.app.state.checkpointer = InMemorySaver()
    chat = await case.conversation(BOB)
    other = await case.conversation(BOB, title="Budget")
    for thread_id in (chat, other):
        await case.add(BOB, thread_id, CAROL)
    # A thread's stored keys, as before the upgrade, are read for nobody; this one is also the latest.
    await case.threads.update_metadata(other, {PIN: True, ARCHIVE: True}, user_id=None)

    async def seen(person, thread_id):
        async with case.client(person) as client:
            return (await client.get(f"/api/threads/{thread_id}")).json()

    async def listed(person, **body):
        async with case.client(person) as client:
            return [row["thread_id"] for row in (await client.post("/api/threads/search", json=body)).json()]

    async def patch(person, thread_id, metadata):
        async with case.client(person) as client:
            client.cookies.set("csrf_token", "token")
            return await client.patch(f"/api/threads/{thread_id}", json={"metadata": metadata}, headers={"X-CSRF-Token": "token"})

    before = await seen(BOB, chat)
    answer = await patch(BOB, chat, {PIN: True, ARCHIVE: True})
    assert answer.status_code == 200 and {key: answer.json()["metadata"][key] for key in (PIN, ARCHIVE)} == {PIN: True, ARCHIVE: True}
    assert (await seen(BOB, chat))["updated_at"] == before["updated_at"]
    stored = (await case.threads.get(chat, user_id=None))["metadata"]
    assert PIN not in stored and ARCHIVE not in stored
    assert {key: (await seen(CAROL, chat))["metadata"][key] for key in (PIN, ARCHIVE)} == {PIN: False, ARCHIVE: False}
    assert {key: (await seen(BOB, other))["metadata"][key] for key in (PIN, ARCHIVE)} == {PIN: False, ARCHIVE: False}
    assert await listed(BOB, archived=True) == [chat] and await listed(BOB, archived=False) == [other]
    assert await listed(CAROL, archived=False) == [other, chat] and await listed(CAROL, archived=True) == []

    # Pinned first by the caller's own pin; the other person keeps recency.
    assert (await patch(BOB, chat, {ARCHIVE: False})).status_code == 200
    assert await listed(BOB) == [chat, other] and await listed(CAROL) == [other, chat]
    # Every other key changes for everyone in it, and is news.
    answer = await patch(BOB, chat, {PIN: False, "topic": "pay"})
    assert answer.json()["metadata"][PIN] is False and answer.json()["updated_at"] != before["updated_at"]
    assert (await seen(CAROL, chat))["metadata"]["topic"] == "pay"

    # A person added again starts with neither.
    assert (await patch(CAROL, chat, {PIN: True, ARCHIVE: True})).status_code == 200
    assert (await case.leave(CAROL, chat)).status_code == 204
    assert (await case.add(BOB, chat, CAROL)).status_code in (200, 201)
    assert {key: (await seen(CAROL, chat))["metadata"][key] for key in (PIN, ARCHIVE)} == {PIN: False, ARCHIVE: False}

    # An assignment's conversation has nobody's row to hold them.
    assignment = await case.conversation(BOB, kind="assignment")
    for metadata in ({PIN: True}, {ARCHIVE: True}):
        refused = await patch(BOB, assignment, metadata)
        assert (refused.status_code, refused.json()["reason"]) == (409, "assignment-conversation")


@pytest.mark.asyncio
@pytest.mark.parametrize("gone", ["access", "account"])
async def test_a_person_who_is_off_for_now_is_still_in_it_and_one_whose_seat_is_released_is_not(instances, monkeypatch, gone):
    case = await people_case(instances, monkeypatch)
    chat = await case.conversation(BOB)
    await case.add(BOB, chat, CAROL)
    if gone == "access":
        await set_access(case.sf, case.agent.id, CAROL, None)
    else:
        case.turned_off.add(CAROL)
    async with case.client(BOB) as client:
        assert (await client.delete(f"/api/threads/{chat}")).json()["reason"] == "not-alone"
    await case.release(CAROL)
    async with case.client(BOB) as client:
        assert [person["user_id"] for person in (await client.get(case.url(chat))).json()["participants"]] == ["bob"]
        assert (await client.delete(f"/api/threads/{chat}")).status_code == 200


@pytest.mark.asyncio
async def test_leaving_does_not_wait_for_a_reply_and_the_last_person_does(instances, monkeypatch):
    case = await people_case(instances, monkeypatch)
    manager = case.app.state.run_manager
    chat = await case.conversation(BOB)
    await case.add(BOB, chat, CAROL)
    reply = await manager.create(chat, user_id="bob")
    assert (await case.leave(CAROL, chat)).status_code == 204
    assert (await row(case, chat, CAROL)).left_at is not None and await case.listed(CAROL) == []
    assert reply.status in (RunStatus.pending, RunStatus.running)
    busy = await case.leave(BOB, chat)
    assert (busy.status_code, busy.json()) == (409, {"detail": "Thread has work in flight. Delete it after the work finishes."})
    assert (await row(case, chat, BOB)).left_at is None and await exists(case, chat)
    # While others remain the person is told that, and not that something is in progress.
    await case.add(BOB, chat, CAROL)
    async with case.client(BOB) as client:
        assert (await client.delete(f"/api/threads/{chat}")).json()["reason"] == "not-alone"
    await case.leave(CAROL, chat)
    await manager.set_status(reply.run_id, RunStatus.success)
    assert (await case.leave(BOB, chat)).status_code == 204
    assert not await exists(case, chat)


@pytest.mark.asyncio
async def test_a_person_outside_it_is_never_told_that_something_is_happening_in_it(instances, monkeypatch):
    case = await people_case(instances, monkeypatch)
    chat = await case.conversation(BOB)
    run = await case.app.state.run_manager.create(chat, user_id="bob")
    for person in (ALICE, CAROL, DAVE, ADMIN):
        assert (await case.leave(person, chat)).content == UNAVAILABLE
        async with case.client(person) as client:
            for method, url, body in (
                ("DELETE", f"/api/threads/{chat}", None),
                ("POST", f"/api/threads/{chat}/runs", {"input": {"messages": []}}),
                ("POST", f"/api/threads/{chat}/branches", {"message_id": "m"}),
                ("POST", f"/api/threads/{chat}/runs/{run.run_id}/cancel", None),
                ("POST", "/api/runs/wait", {"config": {"configurable": {"thread_id": chat}}}),
                ("POST", "/api/runs/stream", {"config": {"configurable": {"thread_id": chat}}}),
            ):
                answer = await client.request(method, url, **({} if body is None else {"json": body}))
                assert (answer.status_code, answer.content) == (404, UNAVAILABLE), (person, method, url)


@pytest.mark.asyncio
@pytest.mark.parametrize("first", ["leave", "delete"])
async def test_the_last_persons_leave_and_a_delete_sent_together_delete_it_once(instances, monkeypatch, first):
    """The second waits for the first, and then there is nothing for it to find."""
    from app.gateway.routers import threads as routes

    case = await people_case(instances, monkeypatch)
    chat = await case.conversation(BOB)
    manager = case.app.state.run_manager
    asked, reserved, go, removals = [], asyncio.Event(), asyncio.Event(), []
    remove, reserve, lock = routes.delete_thread_remains, manager.reserve_thread_operation, routes.goal_thread_lock

    async def removed(request, thread_id, **options):
        removals.append(thread_id)
        return await remove(request, thread_id, **options)

    @asynccontextmanager
    async def held(*args, **options):
        async with reserve(*args, **options) as record:
            reserved.set()
            await go.wait()
            yield record

    def locked(thread_id):
        asked.append(thread_id)
        return lock(thread_id)

    monkeypatch.setattr(routes, "delete_thread_remains", removed)
    monkeypatch.setattr(manager, "reserve_thread_operation", held)
    for module in (routes, gateway):
        monkeypatch.setattr(module, "goal_thread_lock", locked)

    async def delete():
        async with case.client(BOB) as client:
            return await client.delete(f"/api/threads/{chat}")

    calls = [lambda: case.leave(BOB, chat), delete]
    if first == "delete":
        calls.reverse()
    earlier = asyncio.create_task(calls[0]())
    await asyncio.wait_for(reserved.wait(), 60)
    later = asyncio.create_task(calls[1]())
    async with asyncio.timeout(60):
        while len(asked) < 2:
            await asyncio.sleep(0.02)
    await asyncio.sleep(0.2)
    assert not later.done()
    go.set()
    done, refused = await asyncio.gather(earlier, later)
    assert done.status_code in (200, 204) and removals == [chat] and not await exists(case, chat)
    assert (refused.status_code, refused.content) == (404, UNAVAILABLE)


@pytest.mark.asyncio
async def test_of_the_last_two_leaving_at_the_same_moment_one_finds_itself_the_last(instances, monkeypatch):
    """The count is made under the rows' locks, so the conversation never remains with nobody in it."""
    case = await people_case(instances, monkeypatch)
    chat = await case.conversation(BOB)
    await case.add(BOB, chat, CAROL)

    async def leave(person, reserved):
        return await conversation_people.leave(case.authority, actor=person, instance_id=case.agent.id, thread_id=chat, reserved=reserved)

    outcomes = await asyncio.gather(leave(BOB, False), leave(CAROL, False), return_exceptions=True)
    assert sorted(type(outcome).__name__ for outcome in outcomes) == sorted([type(LEFT).__name__, ReservedElsewhere.__name__]), outcomes
    assert len(await current(case, chat)) == 1 and await exists(case, chat)
    [last] = await current(case, chat)
    person = BOB if last == "bob" else CAROL
    assert await leave(person, True) == "deleted" and not await exists(case, chat)
    with pytest.raises(AgentDenied):
        await leave(person, True)


@pytest.mark.asyncio
@pytest.mark.parametrize("busy", [False, True])
async def test_two_people_removing_it_together_leave_it_to_one_or_to_nobody(instances, monkeypatch, busy):
    case = await people_case(instances, monkeypatch)
    chat = await case.conversation(BOB)
    await case.add(BOB, chat, CAROL)
    reply = await case.app.state.run_manager.create(chat, user_id="bob") if busy else None
    answers = await asyncio.gather(case.leave(BOB, chat), case.leave(CAROL, chat))
    assert sorted(answer.status_code for answer in answers) == ([204, 409] if busy else [204, 204])
    if busy:
        assert len(await current(case, chat)) == 1 and await exists(case, chat)
        [last] = await current(case, chat)
        await case.app.state.run_manager.set_status(reply.run_id, RunStatus.success)
        assert (await case.leave(BOB if last == "bob" else CAROL, chat)).status_code == 204
    assert not await exists(case, chat)


@pytest.mark.asyncio
async def test_a_person_unshared_while_they_are_being_added_is_not_in_it(instances, monkeypatch):
    """Both take the synth's row, so the add sees the sharing as it is when it commits."""
    case = await people_case(instances, monkeypatch)
    chat = await case.conversation(BOB)
    if case.sf.kw["bind"].dialect.name != "postgresql":
        await set_access(case.sf, case.agent.id, CAROL, None)
        assert (await case.add(BOB, chat, CAROL)).json()["reason"] == "no-access"
        return
    async with case.sf() as session, session.begin():
        await session.get(AgentInstanceRow, case.agent.id, with_for_update=True)
        adding = asyncio.create_task(case.add(BOB, chat, CAROL))
        await asyncio.sleep(0.5)
        assert not adding.done()
        await session.delete(await session.get(AgentInstanceGrantRow, (case.agent.id, "carol")))
    assert (await asyncio.wait_for(adding, 60)).json()["reason"] == "no-access"
    assert await row(case, chat, CAROL) is None


@pytest.mark.asyncio
async def test_after_a_hand_over_the_new_owner_reads_none_of_the_givers_conversations(instances, monkeypatch):
    case = await people_case(instances, monkeypatch)
    chat = await case.conversation(ALICE)
    await owned_by(case.agents, case.agent, BOB)
    assert await case.listed(BOB) == [] and await case.listed(ALICE) == [chat]
    async with case.client(BOB) as client:
        assert (await client.get(f"/api/threads/{chat}")).content == UNAVAILABLE
        assert (await client.get(f"/api/agent-instances/{case.agent.id}")).json()["activity"]["open_conversations"] == 0
    async with case.client(ALICE) as client:
        assert (await client.get(case.url(chat))).status_code == 200


# -- conversations nobody remains in -----------------------------------------


@pytest.mark.asyncio
async def test_the_maintenance_pass_deletes_what_nobody_remains_in_and_nothing_else(instances, monkeypatch):
    case = await people_case(instances, monkeypatch)
    gone = {kind: await case.conversation(BOB, kind=kind) for kind in ("conversation", "telegram")}
    left_while_released = await case.conversation(BOB)
    await case.add(BOB, left_while_released, CAROL)
    await join(case.sf, {"thread_id": left_while_released}, CAROL, left=True)
    kept = await case.conversation(BOB)
    await case.add(BOB, kept, CAROL)
    before = await case.conversation(BOB)
    async with case.sf() as session, session.begin():
        await session.delete(await session.get(AgentConversationParticipantRow, (before, "bob")))
    assert await delete_abandoned_conversations(case.app) == 0
    await case.release(BOB)
    case.turned_off.add(BOB)
    # Carol is off and has lost access, and both may come back.
    case.turned_off.add(CAROL)
    await set_access(case.sf, case.agent.id, CAROL, None)
    run = await case.app.state.run_store.get("none", user_id=None)
    assert run is None and await delete_abandoned_conversations(case.app) == 3
    for thread_id in (*gone.values(), left_while_released):
        assert not await exists(case, thread_id) and await case.authority.binding(thread_id) == case.agent.id
        assert await row(case, thread_id, BOB) is not None
    assert await exists(case, kept) and await exists(case, before)
    case.turned_off.clear()
    await set_access(case.sf, case.agent.id, CAROL, "shared")
    assert await case.listed(CAROL) == [kept]
    assert await delete_abandoned_conversations(case.app) == 0


@pytest.mark.asyncio
async def test_the_pass_removes_the_messages_and_the_runs_and_leaves_a_reserved_thread_to_a_later_pass(instances, monkeypatch):
    case = await people_case(instances, monkeypatch)
    manager, events = case.app.state.run_manager, case.app.state.run_event_store
    chat = await case.conversation(BOB)
    run = await manager.create(chat, user_id="bob")
    await events.put(thread_id=chat, run_id=run.run_id, category="message", event_type="llm.ai.response", content={"type": "ai", "content": "only Bob's"})
    await case.release(BOB)
    assert await delete_abandoned_conversations(case.app) == 0 and await exists(case, chat)
    await manager.set_status(run.run_id, RunStatus.success)
    async with manager.reserve_thread_operation(chat, kind=ThreadOperationKind.branch, user_id=None):
        assert await delete_abandoned_conversations(case.app) == 0
    assert await delete_abandoned_conversations(case.app) == 1
    assert await events.list_messages(chat, user_id=None) == [] and await case.app.state.run_store.get(run.run_id, user_id=None) is None


@pytest.mark.asyncio
async def test_the_pass_leaves_a_deleted_synths_conversations_and_an_assignments(instances, monkeypatch):
    case = await people_case(instances, monkeypatch)
    record = await case.conversation(BOB, kind="assignment")
    async with case.sf() as session, session.begin():
        session.add(AgentConversationParticipantRow(thread_id=record, user_id="bob", left_at=datetime.now(UTC)))
    assert await delete_abandoned_conversations(case.app) == 0 and await exists(case, record)
    chat = await case.conversation(BOB)
    await case.release(BOB)
    await case.change(status="deleted")
    assert await delete_abandoned_conversations(case.app) == 0 and await exists(case, chat)


@pytest.mark.asyncio
async def test_a_person_added_back_before_the_pass_gets_to_it_keeps_the_conversation(instances, monkeypatch):
    """The four conditions are asked again under the locks."""
    case = await people_case(instances, monkeypatch)
    chat = await case.conversation(BOB)
    await case.release(BOB)
    assert await conversation_people.nobody_remains(case.authority) == [chat]
    await join(case.sf, {"thread_id": chat}, CAROL)
    assert not await conversation_people.delete_if_nobody_remains(case.authority, chat) and await exists(case, chat)


@pytest.mark.asyncio
async def test_the_maintenance_step_runs_the_pass(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from app.gateway import agent_home_maintenance, storage_spaces
    from app.gateway import conversation_people as gateway

    seen = AsyncMock(return_value=0)
    monkeypatch.setattr(gateway, "delete_abandoned_conversations", seen)
    monkeypatch.setattr(agent_home_maintenance, "repair_home_directories", AsyncMock())
    for name in ("_resident_step", "abandon_unfinished"):
        monkeypatch.setattr(storage_spaces, name, AsyncMock())
    monkeypatch.setattr(storage_spaces, "storage_state", AsyncMock(return_value=SimpleNamespace(state="off")))
    app = SimpleNamespace(state=SimpleNamespace(storage_spaces=object(), agent_execution=SimpleNamespace(maintenance_task=None)))
    assert await storage_spaces._maintenance_step(app, timeout=30)
    seen.assert_awaited_once_with(app)


@pytest.mark.asyncio
async def test_the_refusals_of_the_harness_name_no_person(instances, monkeypatch):
    case = await people_case(instances, monkeypatch)
    chat = await case.conversation(BOB)
    with pytest.raises(PeopleRefusal) as refused:
        await conversation_people.add(case.authority, actor=BOB, instance_id=case.agent.id, thread_id=chat, person_id="dave")
    assert (refused.value.reason, refused.value.extra) == ("no-access", {"user_id": "dave"})
    async with case.sf() as session:
        assert len((await session.scalars(select(AgentConversationParticipantRow))).all()) == 1
