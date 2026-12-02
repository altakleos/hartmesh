"""What a synth held before the upgrade moves into a folder only its owner opens."""

import errno
import io
import json
import logging
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from _storage_spaces_test_support import ALICE, BOB, operation
from _synth_files_test_support import CAROL, DAVE, UNAVAILABLE, make_surface
from pydantic import TypeAdapter
from sqlalchemy import select
from test_agent_conversations import join
from test_agent_instances import create
from test_agent_instances import instances as instances

from app.gateway import earlier_files as maintenance
from app.gateway.conversation_file_import import ConversationSource, FileSource, SynthAssignmentSource, SynthLibrarySource, SynthWorkingFileSource, capture_source
from app.gateway.routers import artifacts
from app.gateway.storage_spaces import ExecutionStatus
from deerflow.agent_instances import earlier_files, upgrade_move
from deerflow.agent_instances.agent_files import AgentFileRefusal
from deerflow.agent_instances.contract import ResidentFilesBusy, ResidentFilesFull
from deerflow.agent_instances.resident_preparation import require_free_room
from deerflow.agent_instances.upgrade_move import FULL, HomeMove, move
from deerflow.persistence.agent_instances.human_input import HumanInputRequestRow
from deerflow.persistence.agent_instances.model import SynthLibraryEntryRow
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkEventRow, AgentWorkRow
from deerflow.persistence.spaces.files import SpaceFileOperationRow
from deerflow.persistence.spaces.lifecycle import SpaceAttachmentRow, SpaceMountRow
from deerflow.persistence.spaces.model import SpaceGrantRow, SpaceRow
from deerflow.spaces import directory_creation, upgrade_record
from deerflow.spaces.contract import Custody, MutationMode
from deerflow.spaces.filesystem import ConfinedFilesystem, SpaceFull
from deerflow.spaces.maintenance import discard_interrupted

Source = TypeAdapter(FileSource)
FOLDERS = {"library", "conversations", "assignments"}
MACHINERY = ".agent-skill-packages"
# One of each kind of entry, and names that the new places and the move itself take.
LAYOUT = {
    "outputs/report.txt": b"report",
    "outputs/deep/er/x.bin": b"x",
    "uploads/given.txt": b"given",
    "notes.txt": b"notes",
    "library/old.txt": b"old",
    "conversations/c/x.txt": b"c",
    "assignments/w/x.txt": b"w",
    MACHINERY + "/pkg/SKILL.md": b"skill",
}


@pytest_asyncio.fixture
async def surface(instances, monkeypatch):
    # A test's folder may lie where an inode has no generation; a prepared volume's always has one.
    identity = directory_creation._identity
    monkeypatch.setattr(directory_creation, "_identity", lambda directory: identity(directory) | {"inode_generation": 1})
    return await make_surface(instances, monkeypatch)


def tree(root):
    """Every path below a folder with what it is; links are never followed."""
    found = {}
    for folder, folders, names in os.walk(root, followlinks=False):
        for name in [*folders, *names]:
            path = os.path.join(folder, name)
            key = os.path.relpath(path, root)
            if os.path.islink(path):
                found[key] = ("link", os.readlink(path))
            elif os.path.isdir(path):
                found[key] = "folder"
            else:
                with open(path, "rb") as file:
                    found[key] = file.read()
    return found


async def record_path(surface):
    return (await surface.volume()).control_path / upgrade_record.NAME


async def earlier(surface, layout=LAYOUT, *, links=(), folders=()):
    """Put the Home back as an earlier release left it."""
    root, volume = await surface.root(), await surface.volume()
    aside = root.parent / ("aside-" + operation())
    aside.mkdir()
    for entry in list(root.iterdir()):
        entry.rename(aside / entry.name)
    record = volume.control_path / upgrade_record.NAME
    if record.exists():
        record.unlink()
    surface.agents.files.moved_homes.clear()
    surface.agents.files.emptied_homes.clear()
    for path, content in layout.items():
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    for folder in folders:
        (root / folder).mkdir(parents=True, exist_ok=True)
    for name, target in links:
        (root / name).symlink_to(target)
    return root


def moved_layout(layout=LAYOUT):
    found = {}
    for path, content in layout.items():
        found[path if path.startswith(MACHINERY) else "before-upgrade/" + path] = content
    return found


def files_of(found):
    return {path: content for path, content in found.items() if content != "folder"}


async def recorded(surface):
    return json.loads((await record_path(surface)).read_text())


async def names_of(surface):
    return {entry.name for entry in (await surface.root()).iterdir()}


async def operations(surface, phase):
    async with surface.sf() as session:
        return list(await session.scalars(select(SpaceFileOperationRow).where(SpaceFileOperationRow.space_id == surface.agent.home_id, SpaceFileOperationRow.phase == phase)))


# What moves, and what is there afterwards


@pytest.mark.asyncio
async def test_every_entry_moves_and_the_new_places_are_empty(surface):
    root = await earlier(surface, links=[("shortcut", "notes.txt"), ("outside", "/etc/passwd")], folders=["empty"])
    outcome = await move(surface.agents, surface.agent)
    entries = {"outputs", "uploads", "notes.txt", "library", "conversations", "assignments", "shortcut", "outside", "empty"}
    assert (outcome.entries, outcome.waits, outcome.finished) == (len(entries), None, True)
    found = tree(root)
    assert files_of(found) == moved_layout() | {"before-upgrade/shortcut": ("link", "notes.txt"), "before-upgrade/outside": ("link", "/etc/passwd")}
    assert await names_of(surface) == FOLDERS | {"before-upgrade", MACHINERY}
    assert all(not list((root / name).iterdir()) for name in FOLDERS)
    record = await recorded(surface)
    assert set(record) == {"phase", "entries", "landed", "started_at", "completed_at"} and record["phase"] == "complete" and record["completed_at"] and record["started_at"]
    assert set(record["entries"]) == entries and record["landed"] == {name: "before-upgrade/" + name for name in entries}
    async with surface.sf() as session:
        assert list(await session.scalars(select(SynthLibraryEntryRow))) == []
        # The folder is the owner's by the product's routes, never by a right on the Home.
        holders = {(grant.principal_kind, grant.subject_id) for grant in await session.scalars(select(SpaceGrantRow).where(SpaceGrantRow.space_id == surface.agent.home_id))}
        assert holders == {("nonhuman", surface.agent.principal.subject_id)}
    # A later pass finds nothing to do and moves nothing again.
    (root / "stray.txt").write_bytes(b"later")
    surface.agents.files.moved_homes.clear()
    assert (await move(surface.agents, surface.agent)).entries is None
    assert (root / "stray.txt").exists()
    assert not await operations(surface, "pending")


