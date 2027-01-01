"""Save to library: a participant's button, the synth's tool and the owner's save of earlier files.

Each is one host save: a copy of its own under a free name, with who saved it,
when and from where recorded only once the copy is confirmed.
"""

from types import SimpleNamespace

import pytest
import pytest_asyncio
from _storage_spaces_test_support import ALICE, BOB, operation
from _synth_files_test_support import CAROL, DAVE, UNAVAILABLE, make_surface
from test_agent_instances import instances as instances

from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY


@pytest_asyncio.fixture
async def surface(instances, monkeypatch):
    return await make_surface(instances, monkeypatch)


async def save(surface, person, place, path, **extra):
    return await surface.post(person, f"{place}/files/save-to-library", operation_id=operation(), path=path, **extra)


async def library_file(surface, name):
    return ((await surface.root()) / "library" / name).read_bytes()


@pytest.mark.asyncio
async def test_saved_source_is_not_replaced_when_a_receipt_is_reused(surface):
    from _synth_files_test_support import SpaceBackingRow
    from sqlalchemy import select
    from test_result_history import event, result

    from deerflow.runtime.result_history import History, bind
    from deerflow.sandbox import file_material as files
    from deerflow.spaces.incarnations import BoundVolume

    chat = await surface.chat(BOB)
    path = f"conversations/{chat}/outputs/note"
    target = await surface.put(path, b"note")
    async with surface.sf() as session:
        binding = await session.scalar(select(SpaceBackingRow).where(SpaceBackingRow.space_id == surface.agent.home_id))
    volume = BoundVolume(await surface.volume(), binding.backing_handle)
    history = History("original")
    history.receive(result(1), (event(1),))
    _, runtime, *_ = await tool_run(surface, BOB, chat)
    for current in (history, History("replacement")):
        with bind(chat, current), files.writing(files.on_volume(volume, path), "note"):
            target.write_bytes(b"note")
        saved = await call_tool(runtime, "/mnt/user-data/outputs/note")
        assert saved.artifact == {"library_path": "note"}
        dest = files.on_volume(volume, "library/note")
        assert files.lookup(dest, files.before(dest), b"note").reads == history.reads


@pytest.mark.asyncio
async def test_a_participant_saves_an_independent_copy_that_outlives_the_working_file_and_its_conversation(surface):
    chat = await surface.chat(BOB)
    working = await surface.put(f"conversations/{chat}/outputs/report.txt", b"report")
    answer = await save(surface, BOB, f"/conversations/{chat}", "outputs/report.txt")
    assert answer.status_code == 201, answer.text
    body = answer.json()
    assert (body["library_path"], body["saved_by"]) == ("report.txt", "bob") and body["saved_at"]
    assert (await surface.entries())["report.txt"] == ("bob", "conversation", chat)
    # The same bytes again take a name of their own: each save is its own copy.
    again = await save(surface, BOB, f"/conversations/{chat}", "outputs/report.txt")
    assert again.json()["library_path"] == "report (2).txt"
    named = await save(surface, BOB, f"/conversations/{chat}", "outputs/report.txt", library_path="plans/final.txt")
    assert named.json()["library_path"] == "plans/final.txt"
    working.unlink()
    (await surface.root() / "conversations" / chat / "outputs").rmdir()
    assert await library_file(surface, "report.txt") == b"report"
    assert await library_file(surface, "plans/final.txt") == b"report"


@pytest.mark.asyncio
async def test_only_a_participant_saves_from_a_conversation_and_never_from_outside_its_folder(surface):
    chat = await surface.chat(BOB)
    await surface.put(f"conversations/{chat}/outputs/report.txt", b"report")
    await surface.put("conversations/other/outputs/secret.txt", b"secret")
    for person in (CAROL, DAVE, ALICE):
        refused = await save(surface, person, f"/conversations/{chat}", "outputs/report.txt")
        assert (refused.status_code, refused.json()) == (404, UNAVAILABLE), person
    for path in ("../other/outputs/secret.txt", "/mnt/spaces/home/conversations/other/outputs/secret.txt"):
        refused = await save(surface, BOB, f"/conversations/{chat}", path)
        assert refused.json()["reason"] in ("not-in-folder", "invalid-name"), refused.text
    missing = await save(surface, BOB, f"/conversations/{chat}", "outputs/missing.txt")
    assert (missing.status_code, missing.json()["reason"]) == (404, "not-found")
    assert await surface.entries() == {}


