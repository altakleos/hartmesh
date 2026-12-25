"""People reach a synth's files only through routes that check the place they name."""

import hashlib
import json
from contextlib import AsyncExitStack

import pytest
import pytest_asyncio
from _storage_spaces_test_support import ALICE, BOB, operation
from _synth_files_test_support import CAROL, DAVE, UNAVAILABLE, make_surface
from deerflow_extension_api import ExtensionRuntimeDeps
from sqlalchemy import select
from test_agent_conversations import join
from test_agent_instances import create, definition
from test_agent_instances import instances as instances

from deerflow.agent_instances.contract import Refusal
from deerflow.agent_instances.work import AgentWork
from deerflow.extensions.loader import load_extensions
from deerflow.features.plugins import with_default_features
from deerflow.features.resources import StorageFeatureLinkRow
from deerflow.persistence.spaces.files import SpaceBackingRow, SpaceFileOperationRow
from deerflow.persistence.spaces.model import SpaceGrantRow, SpaceRow
from deerflow.spaces.contract import Custody, MutationMode, Permission, SpaceDenied
from deerflow.spaces.facade import HostStorageProvider
from deerflow.spaces.service import SpaceOperationPending


@pytest_asyncio.fixture
async def surface(instances, monkeypatch):
    return await make_surface(instances, monkeypatch)


def names(response):
    assert response.status_code == 200, response.text
    return {entry["path"] for entry in response.json()["files"]}


@pytest.mark.asyncio
async def test_file_writes_require_agent_write_permission(surface, monkeypatch):
    from unittest.mock import AsyncMock

    monkeypatch.setattr("app.gateway.auth_middleware.resolve_route_permissions", AsyncMock(return_value=["agents:read", "threads:read", "threads:write"]))
    thread = await surface.chat(ALICE)
    for path in (
        f"/conversations/{thread}/files/remove",
        f"/conversations/{thread}/files/from-library",
        f"/conversations/{thread}/files/save-to-library",
        f"/work/{thread}/files/save-to-library",
    ):
        answer = await surface.post(ALICE, path, operation_id=operation(), path="sample.txt")
        assert answer.status_code == 403, (path, answer.text)
    for path, body in (
        ("/conversations", {"creation_id": operation()}),
        (f"/conversations/{thread}/participants", {"user_id": "bob"}),
        (f"/conversations/{thread}/participants/leave", {}),
    ):
        assert (await surface.post(ALICE, path, **body)).status_code == 403
    assert (await surface.attach(ALICE, thread)).status_code == 403
    imported = await surface.call(ALICE, "POST", f"/conversations/{thread}/files/from-conversation", params={"operation_id": operation()}, json={"source_thread_id": thread, "source_run_id": "answer", "path": "sample.txt"})
    assert imported.status_code == 403


# The generic Space routes


SPACE_REQUESTS = {
    ("GET", "/api/spaces/{id}"): {},
    ("GET", "/api/spaces/{id}/recovery"): {},
    ("POST", "/api/spaces/{id}/recovery"): {"json": {"operation_id": "0" * 32, "generation": 1, "acknowledge_uncertain_outcome": True}},
    ("GET", "/api/spaces/{id}/recovery/{operation}"): {"params": {"generation": 1}},
    ("POST", "/api/spaces/{id}/lifecycle"): {"json": {"operation_id": "0" * 32, "generation": 1, "action": "backup"}},
    ("POST", "/api/spaces/{id}/attachments/retire"): {"json": {"generation": 1, "attachment_ids": ["0" * 32]}},
    ("PATCH", "/api/spaces/{id}"): {"json": {"name": "Mine", "generation": 1}},
    ("PUT", "/api/spaces/{id}/grants"): {"json": {"subject_kind": "human", "subject_id": "dave", "permissions": 1, "generation": 1, "acknowledge_existing_data": True}},
    ("GET", "/api/spaces/{id}/files"): {},
    ("GET", "/api/spaces/{id}/text"): {"params": {"path": "library/a.txt"}},
    ("GET", "/api/spaces/{id}/content"): {"params": {"path": "library/a.txt"}},
    ("PUT", "/api/spaces/{id}/content"): {"params": {"path": "library/b.txt", "generation": 1, "operation_id": "0" * 32, "create": True}, "content": b"b"},
    ("POST", "/api/spaces/{id}/files"): {"json": {"operation_id": "0" * 32, "generation": 1, "action": "remove", "path": "library/a.txt"}},
    ("POST", "/api/spaces/{id}/import"): {
        "json": {"operation_id": "0" * 32, "source_id": "{other}", "source_generation": 1, "destination_generation": 1, "source_path": "a", "destination_path": "b"},
    },
}


def test_every_generic_space_route_is_asked_below():
    from app.gateway.routers import spaces

    routes = {(method, route.path.replace("{space_id}", "{id}").replace("{operation_id}", "{operation}")) for route in spaces.router.routes for method in route.methods if "{space_id}" in route.path}
    assert routes == set(SPACE_REQUESTS)


@pytest.mark.asyncio
@pytest.mark.parametrize("request_", SPACE_REQUESTS, ids=lambda value: f"{value[0]} {value[1]}")
async def test_a_grant_on_a_home_opens_nothing_through_the_generic_space_routes(surface, request_):
    """Byte for byte the answer of an unknown Space, for the owner and for a person a stray row names."""
    await surface.put("library/a.txt")
    async with surface.sf() as session, session.begin():
        for person in (ALICE, BOB, DAVE):
            session.add(SpaceGrantRow(space_id=surface.agent.home_id, principal_kind="human", subject_id=person.subject_id, permissions=27))
    method, path = request_
    other = await surface.agents.files.create(actor=ALICE, name="Other", custody=_personal(ALICE), mode=_native())
    for person in (ALICE, BOB, DAVE):
        answers = []
        for space in (surface.agent.home_id, operation()):
            options = json.loads(json.dumps(SPACE_REQUESTS[request_], default=lambda value: value.decode()).replace("{other}", other.id))
            answers.append(await surface.call(person, method, path.format(id=space, operation="0" * 32), **options))
        assert answers[0].status_code == 404, answers[0].text
        assert (answers[0].status_code, answers[0].content) == (answers[1].status_code, answers[1].content)


def _personal(person):
    return Custody.personal(person)


def _native():
    return MutationMode.NATIVE