@pytest.mark.asyncio
async def test_an_old_library_is_moved_and_a_new_empty_one_made(surface):
    root = await earlier(surface, {"library/a.txt": b"a"})
    await move(surface.agents, surface.agent)
    assert (root / "before-upgrade/library/a.txt").read_bytes() == b"a" and not list((root / "library").iterdir())


@pytest.mark.asyncio
@pytest.mark.parametrize("taken,staging", [([], ".before-upgrade-moving"), ([".before-upgrade-moving"], ".before-upgrade-moving-2"), ([".before-upgrade-moving", ".before-upgrade-moving-2"], ".before-upgrade-moving-3")])
async def test_an_old_folder_of_the_same_name_lands_inside_the_new_one(surface, taken, staging):
    layout = {"before-upgrade/own.txt": b"own", **{name + "/x.txt": name.encode() for name in taken}}
    root = await earlier(surface, layout)
    steps = []
    move_ = HomeMove(surface.agents, surface.agent, steps.append)
    assert (await move_.run()).entries == 1 + len(taken)
    assert files_of(tree(root)) == moved_layout(layout)
    async with surface.sf() as session:
        made = [row.request["path"] for row in await session.scalars(select(SpaceFileOperationRow).order_by(SpaceFileOperationRow.created_at)) if row.request["action"] == "mkdir"]
    assert made[0] == staging
    assert await names_of(surface) == FOLDERS | {"before-upgrade"}


@pytest.mark.asyncio
@pytest.mark.parametrize("layout", [{}, {MACHINERY + "/pkg/SKILL.md": b"skill"}], ids=["empty", "machinery-only"])
async def test_a_home_with_nothing_to_move_gets_no_folder_and_no_line(surface, layout, caplog):
    root = await earlier(surface, layout)
    caplog.set_level(logging.INFO)
    await passes(surface)
    assert await names_of(surface) == FOLDERS | ({MACHINERY} if layout else set())
    record = await recorded(surface)
    assert (record["phase"], record["entries"], record["landed"]) == ("complete", [], {})
    assert "file move of synth" not in caplog.text and "before-upgrade folder" not in caplog.text
    assert not (root / "before-upgrade").exists()


@pytest.mark.asyncio
async def test_a_new_synth_starts_with_a_complete_record(surface):
    """Nothing waits for a synth created after the upgrade, and it has no folder of earlier files."""
    record = await recorded(surface)
    assert (record["phase"], record["entries"], record["landed"]) == ("complete", [], {}) and record["started_at"] and record["completed_at"]
    assert "before-upgrade" not in await names_of(surface)
    surface.agents.files.moved_homes.clear()
    await require_free_room(surface.agents.files, surface.agent)
    assert (await surface.get(ALICE, "")).json().get("before_upgrade", False) is False


@pytest.mark.asyncio
async def test_a_name_that_is_not_text_is_kept_under_one_that_is(surface):
    root = await earlier(surface, {"notes.txt": b"notes"})
    with open(os.fsencode(root) + b"/caf\xe9.txt", "wb") as file:
        file.write(b"latin")
    assert (await move(surface.agents, surface.agent)).entries == 2
    assert files_of(tree(root)) == {"before-upgrade/notes.txt": b"notes", "before-upgrade/caf\N{REPLACEMENT CHARACTER}.txt": b"latin"}


@pytest.mark.asyncio
async def test_a_folder_that_refuses_writes_moves_with_its_content(surface):
    root = await earlier(surface, {"closed/x.txt": b"x"})
    (root / "closed").chmod(0o500)
    try:
        assert (await move(surface.agents, surface.agent)).finished
        assert (root / "before-upgrade/closed/x.txt").read_bytes() == b"x"
    finally:
        for place in ("closed", "before-upgrade/closed"):
            if (root / place).exists():
                (root / place).chmod(0o700)


@pytest.mark.asyncio
async def test_a_deleted_synths_home_is_not_moved(surface):
    root = await earlier(surface)
    await surface.set(status="deleted")
    assert surface.agent.id not in {instance.id for instance in await upgrade_move.homes(surface.agents)}
    await move(surface.agents, surface.agent)
    assert files_of(tree(root)) == LAYOUT and not (await record_path(surface)).exists()


@pytest.mark.asyncio
async def test_the_record_is_never_read_through_a_link_and_a_damaged_one_never_starts_the_move_again(surface):
    """What cannot be read may be a finished move, so the Home waits and nothing is listed again."""
    for damage in ("{", "[]", json.dumps({"phase": "complete"}), json.dumps(upgrade_record.new(["a"]) | {"landed": {"a": "../a"}}), json.dumps(upgrade_record.new(["a/b"]))):
        root = await earlier(surface)
        (await record_path(surface)).write_text(damage)
        assert (await move(surface.agents, surface.agent)).waits == upgrade_move.UNVERIFIED
        assert files_of(tree(root)) == LAYOUT and (await record_path(surface)).read_text() == damage
        with pytest.raises(ResidentFilesBusy):
            await require_free_room(surface.agents.files, surface.agent)
    root = await earlier(surface)
    target = root.parent / "elsewhere.json"
    target.write_text(json.dumps(upgrade_record.complete()))
    (await record_path(surface)).symlink_to(target)
    assert (await move(surface.agents, surface.agent)).waits == upgrade_move.UNVERIFIED
    assert files_of(tree(root)) == LAYOUT


# Interruptions


class Stopped(Exception):
    """The Gateway ended here."""


class Points:
    """Every point a move can be stopped at: each step, each intent, effect and confirmation."""

    def __init__(self, files, monkeypatch, stop_at):
        self.passed, self.stop_at, self.stopped = 0, stop_at, None
        direct, confirmed, written = files._direct_io, files.operation_confirmed, upgrade_record.write

        def effect(volume, action, call):
            self.point("before " + action)
            result = direct(volume, action, call)
            self.point("after " + action)
            return result

        async def confirm(session, row):
            self.point("confirm")
            await confirmed(session, row)

        def write(filesystem, record, *, first=False):
            self.point("before record")
            written(filesystem, record, first=first)
            self.point("after record")

        monkeypatch.setattr(files, "_direct_io", effect)
        monkeypatch.setattr(files, "operation_confirmed", confirm)
        monkeypatch.setattr(upgrade_record, "write", write)

    def point(self, name):
        if self.passed == self.stop_at and self.stopped is None:
            self.stopped = name
            raise Stopped(name)
        self.passed += 1


