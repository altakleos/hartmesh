"""Private queued captures and ordinary/Home publication under real file authority."""

import hashlib
import io
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from _storage_spaces_test_support import BOB, operation
from fastapi import HTTPException, Request
from sqlalchemy import select
from starlette.datastructures import UploadFile
from test_agent_file_http import file_app
from test_agent_files import backing_root
from test_agent_instances import instances as instances
from test_compose_native_file_sources import native_request
from test_conversation_file_import import site as site
from test_storage_feature_routes import feature_app as feature_app

from app.gateway import run_input_files as queued
from app.gateway.run_input_cleanup import cleanup_abandoned_queued_uploads
from deerflow.config.paths import Paths
from deerflow.persistence.agent_instances.model import AgentInstanceGrantRow
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.run.sql import RunRepository
from deerflow.persistence.spaces.files import SpaceFileOperationRow

CONFIG = SimpleNamespace(uploads={"auto_convert_documents": False})


def routes(app, thread, owner, monkeypatch, base):
    monkeypatch.setattr(queued, "get_paths", lambda: base)
    stages = []

    @app.post("/test/stage")
    async def stage(request: Request, second: str | None = None):
        uploads = [UploadFile(io.BytesIO(await request.body()), filename="revision.csv")]
        if second is not None:
            uploads.append(UploadFile(io.BytesIO(second.encode()), filename="revision.csv"))
        stage_id, files = await queued.stage_input_files(thread, owner, uploads, CONFIG, request=request, run_id="parent")
        stages.append((stage_id, files))
        return files

    @app.post("/test/deliver/{slot}")
    async def deliver(slot: int, request: Request, lose_receipt: bool = False):
        async def record(_files):
            if lose_receipt:
                raise HTTPException(503, "Database unavailable")

        return await queued.publish_input_files(thread, owner, *stages[slot], request=request, config=CONFIG, on_published=record)

    return stages


@pytest.mark.asyncio
async def test_user_volume_queued_files_reconcile_and_sweep_after_restart(feature_app, monkeypatch):  # noqa: F811
    client, app, files, catalog, base, alice, _, _ = feature_app
    native_request(app)
    owner, thread = str(alice.id), "later"
    app.state.thread_store.get = AsyncMock(return_value={"thread_id": thread, "user_id": owner, "incarnation": "epoch"})
    stages = routes(app, thread, owner, monkeypatch, base)
    root = next(volume for volume in catalog.verified.values() if volume.spec.kind == "user")
    public = root.data_path / "conversations/later/user-data/uploads"

    for data in (b"one", b"two", b"cancelled"):
        reply = await client.post("/test/stage", content=data)
        assert reply.status_code == 200, reply.text
        assert reply.json()[0]["sha256"] == hashlib.sha256(data).hexdigest()
    assert not public.exists() and not (base.base_dir / "users").exists()
    assert sorted(p.read_bytes() for p in root.control_path.glob("queued-input-*")) == [b"cancelled", b"one", b"two"]
    assert (await client.post("/test/deliver/0?lose_receipt=true")).status_code == 503
    assert (await client.post("/test/deliver/0")).json()[0]["filename"] == "revision.csv"
    # Stop after the database receipt, before the redundant private unlink.
    with monkeypatch.context() as interrupted:

        def interrupted_cleanup(*_):
            raise OSError("cleanup interrupted")

        interrupted.setattr(queued, "_remove", interrupted_cleanup)
        assert (await client.post("/test/deliver/1")).json()[0]["filename"] == "revision_1.csv"
    assert {p.name: p.read_bytes() for p in public.iterdir()} == {"revision.csv": b"one", "revision_1.csv": b"two"}
    stage_id = stages[2][0]
    sf = files.registry._sf
    async with sf.kw["bind"].begin() as connection:
        await connection.run_sync(RunRow.__table__.create, checkfirst=True)
    published = {"status": "applied", "attachment_stage": {"id": stages[1][0], "published": True}}
    pending = {"status": "pending", "attachment_stage": {"id": stage_id}}
    async with sf() as session, session.begin():
        session.add(RunRow(run_id="parent", thread_id=thread, user_id=owner, status="success", run_inputs_json={"items": [published, pending]}))
    assert await cleanup_abandoned_queued_uploads(RunRepository(sf), app) == 1
    assert sorted(p.read_bytes() for p in root.control_path.glob("queued-input-*")) == [b"cancelled"]
    async with sf() as session, session.begin():
        parent = await session.get(RunRow, "parent")
        parent.run_inputs_json = {"items": [published, {**pending, "status": "cancelled"}]}
    assert await cleanup_abandoned_queued_uploads(RunRepository(sf), app) == 1
    assert not list(root.control_path.glob("queued-input-*"))
    assert (public / "revision.csv").read_bytes() == b"one"


