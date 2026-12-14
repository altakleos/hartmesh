"""Sharing metadata follows only the publisher's original personal file."""

import pytest
from test_compose_native_file_sources import native_request
from test_shared_router import _client, _own_file, _thread_output, _user
from test_shared_router import paths as paths_fixture
from test_shared_router import repo as repo_fixture
from test_storage_feature_routes import THREAD
from test_storage_feature_routes import feature_app as feature_app_fixture

from app.gateway.routers import file_browser, files
from deerflow.spaces.contract import Permission, PrincipalRef

feature_app = feature_app_fixture
paths = paths_fixture
repo = repo_fixture


@pytest.fixture
def ordinary_paths(paths, monkeypatch):
    monkeypatch.setattr("deerflow.config.paths._paths", paths)
    return paths


PERSONAL = "/api/file-browser/v1/personal"
SHARED = "/api/file-browser/v1/shared"


@pytest.mark.anyio
async def test_ordinary_share_marks_describe_only_the_callers_source(ordinary_paths, repo):
    paths = ordinary_paths
    owner, person = _client(repo)
    owner.app.include_router(file_browser.router)
    owner.app.include_router(files.router)
    other, colleague = _client(repo, _user("colleague"))
    other.app.include_router(file_browser.router)
    other.app.include_router(files.router)
    source = _own_file(paths, person, "notes.txt", b"before")
    _own_file(paths, person, "folder/notes.txt", b"before")
    _own_file(paths, colleague, "notes.txt", b"before")
    conversation = _thread_output(paths, person, "agenda.txt", b"agenda")
    _own_file(paths, person, "agenda.txt", b"agenda")
    with owner:
        made = owner.post("/api/shared/publish", json={"path": source}).json()
        assert owner.post("/api/shared/publish", json={"thread_id": THREAD, "path": conversation}).status_code == 201

        def read_marks():
            listed = owner.get("/api/files")
            folder = owner.get(PERSONAL + "/folder")
            selected = owner.get(PERSONAL + "/selection", params={"path": "notes.txt"})
            assert listed.status_code == folder.status_code == selected.status_code == 200
            by_name = {row["path"]: row for row in listed.json()["files"]}
            folder_by_name = {row["path"]: row for row in folder.json()["files"]}
            assert "shared" not in by_name["folder/notes.txt"]
            assert "shared" not in by_name["agenda.txt"]
            return by_name["notes.txt"].get("shared"), folder_by_name["notes.txt"].get("shared"), selected.json().get("shared")

        expected = {
            "publication_id": made["publication_id"],
            "path": made["path"],
            "published_at": made["published_at"],
            "current": True,
            "can_remove": True,
        }
        assert read_marks() == (expected,) * 3
        with other:
            assert "shared" not in other.get("/api/files").json()["files"][0]
            assert "shared" not in other.get(PERSONAL + "/selection", params={"path": "notes.txt"}).json()
        _own_file(paths, person, "notes.txt", b"change")
        assert read_marks() == ({**expected, "current": False},) * 3
        (paths.shared_dir() / made["path"]).unlink()
        assert read_marks() == (None,) * 3


@pytest.mark.anyio
async def test_ordinary_shared_reads_match_the_existing_removal_authority(ordinary_paths, repo):
    paths = ordinary_paths
    owner, person = _client(repo)
    admin, _ = _client(repo, _user("admin", role="admin"))
    colleague, _ = _client(repo, _user("colleague"))
    source = _own_file(paths, person, "notes.txt", b"note")
    receipt = owner.post("/api/shared/publish", json={"path": source}).json()
    for client, allowed in [(owner, True), (admin, True), (colleague, False)]:
        client.app.include_router(file_browser.router)
        selection = client.get(SHARED + "/selection", params={"path": "notes.txt"})
        folder = client.get(SHARED + "/folder")
        assert selection.status_code == folder.status_code == 200
        for row in (selection.json(), folder.json()["files"][0]):
            assert row["can_remove"] is allowed
            assert row["publication_id"] == receipt["publication_id"]
    assert admin.delete("/api/shared/notes.txt", params={"expected_publication_id": receipt["publication_id"]}).status_code == 200
    assert not (paths.shared_dir() / "notes.txt").exists()


@pytest.mark.anyio
async def test_unshared_listing_never_hashes_a_personal_file(ordinary_paths, repo, monkeypatch):
    paths = ordinary_paths
    owner, person = _client(repo)
    owner.app.include_router(file_browser.router)
    for number in range(500):
        _own_file(paths, person, f"note-{number:03d}.txt", b"note")

    def no_digest(*args, **kwargs):
        pytest.fail("listing unshared files must not read their content")

    monkeypatch.setattr("deerflow.files.shared_attribution.digest_open_file", no_digest)
    response = owner.get(PERSONAL + "/folder")
    assert response.status_code == 200
    assert len(response.json()["files"]) == 500
    assert all("shared" not in entry for entry in response.json()["files"])