@pytest.mark.asyncio
@pytest.mark.parametrize("older", [False, True], ids=["plain", "with-an-old-before-upgrade"])
async def test_a_move_stopped_at_any_point_and_run_again_ends_as_if_it_had_not_been(surface, monkeypatch, older):
    layout = {"outputs/report.txt": b"report", "notes.txt": b"notes", MACHINERY + "/pkg/SKILL.md": b"skill"}
    layout |= {"library/old.txt": b"old", "before-upgrade/own.txt": b"own", "before-upgrade/outputs/report.txt": b"older"} if older else {}
    expected, files, seen, at = None, surface.agents.files, [], 0
    while True:
        root = await earlier(surface, layout, links=[("shortcut", "notes.txt")], folders=["empty"])
        with monkeypatch.context() as patch:
            points = Points(files, patch, at)
            try:
                outcome = await HomeMove(surface.agents, surface.agent, points.point).run()
                assert points.stopped is not None or outcome.finished
            except Stopped:
                pass
        if points.stopped is None:
            break
        seen.append(points.stopped)
        # Nothing is lost at the point itself, and nobody is let in before the end.
        assert len(files_of(tree(root))) == len(layout) + 1
        files.moved_homes.clear()
        if not ((await record_path(surface)).exists() and (await recorded(surface))["phase"] == "complete"):
            with pytest.raises(ResidentFilesBusy):
                await require_free_room(files, surface.agent)
        await files.settle_interrupted()
        assert not await operations(surface, "pending"), points.stopped
        assert (await move(surface.agents, surface.agent)).finished, points.stopped
        found, record = tree(root), await recorded(surface)
        final = (found, record["phase"], sorted(record["entries"]), record["landed"])
        assert not list((await surface.volume()).control_path.glob("stage-*"))
        expected = expected or final
        assert final == expected, points.stopped
        at += 1
    uninterrupted = tree(root)
    assert uninterrupted == expected[0]
    assert files_of(uninterrupted) == moved_layout(layout) | {"before-upgrade/shortcut": ("link", "notes.txt")}
    assert {"before record", "after record", "before rename", "after rename", "before mkdir", "after mkdir", "confirm", "staging folder", "place", "folder library"} <= set(seen)
    assert len(seen) > 40


@pytest.mark.asyncio
async def test_a_step_that_is_not_settled_yet_holds_the_move_and_nothing_else_is_done(surface, monkeypatch):
    root = await earlier(surface)
    files = surface.agents.files
    with monkeypatch.context() as patch:
        Points(files, patch, 18)
        try:
            await move(surface.agents, surface.agent)
        except Stopped:
            pass
    (pending,) = await operations(surface, "pending")
    before = tree(root)
    assert (await move(surface.agents, surface.agent)).waits == upgrade_move.FILE_CHANGE
    assert tree(root) == before
    assert upgrade_move.is_own_step(pending.request, await upgrade_move.unfinished(files, surface.agent.home_id))


@pytest.mark.asyncio
async def test_a_step_of_the_move_left_pending_is_the_owners_to_accept_and_the_move_then_completes(surface, monkeypatch):
    """A step of the move that stays pending is listed as what was left before the upgrade: to the owner alone."""
    root = await earlier(surface)
    files = surface.agents.files
    with monkeypatch.context() as patch:
        Points(files, patch, 18)
        try:
            await move(surface.agents, surface.agent)
        except Stopped:
            pass
    (pending,) = await operations(surface, "pending")
    assert upgrade_move.is_own_step(pending.request, await upgrade_move.unfinished(files, surface.agent.home_id))
    listed = {person: (await surface.get(person, "/files/recovery")).json()["operations"] for person in (ALICE, BOB, CAROL)}
    assert [(row["place"], row["operation_id"]) for row in listed[ALICE]] == [("before-upgrade", pending.operation_id)]
    assert not listed[BOB] and not listed[CAROL]
    body = {"operation_id": pending.operation_id, "generation": pending.generation, "acknowledge_uncertain_outcome": True}
    refused = await surface.post(BOB, "/files/recovery", **body)
    assert (refused.status_code, refused.json()["reason"]) == (404, "not-found")
    accepted = await surface.post(ALICE, "/files/recovery", **body)
    assert accepted.json() == {"complete": True, "resolution": "owner-accepted-current-state"}
    # Accepting changes no file: the move reads its record and the Home, and goes on.
    assert (await move(surface.agents, surface.agent)).finished
    assert files_of(tree(root)) == moved_layout()
    assert (await recorded(surface))["phase"] == "complete"


@pytest.mark.asyncio
async def test_a_synths_files_are_never_restored_from_a_backup_by_anyone_the_host_included(surface):
    """A backup taken before the move would put the old folders back under a complete record."""
    from deerflow.spaces.contract import HostActor, Permission, SpaceDenied
    from deerflow.spaces.recovery import SpaceRecovery

    root = await earlier(surface)
    files = surface.agents.files
    everything = Permission.READ | Permission.WRITE | Permission.EXPORT | Permission.ADMIN
    host = HostActor(surface.agent.principal.kind, surface.agent.principal.subject_id, surface.agent.home_id, AsyncMock(return_value=everything))
    async with surface.sf() as session:
        generation = (await session.get(SpaceRow, surface.agent.home_id)).generation
    backup = await SpaceRecovery(files).backup(actor=host, space_id=surface.agent.home_id, expected_generation=generation, operation_id=operation())
    assert (await move(surface.agents, surface.agent)).finished
    moved = tree(root)
    async with surface.sf() as session:
        generation = (await session.get(SpaceRow, surface.agent.home_id)).generation
    for actor in (host, ALICE):
        with pytest.raises(SpaceDenied):
            await SpaceRecovery(files).restore(actor=actor, space_id=surface.agent.home_id, expected_generation=generation, operation_id=operation(), backup_id=backup.id)
    assert tree(root) == moved
    async with surface.sf() as session:
        restores = [row for row in await session.scalars(select(SpaceFileOperationRow).where(SpaceFileOperationRow.space_id == surface.agent.home_id)) if (row.request or {}).get("action") == "restore"]
    assert restores == []


# Waiting


async def passes(surface, count=1, *, runtime=None, status=None):
    """Run the part of the maintenance pass that moves files."""
    status = status or ExecutionStatus()
    app = SimpleNamespace(state=SimpleNamespace(agent_instances=surface.agents, agent_execution=status, resident_runtime=runtime))
    for _ in range(count):
        await surface.agents.files.settle_interrupted()
        await maintenance.move_earlier_files(app)
    return status


def lines(caplog):
    return [record.getMessage() for record in caplog.records if record.name == maintenance.logger.name]


async def open_workspace(surface, phase="active"):
    attachment = operation()
    async with surface.sf() as session, session.begin():
        home = await session.get(SpaceRow, surface.agent.home_id)
        session.add(SpaceAttachmentRow(id=attachment, incarnation=operation(), actor_kind="nonhuman", actor_id=surface.agent.principal.subject_id, host_id="host", container_id="c" * 64, phase=phase))
        await session.flush()
        session.add(SpaceMountRow(attachment_id=attachment, space_id=home.id, generation=home.generation, alias="home", writable=True))
    return attachment