@pytest.mark.asyncio
async def test_a_home_is_on_no_persons_list_of_spaces_and_is_no_source_of_a_copy(surface):
    await surface.put("library/a.txt")
    async with surface.sf() as session, session.begin():
        session.add(SpaceGrantRow(space_id=surface.agent.home_id, principal_kind="human", subject_id="alice", permissions=27))
    mine = await surface.agents.files.create(actor=ALICE, name="Mine", custody=_personal(ALICE), mode=_native())
    listed = await surface.get(ALICE, "/api/spaces")
    assert [space["id"] for space in listed.json()["spaces"]] == [mine.id]
    copied = await surface.call(
        ALICE,
        "POST",
        f"/api/spaces/{mine.id}/import",
        json={"operation_id": operation(), "source_id": surface.agent.home_id, "source_generation": 1, "destination_generation": 1, "source_path": "library/a.txt", "destination_path": "a.txt", "acknowledge_disclosure": True},
    )
    assert copied.status_code == 404
    with pytest.raises(SpaceDenied):
        await surface.agents.files.read(actor=ALICE, space_id=surface.agent.home_id, path="library/a.txt", max_bytes=100)


# The library


@pytest.mark.asyncio
async def test_everyone_with_access_reads_the_library_and_only_the_owner_writes_it(surface):
    saved = await surface.upload(ALICE, "plans/../plan.txt")
    assert saved.status_code == 400 and saved.json()["reason"] == "invalid-name"
    saved = await surface.upload(ALICE, "plan.txt", b"plan")
    assert saved.status_code == 200 and saved.json()["path"] == "plan.txt"
    assert ((await surface.root()) / "library/plan.txt").read_bytes() == b"plan"
    browser = f"/api/file-browser/v1/agents/{surface.agent.id}"
    for person in (ALICE, BOB):
        (entry,) = (await surface.get(person, browser + "/folder")).json()["files"]
        assert (entry["path"], entry["saved_by"], entry["source_kind"]) == ("plan.txt", "alice", "upload") and entry["saved_at"]
        assert (await surface.get(person, browser + "/text", path="plan.txt")).json()["text"] == "plan"
        assert (await surface.get(person, browser + "/content", path="plan.txt", download=True)).content == b"plan"
        assert (await surface.get(person, browser + "/selection", path="plan.txt")).json()["kind"] == "file"
    for person, answer in ((BOB, (403, "not-owner")), (DAVE, (404, "unavailable"))):
        for response in (
            await surface.upload(person, "other.txt"),
            await surface.upload(person, "other.txt", path="/home/content"),
            await surface.post(person, "/home/files", operation_id=operation(), action="mkdir", path="folder"),
            await surface.post(person, "/home/operations", operation_id=operation(), action="remove", path="plan.txt"),
            await surface.post(person, "/home/operations", operation_id=operation(), action="rename", path="plan.txt", destination="other.txt"),
        ):
            assert (response.status_code, response.json()["reason"]) == answer, response.text
    refused = await surface.upload(BOB, "other.txt")
    assert refused.json() == {"detail": "Only alice@example.com, who owns Analyst, can do this.", "reason": "not-owner", "owner_id": "alice"}
    assert names(await surface.get(BOB, browser + "/folder")) == {"plan.txt"}
    assert (await surface.get(DAVE, browser + "/folder")).json() == UNAVAILABLE
    await surface.ownerless()
    for person in (BOB, CAROL):
        assert (await surface.upload(person, "other.txt")).json()["reason"] == "ownerless"
        assert names(await surface.get(person, browser + "/folder")) == {"plan.txt"}


@pytest.mark.asyncio
async def test_a_paused_synth_keeps_its_files_readable_and_unchanged(surface):
    thread, work = await surface.chat(ALICE), await surface.assignment()
    await surface.put("library/plan.txt")
    await surface.entry("plan.txt", "bob")
    await surface.put(f"conversations/{thread}/outputs/a.txt")
    await surface.put(f"assignments/{work}/outputs/b.txt")
    await surface.set(status="suspended")
    for response in (
        await surface.upload(ALICE, "other.txt"),
        await surface.post(ALICE, "/home/operations", operation_id=operation(), action="remove", path="plan.txt"),
        await surface.attach(ALICE, thread),
        await surface.remove(ALICE, f"/conversations/{thread}/files/remove", "outputs/a.txt"),
        await surface.remove(ALICE, f"/conversations/{thread}/files/from-library", "plan.txt"),
        await surface.remove(BOB, "/library/remove-mine", "plan.txt"),
    ):
        assert (response.status_code, response.json()["reason"]) == (409, "synth-paused"), response.text
    assert (await surface.upload(ALICE, "other.txt")).json()["detail"] == "Analyst is paused, so nobody can send messages, start work or change its files until alice@example.com resumes it."
    assert names(await surface.get(ALICE, f"/conversations/{thread}/files", path="outputs")) == {"outputs/a.txt"}
    assert names(await surface.get(BOB, f"/work/{work}/files", path="outputs")) == {"outputs/b.txt"}
    assert names(await surface.get(BOB, f"/api/file-browser/v1/agents/{surface.agent.id}/folder")) == {"plan.txt"}


@pytest.mark.asyncio
async def test_library_records_move_and_go_with_their_files(surface):
    await surface.upload(ALICE, "plan.txt", b"one")
    await surface.post(ALICE, "/home/operations", operation_id=operation(), action="mkdir", path="kept")
    await surface.post(ALICE, "/home/operations", operation_id=operation(), action="rename", path="plan.txt", destination="kept/plan.txt")
    assert await surface.entries() == {"kept/plan.txt": ("alice", "upload", None)}
    await surface.put("library/saved.txt", b"saved")
    await surface.entry("saved.txt", "bob")
    await surface.post(ALICE, "/home/operations", operation_id=operation(), action="rename", path="kept", destination="moved")
    assert await surface.entries() == {"moved/plan.txt": ("alice", "upload", None), "saved.txt": ("bob", "conversation", "chat")}
    # An upload over a saved file is the owner's file from then on.
    edited = await surface.upload(ALICE, "saved.txt", b"edited", expected_sha256=hashlib.sha256(b"saved").hexdigest())
    assert edited.status_code == 200, edited.text
    assert (await surface.entries())["saved.txt"] == ("alice", "upload", None)
    await surface.post(ALICE, "/home/operations", operation_id=operation(), action="remove", path="moved/plan.txt")
    assert await surface.entries() == {"saved.txt": ("alice", "upload", None)}