@pytest.mark.asyncio
async def test_anyone_with_access_saves_from_an_assignment(surface):
    work = await surface.assignment()
    await surface.put(f"assignments/{work}/outputs/summary.md", b"summary")
    answer = await save(surface, CAROL, f"/work/{work}", "outputs/summary.md")
    assert answer.status_code == 201, answer.text
    assert (await surface.entries())["summary.md"] == ("carol", "assignment", work)
    assert (await save(surface, DAVE, f"/work/{work}", "outputs/summary.md")).json() == UNAVAILABLE


@pytest.mark.asyncio
async def test_a_paused_synth_saves_nothing(surface):
    chat = await surface.chat(BOB)
    await surface.put(f"conversations/{chat}/outputs/report.txt", b"report")
    await surface.set(status="suspended")
    refused = await save(surface, BOB, f"/conversations/{chat}", "outputs/report.txt")
    assert (refused.status_code, refused.json()["reason"]) == (409, "synth-paused")
    assert await surface.entries() == {}


@pytest.mark.asyncio
async def test_the_owner_saves_an_earlier_file_and_a_whole_folder_and_keeps_the_originals(surface):
    root = await surface.root()
    await surface.put("before-upgrade/outputs/report.txt", b"report")
    await surface.put("before-upgrade/notes/a.txt", b"a")
    await surface.put("before-upgrade/notes/deep/b.txt", b"b")
    one = await save(surface, ALICE, "/before-upgrade", "outputs/report.txt")
    assert one.status_code == 201, one.text
    assert (one.json()["library_path"], one.json()["saved_by"]) == ("report.txt", "alice")
    whole = await save(surface, ALICE, "/before-upgrade", "notes", library_path="kept/notes")
    assert whole.status_code == 201, whole.text
    assert whole.json()["library_path"] == "kept/notes"
    assert (root / "library/kept/notes/deep/b.txt").read_bytes() == b"b"
    assert (root / "before-upgrade/notes/deep/b.txt").read_bytes() == b"b" and (root / "before-upgrade/outputs/report.txt").exists()
    entries = await surface.entries()
    assert entries["report.txt"] == ("alice", "before-upgrade", None) and entries["kept/notes"] == ("alice", "before-upgrade", None)
    # The folder's one record covers what is in it.
    listing = await surface.get(BOB, f"/api/file-browser/v1/agents/{surface.agent.id}/folder", path="kept/notes/deep")
    (entry,) = listing.json()["entries"] if "entries" in listing.json() else listing.json()["files"]
    assert (entry["saved_by"], entry["source_kind"]) == ("alice", "before-upgrade")
    refused = await save(surface, BOB, "/before-upgrade", "outputs/report.txt")
    assert (refused.status_code, refused.json()["reason"]) == (403, "not-owner")
    assert (await save(surface, DAVE, "/before-upgrade", "outputs/report.txt")).json() == UNAVAILABLE


# The synth's own tool


async def tool_run(surface, person, thread, *, helper=False):
    from deerflow.agent_instances.runtime import InstanceSandboxProvider, execution_scope

    execution = await surface.authority.execution(actor=person, thread_id=thread)
    context = {AGENT_EXECUTION_CONTEXT_KEY: execution, "thread_id": thread}
    if helper:
        # What the helper executor puts in a helper's context.
        context["sandbox_command_scope_id"] = "helper-lease"
    return execution, SimpleNamespace(context=context, tool_call_id="call-" + operation()[:8], state={}), execution_scope, InstanceSandboxProvider


async def call_tool(runtime, path, library_path=None):
    from deerflow.agent_instances.chat_tools import save_to_library

    return await save_to_library.coroutine(path=path, runtime=runtime, library_path=library_path)


