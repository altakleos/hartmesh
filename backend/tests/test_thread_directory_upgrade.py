import os
from pathlib import Path

import pytest

from deerflow.persistence.thread_meta.directory_upgrade import DirectoryUpgradeRequired, StorageLayout, admit_thread_storage, migrate_thread_storage
from deerflow.utils.thread_id import thread_storage_name


def legacy(bucket, name, relative):
    artifact = bucket / name / relative
    artifact.parent.mkdir(parents=True)
    artifact.write_text(name)
    return artifact


def test_offline_upgrade_preserves_files_history_and_identifiers(tmp_path):
    per_user = tmp_path / "users/alice/threads"
    fallback = tmp_path / "threads"
    external = tmp_path / "node/threads"
    jsonl = tmp_path / "history/threads"
    layout = StorageLayout(tmp_path, jsonl_bucket=jsonl, provisioner_buckets=(external,))
    attachments = Path("user-data/uploads/report.txt")
    events = Path("runs/run/events.jsonl")
    for bucket, suffix in [(per_user, attachments), (fallback, events), (external, attachments), (jsonl, events)]:
        legacy(bucket, "Example", suffix)
    lower = legacy(per_user, "lowercase", attachments)
    managed = legacy(tmp_path / "spaces/volume/conversations", "Example", attachments)
    with pytest.raises(DirectoryUpgradeRequired):
        admit_thread_storage(layout)
    rows = {"Example": "alice", "lowercase": "alice"}
    plan = migrate_thread_storage(layout, rows, apply=False)
    assert len(plan) == 4
    assert all(src.is_dir() and not dst.exists() for src, dst in plan)
    # Emulate an interrupted offline run after its first atomic rename.
    plan[0][0].rename(plan[0][1])
    assert len(migrate_thread_storage(layout, rows, apply=True)) == 3
    assert migrate_thread_storage(layout, rows, apply=True) == []
    admit_thread_storage(layout)
    for bucket, suffix in [(per_user, attachments), (fallback, events), (external, attachments), (jsonl, events)]:
        assert (bucket / thread_storage_name("Example") / suffix).read_text() == "Example"
    assert lower.read_text() == "lowercase"
    assert managed.read_text() == "Example"
    assert (external / ".hartmesh-thread-storage-v1").is_file()


def test_all_buckets_preflight_before_first_move(tmp_path):
    first = legacy(tmp_path / "threads", "Recorded", "runs/r/events.jsonl")
    second = legacy(tmp_path / "users/bob/threads", "Orphan", "user-data/uploads/orphan")
    with pytest.raises(DirectoryUpgradeRequired, match="Orphan"):
        migrate_thread_storage(StorageLayout(tmp_path), {"Recorded": "alice"}, apply=True)
    assert first.exists() and second.exists()


def test_destination_conflict_preserves_both_directories(tmp_path):
    bucket = tmp_path / "threads"
    old = legacy(bucket, "Recorded", "runs/r/events.jsonl")
    current = legacy(bucket, thread_storage_name("Recorded"), "user-data/uploads/new")
    with pytest.raises(DirectoryUpgradeRequired):
        migrate_thread_storage(StorageLayout(tmp_path), {"Recorded": "alice"}, apply=True)
    assert old.exists() and current.exists()


def test_missing_explicit_volume_never_created(tmp_path):
    external = tmp_path / "missing"
    with pytest.raises((FileNotFoundError, DirectoryUpgradeRequired)):
        migrate_thread_storage(StorageLayout(tmp_path, provisioner_buckets=(external,)), {}, apply=True)
    assert not external.exists()


def test_lowercase_dataset_starts_without_migration_or_database(tmp_path):
    artifact = legacy(tmp_path / "users/alice/threads", "lowercase", "user-data/uploads/file")
    if (artifact.parents[2].with_name("LOWERCASE")).exists():
        # An old, already-populated folding volume needs one inventory check.
        assert migrate_thread_storage(StorageLayout(tmp_path), {"lowercase": "alice"}, apply=True) == []
    admit_thread_storage(StorageLayout(tmp_path))
    assert artifact.read_text() == "lowercase"


@pytest.mark.asyncio
async def test_offline_inventory_honors_future_run_leases(tmp_path):
    from datetime import UTC, datetime, timedelta

    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from deerflow.persistence.base import Base
    from deerflow.persistence.run.model import RunRow
    from deerflow.persistence.thread_meta.model import ThreadMetaRow
    from scripts.migrate_thread_storage import read_database_inventory

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/db")
    try:
        async with engine.begin() as connection:
            await connection.run_sync(lambda c: Base.metadata.create_all(c, tables=[ThreadMetaRow.__table__, RunRow.__table__]))
        async with async_sessionmaker(engine)() as session:
            session.add(ThreadMetaRow(thread_id="Example", user_id="alice"))
            await session.commit()
            assert await read_database_inventory(session) == {"Example": "alice"}
            session.add(RunRow(run_id="old-run", thread_id="example", status="success", user_id="bob"))
            await session.commit()
            # A run identifies another historical spelling, not the file owner.
            assert await read_database_inventory(session) == {"Example": "alice", "example": None}
            session.add(RunRow(run_id="run", thread_id="Example", status="running", lease_expires_at=datetime.now(UTC) + timedelta(days=1)))
            await session.commit()
            with pytest.raises(DirectoryUpgradeRequired, match="lease"):
                await read_database_inventory(session)
    finally:
        await engine.dispose()


