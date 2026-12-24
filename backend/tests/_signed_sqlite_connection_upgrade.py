"""Run one SQLite rehearsal phase under the installed code of a release image."""

import asyncio
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

import _compose_stored_text_fixture as stored_text
import sqlalchemy as sa
from _compose_connection_fixture import CONNECTION_TABLES, GRANTS, PERSONAL_ID, candidate_change, digest, new_empty_tables, schema_tables, seed_accounts, stored_snapshot
from sqlalchemy.ext.asyncio import create_async_engine

OWNER = "sqlite-rehearsal-owner"
INSTANCE = "3" * 32
FIXTURE_ENV = {"HARTMESH_PROVIDER_KEYS_SECRET": "fixture-only-sqlite-upgrade-wrapping-secret"}


def backup(source, target):
    with closing(sqlite3.connect(source)) as original, closing(sqlite3.connect(target)) as destination:
        original.backup(destination)


async def start_database(path):
    from deerflow.persistence.bootstrap import bootstrap_schema

    engine = create_async_engine(sa.URL.create("sqlite+aiosqlite", database=str(path)))
    try:
        await bootstrap_schema(engine, backend="sqlite")
    finally:
        await engine.dispose()


def seed_synth(engine, instance, owner):
    import deerflow.persistence.models  # noqa: F401 -- register the installed models
    from deerflow.persistence.base import Base

    with engine.begin() as db:
        tables = Base.metadata.tables
        db.execute(tables["agent_definition_revisions"].insert().values(revision=instance, owner_id=owner, config={}, soul=""))
        db.execute(
            tables["agent_instances"]
            .insert()
            .values(
                id=instance,
                principal_id=f"agent:{instance}",
                name="Connection rehearsal",
                creator_id=owner,
                owner_id=owner,
                creation_id=instance,
                creation_request={},
                definition_revision=instance,
                status="provisioning",
                sharing="shared",
                generation=1,
                owner_set_how="created",
            )
        )


def snapshot(engine, cipher):
    from deerflow.persistence.bootstrap import _MIGRATIONS_DIR

    versions = Path(_MIGRATIONS_DIR) / "versions"
    tables = stored_snapshot(engine, cipher)
    for table, migration in [(name, "0060_connection_sign_in.py") for name in CONNECTION_TABLES] + [(GRANTS, "0061_synth_connection_grants.py")]:
        assert (table in tables) == (versions / migration).is_file(), f"installed schema differs from the image for {table}"
    with engine.connect() as db:
        rows = db.execute(sa.text("SELECT * FROM mcp_oauth_tokens WHERE server_key = 'sqlite-rehearsal'")).mappings().all()
        assert len(rows) == 1, "the pre-upgrade connection must survive"
        assert not db.exec_driver_sql("PRAGMA foreign_key_check").first(), "foreign-key violation during the SQLite rehearsal"
        return {"revision": db.scalar(sa.text("SELECT version_num FROM alembic_version")), "legacy_token_row_sha256": digest(dict(rows[0])), "tables": tables, "stored_text": stored_text.read(db)["documents"]}


def pack_projection(engine, preserved, installed_pack, *, start=False):
    from types import SimpleNamespace

    from sqlalchemy.orm import sessionmaker

    from app.connections.accounts import read_connections
    from app.connections.service import build_service
    from deerflow.mcp.service_catalog import load_service_pack

    results = {}
    for mode, path in (("none", None), ("installed", installed_pack)):
        catalogue = load_service_pack(path)
        expected = "ready" if path else "none"
        assert catalogue.report.state == expected, f"expected {mode} service pack state {expected}, got {catalogue.report.state}"
        service = build_service(
            SimpleNamespace(connection_sign_in=SimpleNamespace(public_base_url="https://fixture.example")),
            environ=FIXTURE_ENV,
            sessions=sessionmaker(engine),
            catalog=catalogue,
            read_extensions=dict,
        )
        if start:
            service.startup()
        member = read_connections(service, OWNER, False)
        report = service.pack()
        if path:
            assert report["digest"] and report["offered"]
            if preserved:
                [mail] = member["services"]
                assert mail["service_id"] == "sample-mail" and mail["personal"]["state"] == "connected"
                rows = {row["service_id"]: row for row in service.services()["services"]}
                assert rows["sample-mail"]["enabled"] and rows["sample-mail"]["setup"] == "ready"
        else:
            assert report["digest"] is None and report["offered"] == []
            assert all(row["status"] == "no-longer-offered" for row in member["services"])
            retained = {row["service_id"]: row for row in report["orphans"]}
            if preserved:
                assert retained["sample-mail"]["connections"]["personal"] == 1 and retained["sample-mail"]["enabled"]
                assert retained["sample-board"]["enabled"] and retained["sample-suite"]["client"]
                assert retained["sample-reach"]["connections"]["company"] == 1
        results[mode] = {"state": report["state"], "digest": report["digest"], "orphans": report["orphans"]}
    return results