@pytest.mark.asyncio
async def test_an_interrupted_upload_is_recorded_when_its_receipt_confirms_it(surface, monkeypatch):
    """The record follows the receipt under the name the file got, not the writer that was interrupted."""
    await surface.put("library/plan.txt", b"the synth's own")
    files = surface.agents.files
    confirm = files._confirm

    async def lost(session, operation_, result):
        raise RuntimeError("the writer stopped after the file was published")

    monkeypatch.setattr(files, "_confirm", lost)
    interrupted = await surface.upload(ALICE, "plan.txt", b"uploaded")
    assert interrupted.json()["reason"] == "storage-busy"
    assert await surface.entries() == {}
    monkeypatch.setattr(files, "_confirm", confirm)
    assert await files.settle_interrupted() == 1
    assert await surface.entries() == {"plan (2).txt": ("alice", "upload", None)}
    assert ((await surface.root()) / "library/plan (2).txt").read_bytes() == b"uploaded"


@pytest.mark.asyncio
async def test_the_library_shows_the_synth_for_a_file_nobody_saved_and_the_folder_for_one_inside_it(surface):
    await surface.put("library/made.txt")
    await surface.put("library/kept/inside.txt")
    await surface.entry("kept", "alice", "before-upgrade")
    browser = f"/api/file-browser/v1/agents/{surface.agent.id}/folder"
    shown = {entry["path"]: (entry["saved_by"], entry["source_kind"]) for entry in (await surface.get(BOB, browser)).json()["files"]}
    assert shown == {"kept": ("alice", "before-upgrade"), "made.txt": (None, None)}
    (inside,) = (await surface.get(BOB, browser, path="kept")).json()["files"]
    assert (inside["path"], inside["saved_by"], inside["source_kind"]) == ("kept/inside.txt", "alice", "before-upgrade")


# A library file one saved


@pytest.mark.asyncio
@pytest.mark.parametrize("owned", [True, False])
async def test_a_person_deletes_a_library_file_they_saved_also_without_an_owner(surface, owned):
    await surface.put("library/mine.txt")
    await surface.entry("mine.txt", "bob")
    if not owned:
        await surface.ownerless()
    key = operation()
    for _ in range(2):
        done = await surface.remove(BOB, "/library/remove-mine", "mine.txt", operation_id=key)
        assert (done.status_code, done.json()) == (200, {"complete": True, "path": "mine.txt"}), done.text
    assert not ((await surface.root()) / "library/mine.txt").exists() and await surface.entries() == {}
    assert (await surface.remove(BOB, "/library/remove-mine", "mine.txt")).json()["reason"] == "not-found"


@pytest.mark.asyncio
async def test_a_person_takes_back_nothing_they_did_not_save_themselves(surface):
    await surface.put("library/theirs.txt")
    await surface.entry("theirs.txt", "carol")
    await surface.put("library/made.txt")
    await surface.put("library/folder/inside.txt")
    await surface.entry("folder", "bob", "before-upgrade")
    await surface.upload(ALICE, "uploaded.txt")
    for person, path in ((BOB, "theirs.txt"), (BOB, "made.txt"), (BOB, "uploaded.txt"), (BOB, "folder/inside.txt"), (BOB, "folder")):
        refused = await surface.remove(person, "/library/remove-mine", path)
        assert (refused.status_code, refused.json()) == (403, {"detail": "You did not save this file to the library, so you cannot delete it.", "reason": "not-yours", "path": path}), refused.text
    assert (await surface.remove(DAVE, "/library/remove-mine", "theirs.txt")).json() == UNAVAILABLE
    assert (await surface.remove(BOB, "/library/remove-mine", "../conversations/x")).json()["reason"] == "invalid-name"
    assert names(await surface.get(BOB, f"/api/file-browser/v1/agents/{surface.agent.id}/folder")) == {"theirs.txt", "made.txt", "uploaded.txt", "folder"}


# A conversation's files


@pytest.mark.asyncio
async def test_each_participant_attaches_downloads_and_deletes_and_nobody_else_reaches_the_folder(surface):
    thread = await surface.chat(BOB, CAROL)
    given = await surface.attach(BOB, thread, "report.pdf", b"given file")
    assert given.status_code == 201, given.text
    assert given.json()["path"] == "uploads/report.pdf" and given.json()["sandbox_path"] == f"/mnt/spaces/home/conversations/{thread}/uploads/report.pdf"
    folder = (await surface.root()) / "conversations" / thread
    assert {child.name for child in folder.iterdir()} == {"uploads", "outputs"}
    assert (folder / "uploads/report.pdf").read_bytes() == b"given file"
    files = f"/conversations/{thread}/files"
    for person in (BOB, CAROL):
        assert names(await surface.get(person, files)) == {"uploads", "outputs"}
        assert names(await surface.get(person, files, path="uploads")) == {"uploads/report.pdf"}
        assert (await surface.get(person, files + "/content", path="uploads/report.pdf", download=True)).content == b"given file"
    assert (await surface.attach(CAROL, thread, "second.txt")).status_code == 201
    # The owner of the synth is not in this conversation.
    for person in (ALICE, DAVE):
        for response in (
            await surface.get(person, files),
            await surface.get(person, files + "/content", path="uploads/report.pdf"),
            await surface.remove(person, files + "/remove", "uploads/report.pdf"),
            await surface.attach(person, thread),
            await surface.remove(person, files + "/from-library", "a.txt"),
        ):
            assert (response.status_code, response.json()) == (404, UNAVAILABLE), response.text
    removed = await surface.remove(CAROL, files + "/remove", "uploads/report.pdf")
    assert (removed.status_code, removed.json()) == (200, {"complete": True, "path": "uploads/report.pdf"})
    assert names(await surface.get(BOB, files, path="uploads")) == {"uploads/second.txt"}
    assert (await surface.get(BOB, files + "/content", path="uploads/report.pdf")).json()["reason"] == "not-found"
    assert (await surface.remove(BOB, files + "/remove", "uploads")).json()["reason"] == "directory-not-empty"
    assert (await surface.remove(BOB, files + "/remove", "uploads/report.pdf")).json()["reason"] == "not-found"


@pytest.mark.asyncio
async def test_a_conversation_without_a_folder_yet_has_no_files(surface):
    thread = await surface.chat(BOB)
    assert names(await surface.get(BOB, f"/conversations/{thread}/files")) == set()
    assert (await surface.get(BOB, f"/conversations/{thread}/files", path="uploads")).json()["reason"] == "not-found"