@pytest.mark.asyncio
async def test_the_synth_saves_a_file_of_its_folder_for_its_requester_with_a_typed_name(surface):
    chat = await surface.chat(BOB)
    await surface.put(f"conversations/{chat}/outputs/chart.png", b"png")
    execution, runtime, *_ = await tool_run(surface, BOB, chat)
    message = await call_tool(runtime, "/mnt/user-data/outputs/chart.png")
    assert message.status != "error", message.content
    assert message.artifact == {"library_path": "chart.png"}
    assert message.content == f"Saved to the library as /mnt/spaces/home/library/chart.png. Everyone {surface.agent.name} is shared with can now open it."
    assert (await surface.entries())["chart.png"] == ("bob", "conversation", chat)
    # A retry of the same call is the same save.
    assert (await call_tool(runtime, "/mnt/user-data/outputs/chart.png")).artifact == {"library_path": "chart.png"}
    # The real path of the same file is the same file; a clash takes a number.
    runtime.tool_call_id = "another-call"
    second = await call_tool(runtime, f"/mnt/spaces/home/conversations/{chat}/outputs/chart.png")
    assert second.artifact == {"library_path": "chart (2).png"}
    assert len(await surface.entries()) == 2


@pytest.mark.asyncio
async def test_a_call_identifier_that_another_save_already_used_gets_a_plain_refusal(surface):
    """Some providers number the calls of every reply from the start, so a second reply can reuse the first one's."""
    chat = await surface.chat(BOB)
    await surface.put(f"conversations/{chat}/outputs/a.txt", b"a")
    await surface.put(f"conversations/{chat}/outputs/b.txt", b"b")
    _, runtime, *_ = await tool_run(surface, BOB, chat)
    runtime.tool_call_id = "call_0"
    assert (await call_tool(runtime, "/mnt/user-data/outputs/a.txt")).artifact == {"library_path": "a.txt"}
    refused = await call_tool(runtime, "/mnt/user-data/outputs/b.txt")
    assert refused.status == "error" and not refused.artifact and refused.content.startswith("Error: ")
    assert set(await surface.entries()) == {"a.txt"}
    # The same call again is still the same save, and a call of its own saves.
    assert (await call_tool(runtime, "/mnt/user-data/outputs/a.txt")).artifact == {"library_path": "a.txt"}
    runtime.tool_call_id = "call_1"
    assert (await call_tool(runtime, "/mnt/user-data/outputs/b.txt")).artifact == {"library_path": "b.txt"}


@pytest.mark.asyncio
async def test_the_tool_refuses_a_helper_and_anything_outside_the_runs_folder(surface):
    chat, other = await surface.chat(BOB), await surface.chat(BOB)
    await surface.put(f"conversations/{chat}/outputs/a.txt", b"a")
    await surface.put(f"conversations/{other}/outputs/b.txt", b"b")
    await surface.put("before-upgrade/outputs/c.txt", b"c")
    _, helper, *_ = await tool_run(surface, BOB, chat, helper=True)
    refused = await call_tool(helper, "/mnt/user-data/outputs/a.txt")
    assert refused.status == "error" and "not a helper" in refused.content and not refused.artifact
    _, runtime, *_ = await tool_run(surface, BOB, chat)
    for path in (f"/mnt/spaces/home/conversations/{other}/outputs/b.txt", "/mnt/spaces/home/before-upgrade/outputs/c.txt", "/mnt/user-data/outputs/../../x", "/mnt/user-data/shared/x"):
        refused = await call_tool(runtime, path)
        assert refused.status == "error" and "Only files in this conversation's folder" in refused.content and not refused.artifact, path
    missing = await call_tool(runtime, "/mnt/user-data/outputs/missing.txt")
    assert missing.status == "error" and not missing.artifact
    assert await surface.entries() == {}


@pytest.mark.asyncio
async def test_an_attempt_saves_from_its_assignments_folder(surface):
    from dataclasses import replace

    chat = await surface.chat(BOB)
    work = await surface.assignment()
    await surface.put(f"assignments/{work}/outputs/r.md", b"r")
    execution, runtime, *_ = await tool_run(surface, BOB, chat)

    class Attempt:
        work_id = work

    runtime.context[AGENT_EXECUTION_CONTEXT_KEY] = replace(execution, work=Attempt())
    message = await call_tool(runtime, "/mnt/user-data/outputs/r.md")
    assert message.artifact == {"library_path": "r.md"}, message.content
    assert (await surface.entries())["r.md"] == ("bob", "assignment", work)
