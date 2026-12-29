"""Branch conversation with a synth: a new conversation, its caller alone in it, with its own copy of the files.

The copied messages and state name the branch's own folder, so nothing in the
branch points into the conversation it came from.
"""

from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from _storage_spaces_test_support import ALICE, BOB, operation
from _synth_files_test_support import CAROL, DAVE, UNAVAILABLE, make_surface
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.base import empty_checkpoint, uuid6
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore
from sqlalchemy import func, select
from test_agent_conversations import join
from test_agent_instances import instances as instances

from app.gateway.synth_branch import Rewrite
from deerflow.persistence.agent_instances.model import AgentConversationParticipantRow, AgentConversationRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow

HOME = "/mnt/spaces/home"


@pytest_asyncio.fixture
async def surface(instances, monkeypatch):
    from app.gateway import services
    from app.gateway.routers import threads as routes
    from deerflow.runtime.checkpoint_state import build_state_mutation_graph

    made = await make_surface(instances, monkeypatch)
    made.app.state.checkpointer = InMemorySaver()
    made.app.state.store = InMemoryStore()
    made.app.state.checkpoint_channel_mode = "full"
    graph = build_state_mutation_graph("branch", "full")
    monkeypatch.setattr(services, "resolve_agent_factory", lambda *_: lambda **kwargs: graph)
    monkeypatch.setattr(routes, "_copy_branch_user_data", AsyncMock(side_effect=AssertionError("A synth's branch copies its own folder")))
    return made


async def checkpoint(surface, thread, values, *, step, parent=None):
    saved = empty_checkpoint()
    saved["id"] = str(uuid6())
    saved["channel_values"] = values
    saved["channel_versions"] = dict.fromkeys(values, step)
    metadata = {"step": step, "source": "loop", "writes": {}, "parents": {}, "created_at": f"2026-07-05T00:00:0{step}+00:00"}
    config = parent or {"configurable": {"thread_id": thread, "checkpoint_ns": ""}}
    return await surface.app.state.checkpointer.aput(config, saved, metadata, dict.fromkeys(values, step))


async def conversation_with_files(surface, starter=BOB, *others):
    """A conversation whose synth wrote a report into its folder and showed it."""
    chat = await surface.chat(starter, *others)
    folder = f"{HOME}/conversations/{chat}"
    await surface.put(f"conversations/{chat}/outputs/report.md", b"first")
    human = HumanMessage(id="human", content=f"Look at {folder}/uploads/data.csv", additional_kwargs={"sender_id": starter.subject_id, "sender_name": "Bob"})
    call = AIMessage(id="call", content="", tool_calls=[{"name": "bash", "id": "t1", "args": {"command": f"cat {folder}/uploads/data.csv > {folder}/outputs/report.md"}}])
    result = ToolMessage(id="result", tool_call_id="t1", content=f"wrote {folder}/outputs/report.md", additional_kwargs={"presented_files": [f"{folder}/outputs/report.md"]})
    answer = AIMessage(id="answer", content=f"Done: {folder}/outputs/report.md. Elsewhere: {folder}-old/x and {HOME}/conversations/{chat}x")
    first = await checkpoint(surface, chat, {"messages": [human]}, step=1)
    await checkpoint(surface, chat, {"messages": [human, call, result, answer], "artifacts": [f"{folder}/outputs/report.md"], "viewed_images": {f"{folder}/a.png": {"actual_path": f"{folder}/a.png"}}}, step=2, parent=first)
    return chat


async def branch(surface, person, chat, message="answer"):
    return await surface.post(person, f"/api/threads/{chat}/branches", message_id=message)


async def bound_threads(surface):
    async with surface.sf() as session:
        return await session.scalar(select(func.count()).select_from(ThreadMetaRow).join(AgentConversationRow, AgentConversationRow.thread_id == ThreadMetaRow.thread_id))


