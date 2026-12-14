"""Serve the real file routes on a small disposable filesystem for browser checks."""

import os
from pathlib import Path

import pytest
import uvicorn
from langgraph.store.memory import InMemoryStore
from test_compose_native_file_sources import native_request
from test_storage_feature_routes import THREAD
from test_storage_feature_routes import feature_app as feature_app_fixture

from app.gateway.routers import uploads
from deerflow.persistence.spaces.files import SpaceBackingRow
from deerflow.persistence.thread_meta.memory import MemoryThreadMetaStore
from deerflow.spaces.contract import PrincipalRef

feature_app = feature_app_fixture
MEBIBYTE = 1 << 20


@pytest.mark.asyncio
async def test_serve_full_storage(feature_app):
    _, app, files, catalog, _, user, _, _ = feature_app
    native_request(app)
    app.include_router(uploads.router)
    owner = str(user.id)
    app.state.thread_store = MemoryThreadMetaStore(InMemoryStore())
    await app.state.thread_store.create(THREAD, user_id=owner, metadata={"title": "Draft checklist"})
    actor = PrincipalRef("human", owner)
    personal = next(space for space in await files.registry.list(actor=actor) if space.custody.kind == "personal")
    async with files.registry._sf() as session:
        binding = await session.get(SpaceBackingRow, personal.backing_handle)
    volume = catalog.verified[binding.slot_id]

    root = Path("/storage-proof")
    assert root.is_mount() and volume.data_path.is_relative_to(root)
    size = os.statvfs(root)
    assert 16 * MEBIBYTE <= size.f_blocks * size.f_frsize <= 32 * MEBIBYTE
    outputs = volume.data_path / f"conversations/{THREAD}/user-data/outputs"
    outputs.mkdir(parents=True)
    (outputs / "report.txt").write_bytes(b"q" * (7 * MEBIBYTE))
    free = os.statvfs(root)
    # Leave room for SQL and staging metadata. All three operations still
    # require more bytes than the real destination filesystem has available.
    with (root / "fill").open("xb") as filler:
        os.posix_fallocate(filler.fileno(), 0, free.f_bavail * free.f_frsize - 4 * MEBIBYTE)

    @app.get("/health")
    async def health():
        return {"status": "ready"}

    port = int(os.environ.get("HARTMESH_STORAGE_REFUSAL_TEST_PORT", "3420"))
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, lifespan="off", access_log=False))
    await server.serve()