async def set_phase(surface, attachment, phase):
    async with surface.sf() as session, session.begin():
        (await session.get(SpaceAttachmentRow, attachment)).phase = phase


@pytest.mark.asyncio
@pytest.mark.parametrize("phase", ["pending", "active", "fence_pending"])
async def test_a_home_with_an_open_workspace_waits_and_moves_once_it_closes(surface, caplog, phase):
    caplog.set_level(logging.INFO)
    root = await earlier(surface)
    attachment = await open_workspace(surface, phase)
    status = await passes(surface, 3)
    assert files_of(tree(root)) == LAYOUT and not (await record_path(surface)).exists()
    assert lines(caplog) == [f"agents: file move of synth {surface.agent.id} waits (its workspace is still open)"]
    await set_phase(surface, attachment, "fenced")
    await passes(surface, 2, status=status)
    assert lines(caplog)[1:] == [f"agents: files of synth {surface.agent.id} moved into its before-upgrade folder (6 entries)"]
    assert files_of(tree(root)) == moved_layout()


@pytest.mark.asyncio
async def test_a_workspace_nobody_uses_is_closed_so_that_the_move_never_waits_for_one_kept_open(surface, caplog):
    caplog.set_level(logging.INFO)
    root = await earlier(surface)
    attachment, asked = await open_workspace(surface), []

    async def request_recycle(instance_id, home_id, attachment_id, reason):
        asked.append((instance_id, home_id, attachment_id, reason))
        await set_phase(surface, attachment, "fenced")
        return True

    entry = SimpleNamespace(attachment_id=attachment)
    runtime = SimpleNamespace(registry=SimpleNamespace(homes={surface.agent.home_id: entry}, request_recycle=request_recycle))
    await passes(surface, 2, runtime=runtime)
    assert asked == [(surface.agent.id, surface.agent.home_id, attachment, "idle")]
    assert files_of(tree(root)) == moved_layout() and not [line for line in lines(caplog) if "waits" in line]


@pytest.mark.asyncio
async def test_a_workspace_opened_between_two_steps_stops_the_move_until_it_is_fenced(surface):
    root = await earlier(surface)
    opened = []

    async def attach():
        opened.append(await open_workspace(surface))

    class Opening(HomeMove):
        async def _change(self, action, **names):
            if not opened and names.get("path") == "outputs":
                await attach()
            return await super()._change(action, **names)

    outcome = await Opening(surface.agents, surface.agent).run()
    assert outcome.waits == upgrade_move.OPEN and not outcome.finished
    assert (root / "outputs/report.txt").exists() and not await operations(surface, "pending")
    await set_phase(surface, opened[0], "fenced")
    assert (await move(surface.agents, surface.agent)).finished
    assert files_of(tree(root)) == moved_layout()


@pytest.mark.asyncio
async def test_a_home_without_room_for_a_file_moves(surface, monkeypatch):
    """The renames need no room for a file's content; that a run is refused in a full Home holds nothing up."""
    root = await earlier(surface)
    monkeypatch.setattr(surface.agents.files, "quota", AsyncMock(return_value={"available_bytes": 4096, "available_inodes": 8}))
    assert (await move(surface.agents, surface.agent)).finished
    assert files_of(tree(root)) == moved_layout()


@pytest.mark.asyncio
@pytest.mark.parametrize("where", ["record", "folder", "rename", "rename-uncertain"])
async def test_a_home_without_a_free_block_or_inode_waits_and_moves_after_a_resize(surface, monkeypatch, caplog, where):
    root = await earlier(surface)
    status = ExecutionStatus()
    with monkeypatch.context() as patch:

        def full(*_args, **_kwargs):
            raise OSError(errno.ENOSPC, "No space left on device")

        def no_room(*_args, **_kwargs):
            raise SpaceFull("The filesystem has no room; nothing was published")

        if where == "record":
            patch.setattr(upgrade_record, "write", no_room)
        elif where == "folder":
            patch.setattr(directory_creation, "prepare", full)
        else:
            patch.setattr(ConfinedFilesystem, "rename", no_room if where == "rename" else full)
        await passes(surface, 3, status=status)
        await surface.agents.files.settle_interrupted()
        assert (await move(surface.agents, surface.agent)).waits == FULL
        await surface.agents.files.settle_interrupted()
    assert lines(caplog) == [f"agents: file move of synth {surface.agent.id} waits (its space is full; grow it with si resize --kind synth <GiB>)"]
    assert len(files_of(tree(root))) == len(LAYOUT)
    await passes(surface, 1, status=status)
    assert files_of(tree(root)) == moved_layout()


@pytest.mark.asyncio
async def test_an_unverified_space_waits(surface, monkeypatch, caplog):
    from deerflow.spaces.backings import BackingUnavailable

    root = await earlier(surface)
    with monkeypatch.context() as patch:
        patch.setattr(surface.agents.files, "_volume", AsyncMock(side_effect=BackingUnavailable("unverified")))
        status = await passes(surface, 2)
    assert lines(caplog) == [f"agents: file move of synth {surface.agent.id} waits (its space is unverified)"]
    await passes(surface, 1, status=status)
    assert files_of(tree(root)) == moved_layout()