@pytest.mark.asyncio
async def test_a_path_that_leads_out_of_its_place_is_refused(surface):
    thread, other, work = await surface.chat(BOB), await surface.chat(CAROL), await surface.assignment()
    await surface.put(f"conversations/{other}/secret.txt", b"secret")
    await surface.put(f"conversations/{thread}/uploads/mine.txt", b"mine")
    root = await surface.root()
    places = {f"/conversations/{thread}/files": root / "conversations" / thread, f"/work/{work}/files": root / "assignments" / work}
    for prefix, folder in places.items():
        folder.mkdir(parents=True, exist_ok=True)
        # Links that stay inside the Home lead out of the place all the same.
        (folder / "file-link").symlink_to(f"../../conversations/{other}/secret.txt")
        (folder / "folder-link").symlink_to(f"../../conversations/{other}", target_is_directory=True)
        for path in ("file-link", "folder-link/secret.txt", f"../{other}/secret.txt", "/etc/passwd", f"../../conversations/{other}/secret.txt", "uploads/../../x", ""):
            response = await surface.get(BOB, prefix + "/content", path=path)
            assert (response.status_code, response.json()["reason"]) == (404, "not-found"), (path, response.text)
        for path in ("folder-link", "..", f"../{other}", "/"):
            assert (await surface.get(BOB, prefix, path=path)).json()["reason"] == "not-found", path
        listed = {entry["path"]: entry["accessible"] for entry in (await surface.get(BOB, prefix)).json()["files"]}
        assert listed["file-link"] is False and listed["folder-link"] is False
    for path in ("../" + other + "/secret.txt", "folder-link/secret.txt"):
        assert (await surface.remove(BOB, f"/conversations/{thread}/files/remove", path)).status_code in (400, 404)
    assert (root / "conversations" / other / "secret.txt").read_bytes() == b"secret"
    library = root / "library"
    library.rmdir()
    library.symlink_to(f"conversations/{other}", target_is_directory=True)
    browser = f"/api/file-browser/v1/agents/{surface.agent.id}"
    for route in ("/folder", "/text", "/content", "/selection"):
        response = await surface.get(BOB, browser + route, path="secret.txt" if route != "/folder" else "")
        assert response.status_code in (400, 404) and b"secret" not in response.content, route
    assert (await surface.upload(ALICE, "planted.txt")).json()["reason"] == "invalid-name"


@pytest.mark.asyncio
async def test_a_folder_of_a_conversation_replaced_by_a_link_opens_nothing(surface):
    thread, other = await surface.chat(BOB), await surface.chat(CAROL)
    await surface.put(f"conversations/{other}/uploads/secret.txt", b"secret")
    root = await surface.root()
    (root / "conversations" / thread).symlink_to(other, target_is_directory=True)
    for response in (
        await surface.get(BOB, f"/conversations/{thread}/files"),
        await surface.get(BOB, f"/conversations/{thread}/files/content", path="uploads/secret.txt"),
        await surface.remove(BOB, f"/conversations/{thread}/files/remove", "uploads/secret.txt"),
        await surface.attach(BOB, thread),
    ):
        assert response.status_code in (400, 404), response.text
    assert sorted(child.name for child in (root / "conversations" / other / "uploads").iterdir()) == ["secret.txt"]


@pytest.mark.asyncio
async def test_everyone_with_access_reads_an_assignments_folder(surface):
    work = await surface.assignment()
    assert names(await surface.get(BOB, f"/work/{work}/files")) == set()
    await surface.put(f"assignments/{work}/outputs/result.txt", b"result")
    for person in (ALICE, BOB):
        assert names(await surface.get(person, f"/work/{work}/files", path="outputs")) == {"outputs/result.txt"}
        assert (await surface.get(person, f"/work/{work}/files/content", path="outputs/result.txt")).content == b"result"
    second = await create(surface.agents, name="Second")
    for person, path in ((DAVE, f"/work/{work}/files"), (BOB, f"/work/{operation()}/files"), (ALICE, f"/api/agent-instances/{second.id}/work/{work}/files")):
        assert (await surface.get(person, path)).json() == UNAVAILABLE
        assert (await surface.get(person, path + "/content", path="outputs/result.txt")).json() == UNAVAILABLE


# What a person loses with their access


async def _every_file_route(surface, person, thread, work):
    """One request of each route that reaches a synth's files."""
    browser, run = f"/api/file-browser/v1/agents/{surface.agent.id}", operation()
    files = f"/conversations/{thread}/files"
    source = {"kind": "synth_library", "instance_id": surface.agent.id, "path": "plan.txt"}
    return {
        "library folder": await surface.get(person, browser + "/folder"),
        "library selection": await surface.get(person, browser + "/selection", path="plan.txt"),
        "library text": await surface.get(person, browser + "/text", path="plan.txt"),
        "library content": await surface.get(person, browser + "/content", path="plan.txt"),
        "library upload": await surface.upload(person, "new.txt"),
        "library change": await surface.post(person, "/home/operations", operation_id=operation(), action="remove", path="plan.txt"),
        "library status": await surface.get(person, f"/home/operations/{operation()}"),
        "take back": await surface.remove(person, "/library/remove-mine", "plan.txt"),
        "conversation list": await surface.get(person, files),
        "conversation content": await surface.get(person, files + "/content", path="uploads/a.txt"),
        "conversation remove": await surface.remove(person, files + "/remove", "uploads/a.txt"),
        "conversation from library": await surface.remove(person, files + "/from-library", "plan.txt"),
        "conversation attach": await surface.attach(person, thread),
        "conversation import": await surface.call(
            person, "POST", files + "/from-conversation", params={"operation_id": operation()}, json={"source_thread_id": thread, "source_run_id": run, "path": "/mnt/spaces/home/library/plan.txt", "acknowledge_disclosure": True}
        ),
        "conversation status": await surface.get(person, f"{files}/operations/{operation()}", filename="a.txt"),
        "artifact": await surface.get(person, f"/api/threads/{thread}/artifacts/mnt/spaces/home/conversations/{thread}/uploads/a.txt"),
        "presented": await surface.get(person, f"/api/threads/{thread}/presented-files"),
        "assignment list": await surface.get(person, f"/work/{work}/files"),
        "assignment content": await surface.get(person, f"/work/{work}/files/content", path="a.txt"),
        "my files": await surface.post(person, "/files/copy-to-my-files", source=source),
        "recovery": await surface.get(person, "/files/recovery"),
        "accept": await surface.post(person, "/files/recovery", operation_id=operation(), generation=1, acknowledge_uncertain_outcome=True),
    }


