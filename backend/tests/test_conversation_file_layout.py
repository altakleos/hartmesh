import os
from types import SimpleNamespace

from _router_auth_helpers import make_authed_test_app
from fastapi.testclient import TestClient

from app.gateway.auth.models import User
from app.gateway.deps import get_config
from app.gateway.routers import artifacts, uploads
from deerflow.config import paths


def test_upload_urls_and_deletion_preserve_the_conversation_id(tmp_path, monkeypatch, record_property):
    probe = tmp_path / "FileSystemProbe"
    probe.touch()
    folding = (tmp_path / "filesystemprobe").exists()
    record_property("case_sensitive_filesystem", not folding)
    if os.getenv("HARTMESH_REQUIRE_CASEFOLD") == "1":
        assert folding, "This qualification requires a case-insensitive test directory"
    user = User(email="files@example.com")
    app = make_authed_test_app(user_factory=lambda: user, bind_current_user=True)
    app.include_router(uploads.router)
    app.include_router(artifacts.router)
    app.dependency_overrides[get_config] = lambda: SimpleNamespace()
    storage = paths.Paths(tmp_path)
    monkeypatch.setattr(paths, "_paths", storage)
    monkeypatch.setattr(uploads, "get_sandbox_provider", lambda: SimpleNamespace(uses_thread_data_mounts=True))

    documents = {"CaseOne": b"first report", "caseone": b"second report"}
    links = {}
    with TestClient(app) as client:
        for conversation, data in documents.items():
            url = f"/api/threads/{conversation}/uploads"
            response = client.post(url, files={"files": ("report.txt", data)})
            assert response.status_code == 200, response.text
            (entry,) = response.json()["files"]
            assert entry["filename"] == "report.txt"
            links[conversation] = entry["artifact_url"]
            assert links[conversation] == f"/api/threads/{conversation}/artifacts/mnt/user-data/uploads/report.txt"

        buckets = tmp_path / "users" / str(user.id) / "threads"
        assert {entry.name for entry in buckets.iterdir()} == {"~436173654f6e65", "caseone"}
        for conversation, data in documents.items():
            response = client.get(links[conversation])
            assert response.status_code == 200, response.text
            assert response.content == data

        response = client.delete("/api/threads/CaseOne/uploads/report.txt")
        assert response.status_code == 200, response.text
        assert client.get("/api/threads/CaseOne/uploads/list").json()["files"] == []
        (remaining,) = client.get("/api/threads/caseone/uploads/list").json()["files"]
        assert remaining["artifact_url"] == links["caseone"]
        assert client.get(links["caseone"]).content == documents["caseone"]