@pytest.mark.asyncio
async def test_a_home_whose_files_another_operation_holds_says_it_waits_and_moves_once_it_lets_go(surface, monkeypatch, caplog):
    from deerflow.spaces.service import SpaceOperationPending

    root = await earlier(surface)

    def held(*_args, **_kwargs):
        raise SpaceOperationPending("A file operation has an unconfirmed outcome; recovery is required")

    with monkeypatch.context() as patch:
        patch.setattr(upgrade_move, "acquire", held)
        status = await passes(surface, 3)
    assert files_of(tree(root)) == LAYOUT and not (await record_path(surface)).exists()
    # One line, however many passes find the same wait.
    assert lines(caplog) == [f"agents: file move of synth {surface.agent.id} waits (another operation holds its files; the move goes on when it ends)"]
    await passes(surface, 2, status=status)
    assert files_of(tree(root)) == moved_layout()


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["outputs/report.txt", "library/old.txt", "conversations/c/x.txt", "assignments/w/x.txt"])
async def test_a_change_left_pending_before_the_upgrade_is_the_owners_to_accept(surface, caplog, path):
    """Its path names what the Home held then, whatever it looks like now."""
    root = await earlier(surface)
    key = await surface.pending({"action": "put", "path": path, "destination": None, "sha256": "0" * 64, "size": 6, "on_behalf_of": "bob", "import": {}})
    moving = ExecutionStatus()
    app = SimpleNamespace(state=SimpleNamespace(agent_instances=surface.agents, agent_execution=moving, resident_runtime=None))
    for _ in range(2):
        await maintenance.move_earlier_files(app)
    assert files_of(tree(root)) == LAYOUT and not (await record_path(surface)).exists()
    assert lines(caplog) == [f"agents: file move of synth {surface.agent.id} waits (a file change is pending; its owner accepts it on the synth's Files tab, or run ai settle)"]
    async with surface.sf() as session:
        generation = (await session.get(SpaceRow, surface.agent.home_id)).generation
    body = {"operation_id": key, "generation": generation, "acknowledge_uncertain_outcome": True}
    for person in (BOB, CAROL):
        assert (await surface.get(person, "/files/recovery")).json() == {"operations": []}
        refused = await surface.post(person, "/files/recovery", **body)
        assert (refused.status_code, refused.json()["reason"]) == (404, "not-found")
    (shown,) = (await surface.get(ALICE, "/files/recovery")).json()["operations"]
    assert (shown["place"], shown["path"], shown["operation_id"], shown["action"]) == ("before-upgrade", path, key, "put")
    accepted = await surface.post(ALICE, "/files/recovery", **body)
    assert accepted.json() == {"complete": True, "resolution": "owner-accepted-current-state"}
    await maintenance.move_earlier_files(app)
    assert files_of(tree(root)) == moved_layout()


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["backup", "restore", "feature-workflow"])
async def test_a_pending_operation_that_is_no_file_change_is_listed_to_nobody_and_holds_the_move(surface, caplog, action):
    root = await earlier(surface)
    key = await surface.pending({"action": action})
    await passes(surface, 2)
    assert files_of(tree(root)) == LAYOUT
    assert lines(caplog) == [f"agents: file move of synth {surface.agent.id} waits (an operation that is not a file change is pending; only ai settle settles it)"]
    async with surface.sf() as session:
        generation = (await session.get(SpaceRow, surface.agent.home_id)).generation
    assert (await surface.get(ALICE, "/files/recovery")).json() == {"operations": []}
    refused = await surface.post(ALICE, "/files/recovery", operation_id=key, generation=generation, acknowledge_uncertain_outcome=True)
    assert (refused.status_code, refused.json()["reason"]) == (404, "not-found")
    async with surface.sf() as session, session.begin():
        (await session.get(SpaceFileOperationRow, (surface.agent.home_id, key))).phase = "failed"
    assert (await move(surface.agents, surface.agent)).finished


@pytest.mark.asyncio
async def test_a_copy_left_pending_on_a_synth_without_an_owner_is_the_operators_to_discard(surface):
    root = await earlier(surface)
    await surface.ownerless()
    key = await surface.pending({"action": "copy", "source_id": operation(), "source_generation": 1, "source_path": "a", "destination_id": surface.agent.home_id, "destination_path": "outputs/a", "on_behalf_of": "alice"})
    await surface.agents.files.settle_interrupted()
    assert (await move(surface.agents, surface.agent)).waits == upgrade_move.FILE_CHANGE
    for person in (ALICE, BOB):
        answer = await surface.get(person, "/files/recovery")
        assert answer.json() == {"operations": []} if answer.status_code == 200 else answer.json() == UNAVAILABLE
    # The operator's command settles what the maintenance pass settles, and records the rest only as discarded.
    assert not await surface.agents.files.settle_interrupted(space_id=surface.agent.home_id, operation_id=key)
    assert await discard_interrupted(surface.agents.files, space_id=surface.agent.home_id, operation_id=key, host_id="host")
    assert (await move(surface.agents, surface.agent)).finished
    assert files_of(tree(root)) == moved_layout()


# While the move is not complete


async def capturing(surface, person, source):
    """Read a file source as a route that attaches it to an ordinary chat does."""
    from fastapi import Request

    if not getattr(surface, "capturing", False):

        @surface.app.post("/api/capture")
        async def capture(request: Request):
            try:
                await capture_source(request, Source.validate_python(await request.json()), maximum_bytes=1 << 20)
            except ResidentFilesBusy as refusal:
                return {"reason": refusal.reason}
            return {"reason": None}

        surface.capturing = True
    answer = await surface.call(person, "POST", "/api/capture", json=source.model_dump())
    assert answer.status_code == 200, answer.text
    return answer.json()["reason"]


@pytest.mark.asyncio
async def test_while_the_move_is_incomplete_nobody_reaches_a_file_and_no_run_starts(surface):
    await earlier(surface)
    chat = await surface.chat(ALICE)
    work = await surface.assignment()
    with pytest.raises(ResidentFilesBusy) as refused:
        await require_free_room(surface.agents.files, surface.agent)
    assert refused.value.reason == "storage-busy"
    run = await surface.presented(chat, "/mnt/user-data/outputs/report.txt")
    op = {"operation_id": operation(), "path": "a.txt"}
    browser = f"/api/file-browser/v1/agents/{surface.agent.id}"
    asked = [
        ("GET", f"/conversations/{chat}/files", {}),
        ("GET", f"/conversations/{chat}/files/content", {"params": {"path": "a.txt"}}),
        ("POST", f"/conversations/{chat}/files/remove", {"json": op}),
        ("POST", f"/conversations/{chat}/files/from-library", {"json": op}),
        ("POST", f"/conversations/{chat}/files/operations", {"params": {"operation_id": operation()}, "files": {"file": ("a.txt", b"a")}}),
        ("POST", f"/conversations/{chat}/files", {"params": {"operation_id": operation()}, "files": {"file": ("a.txt", b"a")}}),
        ("POST", f"/conversations/{chat}/files/from-conversation", {"params": {"operation_id": operation()}, "json": {"source": {"kind": "synth_library", "instance_id": surface.agent.id, "path": "old.txt"}}}),
        ("GET", f"/work/{work}/files", {}),
        ("GET", f"/work/{work}/files/content", {"params": {"path": "a.txt"}}),
        ("GET", f"{browser}/folder", {}),
        ("GET", f"{browser}/selection", {"params": {"path": "old.txt"}}),
        ("GET", f"{browser}/text", {"params": {"path": "old.txt"}}),
        ("GET", f"{browser}/content", {"params": {"path": "old.txt"}}),
        ("PUT", "/home/operations/content", {"params": {"path": "a.txt", "operation_id": operation()}, "content": b"a"}),
        ("POST", "/home/operations", {"json": {**op, "action": "mkdir"}}),
        ("POST", "/library/remove-mine", {"json": op}),
        ("GET", "/before-upgrade/files", {}),
        ("GET", "/before-upgrade/files/content", {"params": {"path": "outputs/report.txt"}}),
        ("POST", "/before-upgrade/files/remove", {"json": op}),
        ("POST", "/before-upgrade/files/save-to-library", {"json": op}),
        ("POST", f"/conversations/{chat}/files/save-to-library", {"json": op}),
        ("POST", f"/work/{work}/files/save-to-library", {"json": op}),
        ("POST", "/files/copy-to-my-files", {"json": {"source": {"kind": "synth_library", "instance_id": surface.agent.id, "path": "old.txt"}}}),
        ("GET", f"/api/threads/{chat}/presented-files", {}),
        ("GET", f"/api/threads/{chat}/artifacts/mnt/user-data/outputs/report.txt", {}),
        ("GET", f"/api/threads/{chat}/artifacts/mnt/spaces/home/library/old.txt", {}),
    ]
    surface.app.include_router(artifacts.router)
    for method, path, options in asked:
        answer = await surface.call(ALICE, method, path, **options)
        assert (answer.status_code, answer.json().get("reason")) == (409, "storage-busy"), (method, path, answer.text)
        # Somebody without access learns nothing from it.
        if path.startswith("/before-upgrade") or path.startswith(browser):
            assert (await surface.call(DAVE, method, path, **options)).json() == UNAVAILABLE
    # A file attached to an ordinary chat names the synth, or the conversation that showed it.
    for source in (
        SynthLibrarySource(instance_id=surface.agent.id, path="old.txt"),
        SynthAssignmentSource(instance_id=surface.agent.id, work_id=work, path="x.txt"),
        SynthWorkingFileSource(instance_id=surface.agent.id, thread_id=chat, path="x.txt"),
        ConversationSource(thread_id=chat, run_id=run, path="/mnt/user-data/outputs/report.txt"),
    ):
        assert await capturing(surface, ALICE, source) == "storage-busy", source
    assert (await surface.get(ALICE, "/files/recovery")).status_code == 200
    await move(surface.agents, surface.agent)
    assert (await surface.get(ALICE, f"/conversations/{chat}/files")).status_code == 200