@pytest.mark.asyncio
async def test_after_a_removal_every_file_route_answers_the_person_as_for_an_unknown_synth(surface):
    thread, work = await surface.chat(BOB), await surface.assignment()
    await surface.put("library/plan.txt")
    await surface.entry("plan.txt", "bob")
    await surface.put(f"conversations/{thread}/uploads/a.txt")
    await surface.put(f"assignments/{work}/a.txt")
    before = await _every_file_route(surface, CAROL, thread, work)
    assert before["library folder"].status_code == before["assignment list"].status_code == 200
    await surface.share(BOB, None)
    for name, response in (await _every_file_route(surface, BOB, thread, work)).items():
        assert (response.status_code, response.json()) == (404, UNAVAILABLE), (name, response.text)
    assert ((await surface.root()) / "library/plan.txt").exists()


# What a conversation was shown


@pytest.mark.asyncio
async def test_a_link_into_a_working_folder_opens_only_within_its_own_conversation(surface):
    thread, other = await surface.chat(BOB, CAROL), await surface.chat(BOB, CAROL)
    work = await surface.assignment()
    await surface.put(f"conversations/{thread}/outputs/a.txt", b"shown here")
    await surface.put("library/plan.txt", b"plan")
    await surface.put(f"assignments/{work}/outputs/r.txt", b"result")
    await surface.put("outputs/old.txt", b"root")
    await surface.put(".agent-skill-packages/x.txt", b"machinery")
    own = f"mnt/spaces/home/conversations/{thread}/outputs/a.txt"
    for person in (BOB, CAROL):
        assert (await surface.get(person, f"/api/threads/{thread}/artifacts/{own}")).content == b"shown here"
        # A participant of both conversations opens it through neither but its own.
        assert (await surface.get(person, f"/api/threads/{other}/artifacts/{own}")).status_code == 404
        for shown, content in (("library/plan.txt", b"plan"), (f"assignments/{work}/outputs/r.txt", b"result")):
            assert (await surface.get(person, f"/api/threads/{other}/artifacts/mnt/spaces/home/{shown}")).content == content
    assert (await surface.get(ALICE, f"/api/threads/{thread}/artifacts/{own}")).json() == UNAVAILABLE
    for path in (
        "mnt/spaces/home/.agent-skill-packages/x.txt",
        "mnt/spaces/home/before-upgrade/outputs/old.txt",
        "mnt/spaces/home/uploads/old.txt",
        f"mnt/spaces/home/conversations/{thread}/../{other}/outputs/a.txt",
        f"mnt/spaces/home/conversations/{thread}",
        "mnt/user-data/uploads/a.txt",
        "etc/passwd",
    ):
        response = await surface.get(BOB, f"/api/threads/{thread}/artifacts/{path}")
        assert response.status_code == 404, (path, response.text)
    run = await surface.presented(thread, "/" + own, person=BOB)
    (shown,) = (await surface.get(CAROL, f"/api/threads/{thread}/presented-files")).json()["files"]
    assert (shown["run_id"], shown["path"], shown["available"], shown["size"]) == (run, "/" + own, True, 10)


@pytest.mark.asyncio
async def test_a_presented_link_is_read_without_following_links(surface):
    thread, other = await surface.chat(BOB), await surface.chat(CAROL)
    await surface.put(f"conversations/{other}/secret.txt", b"secret")
    folder = (await surface.put(f"conversations/{thread}/outputs/a.txt")).parent
    (folder / "link.txt").symlink_to(f"../../{other}/secret.txt")
    (folder / "linked").symlink_to(f"../../{other}", target_is_directory=True)
    for path in ("link.txt", "linked/secret.txt"):
        response = await surface.get(BOB, f"/api/threads/{thread}/artifacts/mnt/spaces/home/conversations/{thread}/outputs/{path}")
        assert response.status_code == 404 and b"secret" not in response.content


# Interrupted changes


@pytest.mark.asyncio
async def test_a_change_left_pending_under_the_homes_new_generation_is_accepted_by_the_owner(surface):
    """The upgrade moved the Home to a new generation and its pending changes with it."""
    await surface.put("outputs/report.txt")
    async with surface.sf() as session, session.begin():
        (await session.get(SpaceRow, surface.agent.home_id)).generation += 3
    key = await surface.pending({"action": "put", "path": "outputs/report.txt", "sha256": "0" * 64})
    (listed,) = (await surface.get(ALICE, "/files/recovery")).json()["operations"]
    assert (listed["operation_id"], listed["action"], listed["generation"]) == (key, "put", (await surface.operation(key)).generation)
    assert (await surface.get(BOB, "/files/recovery")).json() == {"operations": []}
    body = {"operation_id": key, "generation": listed["generation"], "acknowledge_uncertain_outcome": True}
    assert (await surface.post(BOB, "/files/recovery", **body)).json()["reason"] == "not-found"
    accepted = await surface.post(ALICE, "/files/recovery", **body)
    assert (accepted.status_code, accepted.json()) == (200, {"complete": True, "resolution": "owner-accepted-current-state"}), accepted.text
    row = await surface.operation(key)
    assert (row.phase, row.result["resolution"], row.result["actor_id"]) == ("failed", "owner-accepted-current-state", "alice")
    assert (await surface.post(ALICE, "/files/recovery", **body)).json()["reason"] == "not-found"
    assert (await surface.get(ALICE, "/files/recovery")).json() == {"operations": []}
    # Accepting the files as they are gives no person a right on the Home.
    async with surface.sf() as session:
        holders = {(grant.principal_kind, grant.subject_id) for grant in await session.scalars(select(SpaceGrantRow).where(SpaceGrantRow.space_id == surface.agent.home_id))}
    assert holders == {("nonhuman", surface.agent.principal.subject_id)}