async def kept_and_published(feature_app):
    client, app, storage, _, _, alice, _, _ = feature_app
    app.include_router(file_browser.router)
    native_request(app)
    actor = PrincipalRef("human", str(alice.id))
    personal = await storage.registry.list(actor=actor)
    home = next(space for space in personal if space.custody.kind == "personal")
    async with storage.registry.admitted(actor=actor, requests={home.id: (Permission.READ, home.generation)}) as (session, rows):
        volume = await storage._volume(session, rows[home.id][0])
        mine = volume.data_path / "files" / "sample.txt"
        mine.parent.mkdir(exist_ok=True)
        mine.write_bytes(b"before")
    body = {"path": "/mnt/user-data/files/sample.txt"}
    made = await client.post("/api/shared/publish", json=body)
    assert made.status_code == 201, made.text
    return body, made.json(), mine


@pytest.mark.asyncio
async def test_managed_personal_share_mark_has_the_selected_revision(feature_app):
    client, _, storage, _, _, alice, bob, user = feature_app
    _, made, mine = await kept_and_published(feature_app)
    selected = (await client.get(SHARED + "/selection", params={"path": "sample.txt"})).json()
    expected = {
        "publication_id": made["publication_id"],
        "path": made["path"],
        "published_at": made["published_at"],
        "current": True,
        "can_remove": True,
        "revision": selected["revision"],
    }
    listing = (await client.get("/api/files")).json()["files"][0]
    folder = (await client.get(PERSONAL + "/folder")).json()["files"][0]
    own = (await client.get(PERSONAL + "/selection", params={"path": "sample.txt"})).json()
    assert listing["shared"] == folder["shared"] == own["shared"] == expected
    mine.write_bytes(b"change")
    revision = (await client.get(PERSONAL + "/selection", params={"path": "sample.txt"})).json()
    assert revision["shared"] == {**expected, "current": False}
    actor = PrincipalRef("human", str(alice.id))
    company = next(space for space in await storage.registry.list(actor=actor) if space.custody.kind == "company")
    await storage.registry.host_grant(company.id, PrincipalRef("human", str(bob.id)), Permission.READ | Permission.EXPORT)
    user[0] = bob
    person = PrincipalRef("human", str(bob.id))
    home = next(space for space in await storage.registry.list(actor=person) if space.custody.kind == "personal")
    async with storage.registry.admitted(actor=person, requests={home.id: (Permission.READ, home.generation)}) as (session, rows):
        volume = await storage._volume(session, rows[home.id][0])
        same_path = volume.data_path / "files" / mine.name
        same_path.parent.mkdir(exist_ok=True)
        same_path.write_bytes(b"before")
    assert "shared" not in (await client.get(PERSONAL + "/selection", params={"path": "sample.txt"})).json()
    user[0] = alice
    assert (await client.delete("/api/shared/sample.txt", params={"expected_publication_id": made["publication_id"]})).status_code == 200
    assert "shared" not in (await client.get("/api/files")).json()["files"][0]


@pytest.mark.asyncio
async def test_managed_changed_source_replaces_its_previous_copy(feature_app):
    client, app, _, _, _, alice, _, _ = feature_app
    source, original, mine = await kept_and_published(feature_app)
    mine.write_bytes(b"after")
    second = await client.post("/api/shared/publish", json=source)
    assert second.status_code == 201, second.text
    report = second.json()
    assert report["path"] == "sample.txt"
    assert report["replaced_publication_id"] == original["publication_id"]
    listing = (await client.get("/api/shared")).json()["files"]
    assert [entry["publication_id"] for entry in listing] == [report["publication_id"]]
    assert (await client.get("/api/shared/sample.txt")).content == b"after"
    previous = await app.state.shared_publications_repo.publication(original["publication_id"])
    assert previous["removed_by"] == str(alice.id)
    duplicate = await client.post("/api/shared/publish", json=source)
    assert duplicate.status_code == 200 and duplicate.json()["publication_id"] == report["publication_id"]


@pytest.mark.parametrize("fail", ["copy", "record"])
@pytest.mark.anyio
async def test_failed_ordinary_replacement_keeps_the_earlier_copy(ordinary_paths, repo, monkeypatch, fail):
    from app.gateway.routers import shared
    from deerflow.files import SharedFileError

    owner, person = _client(repo)
    source = _own_file(ordinary_paths, person, "notes.txt", b"before")
    first = owner.post("/api/shared/publish", json={"path": source}).json()
    _own_file(ordinary_paths, person, "notes.txt", b"after")
    if fail == "copy":

        def rejected(*args, **kwargs):
            raise SharedFileError("Synthetic copy refused")

        monkeypatch.setattr(shared, "publish_file", rejected)
    else:

        async def rejected(**kwargs):
            assert kwargs["replaces"] == (first["publication_id"],)
            raise RuntimeError("Synthetic record refused")

        monkeypatch.setattr(repo, "record_publication", rejected)
    response = owner.post("/api/shared/publish", json={"path": source})
    assert response.status_code == (400 if fail == "copy" else 503)
    listed = owner.get("/api/shared").json()["files"]
    assert [entry["publication_id"] for entry in listed] == [first["publication_id"]]
    assert owner.get("/api/shared/notes.txt").content == b"before"