@pytest.mark.asyncio
async def test_the_view_of_the_home_says_that_the_files_are_being_moved(surface):
    from app.gateway.agent_discovery import _home

    await earlier(surface)
    assert (await _home(surface.agents, surface.agent, ALICE))["state"] == "moving"
    await move(surface.agents, surface.agent)
    assert (await _home(surface.agents, surface.agent, ALICE))["state"] == "available"


# The folder afterwards


async def moved_surface(surface):
    root = await earlier(surface)
    assert (await move(surface.agents, surface.agent)).finished
    return root


async def view_of(surface, person):
    from app.gateway.agent_discovery import view

    instance = await surface.agents.get(actor=person, instance_id=surface.agent.id)
    return (await view(surface.agents, person, instance))["before_upgrade"]


@pytest.mark.asyncio
async def test_the_owner_lists_opens_and_deletes_and_the_folder_goes_with_its_last_entry(surface):
    root = await moved_surface(surface)
    listed = await surface.get(ALICE, "/before-upgrade/files")
    assert {entry["path"] for entry in listed.json()["files"]} == {"outputs", "uploads", "notes.txt", "library", "conversations", "assignments"}
    inside = await surface.get(ALICE, "/before-upgrade/files", path="outputs")
    assert {entry["path"] for entry in inside.json()["files"]} == {"outputs/report.txt", "outputs/deep"}
    opened = await surface.get(ALICE, "/before-upgrade/files/content", path="outputs/report.txt")
    assert opened.content == b"report"
    downloaded = await surface.get(ALICE, "/before-upgrade/files/content", path="library/old.txt", download=True)
    assert downloaded.content == b"old" and downloaded.headers["content-disposition"].startswith("attachment")
    assert (await surface.get(ALICE, "/before-upgrade/files/content", path="no.txt")).json()["reason"] == "not-found"
    assert await view_of(surface, ALICE) is True and await view_of(surface, BOB) is False
    removed = await surface.remove(ALICE, "/before-upgrade/files/remove", "notes.txt")
    assert removed.json() == {"complete": True, "path": "notes.txt"} and not (root / "before-upgrade/notes.txt").exists()
    # A folder goes with everything in it.
    for name in ("outputs", "uploads", "library", "conversations"):
        assert (await surface.remove(ALICE, "/before-upgrade/files/remove", name)).status_code == 200
    assert (root / "before-upgrade").exists() and await view_of(surface, ALICE) is True
    last = operation()
    for _ in range(2):
        # The same removal asked again answers the same, though the folder is gone.
        gone = await surface.post(ALICE, "/before-upgrade/files/remove", operation_id=last, path="assignments")
        assert gone.json() == {"complete": True, "path": "assignments"}
    assert not (root / "before-upgrade").exists() and await view_of(surface, ALICE) is False
    assert (await surface.get(ALICE, "/before-upgrade/files")).json() == {"files": [], "truncated": False}
    assert (await recorded(surface))["landed"]["outputs"] == "before-upgrade/outputs"
    assert not list((await surface.volume()).control_path.glob("removed-*"))


@pytest.mark.asyncio
async def test_nobody_but_the_owner_reaches_the_folder(surface):
    await moved_surface(surface)
    chat = await surface.chat(BOB, CAROL)
    asked = [("GET", "/before-upgrade/files", {}), ("GET", "/before-upgrade/files/content", {"params": {"path": "outputs/report.txt"}}), ("POST", "/before-upgrade/files/remove", {"json": {"operation_id": operation(), "path": "notes.txt"}})]
    for person in (BOB, CAROL):
        for method, path, options in asked:
            answer = await surface.call(person, method, path, **options)
            assert (answer.status_code, answer.json()["reason"], answer.json()["owner_id"]) == (403, "not-owner", "alice")
    # An administrator without access is told exactly what is said of a synth that is not there.
    surface._user.system_role = "admin"
    for method, path, options in asked:
        answer = await surface.call(DAVE, method, path, **options)
        unknown = await surface.call(DAVE, method, "/api/agent-instances/" + operation() + path, **options)
        assert (answer.status_code, answer.content) == (unknown.status_code, unknown.content) and answer.json() == UNAVAILABLE
    surface._user.system_role = "user"
    # Another place never leads into it.
    for path in ("../../before-upgrade/outputs/report.txt", "before-upgrade/outputs/report.txt"):
        assert (await surface.get(BOB, f"/conversations/{chat}/files/content", path=path)).json()["reason"] == "not-found"
    await surface.ownerless()
    for method, path, options in asked:
        for person in (BOB, ALICE):
            answer = await surface.call(person, method, path, **options)
            assert answer.json()["reason"] in ("ownerless", "unavailable")
            assert person is ALICE or answer.json()["reason"] == "ownerless"