@pytest.mark.asyncio
async def test_each_person_is_shown_and_accepts_the_changes_in_places_they_read(surface):
    thread, theirs, work = await surface.chat(BOB), await surface.chat(CAROL), await surface.assignment()
    changes = {
        "library": {"action": "put", "path": "library/a.txt", "sha256": "0" * 64},
        "moved": {"action": "rename", "path": "library/a.txt", "destination": "library/b.txt"},
        "assignment": {"action": "mkdir", "path": f"assignments/{work}/x"},
        "conversation": {"action": "remove", "path": f"conversations/{thread}/uploads/a.txt"},
        "theirs": {"action": "put", "path": f"conversations/{theirs}/uploads/a.txt", "sha256": "0" * 64},
        "copy": {"action": "copy", "tree": True, "source_path": f"conversations/{theirs}", "path": f"conversations/{thread}"},
        "backup": {"action": "backup", "backup_id": "0" * 32},
        "workflow": {"action": "feature-workflow", "namespace": "hm.x"},
    }
    keys = {name: await surface.pending(request) for name, request in changes.items()}
    stale = await surface.pending(changes["library"], generation=99)

    async def shown(person):
        response = await surface.get(person, "/files/recovery")
        assert response.status_code == 200, response.text
        return {row["operation_id"]: (row["place"], row["path"]) for row in response.json()["operations"]}

    everywhere = {keys["library"]: ("library", "library/a.txt"), keys["moved"]: ("library", "library/b.txt"), keys["assignment"]: ("assignment", f"assignments/{work}/x")}
    mine = {keys["conversation"]: ("conversation", f"conversations/{thread}/uploads/a.txt")}
    assert await shown(BOB) == everywhere | mine
    hidden = ("other-conversation", None)
    # The owner is in neither conversation: every file change is listed, without its name.
    assert await shown(ALICE) == everywhere | {keys[name]: hidden for name in ("conversation", "theirs", "copy")}
    assert (await surface.get(DAVE, "/files/recovery")).json() == UNAVAILABLE
    generation = (await surface.operation(keys["library"])).generation

    async def accept(person, key):
        return await surface.post(person, "/files/recovery", operation_id=key, generation=generation, acknowledge_uncertain_outcome=True)

    for person, name in ((BOB, "theirs"), (BOB, "copy"), (BOB, "backup"), (CAROL, "conversation"), (ALICE, "backup"), (ALICE, "workflow")):
        refused = await accept(person, keys[name])
        assert (refused.status_code, refused.json()["reason"]) == (404, "not-found"), (person, name, refused.text)
    assert (await accept(ALICE, stale)).json()["reason"] == "not-found"
    for name in ("library", "conversation"):
        assert (await accept(DAVE, keys[name])).json() == UNAVAILABLE
    # A person who left the conversation is no longer shown its changes, nor accepts them.
    await join(surface.sf, {"thread_id": thread}, BOB, left=True)
    assert await shown(BOB) == everywhere
    assert (await accept(BOB, keys["conversation"])).json()["reason"] == "not-found"
    await join(surface.sf, {"thread_id": thread}, BOB)

    async def alone(request):
        """The one change a Home can have pending, as a later change is refused before it is recorded."""
        async with surface.sf() as session, session.begin():
            for row in await session.scalars(select(SpaceFileOperationRow).where(SpaceFileOperationRow.space_id == surface.agent.home_id)):
                row.phase = "failed"
        return await surface.pending(request)

    for person, name in ((ALICE, "theirs"), (ALICE, "copy"), (CAROL, "library")):
        done = await accept(person, await alone(changes[name]))
        assert done.status_code == 200, (name, done.text)
    await surface.ownerless()
    await surface.set(status="suspended")
    for person, name in ((CAROL, "library"), (BOB, "conversation"), (BOB, "assignment")):
        key = await alone(changes[name])
        done = await accept(person, key)
        assert done.status_code == 200, (name, done.text)
        assert (await surface.operation(key)).phase == "failed"


@pytest.mark.asyncio
async def test_the_owner_settles_a_change_in_a_task_that_is_closed_to_him_without_reading_its_name(surface):
    work = await surface.assignment(by=BOB, open_to_everyone=False)
    key = await surface.pending({"action": "put", "path": f"assignments/{work}/salaries.csv", "sha256": "0" * 64})

    async def shown(person):
        return [(row["place"], row["path"]) for row in (await surface.get(person, "/files/recovery")).json()["operations"]]

    assert await shown(BOB) == [("assignment", f"assignments/{work}/salaries.csv")]
    assert await shown(CAROL) == []
    assert await shown(ALICE) == [("other-task", None)]
    body = {"operation_id": key, "generation": (await surface.operation(key)).generation, "acknowledge_uncertain_outcome": True}
    assert (await surface.post(CAROL, "/files/recovery", **body)).json()["reason"] == "not-found"
    assert (await surface.post(ALICE, "/files/recovery", **body)).status_code == 200


@pytest.mark.asyncio
async def test_a_closed_tasks_folder_opens_only_for_whoever_gave_it(surface):
    work, unknown = await surface.assignment(by=BOB, open_to_everyone=False), operation()
    await surface.put(f"assignments/{work}/outputs/salaries.csv", b"result")

    async def asked(person, work_id):
        source = {"kind": "synth_assignment", "instance_id": surface.agent.id, "work_id": work_id, "path": "outputs/salaries.csv"}
        return [
            await surface.get(person, f"/work/{work_id}/files", path="outputs"),
            await surface.get(person, f"/work/{work_id}/files/content", path="outputs/salaries.csv"),
            await surface.post(person, f"/work/{work_id}/files/save-to-library", operation_id=operation(), path="outputs/salaries.csv"),
            await surface.post(person, "/files/copy-to-my-files", source=source),
        ]

    for person in (ALICE, CAROL):
        assert [(answer.status_code, answer.text) for answer in await asked(person, work)] == [(answer.status_code, answer.text) for answer in await asked(person, unknown)]
    listed, content, saved, _copied = await asked(BOB, work)
    assert "salaries.csv" in listed.text and content.content == b"result" and saved.status_code == 201, saved.text
    # What was saved to the synth's own files is everybody's.
    assert (await surface.get(CAROL, f"/api/file-browser/v1/agents/{surface.agent.id}/content", path=saved.json()["library_path"])).content == b"result"


@pytest.mark.asyncio
async def test_an_interrupted_attach_is_accepted_by_a_participant(surface, monkeypatch):
    thread = await surface.chat(BOB, CAROL)
    files, confirm = surface.agents.files, surface.agents.files._confirm

    async def lost(session, operation_, result):
        raise RuntimeError("stopped")

    monkeypatch.setattr(files, "_confirm", lost)
    assert (await surface.attach(BOB, thread)).json()["reason"] == "storage-busy"
    monkeypatch.setattr(files, "_confirm", confirm)
    (change,) = (await surface.get(CAROL, "/files/recovery")).json()["operations"]
    assert (change["place"], change["path"]) == ("conversation", f"conversations/{thread}/uploads/given.txt")
    accepted = await surface.post(CAROL, "/files/recovery", operation_id=change["operation_id"], generation=change["generation"], acknowledge_uncertain_outcome=True)
    assert accepted.status_code == 200, accepted.text
    assert (await surface.get(CAROL, f"/conversations/{thread}/files/content", path="uploads/given.txt")).content == b"given"
    for body in ({"acknowledge_uncertain_outcome": False}, {"file_change_only": True}):
        refused = await surface.post(CAROL, "/files/recovery", **({"operation_id": operation(), "generation": 1, "acknowledge_uncertain_outcome": True} | body))
        assert refused.status_code in (400, 422)


