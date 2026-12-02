"""A synth's file routes, its save to the library, the move of its earlier files and
the removal of a deleted conversation's folder keep their file I/O off the event loop.

The synth and its storage are made by test fixtures that touch files directly, so
the strict gate is applied to what each test exercises, not to its setup.
"""

import asyncio

import pytest
import pytest_asyncio
from _storage_spaces_test_support import ALICE, BOB, operation
from _synth_files_test_support import make_surface
from support.detectors.blocking_io_runtime import detect_blocking_io_strict
from test_agent_instances import instances as instances

from deerflow.agent_instances.conversation_folders import sweep
from deerflow.agent_instances.upgrade_move import move
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.spaces import upgrade_record

pytestmark = pytest.mark.allow_blocking_io


@pytest_asyncio.fixture
async def surface(instances, monkeypatch):
    from _storage_spaces_test_support import FixtureVolume

    made = await make_surface(instances, monkeypatch)
    # Production qualified volumes carry these captured inodes as plain fields.
    identities = {key: (volume.root_inode, volume.control_inode) for key, volume in instances[3].verified.items()}
    monkeypatch.setattr(FixtureVolume, "root_inode", property(lambda volume: identities[volume.spec.slot_id][0]))
    monkeypatch.setattr(FixtureVolume, "control_inode", property(lambda volume: identities[volume.spec.slot_id][1]))
    return made


def _write(root, path, content):
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content)


async def put(surface, path, content=b"content"):
    await asyncio.to_thread(_write, await surface.root(), path, content)


@pytest.mark.asyncio
async def test_conversation_and_assignment_routes_and_their_saves_keep_io_off_the_loop(surface):
    chat, work = await surface.chat(BOB), await surface.assignment()
    await put(surface, f"conversations/{chat}/outputs/report.txt", b"report")
    await put(surface, f"assignments/{work}/outputs/summary.md", b"summary")
    # Warm the application's lazy imports outside the gate.
    await surface.get(BOB, f"/conversations/{chat}/files")
    with detect_blocking_io_strict():
        assert (await surface.get(BOB, f"/conversations/{chat}/files", path="outputs")).status_code == 200
        assert (await surface.get(BOB, f"/conversations/{chat}/files/content", path="outputs/report.txt")).content == b"report"
        saved = await surface.post(BOB, f"/conversations/{chat}/files/save-to-library", operation_id=operation(), path="outputs/report.txt")
        assert saved.status_code == 201, saved.text
        assert (await surface.post(ALICE, f"/work/{work}/files/save-to-library", operation_id=operation(), path="outputs/summary.md")).status_code == 201
        assert (await surface.get(ALICE, f"/work/{work}/files")).status_code == 200
        copied = await surface.post(BOB, f"/conversations/{chat}/files/from-library", operation_id=operation(), path="report.txt")
        assert copied.status_code == 201, copied.text
        removed = await surface.post(BOB, f"/conversations/{chat}/files/remove", operation_id=operation(), path="outputs/report.txt")
        assert removed.status_code == 200, removed.text
        assert (await surface.get(ALICE, "/files/recovery")).status_code == 200


@pytest.mark.asyncio
async def test_the_move_and_the_earlier_files_routes_keep_io_off_the_loop(surface):
    def earlier(root, control):
        for entry in list(root.iterdir()):
            if entry.name != ".agent-skill-packages":
                entry.rename(root.parent / f"aside-{entry.name}-{operation()}")
        (control / upgrade_record.NAME).unlink()
        _write(root, "outputs/report.txt", b"report")
        _write(root, "notes/a.txt", b"a")

    volume = await surface.volume()
    await asyncio.to_thread(earlier, volume.data_path, volume.control_path)
    surface.agents.files.moved_homes.clear()
    await surface.get(ALICE, "/before-upgrade/files")
    with detect_blocking_io_strict():
        assert (await move(surface.agents, surface.agent)).finished
        assert (await surface.get(ALICE, "/before-upgrade/files")).status_code == 200
        assert (await surface.get(ALICE, "/before-upgrade/files/content", path="outputs/report.txt")).content == b"report"
        for path in ("outputs/report.txt", "notes"):
            saved = await surface.post(ALICE, "/before-upgrade/files/save-to-library", operation_id=operation(), path=path)
            assert saved.status_code == 201, saved.text
        removed = await surface.post(ALICE, "/before-upgrade/files/remove", operation_id=operation(), path="notes")
        assert removed.status_code == 200, removed.text


@pytest.mark.asyncio
async def test_the_folder_of_a_deleted_conversation_is_removed_off_the_loop(surface):
    chat = await surface.chat(BOB)
    await put(surface, f"conversations/{chat}/outputs/report.txt")
    async with surface.sf() as session, session.begin():
        await session.delete(await session.get(ThreadMetaRow, chat))
    with detect_blocking_io_strict():
        assert await sweep(surface.agents) == 1