@pytest.mark.asyncio
async def test_synth_queue_rechecks_revocation_and_delivers_to_conversation(instances, monkeypatch, tmp_path):  # noqa: F811
    app, agents, agent, authority, sf = await file_app(instances, monkeypatch, actor=BOB)
    app.state.storage_spaces = agents.files
    async with sf() as session, session.begin():
        session.add(AgentInstanceGrantRow(instance_id=agent.id, user_id="bob"))
    chat = await authority.create(actor=BOB, instance_id=agent.id, creation_id=operation())
    thread = chat["thread_id"]
    base = Paths(tmp_path / "state")
    stages = routes(app, thread, "bob", monkeypatch, base)
    root = await backing_root(instances, agent)
    uploads = root / f"conversations/{thread}/uploads"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", cookies={"access_token": "fixture"}) as client:
        for data in (b"one", b"two", b"revoked"):
            result = await client.post("/test/stage", content=data)
            assert result.status_code == 200, result.text
        assert not list(uploads.glob("*"))
        assert not (base.base_dir / "users").exists()
        assert (await client.post("/test/deliver/0?lose_receipt=true")).status_code == 503
        # A completed Home receipt still needs the right bytes for this new run.
        (uploads / "revision.csv").write_bytes(b"a later edit")
        assert (await client.post("/test/deliver/0")).status_code == 409
        (uploads / "revision.csv").write_bytes(b"one")
        for slot, data in enumerate((b"one", b"two")):
            result = await client.post(f"/test/deliver/{slot}")
            assert result.status_code == 200, result.text
            [metadata] = result.json()
            assert metadata["path"] == f"/mnt/spaces/home/conversations/{thread}/uploads/{metadata['filename']}"
            assert (uploads / metadata["filename"]).read_bytes() == data
        async with sf() as session, session.begin():
            puts = (await session.scalars(select(SpaceFileOperationRow).where(SpaceFileOperationRow.space_id == agent.home_id))).all()
            assert {p.request["path"] for p in puts if p.request.get("action") == "put"} == {f"conversations/{thread}/uploads/{p.name}" for p in uploads.iterdir()}
            await session.delete(await session.get(AgentInstanceGrantRow, (agent.id, "bob")))
        assert (await client.post("/test/deliver/2")).status_code in (403, 404)
        await queued.discard_input_files(thread, "bob", stages[2][0], app=app)
        assert sorted(p.read_bytes() for p in uploads.iterdir()) == [b"one", b"two"]


@pytest.mark.asyncio
async def test_quota_refusal_uses_the_managed_volume_and_removes_partial_capture(feature_app, monkeypatch):  # noqa: F811
    client, app, _, catalog, base, alice, _, _ = feature_app
    native_request(app)
    owner, thread = str(alice.id), "later"
    app.state.thread_store.get = AsyncMock(return_value={"thread_id": thread, "user_id": owner, "incarnation": "epoch"})
    routes(app, thread, owner, monkeypatch, base)
    root = next(volume for volume in catalog.verified.values() if volume.spec.kind == "user")
    available = os.fstatvfs
    probes = []

    def almost_full(fd):
        from pathlib import Path

        if Path(f"/proc/self/fd/{fd}").readlink().parent == root.control_path:
            probes.append(fd)
            return SimpleNamespace(f_bavail=1, f_frsize=1, f_favail=1)
        return available(fd)

    monkeypatch.setattr(queued.os, "fstatvfs", almost_full)
    response = await client.post("/test/stage", content=b"over limit")
    assert response.status_code == 507 and probes
    assert not list(root.control_path.glob("queued-input-*"))
    assert not list((base.base_dir / "queued-inputs").glob("*.json"))
    assert not (root.data_path / "conversations/later/user-data/uploads").exists()


def test_legacy_capture_is_private_and_changed_incarnation_cannot_publish(site, monkeypatch):
    routes(site.app, "later", site.owner, monkeypatch, site.paths)
    assert site.client.post("/test/stage", content=b"legacy-one").status_code == 200
    assert site.client.post("/test/stage", content=b"legacy-two").status_code == 200
    private = site.paths.thread_dir("later", user_id=site.owner) / ".queued-uploads"
    assert sorted(p.read_bytes() for p in private.iterdir()) == [b"legacy-one", b"legacy-two"]
    assert not list(site.destination.iterdir())
    info = site.client.post("/test/deliver/0").json()[0]
    assert (site.destination / info["filename"]).read_bytes() == b"legacy-one"
    site.rows["later"]["incarnation"] = "replacement"
    assert site.client.post("/test/deliver/1").status_code == 409
    assert [p.read_bytes() for p in private.iterdir()] == [b"legacy-two"]


def test_interrupted_multi_file_publication_reuses_the_already_saved_file(site, monkeypatch):
    routes(site.app, "later", site.owner, monkeypatch, site.paths)
    assert site.client.post("/test/stage?second=two", content=b"one").status_code == 200
    read = queued._read_file

    def interrupt_second(target, manifest, stage_id, offset, file):
        if offset:
            raise HTTPException(503, "Unavailable")
        return read(target, manifest, stage_id, offset, file)

    with monkeypatch.context() as interrupted:
        interrupted.setattr(queued, "_read_file", interrupt_second)
        assert site.client.post("/test/deliver/0").status_code == 503
    assert {path.name: path.read_bytes() for path in site.destination.iterdir()} == {"revision.csv": b"one"}
    files = site.client.post("/test/deliver/0").json()
    assert [f["filename"] for f in files] == ["revision.csv", "revision_1.csv"]
    assert {path.name: path.read_bytes() for path in site.destination.iterdir()} == {"revision.csv": b"one", "revision_1.csv": b"two"}


@pytest.mark.parametrize("change", ["edit", "remove"])
def test_first_file_changing_while_the_next_is_saved_withholds_the_batch(site, monkeypatch, change):
    from app.gateway import conversation_file_upload

    routes(site.app, "later", site.owner, monkeypatch, site.paths)
    assert site.client.post("/test/stage?second=two", content=b"one").status_code == 200
    attach = conversation_file_upload.attach_captured

    async def edit_during_batch(*args, **kwargs):
        saved = await attach(*args, **kwargs)
        if saved["filename"] == "revision_1.csv":
            first = site.destination / "revision.csv"
            if change == "edit":
                first.write_bytes(b"someone else's revision")
            else:
                first.unlink()
        return saved

    monkeypatch.setattr(conversation_file_upload, "attach_captured", edit_during_batch)
    assert site.client.post("/test/deliver/0").status_code == 409
    assert list((site.paths.base_dir / "queued-inputs").glob("*.json"))
