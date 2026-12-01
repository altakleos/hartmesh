"""Direct Space exports keep the recipient's current instance and file grants."""

import asyncio
import threading
from datetime import UTC, datetime

import pytest
import pytest_asyncio
from _telegram_repository_test_support import db as db
from sqlalchemy import select, update
from test_telegram_instance_file_admission import file_admission as file_admission
from test_telegram_instance_publication import publication as publication

from deerflow.agent_instances.contract import AgentDenied
from deerflow.persistence.spaces.files import SpaceBackingRow
from deerflow.runtime.events.store.memory import MemoryRunEventStore
from deerflow.spaces import upgrade_record
from deerflow.spaces.contract import SpaceDenied, SpaceNotFound
from deerflow.spaces.filesystem import ConfinedFilesystem, FileTooLarge, UnsafeSpacePath
from deerflow.spaces.service import SpaceOperationPending

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def exports(file_admission, monkeypatch):
    from uuid import uuid4

    e = file_admission
    e.http_app.state.storage_spaces = e.files
    view = await e.file_service.get(actor=e.actor, instance_id=e.link.agent_ref)
    home = await e.files.registry.get(actor=view.principal, space_id=e.home.id)
    # The conversation's own folder, where its runs work and present.
    folder = f"conversations/{e.thread_id}/outputs"
    for path in (f"conversations/{e.thread_id}", folder):
        await e.files.mkdir(actor=view.principal, space_id=home.id, expected_generation=home.generation, operation_id=uuid4().hex, path=path)
    e.stored, e.folder = f"{folder}/result.txt", folder
    e.result = "/mnt/spaces/home/" + e.stored
    await e.files.write(actor=view.principal, space_id=home.id, expected_generation=home.generation, operation_id=uuid4().hex, path=e.stored, content=b"result", create=True)
    e.http_app.state.run_event_store = e.events = MemoryRunEventStore()

    async def present(*names, thread_id=None):
        """A finished run of the conversation presented these files."""
        paths = [f"/mnt/spaces/home/{folder}/{name}" for name in names]
        await e.events.put(thread_id=thread_id or e.thread_id, run_id=uuid4().hex, event_type="run.delivery", category="outputs", content={"presented_files": paths})

    e.present = present
    await present("result.txt")
    e.export_calls, e.native_reads = [], []
    original, read = e.files.export_file, ConfinedFilesystem.read_bytes

    async def exported(**kwargs):
        e.export_calls.append((kwargs["actor"], kwargs["space_id"], kwargs["path"], kwargs["max_bytes"]))
        return await original(**kwargs)

    def reading(filesystem, path, **kwargs):
        e.native_reads.append(path)
        return read(filesystem, path, **kwargs)

    async def no_execution(*args, **kwargs):
        raise AssertionError("File export must not require execution readiness or a workspace")

    monkeypatch.setattr(e.files, "export_file", exported)
    monkeypatch.setattr(ConfinedFilesystem, "read_bytes", reading)
    monkeypatch.setattr("app.gateway.storage_spaces.require_execution", no_execution)
    return e


async def test_exports_as_the_human_without_execution_or_workspace(exports):
    from app.telegram_bots.instance_file_exports import prepare_file_export

    e = exports
    access = await prepare_file_export(e.live.authority, e.link, current=lambda: e.active[0])
    assert await access.read(e.result, thread_id=e.thread_id, max_bytes=20) == b"result"
    assert [(call[0].subject_id, *call[1:]) for call in e.export_calls] == [(e.actor.subject_id, e.home.id, e.stored, 20)]
    assert e.export_calls[0][0].space_id == e.home.id
    assert e.native_reads == [e.stored]
    # An old form that no run of this conversation presented opens nothing, whoever asks and whatever lies there.
    for path in ("/mnt/user-data/outputs/other.txt", "/mnt/spaces/home/outputs/other.txt"):
        with pytest.raises(FileNotFoundError):
            await access.read(path, thread_id=e.thread_id, max_bytes=20)
    # Nor does a file of another conversation's folder.
    with pytest.raises(ValueError):
        await access.read("/mnt/spaces/home/conversations/another/outputs/result.txt", thread_id=e.thread_id, max_bytes=20)
    assert e.native_reads == [e.stored]