def rehearse_pack_modes(database, preserved, installed_pack):
    # Starting with the pack stamps legacy credentials. Use a separate copy so
    # the database that goes through the upgrade and return retains its exact rows.
    with TemporaryDirectory(dir=database.parent) as scratch:
        copy = Path(scratch) / database.name
        backup(database, copy)
        engine = sa.create_engine(sa.URL.create("sqlite", database=str(copy)))
        try:
            return pack_projection(engine, preserved, installed_pack, start=True)
        finally:
            engine.dispose()


def rehearse(phase, directory, way_back, *, installed_pack=Path("/srv/hartmesh/operator/product")):
    database = directory / "app.sqlite"
    saved = directory / "snapshot.sqlite"
    assert phase in ("older", "candidate", "return") and way_back in ("snapshot", "bundle")
    if phase == "older":
        assert not database.exists(), "the older image needs a fresh SQLite directory"
    else:
        assert database.is_file() and saved.is_file()
    if phase == "return" and way_back == "snapshot":
        backup(saved, database)
    asyncio.run(start_database(database))
    engine = sa.create_engine(sa.URL.create("sqlite", database=str(database)))
    try:
        cipher = None
        if schema_tables(engine):
            from app.connections.cipher import connections_cipher

            cipher = connections_cipher(FIXTURE_ENV)
        if phase == "older":
            with engine.begin() as db:
                db.execute(sa.text("INSERT INTO mcp_oauth_tokens (scope,owner_user_id,server_key,config_fingerprint,version,updated_at) VALUES ('deployment','','sqlite-rehearsal','preserve',1,0)"))
                stored_text.seed(db, OWNER)
            if cipher:
                seed_accounts(engine, cipher, OWNER)
            report = snapshot(engine, cipher)
            backup(database, saved)
        elif phase == "candidate":
            previous = json.loads((directory / "older.json").read_text())
            current = snapshot(engine, cipher)
            assert current["legacy_token_row_sha256"] == previous["legacy_token_row_sha256"], "the upgrade changed the stored by-address token"
            assert current["stored_text"] == previous["stored_text"], "the upgrade changed stored text, which SQLite can open"
            new = new_empty_tables(previous["tables"], current["tables"])
            packs = rehearse_pack_modes(database, bool(previous["tables"]), installed_pack)
            assert snapshot(engine, cipher) == current
            instance = ""
            if GRANTS in current["tables"]:
                instance = INSTANCE
                seed_synth(engine, instance, OWNER)
            assert candidate_change(engine, cipher, OWNER, instance), "the candidate did not write its fixture credentials"
            changed = snapshot(engine, cipher)
            assert changed != current, "the candidate did not change any persisted data"
            if instance:
                assert changed["tables"][GRANTS]["count"] == current["tables"][GRANTS]["count"] + 1
                with engine.connect() as db:
                    grantee = db.execute(
                        sa.text("SELECT user_id FROM synth_connection_grants WHERE agent_instance_id = :instance AND connection_id = :connection AND granted_at IS NOT NULL"),
                        {"instance": instance, "connection": PERSONAL_ID},
                    ).scalar_one()
                    assert grantee == OWNER
            report = {"before_write": current, "after_write": changed, "new_empty_tables": new, "packs": packs}
        else:
            report = snapshot(engine, cipher)
            expected = json.loads((directory / "older.json").read_text()) if way_back == "snapshot" else json.loads((directory / "candidate.json").read_text())["after_write"]
            assert report == expected, "the older image cannot recover the expected populated data"
    finally:
        engine.dispose()
    (directory / f"{phase}.json").write_text(json.dumps(report, sort_keys=True), encoding="utf-8")
    return report


if __name__ == "__main__":
    phase, directory, way_back = sys.argv[1:]
    print(json.dumps(rehearse(phase, Path(directory), way_back), sort_keys=True))