@pytest.mark.asyncio
async def test_a_branch_has_its_caller_alone_and_its_own_copy_of_the_files_which_its_copied_paths_name(surface):
    chat = await conversation_with_files(surface, BOB, CAROL)
    answer = await branch(surface, CAROL, chat)
    assert answer.status_code == 200, answer.text
    body = answer.json()
    new = body["thread_id"]
    assert body["workspace_clone_mode"] == "synth_working_folder" and body["history_seed_mode"] == "seeded"
    async with surface.sf() as session:
        binding = await session.get(AgentConversationRow, new)
        people = (await session.scalars(select(AgentConversationParticipantRow.user_id).where(AgentConversationParticipantRow.thread_id == new))).all()
    assert (binding.instance_id, binding.kind) == (surface.agent.id, "conversation") and people == ["carol"]
    root = await surface.root()
    assert (root / f"conversations/{new}/outputs/report.md").read_bytes() == b"first"
    # The branch's state names its own folder only; what merely looks alike is left alone.
    saved = await surface.app.state.checkpointer.aget_tuple({"configurable": {"thread_id": new, "checkpoint_ns": ""}})
    values = saved.checkpoint["channel_values"]
    text = repr(values)
    assert f"conversations/{chat}/" not in text and f"conversations/{chat}'" not in text
    assert f"{HOME}/conversations/{new}/outputs/report.md" in text
    assert f"{HOME}/conversations/{chat}-old/x" in text and f"{HOME}/conversations/{chat}x" in text
    assert values["artifacts"] == [f"{HOME}/conversations/{new}/outputs/report.md"]
    assert set(values["viewed_images"]) == {f"{HOME}/conversations/{new}/a.png"}
    messages = values["messages"]
    assert messages[0].additional_kwargs["sender_id"] == "bob"
    assert messages[1].tool_calls[0]["args"]["command"] == f"cat {HOME}/conversations/{new}/uploads/data.csv > {HOME}/conversations/{new}/outputs/report.md"
    events = await surface.app.state.run_event_store.list_messages(new)
    assert events and f"conversations/{chat}/" not in repr(events)
    # The branch changes its copy only, and keeps it when the original goes.
    (root / f"conversations/{new}/outputs/report.md").write_bytes(b"changed")
    assert (root / f"conversations/{chat}/outputs/report.md").read_bytes() == b"first"
    (root / f"conversations/{chat}/outputs/report.md").unlink()
    assert (root / f"conversations/{new}/outputs/report.md").read_bytes() == b"changed"


@pytest.mark.asyncio
async def test_a_branch_keeps_that_its_replies_do_not_teach_and_no_answer_says_so(surface):
    chat = await surface.chat(BOB)
    human, reply = HumanMessage(id="human", content="hi"), AIMessage(id="answer", content="hello")
    first = await checkpoint(surface, chat, {"messages": [human]}, step=1)
    await checkpoint(surface, chat, {"messages": [human, reply], "replies_do_not_teach": True}, step=2, parent=first)
    answer = await branch(surface, BOB, chat)
    assert answer.status_code == 200, answer.text
    new = answer.json()["thread_id"]
    saved = await surface.app.state.checkpointer.aget_tuple({"configurable": {"thread_id": new, "checkpoint_ns": ""}})
    assert saved.checkpoint["channel_values"]["replies_do_not_teach"] is True
    for thread in (chat, new):
        shown = await surface.get(BOB, f"/api/threads/{thread}/state")
        assert shown.status_code == 200 and "hello" in shown.text and "replies_do_not_teach" not in shown.text


@pytest.mark.asyncio
async def test_a_branch_of_a_conversation_without_a_folder_gets_none(surface):
    chat = await surface.chat(BOB)
    human, reply = HumanMessage(id="human", content="hi"), AIMessage(id="answer", content="hello")
    first = await checkpoint(surface, chat, {"messages": [human]}, step=1)
    await checkpoint(surface, chat, {"messages": [human, reply]}, step=2, parent=first)
    answer = await branch(surface, BOB, chat)
    assert answer.status_code == 200, answer.text
    assert not ((await surface.root()) / "conversations" / answer.json()["thread_id"]).exists()


@pytest.mark.asyncio
async def test_only_a_current_participant_branches_and_learns_nothing_else(surface):
    chat = await conversation_with_files(surface, BOB)
    before = await bound_threads(surface)
    for person in (CAROL, DAVE, ALICE):
        refused = await branch(surface, person, chat)
        assert (refused.status_code, refused.json()) == (404, UNAVAILABLE), person
    assert await bound_threads(surface) == before