async def test_an_old_presented_form_opens_nothing_once_runs_work_in_their_own_folders(exports):
    """The Home's own outputs are no conversation's: an old form is read only where the move put it."""
    from uuid import uuid4

    from app.telegram_bots.instance_file_exports import prepare_file_export

    e = exports
    view = await e.file_service.get(actor=e.actor, instance_id=e.link.agent_ref)
    home = await e.files.registry.get(actor=view.principal, space_id=e.home.id)
    await e.files.mkdir(actor=view.principal, space_id=home.id, expected_generation=home.generation, operation_id=uuid4().hex, path="outputs")
    await e.files.write(actor=view.principal, space_id=home.id, expected_generation=home.generation, operation_id=uuid4().hex, path="outputs/result.txt", content=b"stray", create=True)
    old = "/mnt/user-data/outputs/result.txt"
    await e.events.put(thread_id=e.thread_id, run_id=uuid4().hex, event_type="run.delivery", category="outputs", content={"presented_files": [old]})
    access = await prepare_file_export(e.live.authority, e.link, current=lambda: e.active[0])
    with pytest.raises(FileNotFoundError):
        await access.read(old, thread_id=e.thread_id, max_bytes=20)
    assert e.native_reads == []


async def test_a_conversation_begun_before_the_move_is_sent_its_file_from_where_it_landed(exports):
    from uuid import uuid4

    from app.telegram_bots.instance_file_exports import prepare_file_export

    e = exports
    view = await e.file_service.get(actor=e.actor, instance_id=e.link.agent_ref)
    home = await e.files.registry.get(actor=view.principal, space_id=e.home.id)
    for folder in ("before-upgrade", "before-upgrade/outputs"):
        await e.files.mkdir(actor=view.principal, space_id=home.id, expected_generation=home.generation, operation_id=uuid4().hex, path=folder)
    await e.files.write(actor=view.principal, space_id=home.id, expected_generation=home.generation, operation_id=uuid4().hex, path="before-upgrade/outputs/result.txt", content=b"earlier", create=True)
    # A run of the conversation presented the file before the upgrade, which moved the Home's outputs.
    e.files.moved_homes[home.id] = upgrade_record.complete() | {"entries": ["outputs"], "landed": upgrade_record.landed(["outputs"])}
    await e.events.put(thread_id=e.thread_id, run_id=uuid4().hex, event_type="run.delivery", category="outputs", content={"presented_files": ["/mnt/user-data/outputs/result.txt"]})
    access = await prepare_file_export(e.live.authority, e.link, current=lambda: e.active[0])
    assert await access.read("/mnt/user-data/outputs/result.txt", thread_id=e.thread_id, max_bytes=20) == b"earlier"
    assert e.native_reads == ["before-upgrade/outputs/result.txt"]
    with pytest.raises(FileNotFoundError):
        await access.read("/mnt/user-data/outputs/other.txt", thread_id=e.thread_id, max_bytes=20)


async def test_nothing_is_sent_while_the_earlier_files_are_being_moved(exports):
    from app.telegram_bots.instance_file_exports import prepare_file_export

    e = exports
    access = await prepare_file_export(e.live.authority, e.link, current=lambda: e.active[0])
    e.files.moved_homes.clear()
    for path in ("/mnt/user-data/outputs/result.txt", f"/mnt/spaces/home/conversations/{e.thread_id}/outputs/a.txt", "/mnt/spaces/home/library/plan.txt"):
        # The sender tries again, as it does while any change of these files is pending.
        with pytest.raises(SpaceOperationPending):
            await access.read(path, thread_id=e.thread_id, max_bytes=20)
    assert not e.native_reads


