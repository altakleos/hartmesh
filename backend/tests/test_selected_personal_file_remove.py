"""A selected personal file can only be removed at its observed revision."""

import pytest
from test_file_browser_shared_remove import published
from test_shared_router import _client, _own_file, _user
from test_shared_router import paths as paths_fixture
from test_shared_router import repo as repo_fixture
from test_storage_feature_routes import feature_app as feature_app_fixture

from app.gateway.routers import file_browser, files

feature_app = feature_app_fixture
paths = paths_fixture
repo = repo_fixture
PERSONAL = "/api/file-browser/v1/personal"


@pytest.mark.anyio
async def test_ordinary_selected_delete_compares_the_opened_file(paths, repo, monkeypatch):
    monkeypatch.setattr("deerflow.config.paths._paths", paths)
    owner, person = _client(repo)
    stranger, _ = _client(repo, _user("stranger"))
    for client in (owner, stranger):
        client.app.include_router(file_browser.router)
        client.app.include_router(files.router)
    area = "notes/"
    path = area + "one.txt"
    source = _own_file(paths, person, path, b"before")
    shared = owner.post("/api/shared/publish", json={"path": source})
    assert shared.status_code == 201, shared.text

    def selected():
        response = owner.get(PERSONAL + "/selection", params={"path": path})
        assert response.status_code == 200, response.text
        return response.json()["revision"]

    original_revision = selected()
    _own_file(paths, person, path, b"change")
    delete = "/api/files/" + path
    refused = owner.delete(delete, params={"expected_revision": original_revision})
    assert refused.status_code == 409 and refused.json() == {"code": "file-changed"}
    assert owner.get(delete).content == b"change"
    assert stranger.delete(delete, params={"expected_revision": selected()}).status_code == 404
    assert stranger.delete(f"/api/files/..%2F{person.id}%2Ffiles%2Fnotes%2Fone.txt").status_code == 400
    assert owner.get(delete).content == b"change"
    current_revision = selected()
    assert current_revision != original_revision
    assert owner.delete(delete, params={"expected_revision": current_revision}).status_code == 200
    assert owner.delete(delete, params={"expected_revision": current_revision}).status_code == 404
    listing = owner.get(PERSONAL + "/folder")
    assert listing.status_code == 200 and listing.json()["files"] == []
    assert (paths.user_files_dir(str(person.id)) / "notes").is_dir()
    assert owner.get("/api/shared/one.txt").content == b"before"
    assert owner.get("/api/shared").json()["files"][0]["publication_id"] == shared.json()["publication_id"]
    _own_file(paths, person, path, b"legacy")
    assert owner.delete(delete).status_code == 200


@pytest.mark.asyncio
async def test_managed_selected_delete_compares_the_opened_file(feature_app):
    client, _, _, catalog, _, _, bob, current_user = feature_app
    copied, _, company_file, _ = await published(feature_app)
    mine = next(volume.data_path / "files" / company_file.name for volume in catalog.verified.values() if (volume.data_path / "files" / company_file.name).is_file())
    url = f"/api/files/{mine.name}"

    async def selected():
        result = await client.get(PERSONAL + "/selection", params={"path": mine.name})
        assert result.status_code == 200, result.text
        return result.json()["revision"]

    original_revision = await selected()
    mine.write_bytes(b"protected")
    refused = await client.delete(url, params={"expected_revision": original_revision})
    assert refused.status_code == 409 and refused.json() == {"code": "file-changed"}
    assert mine.read_bytes() == b"protected"
    new_revision = await selected()
    assert new_revision != original_revision
    owner = current_user[0]
    current_user[0] = bob
    try:
        forbidden = await client.delete(url, params={"expected_revision": new_revision})
        assert forbidden.status_code == 404
    finally:
        current_user[0] = owner
    assert mine.read_bytes() == b"protected"
    assert (await client.delete(url, params={"expected_revision": new_revision})).status_code == 200
    assert (await client.delete(url, params={"expected_revision": new_revision})).status_code == 404
    assert mine.parent.is_dir()
    listing = await client.get(PERSONAL + "/folder")
    assert listing.status_code == 200 and listing.json()["files"] == []
    assert (await client.get("/api/shared/sample.txt")).content == b"shared note"
    assert (await client.get("/api/shared")).json()["files"][0]["publication_id"] == copied["publication_id"]
    mine.write_bytes(b"legacy")
    assert (await client.delete(url)).status_code == 200