@pytest.mark.asyncio
@pytest.mark.parametrize("kind,reason", [("telegram", "telegram-conversation"), ("assignment", "assignment-conversation")])
async def test_telegram_and_assignment_conversations_are_never_branched(surface, kind, reason):
    chat = await conversation_with_files(surface, BOB)
    async with surface.sf() as session, session.begin():
        binding = await session.get(AgentConversationRow, chat)
        binding.kind = kind
        if kind == "assignment":
            binding.work_id = await surface.assignment()
    refused = await branch(surface, BOB, chat)
    assert (refused.status_code, refused.json().get("reason")) == (409, reason), refused.text


@pytest.mark.asyncio
async def test_a_paused_synth_and_an_unfinished_move_refuse_the_branch(surface):
    chat = await conversation_with_files(surface, BOB)
    await surface.set(status="suspended")
    refused = await branch(surface, BOB, chat)
    assert (refused.status_code, refused.json()["reason"]) == (409, "synth-paused")
    await surface.set(status="active")
    volume = await surface.volume()
    (volume.control_path / "synth-upgrade-move.json").unlink()
    surface.agents.files.moved_homes.clear()
    before = await bound_threads(surface)
    refused = await branch(surface, BOB, chat)
    assert (refused.status_code, refused.json()["reason"]) == (409, "storage-busy")
    assert await bound_threads(surface) == before


@pytest.mark.asyncio
async def test_a_full_home_refuses_the_branch_and_nothing_of_it_remains(surface, monkeypatch):
    chat = await conversation_with_files(surface, BOB)
    before = await bound_threads(surface)
    folders = set(((await surface.root()) / "conversations").iterdir())
    monkeypatch.setattr(surface.agents.files, "quota", AsyncMock(return_value={"available_bytes": 0, "available_inodes": 0}))
    refused = await branch(surface, BOB, chat)
    assert (refused.status_code, refused.json()["reason"]) == (507, "files-full"), refused.text
    assert await bound_threads(surface) == before
    assert set(((await surface.root()) / "conversations").iterdir()) == folders


@pytest.mark.asyncio
async def test_a_source_that_changes_during_the_copy_answers_500_and_leaves_nothing(surface, monkeypatch):
    from deerflow.spaces.trees import SOURCE_CHANGED, SourceChanged

    chat = await conversation_with_files(surface, BOB)
    before = await bound_threads(surface)
    monkeypatch.setattr(surface.agents.files, "copy_tree", AsyncMock(side_effect=SourceChanged(SOURCE_CHANGED)))
    failed = await branch(surface, BOB, chat)
    assert failed.status_code == 500
    assert await bound_threads(surface) == before


@pytest.mark.asyncio
async def test_a_branch_whose_history_cannot_be_written_after_the_copy_leaves_no_folder(surface, monkeypatch):
    from app.gateway.routers import threads as routes

    chat = await conversation_with_files(surface, BOB)
    before = await bound_threads(surface)
    folders = set(((await surface.root()) / "conversations").iterdir())
    real = routes.build_checkpoint_state_mutation_accessor

    def failing(*args, **kwargs):
        accessor, config = real(*args, **kwargs)

        class Failing:
            graph = getattr(accessor, "graph", None)

            async def aupdate(self, *args, **kwargs):
                raise RuntimeError("the checkpoint store is down")

        return Failing(), config

    monkeypatch.setattr(routes, "build_checkpoint_state_mutation_accessor", failing)
    failed = await branch(surface, BOB, chat)
    assert failed.status_code == 500
    assert await bound_threads(surface) == before
    assert set(((await surface.root()) / "conversations").iterdir()) == folders


async def leave_while_the_branch_is_made(surface, monkeypatch, change):
    """Make ``change`` happen after the branch's row exists and before its folder is copied."""
    from app.gateway import synth_branch

    real = synth_branch.require_free_room

    async def changed_meanwhile(*args, **kwargs):
        await change()
        return await real(*args, **kwargs)

    monkeypatch.setattr(synth_branch, "require_free_room", changed_meanwhile)