@pytest.mark.asyncio
async def test_a_new_owner_reaches_the_folder_and_the_one_before_no_longer_does(surface):
    await moved_surface(surface)
    await surface.set(owner_id="bob", owner_set_how="hand-over")
    await surface.share(ALICE)
    assert (await surface.get(BOB, "/before-upgrade/files")).status_code == 200 and await view_of(surface, BOB) is True
    answer = await surface.get(ALICE, "/before-upgrade/files")
    assert (answer.status_code, answer.json()["reason"], answer.json()["owner_id"]) == (403, "not-owner", "bob")
    assert await view_of(surface, ALICE) is False


@pytest.mark.asyncio
async def test_no_route_adds_to_the_folder(surface):
    root = await moved_surface(surface)
    before = tree(root / "before-upgrade")
    for path in ("../before-upgrade/new.txt", "before-upgrade/new.txt"):
        await surface.upload(ALICE, path)
    await surface.post(ALICE, "/home/operations", operation_id=operation(), action="rename", path="a.txt", destination="../before-upgrade/a.txt")
    for action, options in (("put", {"content": io.BytesIO(b"x"), "size": 1}), ("mkdir", {}), ("rename", {"destination": "before-upgrade/moved"})):
        source = "library/a.txt" if action == "rename" else "before-upgrade/new"
        with pytest.raises(AgentFileRefusal):
            await surface.agents.agent_files.apply(instance=surface.agent, requester=ALICE, operation_id=operation(), action=action, path=source, **options)
    assert tree(root / "before-upgrade") == before


@pytest.mark.asyncio
async def test_an_interrupted_removal_in_the_folder_is_the_owners_to_accept(surface):
    await moved_surface(surface)
    key = await surface.pending({"action": "remove", "path": "before-upgrade/notes.txt", "tree": True, "on_behalf_of": "alice"})
    (shown,) = (await surface.get(ALICE, "/files/recovery")).json()["operations"]
    assert (shown["place"], shown["path"], shown["action"]) == ("before-upgrade", "before-upgrade/notes.txt", "remove")
    body = {"operation_id": key, "generation": shown["generation"], "acknowledge_uncertain_outcome": True}
    for person in (BOB, CAROL):
        assert (await surface.get(person, "/files/recovery")).json() == {"operations": []}
        assert (await surface.post(person, "/files/recovery", **body)).json()["reason"] == "not-found"
    assert (await surface.post(ALICE, "/files/recovery", **body)).json()["complete"] is True


@pytest.mark.asyncio
async def test_a_paused_synths_folder_opens_and_is_not_changed(surface):
    await moved_surface(surface)
    await surface.set(status="suspended")
    assert (await surface.get(ALICE, "/before-upgrade/files/content", path="notes.txt")).content == b"notes"
    assert (await surface.remove(ALICE, "/before-upgrade/files/remove", "notes.txt")).json()["reason"] == "synth-paused"


@pytest.mark.asyncio
async def test_a_paused_or_ownerless_synths_files_are_moved_too(surface):
    """Its principal resolves for nobody then; the host moves the files."""
    root = await earlier(surface)
    await surface.ownerless()
    await surface.set(status="suspended")
    (paused,) = [instance for instance in await upgrade_move.homes(surface.agents) if instance.id == surface.agent.id]
    assert (await move(surface.agents, paused)).finished
    assert files_of(tree(root)) == moved_layout()


@pytest.mark.asyncio
async def test_a_folder_the_synth_emptied_itself_is_taken_away(surface):
    root = await earlier(surface, {"notes.txt": b"notes"})
    status = await passes(surface)
    (root / "before-upgrade/notes.txt").unlink()
    await passes(surface, status=status)
    assert not (root / "before-upgrade").exists()


# What was presented before


@pytest.mark.asyncio
async def test_a_presented_file_opens_for_the_people_of_its_conversation_and_nobody_else(surface):
    root = await earlier(surface)
    chat, other = await surface.chat(BOB, CAROL), await surface.chat(BOB)
    assert (await move(surface.agents, surface.agent)).finished
    run = await surface.presented(chat, "/mnt/user-data/outputs/report.txt", person=BOB)
    await surface.presented(chat, "/mnt/spaces/home/outputs/deep/er/x.bin", person=BOB)
    forms = {"mnt/user-data/outputs/report.txt": b"report", "mnt/spaces/home/outputs/deep/er/x.bin": b"x"}
    for person in (BOB, CAROL):
        for path, content in forms.items():
            opened = await artifact(surface, person, chat, path)
            assert (opened.status_code, opened.content) == (200, content)
        page = await surface.get(person, f"/api/threads/{chat}/presented-files")
        assert {file["path"]: file["available"] for file in page.json()["files"]} == {"/" + path: True for path in forms}
    # The owner is not in that conversation; he has the folder, not the conversation. Nor
    # does a person without access, nor one who left it: each is answered as for no conversation.
    await join(surface.sf, {"thread_id": chat}, CAROL, left=True)
    for person in (ALICE, CAROL, DAVE):
        for path in forms:
            refused = await artifact(surface, person, chat, path)
            assert (refused.status_code, refused.json()) == (404, UNAVAILABLE), (person, path, refused.text)
        assert (await surface.get(person, f"/api/threads/{chat}/presented-files")).json() == UNAVAILABLE
    await join(surface.sf, {"thread_id": chat}, CAROL)
    # A path no run of that conversation presented, and the same path from another conversation.
    for thread, path in ((chat, "mnt/user-data/outputs/other.txt"), (other, "mnt/user-data/outputs/report.txt"), (chat, "mnt/spaces/home/before-upgrade/outputs/report.txt"), (chat, "mnt/user-data/uploads/given.txt")):
        assert (await artifact(surface, BOB, thread, path)).status_code == 404
    source = {"source_thread_id": chat, "source_run_id": run, "path": "/mnt/user-data/outputs/report.txt"}
    imported = await surface.call(BOB, "POST", f"/conversations/{other}/files/from-conversation", params={"operation_id": operation()}, json={**source, "acknowledge_disclosure": True})
    assert imported.status_code == 201, imported.text
    assert (root / f"conversations/{other}/uploads/report.txt").read_bytes() == b"report"
    refused = await surface.call(BOB, "POST", f"/conversations/{other}/files/from-conversation", params={"operation_id": operation()}, json={**source, "path": "/mnt/user-data/outputs/deep/er/x.bin", "acknowledge_disclosure": True})
    assert refused.status_code == 404
    # What the owner deleted is gone for everybody.
    assert (await surface.remove(ALICE, "/before-upgrade/files/remove", "outputs/report.txt")).status_code == 200
    assert (await artifact(surface, BOB, chat, "mnt/user-data/outputs/report.txt")).status_code == 404
    page = await surface.get(BOB, f"/api/threads/{chat}/presented-files")
    assert [file["available"] for file in page.json()["files"] if file["path"].endswith("report.txt")] == [False]