async def test_a_file_is_sent_only_from_the_conversation_that_showed_it_the_library_or_an_assignment(exports):
    """The person meets the read rule of the conversation; a link or another folder is never followed or sent."""
    from app.telegram_bots.instance_file_exports import prepare_file_export
    from deerflow.persistence.agent_instances.model import AgentConversationParticipantRow

    e = exports
    async with e.db.sessions() as reader:
        slot = await reader.scalar(select(SpaceBackingRow.slot_id).where(SpaceBackingRow.space_id == e.home.id))
    root = e.files.catalog.verified[slot].data_path
    shown = {f"conversations/{e.thread_id}/outputs/a.txt": b"own", "library/plan.txt": b"plan", "assignments/w/outputs/r.txt": b"result", "conversations/other/outputs/b.txt": b"other"}
    for path, content in shown.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_bytes(content)
    (root / f"conversations/{e.thread_id}/outputs/link.txt").symlink_to("../../other/outputs/b.txt")
    access = await prepare_file_export(e.live.authority, e.link, current=lambda: e.active[0])
    for path, content in list(shown.items())[:3]:
        assert await access.read("/mnt/spaces/home/" + path, thread_id=e.thread_id, max_bytes=20) == content
    with pytest.raises(UnsafeSpacePath):
        await access.read(f"/mnt/spaces/home/conversations/{e.thread_id}/outputs/link.txt", thread_id=e.thread_id, max_bytes=20)
    for path in ("conversations/other/outputs/b.txt", "uploads/a.txt", "before-upgrade/outputs/a.txt", f"conversations/{e.thread_id}/../other/outputs/b.txt", ".agent-skill-packages/x"):
        with pytest.raises(ValueError, match="instance-output-path-unavailable"):
            await access.read("/mnt/spaces/home/" + path, thread_id=e.thread_id, max_bytes=20)
    async with e.db.sessions.begin() as writer:
        (await writer.get(AgentConversationParticipantRow, (e.thread_id, e.link.owner_user_id))).left_at = datetime.now(UTC)
    with pytest.raises(AgentDenied):
        await access.read("/mnt/spaces/home/library/plan.txt", thread_id=e.thread_id, max_bytes=20)


async def test_a_paused_synths_file_is_still_sent_to_the_person_of_its_conversation(exports):
    from app.telegram_bots.instance_file_exports import prepare_file_export
    from deerflow.persistence.agent_instances.model import AgentConversationParticipantRow, AgentInstanceRow

    e = exports
    async with e.db.sessions.begin() as writer:
        (await writer.get(AgentInstanceRow, e.link.agent_ref)).status = "suspended"
    access = await prepare_file_export(e.live.authority, e.link, current=lambda: e.active[0])
    assert await access.read(e.result, thread_id=e.thread_id, max_bytes=20) == b"result"

    async with e.db.sessions.begin() as writer:
        participant = await writer.get(AgentConversationParticipantRow, (e.thread_id, e.link.owner_user_id))
        participant.left_at = datetime.now(UTC)
    with pytest.raises(AgentDenied):
        await access.authorize(thread_id=e.thread_id)
    with pytest.raises(AgentDenied):
        await access.read(e.result, thread_id=e.thread_id, max_bytes=20)
    assert e.native_reads == [e.stored]


@pytest.mark.parametrize("change", ["access", "home"])
async def test_missing_access_or_closed_home_never_reads_bytes(exports, change):
    from app.telegram_bots.instance_file_exports import prepare_file_export
    from deerflow.persistence.spaces.model import SpaceRow

    e = exports
    async with e.db.sessions.begin() as writer:
        if change == "access":
            await writer.execute(e.db.access_lost())
        else:
            (await writer.get(SpaceRow, e.home.id)).status = "deleted"
    with pytest.raises((AgentDenied, SpaceDenied, SpaceNotFound)):
        access = await prepare_file_export(e.live.authority, e.link, current=lambda: e.active[0])
        await access.read(e.result, thread_id=e.thread_id, max_bytes=20)
    assert not e.native_reads


async def test_actual_confined_read_enforces_export_ceiling(exports):
    from app.telegram_bots.instance_file_exports import prepare_file_export

    e = exports
    access = await prepare_file_export(e.live.authority, e.link, current=lambda: e.active[0])
    with pytest.raises(FileTooLarge):
        await access.read(e.result, thread_id=e.thread_id, max_bytes=3)
    assert [call[1:] for call in e.export_calls] == [(e.home.id, e.stored, 3)]


async def test_inspect_lost_after_volume_validation_prevents_native_read(exports, monkeypatch):
    from app.telegram_bots.instance_file_exports import prepare_file_export

    e = exports
    access = await prepare_file_export(e.live.authority, e.link, current=lambda: e.active[0])
    volume = e.files._volume

    async def validated(session, row):
        result = await volume(session, row)
        await session.execute(e.db.access_lost())
        return result

    monkeypatch.setattr(e.files, "_volume", validated)
    with pytest.raises((AgentDenied, SpaceDenied)):
        await access.read(e.result, thread_id=e.thread_id, max_bytes=20)
    assert not e.native_reads