# Taking files elsewhere


@pytest.mark.asyncio
async def test_a_library_file_is_copied_into_a_conversation_one_is_in(surface):
    thread, theirs = await surface.chat(BOB), await surface.chat(CAROL)
    await surface.put("library/kept/plan.txt", b"plan")
    key = operation()
    for _ in range(2):
        copied = await surface.remove(BOB, f"/conversations/{thread}/files/from-library", "kept/plan.txt", operation_id=key)
        assert copied.status_code == 201, copied.text
    assert copied.json()["virtual_path"] == f"/mnt/spaces/home/conversations/{thread}/uploads/plan.txt" and copied.json()["filename"] == "plan.txt" and copied.json()["size"] == 4
    assert ((await surface.root()) / "conversations" / thread / "uploads/plan.txt").read_bytes() == b"plan"
    assert (await surface.remove(BOB, f"/conversations/{theirs}/files/from-library", "kept/plan.txt")).json() == UNAVAILABLE
    assert (await surface.remove(BOB, f"/conversations/{thread}/files/from-library", "missing.txt")).json()["reason"] == "not-found"


@pytest_asyncio.fixture
async def my_files(surface):
    """Managed My files, with Bob's own Space."""
    async with surface.sf.kw["bind"].begin() as connection:
        await connection.run_sync(StorageFeatureLinkRow.__table__.create)
    installed, diagnostics = load_extensions(with_default_features([]))
    assert not diagnostics
    surface.app.state.extensions = installed
    async with AsyncExitStack() as stack:
        for _, service in installed.services:
            await service.start(ExtensionRuntimeDeps(app_store=installed.app_store, session_factory=surface.sf, storage=HostStorageProvider(lambda: surface.agents.files)))
            stack.push_async_callback(service.stop)
        space = await surface.agents.files.assign(kind="user", actor=BOB, name="Files", custody=_personal(BOB), mode=_native())
        async with surface.sf() as session:
            slot = await session.scalar(select(SpaceBackingRow.slot_id).where(SpaceBackingRow.space_id == space))
        yield surface.catalog.verified[slot].data_path / "files"


@pytest.mark.asyncio
async def test_a_file_is_copied_to_my_files_by_the_rule_of_its_place(surface, my_files):
    thread, work = await surface.chat(BOB), await surface.assignment()
    await surface.put("library/plan.txt", b"plan")
    await surface.put(f"assignments/{work}/outputs/result.txt", b"result")
    await surface.put(f"conversations/{thread}/working/draft.txt", b"never presented")
    sources = {
        b"plan": {"kind": "synth_library", "path": "plan.txt"},
        b"result": {"kind": "synth_assignment", "work_id": work, "path": "outputs/result.txt"},
        b"never presented": {"kind": "synth_working_file", "thread_id": thread, "path": "working/draft.txt"},
    }
    await surface.ownerless()
    await surface.set(status="suspended")
    for content, source in sources.items():
        kept = await surface.post(BOB, "/files/copy-to-my-files", source={"instance_id": surface.agent.id, **source}, folder="From work")
        assert kept.status_code == 201, kept.text
        path = kept.json()["path"]
        assert path.startswith("From work/") and kept.json()["size"] == len(content)
        assert (my_files / path).read_bytes() == content
    again = await surface.post(BOB, "/files/copy-to-my-files", source={"instance_id": surface.agent.id, **sources[b"plan"]}, folder="From work")
    assert again.json()["path"] not in {"From work/plan.txt"}
    working = {"instance_id": surface.agent.id, **sources[b"never presented"]}
    assert (await surface.post(CAROL, "/files/copy-to-my-files", source=working)).json() == UNAVAILABLE
    for source in sources.values():
        assert (await surface.post(DAVE, "/files/copy-to-my-files", source={"instance_id": surface.agent.id, **source})).json() == UNAVAILABLE
    assert (await surface.post(BOB, "/files/copy-to-my-files", source={**working, "path": "missing.txt"})).json()["reason"] == "not-found"
    assert (await surface.post(BOB, "/files/copy-to-my-files", source={**working, "instance_id": operation()})).json() == UNAVAILABLE
    ordinary = await surface.call(BOB, "POST", f"/api/threads/{thread}/files", json={"path": "/mnt/user-data/outputs/a.txt"})
    assert ordinary.status_code == 501
    # Once Bob has left the conversation, its files are no longer his to copy; the library still is.
    await join(surface.sf, {"thread_id": thread}, BOB, left=True)
    assert (await surface.post(BOB, "/files/copy-to-my-files", source=working)).json() == UNAVAILABLE
    assert (await surface.post(BOB, "/files/copy-to-my-files", source={"instance_id": surface.agent.id, **sources[b"plan"]})).status_code == 201


@pytest.mark.asyncio
async def test_a_file_is_attached_to_an_ordinary_chat_by_the_rule_of_its_place(surface):
    """The reader an ordinary chat's attach and copy use: a working file for the conversation's people, the library and an assignment for everyone with access."""
    from fastapi import Request
    from pydantic import TypeAdapter

    from app.gateway.conversation_file_import import FileSource, capture_source

    @surface.app.post("/api/test/capture")
    async def capture(request: Request):
        captured = await capture_source(request, TypeAdapter(FileSource).validate_python(await request.json()), maximum_bytes=1 << 20)
        return {"content": captured.content.decode()}

    thread, work = await surface.chat(BOB), await surface.assignment()
    await surface.put("library/plan.txt", b"plan")
    await surface.put(f"assignments/{work}/outputs/result.txt", b"result")
    await surface.put(f"conversations/{thread}/outputs/draft.txt", b"draft")
    sources = {
        "plan": {"kind": "synth_library", "path": "plan.txt"},
        "result": {"kind": "synth_assignment", "work_id": work, "path": "outputs/result.txt"},
        "draft": {"kind": "synth_working_file", "thread_id": thread, "path": "outputs/draft.txt"},
    }

    async def read(person):
        """What this person reads; every other file answers as an unknown synth."""
        given = set()
        for content, source in sources.items():
            answer = await surface.call(person, "POST", "/api/test/capture", json={"instance_id": surface.agent.id, **source})
            if answer.json() == {"content": content}:
                given.add(content)
            else:
                assert answer.json() == UNAVAILABLE, (person, content, answer.text)
        return given

    assert await read(BOB) == {"plan", "result", "draft"}
    for person in (ALICE, CAROL):
        assert await read(person) == {"plan", "result"}
    assert await read(DAVE) == set()
    await join(surface.sf, {"thread_id": thread}, BOB, left=True)
    assert await read(BOB) == {"plan", "result"}