@pytest.mark.parametrize("fail", ["copy", "record"])
@pytest.mark.asyncio
async def test_failed_managed_replacement_keeps_the_earlier_copy(feature_app, monkeypatch, fail):
    from app.gateway.native_shared_publications import NativeSharedCopy
    from deerflow.files import SharedFileError

    client, app, _, _, _, _, _, _ = feature_app
    source, original, mine = await kept_and_published(feature_app)
    mine.write_bytes(b"after")
    if fail == "copy":

        async def rejected(*args, **kwargs):
            raise SharedFileError("Synthetic copy refused")

        monkeypatch.setattr(NativeSharedCopy, "copy", rejected)
    else:

        async def rejected(**kwargs):
            assert kwargs["replaces"] == (original["publication_id"],)
            raise RuntimeError("Synthetic record refused")

        monkeypatch.setattr(app.state.shared_publications_repo, "record_publication", rejected)
    response = await client.post("/api/shared/publish", json=source)
    assert response.status_code == (400 if fail == "copy" else 409), response.text
    listed = (await client.get("/api/shared")).json()["files"]
    assert [entry["publication_id"] for entry in listed] == [original["publication_id"]]
    assert (await client.get("/api/shared/sample.txt")).content == b"before"


@pytest.mark.anyio
async def test_republishing_a_changed_source_preserves_a_colleagues_name(ordinary_paths, repo):
    owner, person = _client(repo)
    other, colleague = _client(repo, _user("colleague"))
    source = _own_file(ordinary_paths, person, "notes.txt", b"before")
    other_source = _own_file(ordinary_paths, colleague, "notes.txt", b"other")
    colleague_share = other.post("/api/shared/publish", json={"path": other_source}).json()
    original = owner.post("/api/shared/publish", json={"path": source}).json()
    archive = owner.post("/api/shared/publish", json={"path": source, "folder": "Archive"}).json()
    assert original["path"] == "notes_1.txt" and archive["path"] == "Archive/notes.txt"

    _own_file(ordinary_paths, person, "notes.txt", b"after")
    updated = owner.post("/api/shared/publish", json={"path": source})
    assert updated.status_code == 201, updated.text
    assert updated.json()["replaced_publication_id"] == archive["publication_id"]
    entries = owner.get("/api/shared").json()["files"]
    assert {row["publication_id"] for row in entries} == {colleague_share["publication_id"], updated.json()["publication_id"]}
    assert owner.get("/api/shared/notes.txt").content == b"other"
    assert owner.get("/api/shared/notes_1.txt").content == b"after"
    assert (await repo.publication(original["publication_id"]))["removed_by"] == str(person.id)
    assert (await repo.publication(archive["publication_id"]))["removed_by"] == str(person.id)


@pytest.mark.parametrize("commit_new", [False, True])
@pytest.mark.anyio
async def test_ordinary_replacement_recovery_keeps_the_committed_version(ordinary_paths, repo, commit_new):
    from deerflow.files import shared
    from deerflow.files.shared_attribution import observed_file, stage_observed

    owner, person = _client(repo)
    source = _own_file(ordinary_paths, person, "notes.txt", b"before")
    original = owner.post("/api/shared/publish", json={"path": source}).json()
    original_id = original["publication_id"]
    _own_file(ordinary_paths, person, "notes.txt", b"after")
    state = shared.shared_mutation_state()
    state.acquire()
    try:
        proof = observed_file(state.root / "notes.txt")
        pending = stage_observed(state, "notes.txt", original_id, proof, for_publication=True)
        try:
            candidate = shared.publish_file(
                ordinary_paths.user_files_dir(str(person.id)) / "notes.txt",
                name="notes.txt",
                before_name=pending.remember_replacement,
            )
            if commit_new:
                await repo.record_publication(
                    path=candidate.path,
                    size=candidate.size,
                    sha256=candidate.sha256,
                    published_by=str(person.id),
                    from_thread_id=None,
                    from_path=source,
                    replaces=(original_id,),
                )
        finally:
            # Simulate an interrupted writer leaving its journal for recovery.
            pending.close()
    finally:
        state.close()
    listed = owner.get("/api/shared").json()["files"]
    assert [row["path"] for row in listed] == ["notes.txt"]
    assert (listed[0]["publication_id"] != original_id) is commit_new
    expected = b"after" if commit_new else b"before"
    assert owner.get("/api/shared/notes.txt").content == expected
    state.acquire()
    try:
        assert state.pending_names() == []
    finally:
        state.close()