def test_candidate_must_belong_to_exact_user(tmp_path):
    artifact = legacy(tmp_path / "users/bob/threads", "Example", "user-data/outputs/report")
    with pytest.raises(DirectoryUpgradeRequired, match="ownership"):
        migrate_thread_storage(StorageLayout(tmp_path), {"Example": "alice"}, apply=True)
    assert artifact.exists()


def test_startup_checks_actual_separate_jsonl_root(tmp_path, monkeypatch):
    from deerflow.persistence.thread_meta.directory_upgrade import gateway_storage_layout

    monkeypatch.chdir(tmp_path)
    home = tmp_path / "home"
    monkeypatch.setenv("DEER_FLOW_HOME", str(home))
    stale = legacy(tmp_path / ".deer-flow/threads", "History", "runs/r/events.jsonl")
    admit_thread_storage(gateway_storage_layout("db"))
    with pytest.raises(DirectoryUpgradeRequired):
        admit_thread_storage(gateway_storage_layout("jsonl"))
    assert stale.exists()


def require_folding_tmp(tmp_path):
    probe = tmp_path / ".case-probe"
    probe.touch()
    if not probe.with_name(".CASE-PROBE").exists():
        if os.getenv("HARTMESH_REQUIRE_CASEFOLD") == "1":
            pytest.fail("expected a case-insensitive backing filesystem")
        pytest.skip("requires a case-insensitive backing filesystem")


def test_folding_volume_upgrade_and_retry(tmp_path):
    require_folding_tmp(tmp_path)
    bucket = tmp_path / "users/alice/threads"
    raw = legacy(bucket, "Example", "user-data/uploads/report")
    lower = legacy(bucket, "lower", "user-data/outputs/old")
    rows = {"Example": "alice", "lower": "alice"}
    with pytest.raises(DirectoryUpgradeRequired):
        admit_thread_storage(StorageLayout(tmp_path))
    assert len(migrate_thread_storage(StorageLayout(tmp_path), rows, apply=True)) == 1
    assert not raw.exists()
    assert lower.read_text() == "lower"
    assert (bucket / thread_storage_name("Example") / "user-data/uploads/report").read_text() == "Example"
    assert migrate_thread_storage(StorageLayout(tmp_path), rows, apply=True) == []
    admit_thread_storage(StorageLayout(tmp_path))


def test_folding_volume_ambiguous_ownership_stops_all_moves(tmp_path):
    require_folding_tmp(tmp_path)
    first = legacy(tmp_path / "threads", "Known", "runs/r/events.jsonl")
    shared = legacy(tmp_path / "users/alice/threads", "example", "user-data/uploads/report")
    rows = {"Known": "alice", "Example": "alice", "example": "alice"}
    with pytest.raises(DirectoryUpgradeRequired, match="ownership"):
        migrate_thread_storage(StorageLayout(tmp_path), rows, apply=True)
    assert first.read_text() == "Known"
    assert shared.read_text() == "example"