@pytest.mark.asyncio
async def test_a_person_removed_from_the_source_while_the_branch_is_made_gets_no_copy(surface, monkeypatch):
    chat = await conversation_with_files(surface, BOB, CAROL)
    before = await bound_threads(surface)
    folders = set(((await surface.root()) / "conversations").iterdir())

    async def removed():
        async with surface.sf() as session, session.begin():
            row = (await session.scalars(select(AgentConversationParticipantRow).where(AgentConversationParticipantRow.thread_id == chat, AgentConversationParticipantRow.user_id == "carol"))).one()
            row.left_at = datetime.now(UTC)

    await leave_while_the_branch_is_made(surface, monkeypatch, removed)
    refused = await branch(surface, CAROL, chat)
    assert (refused.status_code, refused.json()) == (404, UNAVAILABLE), refused.text
    assert await bound_threads(surface) == before
    assert set(((await surface.root()) / "conversations").iterdir()) == folders


@pytest.mark.asyncio
async def test_a_person_whose_access_to_the_synth_ends_while_the_branch_is_made_gets_no_copy(surface, monkeypatch):
    chat = await conversation_with_files(surface, BOB, CAROL)
    before = await bound_threads(surface)
    folders = set(((await surface.root()) / "conversations").iterdir())

    async def unshared():
        await surface.share(CAROL, held=None)

    await leave_while_the_branch_is_made(surface, monkeypatch, unshared)
    refused = await branch(surface, CAROL, chat)
    assert (refused.status_code, refused.json()) == (404, UNAVAILABLE), refused.text
    assert await bound_threads(surface) == before
    assert set(((await surface.root()) / "conversations").iterdir()) == folders


@pytest.mark.asyncio
async def test_a_colleague_added_to_the_branch_opens_its_copied_files(surface):
    chat = await conversation_with_files(surface, BOB)
    new = (await branch(surface, BOB, chat)).json()["thread_id"]
    await join(surface.sf, {"thread_id": new}, CAROL)
    opened = await surface.get(CAROL, f"/conversations/{new}/files/content", path="outputs/report.md")
    assert (opened.status_code, opened.content) == (200, b"first")
    # The original stays closed to her.
    assert (await surface.get(CAROL, f"/conversations/{chat}/files/content", path="outputs/report.md")).json() == UNAVAILABLE


def test_the_rewrite_takes_the_folder_whole_and_nothing_that_merely_begins_like_it():
    rewrite = Rewrite("a" * 32, "b" * 32)
    old, new = f"{HOME}/conversations/{'a' * 32}", f"{HOME}/conversations/{'b' * 32}"
    assert rewrite(f"{old}/x {old} {old}. ({old})") == f"{new}/x {new} {new}. ({new})"
    assert rewrite(f"{old}-old {old}_2 {old}x") == f"{old}-old {old}_2 {old}x"
    assert rewrite({f"{old}/k": [f"{old}/v", (f"{old}",)]}) == {f"{new}/k": [f"{new}/v", (f"{new}",)]}
    assert rewrite("/mnt/user-data/outputs/a") == "/mnt/user-data/outputs/a"
    assert rewrite(7) == 7


@pytest.mark.asyncio
async def test_while_a_branch_is_made_nobody_changes_the_folders_and_the_maintenance_pass_waits(surface):
    from deerflow.agent_instances.conversation_folders import sweep
    from deerflow.persistence.run.model import RunRow

    chat = await conversation_with_files(surface, BOB)
    async with surface.sf() as session, session.begin():
        session.add(RunRow(run_id=operation(), thread_id=chat, user_id="bob", status="pending", operation_kind="branch"))
    attached = await surface.attach(BOB, chat)
    assert (attached.status_code, attached.json()["reason"]) == (409, "storage-busy"), attached.text
    removed = await surface.remove(BOB, f"/conversations/{chat}/files/remove", "outputs/report.md")
    assert (removed.status_code, removed.json()["reason"]) == (409, "storage-busy")
    # Reading goes on.
    assert (await surface.get(BOB, f"/conversations/{chat}/files/content", path="outputs/report.md")).content == b"first"
    async with surface.sf() as session, session.begin():
        await session.delete(await session.get(ThreadMetaRow, chat))
    assert await sweep(surface.agents) == 0 and ((await surface.root()) / f"conversations/{chat}").is_dir()
