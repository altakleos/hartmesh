"""A deleted conversation's working folder is removed, at once or by the maintenance pass."""

import pytest
import pytest_asyncio
from _storage_spaces_test_support import BOB, operation
from _synth_files_test_support import CAROL, make_surface
from sqlalchemy import update
from test_agent_instances import instances as instances

from deerflow.agent_instances.conversation_folders import remove_for_thread, sweep
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow


@pytest_asyncio.fixture
async def surface(instances, monkeypatch):
    return await make_surface(instances, monkeypatch)


async def deleted(surface, thread):
    """What Delete does first: the thread goes, its binding stays as a tombstone."""
    async with surface.sf() as session, session.begin():
        await session.delete(await session.get(ThreadMetaRow, thread))


async def folder(surface, thread):
    await surface.put(f"conversations/{thread}/outputs/report.txt", b"report")
    return (await surface.root()) / "conversations" / thread


@pytest.mark.asyncio
async def test_deleting_a_conversation_removes_its_folder_and_leaves_what_was_saved_from_it(surface):
    chat = await surface.chat(BOB)
    path = await folder(surface, chat)
    saved = await surface.post(BOB, f"/conversations/{chat}/files/save-to-library", operation_id=operation(), path="outputs/report.txt")
    assert saved.status_code == 201, saved.text
    # A live conversation keeps its folder.
    assert not await remove_for_thread(surface.agents, chat) and path.is_dir()
    await deleted(surface, chat)
    assert await remove_for_thread(surface.agents, chat, reserved_by_caller=True)
    assert not path.exists()
    assert ((await surface.root()) / "library/report.txt").read_bytes() == b"report"


@pytest.mark.asyncio
async def test_the_maintenance_pass_removes_only_folders_of_deleted_conversations_it_can_name(surface):
    live, gone, held = await surface.chat(BOB), await surface.chat(BOB), await surface.chat(BOB)
    paths = {name: await folder(surface, name) for name in (live, gone, held)}
    stray = await folder(surface, "not-a-conversation")
    for thread in (gone, held):
        await deleted(surface, thread)
    # A thread being branched or deleted holds a reservation: its folder is left alone.
    async with surface.sf() as session, session.begin():
        session.add(RunRow(run_id=operation(), thread_id=held, user_id="bob", status="pending", operation_kind="branch"))
    assert await sweep(surface.agents) == 1
    assert not paths[gone].exists()
    assert paths[live].is_dir() and paths[held].is_dir() and stray.is_dir()
    async with surface.sf() as session, session.begin():
        await session.execute(update(RunRow).where(RunRow.thread_id == held).values(status="error"))
    assert await sweep(surface.agents) == 1 and not paths[held].exists()


@pytest.mark.asyncio
async def test_delete_by_the_only_participant_removes_the_folder_also_while_a_workspace_is_open(surface):
    from test_upgrade_move import open_workspace

    chat = await surface.chat(BOB)
    path = await folder(surface, chat)
    await open_workspace(surface)
    deleted_now = await surface.call(BOB, "DELETE", f"/api/threads/{chat}")
    assert deleted_now.status_code == 200, deleted_now.text
    assert not path.exists()


@pytest.mark.asyncio
async def test_the_last_participant_leaving_removes_the_folder_and_an_earlier_one_does_not(surface):
    chat = await surface.chat(BOB, CAROL)
    path = await folder(surface, chat)
    leave = f"/conversations/{chat}/participants/leave"
    assert (await surface.post(CAROL, leave)).status_code == 204
    assert path.is_dir()
    assert (await surface.post(BOB, leave)).status_code == 204
    assert not path.exists()


@pytest.mark.asyncio
async def test_a_conversation_nobody_remains_in_is_deleted_with_its_folder_by_the_maintenance_pass(surface):
    from datetime import UTC, datetime

    from app.gateway.conversation_people import delete_abandoned_conversations
    from deerflow.persistence.agent_instances.model import AgentConversationParticipantRow

    chat = await surface.chat(BOB)
    path = await folder(surface, chat)
    async with surface.sf() as session, session.begin():
        await session.execute(update(AgentConversationParticipantRow).where(AgentConversationParticipantRow.thread_id == chat).values(left_at=datetime.now(UTC)))
    assert await delete_abandoned_conversations(surface.app) == 1
    assert not path.exists()


@pytest.mark.asyncio
async def test_nothing_is_removed_while_the_earlier_files_wait_to_be_moved(surface):
    gone = await surface.chat(BOB)
    path = await folder(surface, gone)
    await deleted(surface, gone)
    volume = await surface.volume()
    (volume.control_path / "synth-upgrade-move.json").unlink()
    surface.agents.files.moved_homes.clear()
    assert await sweep(surface.agents) == 0 and path.is_dir()
    assert not await remove_for_thread(surface.agents, gone, reserved_by_caller=True) and path.is_dir()