def test_clean_cli_plan_needs_no_existing_sqlite_file(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from scripts import migrate_thread_storage as cli

    db = tmp_path / "db/deerflow.db"
    config = SimpleNamespace(database=SimpleNamespace(backend="sqlite", sqlite_path=str(db)), run_events=SimpleNamespace(backend="memory"))
    monkeypatch.setattr(cli, "get_app_config", lambda: config)
    monkeypatch.setenv("DEER_FLOW_HOME", str(tmp_path))
    assert cli.main([]) == 0
    assert list(tmp_path.iterdir()) == []
    assert cli.main(["--apply", "--offline"]) == 0
    assert not db.exists()


def test_inventory_preserves_recorded_null_owner_and_rejects_duplicate_rows(tmp_path):
    from scripts.migrate_thread_storage import load_inventory

    source = tmp_path / "inventory.json"
    source.write_text('[{"thread_id":"Example","user_id":"alice"}]')
    with pytest.raises(ValueError, match="Conflicting"):
        load_inventory(source, {"Example": None})
    source.write_text('[{"thread_id":"Example","user_id":"alice"},{"thread_id":"Example","user_id":"alice"}]')
    with pytest.raises(ValueError, match="Duplicate"):
        load_inventory(source, {})


def test_offline_snapshot_restores_pre_cutover_links_files_and_metadata(tmp_path):
    import shutil
    import sqlite3

    home = tmp_path / "home"
    attachment = legacy(home / "users/alice/threads", "Example", "user-data/outputs/report.txt")
    history = legacy(home / "threads", "Example", "runs/r/events.jsonl")
    link = "/api/threads/Example/artifacts/mnt/user-data/outputs/report.txt"
    with sqlite3.connect(home / "deerflow.db") as db:
        db.execute("CREATE TABLE history (thread_id TEXT, link TEXT)")
        db.execute("INSERT INTO history VALUES (?, ?)", ("Example", link))
    snapshot = shutil.copytree(home, tmp_path / "snapshot")
    migrate_thread_storage(StorageLayout(home), {"Example": "alice"}, apply=True)
    restored = shutil.copytree(snapshot, tmp_path / "restore")
    assert (restored / attachment.relative_to(home)).read_text() == "Example"
    assert (restored / history.relative_to(home)).read_text() == "Example"
    with sqlite3.connect(restored / "deerflow.db") as db:
        assert db.execute("SELECT thread_id, link FROM history").fetchone() == ("Example", link)
    assert not (restored / "threads" / thread_storage_name("Example")).exists()


def test_held_sandbox_acquire_lock_refuses_offline_move(tmp_path):
    fcntl = pytest.importorskip("fcntl")
    bucket = tmp_path / "threads"
    old = legacy(bucket, "Example", "runs/r/events.jsonl")
    with (bucket / "Example/sandbox.lock").open("wb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with pytest.raises(DirectoryUpgradeRequired, match="lock"):
            migrate_thread_storage(StorageLayout(tmp_path), {"Example": "alice"}, apply=True)
    assert old.exists()


def test_mounted_bucket_gets_independent_qualification(tmp_path, monkeypatch):
    from deerflow.persistence.thread_meta import directory_upgrade

    layout = StorageLayout(tmp_path)
    admit_thread_storage(layout)
    bucket = tmp_path / "users/alice/threads"
    artifact = legacy(bucket, "lower", "user-data/uploads/file")
    monkeypatch.setattr(directory_upgrade, "_mounts", lambda: {bucket})
    monkeypatch.setattr(directory_upgrade, "_folds", lambda path: True)
    with pytest.raises(DirectoryUpgradeRequired):
        admit_thread_storage(layout)
    assert migrate_thread_storage(layout, {"lower": "alice"}, apply=True) == []
    admit_thread_storage(layout)
    assert artifact.read_text() == "lower"


def test_nested_mount_inside_thread_stops_move(tmp_path, monkeypatch):
    from deerflow.persistence.thread_meta import directory_upgrade

    bucket = tmp_path / "threads"
    artifact = legacy(bucket, "Example", "user-data/uploads/file")
    monkeypatch.setattr(directory_upgrade, "_mounts", lambda: {artifact.parent})
    with pytest.raises(DirectoryUpgradeRequired, match="Unmount"):
        migrate_thread_storage(StorageLayout(tmp_path), {"Example": "alice"}, apply=True)
    assert artifact.exists()


@pytest.mark.skipif(os.name == "nt", reason="POSIX operator/service UIDs use directory modes")
def test_offline_marker_readable_by_gateway_service_user(tmp_path):
    import stat

    bucket = tmp_path / "node/threads"
    bucket.mkdir(parents=True)
    migrate_thread_storage(StorageLayout(None, provisioner_buckets=(bucket,)), {}, apply=True)
    for marker in bucket.iterdir():
        assert stat.S_IMODE(marker.stat().st_mode) == 0o644


def test_jsonl_only_qualification_never_qualifies_user_buckets(tmp_path, monkeypatch):
    from deerflow.persistence.thread_meta import directory_upgrade

    first = legacy(tmp_path / "users/alice/threads", "ordinary", "user-data/uploads/file")
    admit_thread_storage(StorageLayout(None, jsonl_bucket=tmp_path / "threads"))
    monkeypatch.setattr(directory_upgrade, "_folds", lambda path: True)
    with pytest.raises(DirectoryUpgradeRequired):
        admit_thread_storage(StorageLayout(tmp_path))
    assert first.exists()


def test_custom_jsonl_cli_qualifies_only_existing_bucket(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from scripts import migrate_thread_storage as cli

    monkeypatch.setattr(cli, "get_app_config", lambda: SimpleNamespace(database=None))
    bucket = tmp_path / "custom/threads"
    assert cli.main(["--jsonl-bucket", str(bucket), "--apply", "--offline"]) == 1
    assert not bucket.exists()
    bucket.mkdir(parents=True)
    assert cli.main(["--jsonl-bucket", str(bucket), "--apply", "--offline"]) == 0
    assert (bucket / ".hartmesh-ordinary-storage-v1").is_file()
    assert not (bucket / ".hartmesh-thread-storage-v1").exists()
    assert not (bucket.parent / ".hartmesh-ordinary-storage-v1").exists()


def test_peer_qualifying_fresh_folding_root_during_admission(tmp_path, monkeypatch):
    from deerflow.persistence.thread_meta import directory_upgrade

    legacy(tmp_path / "threads", "lower", "user-data/uploads/report")

    def concurrent_first_write(_):
        directory_upgrade._qualify(tmp_path)
        return True

    monkeypatch.setattr(directory_upgrade, "_folds", concurrent_first_write)
    admit_thread_storage(StorageLayout(tmp_path))