async def test_inspect_lost_after_native_read_discards_result(exports, monkeypatch):
    from app.telegram_bots.instance_file_exports import prepare_file_export
    from deerflow.spaces import service

    e = exports
    access = await prepare_file_export(e.live.authority, e.link, current=lambda: e.active[0])
    original, snapshots = service.run_file_io, []
    admit = access._admit

    async def observed(self, writer, rows, **options):
        snapshots.append(writer)
        await admit(writer, rows, **options)

    async def reading(call, *args, **kwargs):
        result = await original(call, *args, **kwargs)
        if call == e.files._io:
            await snapshots[-1].execute(e.db.access_lost())
        return result

    monkeypatch.setattr(type(access), "_admit", observed)
    monkeypatch.setattr(service, "run_file_io", reading)
    with pytest.raises((AgentDenied, SpaceDenied)):
        await access.read(e.result, thread_id=e.thread_id, max_bytes=20)
    assert e.native_reads == [e.stored]


@pytest.mark.parametrize("change", ["access", "binding", "disabled", "home_generation"])
async def test_final_authorization_uses_one_current_joined_snapshot(exports, change):
    from datetime import UTC, datetime

    from sqlalchemy import event, insert

    from app.telegram_bots.authority import AccessOff
    from app.telegram_bots.instance_file_exports import prepare_file_export
    from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER
    from deerflow.persistence.spaces.model import SpaceRow
    from deerflow.persistence.telegram_bots.model import TelegramBotLinkRow
    from deerflow.persistence.user.access import DisabledIdentityRow

    e = exports
    access = await prepare_file_export(e.live.authority, e.link, current=lambda: e.active[0])
    changed = []

    def withdraw(connection, cursor, statement, parameters, context, many):
        if "FROM telegram_bot_links JOIN agent_instances" not in statement or changed:
            return
        changed.append(True)
        if change == "access":
            connection.execute(e.db.access_lost())
        elif change == "binding":
            connection.execute(update(TelegramBotLinkRow).values(binding_generation=TelegramBotLinkRow.binding_generation + 1))
        elif change == "disabled":
            connection.execute(insert(DisabledIdentityRow).values(issuer=LOCAL_ACCOUNT_ISSUER, subject=e.link.owner_user_id, disabled_at=datetime.now(UTC)))
        else:
            connection.execute(update(SpaceRow).where(SpaceRow.id == e.home.id).values(generation=SpaceRow.generation + 1))

    event.listen(e.db.engine.sync_engine, "before_cursor_execute", withdraw)
    try:
        with pytest.raises((AgentDenied, SpaceDenied, AccessOff)):
            await access.authorize(thread_id=e.thread_id)
        assert changed == [True] and not e.native_reads
    finally:
        event.remove(e.db.engine.sync_engine, "before_cursor_execute", withdraw)


async def test_repeated_cancellation_drains_native_export(exports, monkeypatch):
    from app.telegram_bots.instance_file_exports import prepare_file_export

    e = exports
    access = await prepare_file_export(e.live.authority, e.link, current=lambda: e.active[0])
    entered, release = asyncio.Event(), threading.Event()
    loop, original = asyncio.get_running_loop(), ConfinedFilesystem.read_bytes

    def read(filesystem, *args, **kwargs):
        loop.call_soon_threadsafe(entered.set)
        assert release.wait(10)
        return original(filesystem, *args, **kwargs)

    monkeypatch.setattr(ConfinedFilesystem, "read_bytes", read)
    task = asyncio.create_task(access.read(e.result, thread_id=e.thread_id, max_bytes=20))
    try:
        await asyncio.wait_for(entered.wait(), 5)
        task.cancel()
        await asyncio.sleep(0)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert e.native_reads == [e.stored]
    finally:
        release.set()
        await asyncio.gather(task, return_exceptions=True)


async def test_repeated_cancellation_retains_authorization_writer(exports, monkeypatch):
    from app.telegram_bots.instance_file_exports import prepare_file_export

    e = exports
    access = await prepare_file_export(e.live.authority, e.link, current=lambda: e.active[0])
    entered, release, completed = asyncio.Event(), asyncio.Event(), []
    original = type(access)._admit

    async def admitted(self, writer, rows, **options):
        await original(self, writer, rows, **options)
        entered.set()
        await release.wait()
        assert writer.in_transaction() and writer.is_active
        completed.append(True)

    monkeypatch.setattr(type(access), "_admit", admitted)
    task = asyncio.create_task(access.authorize(thread_id=e.thread_id))
    try:
        await asyncio.wait_for(entered.wait(), 5)
        task.cancel()
        await asyncio.sleep(0)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done() and not completed
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert completed == [True] and not e.native_reads
    finally:
        release.set()
        await asyncio.gather(task, return_exceptions=True)