async def artifact(surface, person, thread, path):
    if not getattr(surface, "artifacts", False):
        surface.app.include_router(artifacts.router)
        surface.artifacts = True
    return await surface.get(person, f"/api/threads/{thread}/artifacts/{path}")


@pytest.mark.asyncio
async def test_a_branch_made_before_the_upgrade_opens_no_file_its_own_runs_did_not_present(surface):
    await earlier(surface)
    original, branch = await surface.chat(BOB), await surface.chat(BOB)
    assert (await move(surface.agents, surface.agent)).finished
    await surface.presented(original, "/mnt/user-data/outputs/report.txt", person=BOB)
    assert (await artifact(surface, BOB, original, "mnt/user-data/outputs/report.txt")).status_code == 200
    assert (await artifact(surface, BOB, branch, "mnt/user-data/outputs/report.txt")).status_code == 404


@pytest.mark.asyncio
async def test_a_conversation_begun_before_the_move_is_told_where_its_files_lie(surface, monkeypatch):
    from deerflow.agent_instances import runtime
    from deerflow.agents.runtime_scope import build_runtime_scope

    await earlier(surface)
    begun = await surface.chat(ALICE)
    await move(surface.agents, surface.agent)
    later = await surface.chat(ALICE)
    said = {}
    for chat in (begun, later):
        execution = await surface.authority.execution(actor=ALICE, thread_id=chat)
        environment = runtime.ExecutionEnvironment(execution)
        environment.earlier_files = await earlier_files.of_conversation(execution)
        environment.provider = object.__new__(runtime.InstanceSandboxProvider)
        environment.provider.__dict__["execution"] = execution
        monkeypatch.setattr(runtime, "current_environment", lambda environment=environment: environment)
        said[chat] = build_runtime_scope(execution=execution).working_directory()
    assert "`/mnt/user-data/outputs/` at `/mnt/spaces/home/before-upgrade/outputs/`" in said[begun]
    assert "`/mnt/user-data/uploads/` at `/mnt/spaces/home/before-upgrade/uploads/`" in said[begun]
    assert "before-upgrade" not in said[later]


# Assignments


@pytest.mark.asyncio
async def test_a_stored_source_is_read_where_it_landed_and_shown_as_the_owners(surface):
    from deerflow.features.resources import StorageFeatureLinkRow

    async with surface.sf.kw["bind"].begin() as connection:
        await connection.run_sync(StorageFeatureLinkRow.__table__.create, checkfirst=True)
    root = await moved_surface(surface)
    home = surface.agent.home_id
    (root / "library/old.txt").write_bytes(b"new")
    personal = await surface.agents.files.create(actor=ALICE, name="Mine", custody=Custody.personal(ALICE), mode=MutationMode.NATIVE)

    def source(path, space=home):
        return {"kind": "space_file", "space_id": space, "path": path, "current_contents": "not_checked"}

    value = {"sources": [source("outputs/report.txt"), source("library/old.txt"), source("outputs/gone.txt"), source("a", personal.id)], "outcome": {"sources": [source("notes.txt")]}}
    shown = await earlier_files.shown(surface.agents, value)
    unavailable = {"kind": "unavailable", "current_contents": "not_checked"}
    assert shown["sources"] == [source("outputs/report.txt") | {"before_upgrade": True}, source("library/old.txt") | {"before_upgrade": False}, unavailable, unavailable]
    assert shown["outcome"]["sources"] == [source("notes.txt") | {"before_upgrade": True}]
    execution = SimpleNamespace(instance=surface.agent, authority=SimpleNamespace(instances=surface.agents))
    told = await earlier_files.told(execution, value)
    assert [item["path"] for item in told["sources"][:3]] == ["before-upgrade/outputs/report.txt", "library/old.txt", "before-upgrade/outputs/gone.txt"]
    assert told["sources"][3] == unavailable
    company = await surface.agents.files.create(actor=ALICE, name="Company files", custody=Custody.company(), mode=MutationMode.NATIVE)
    async with surface.sf.begin() as session:
        session.add(StorageFeatureLinkRow(namespace="hm.company-space", key="company", space_id=company.id))
    external = [source("shared/report.txt", company.id), source("other/report.txt", company.id), source("shared/report.txt", personal.id)]
    assert await earlier_files.told(execution, external) == [external[0], unavailable, unavailable]
    assert await earlier_files.shown(surface.agents, external) == [external[0] | {"before_upgrade": False}, unavailable, unavailable]
    # The stored path itself is what the owner's screen opens in the folder; nobody else opens it.
    assert (await surface.get(ALICE, "/before-upgrade/files/content", path="outputs/report.txt")).content == b"report"
    assert (await surface.get(BOB, "/before-upgrade/files/content", path="outputs/report.txt")).json()["reason"] == "not-owner"


@pytest.mark.asyncio
async def test_the_work_views_mark_what_an_assignment_was_given_before_the_upgrade(surface):
    from app.gateway.routers import agent_work

    await moved_surface(surface)
    work = await surface.assignment()
    async with surface.sf() as session, session.begin():
        row = await session.get(AgentWorkRow, work)
        row.sources = [{"kind": "space_file", "space_id": surface.agent.home_id, "path": path} for path in ("outputs/report.txt", "library/new.txt")]
    surface.app.include_router(agent_work.router)
    async with surface.sf.kw["bind"].begin() as connection:
        for model in (AgentWorkAttemptRow, HumanInputRequestRow, AgentWorkEventRow):
            await connection.run_sync(model.__table__.create, checkfirst=True)
    for person in (ALICE, BOB):
        seen = await surface.get(person, f"/work/{work}")
        assert seen.status_code == 200, seen.text
        assert [(item["path"], item["before_upgrade"]) for item in seen.json()["sources"]] == [("outputs/report.txt", True), ("library/new.txt", False)]
    async with surface.sf() as session:
        assert [item["path"] for item in (await session.get(AgentWorkRow, work)).sources] == ["outputs/report.txt", "library/new.txt"]


@pytest.mark.asyncio
async def test_the_folder_goes_with_the_synth_and_counts_like_every_other_file(surface, instances):
    """It lies in the Home, so the Home's free room and its release cover it."""
    root = await moved_surface(surface)
    assert root in (root / "before-upgrade").parents
    other = await create(surface.agents)
    assert (await upgrade_move.record(surface.agents.files, other.home_id))["entries"] == []
    with pytest.raises(ResidentFilesFull):
        surface.agents.files.quota.return_value = {"available_bytes": 0, "available_inodes": 1000}
        await require_free_room(surface.agents.files, surface.agent)