@pytest.mark.asyncio
async def test_a_file_moves_between_two_conversations_with_one_synth_and_not_between_synths(surface):
    thread, target, theirs = await surface.chat(BOB, CAROL), await surface.chat(BOB), await surface.chat(CAROL)
    path = f"/mnt/spaces/home/conversations/{thread}/outputs/a.txt"
    await surface.put(f"conversations/{thread}/outputs/a.txt", b"shown")
    run = await surface.presented(thread, path, person=BOB)
    body = {"source_thread_id": thread, "source_run_id": run, "path": path}

    async def bring(person, destination, instance=surface.agent.id, **changes):
        return await surface.call(person, "POST", f"/api/agent-instances/{instance}/conversations/{destination}/files/from-conversation", params={"operation_id": operation()}, json={**body, **changes})

    unconfirmed = await bring(BOB, target)
    assert unconfirmed.status_code == 409 and unconfirmed.json()["detail"]["code"] == "disclosure-needs-confirmation"
    brought = await bring(BOB, target, acknowledge_disclosure=True)
    assert brought.status_code == 201 and brought.json()["virtual_path"] == f"/mnt/spaces/home/conversations/{target}/uploads/a.txt", brought.text
    assert (await bring(CAROL, theirs, acknowledge_disclosure=True)).status_code == 201
    # Not shown to a person who is in the destination and not in the source.
    assert (await bring(ALICE, await surface.chat(ALICE), acknowledge_disclosure=True)).json() == UNAVAILABLE
    # Nor brought by a person of the source into a conversation they are not in.
    assert (await bring(BOB, theirs, acknowledge_disclosure=True)).json() == UNAVAILABLE
    second = await create(surface.agents, actor=BOB, name="Second", snapshot=definition("bob"))
    away = (await surface.authority.create(actor=BOB, instance_id=second.id, creation_id=operation()))["thread_id"]
    for source in (body, {"source": {"kind": "synth_library", "instance_id": surface.agent.id, "path": "plan.txt"}}):
        refused = await surface.call(BOB, "POST", f"/api/agent-instances/{second.id}/conversations/{away}/files/from-conversation", params={"operation_id": operation()}, json={**source, "acknowledge_disclosure": True})
        assert refused.status_code == 403 and refused.json()["detail"]["code"] == "not-between-agents", refused.text
    never = f"/mnt/spaces/home/conversations/{thread}/outputs/never.txt"
    await surface.put(f"conversations/{thread}/outputs/never.txt")
    assert (await bring(BOB, target, path=never, acknowledge_disclosure=True)).status_code == 404
    working = {"source": {"kind": "synth_working_file", "instance_id": surface.agent.id, "thread_id": thread, "path": "outputs/never.txt"}, "acknowledge_disclosure": True}
    named = await surface.call(BOB, "POST", f"/conversations/{target}/files/from-conversation", params={"operation_id": operation()}, json=working)
    assert named.status_code == 201, named.text


# Assignments' sources


@pytest.mark.asyncio
async def test_library_and_assignment_sources_read_as_available_with_no_persons_grant(surface):
    work = await surface.assignment()
    records = AgentWork(surface.agents)
    async with surface.sf() as session:
        assert not (await session.scalars(select(SpaceGrantRow).where(SpaceGrantRow.space_id == surface.agent.home_id, SpaceGrantRow.principal_kind == "human"))).all()
        for person in (ALICE, BOB):
            for path in ("library/plan.txt", f"assignments/{work}/outputs/r.txt"):
                source = {"kind": "space_file", "space_id": surface.agent.home_id, "path": path}
                assert await records._can_read_source(session, person, source)
                assert (await records._redact(session, person, surface.agent, [source]))[0]["path"] == path
        assert not await records._can_read_source(session, DAVE, {"kind": "space_file", "space_id": surface.agent.home_id, "path": "library/plan.txt"})


@pytest.mark.asyncio
async def test_a_pending_change_is_not_shown_as_a_read(surface):
    """A change that waits refuses writes with the one sentence every file screen shows."""
    await surface.put("library/plan.txt")
    await surface.pending({"action": "backup", "backup_id": "0" * 32})
    for response in (await surface.upload(ALICE, "b.txt"), await surface.post(ALICE, "/home/operations", operation_id=operation(), action="remove", path="plan.txt")):
        assert response.status_code == 409 and response.json()["reason"] == "storage-busy", response.text
    with pytest.raises(SpaceOperationPending):
        await surface.agents.files.read(actor=surface.agent.principal, space_id=surface.agent.home_id, path="library/plan.txt", max_bytes=10)


@pytest.mark.asyncio
async def test_the_principal_alone_still_holds_a_right_on_the_home(surface):
    thread = await surface.chat(BOB)
    await surface.attach(BOB, thread)
    await surface.upload(ALICE, "plan.txt")
    await join(surface.sf, {"thread_id": thread}, CAROL)
    async with surface.sf() as session:
        grants = [(row.principal_kind, row.subject_id, row.permissions) for row in await session.scalars(select(SpaceGrantRow).where(SpaceGrantRow.space_id == surface.agent.home_id))]
        rows = (await session.scalars(select(SpaceFileOperationRow).where(SpaceFileOperationRow.space_id == surface.agent.home_id))).all()
    assert grants == [("nonhuman", surface.agent.principal.subject_id, int(Permission.READ | Permission.WRITE | Permission.EXPORT))]
    assert {(row.actor_kind, row.actor_id) for row in rows} == {("nonhuman", surface.agent.principal.subject_id)}
    assert {row.request["on_behalf_of"] for row in rows} == {"alice", "bob"}


def test_refusals_carry_the_code_a_screen_shows():
    from deerflow.agent_instances import areas

    assert isinstance(areas.not_yours("a"), Refusal) and areas.not_in_folder("Ada", "/x").reason == "not-in-folder"
