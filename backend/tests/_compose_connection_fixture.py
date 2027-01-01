"""Run inside each signed Gateway to exercise connection data on its mounted volume."""

import asyncio
import hashlib
import json
import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import sqlalchemy as sa

CONNECTION_TABLES = ("connection_clients", "connection_services", "service_connections", "service_sign_ins")
GRANTS = "synth_connection_grants"
ACTIVE = "rehearsal-by-address"
INACTIVE = "rehearsal-by-address-off"
PERSONAL = "rehearsal-personal"
TOKEN = "fixture-by-address-token"
PERSONAL_ID = "a" * 32
COMPANY_ID = "b" * 32
STATE = hashlib.sha256(b"fixture-state").hexdigest()
EXPECTED_ISSUED_HOSTS = {
    ("connection_clients", "sample-suite"): ["id.example.com"],
    ("service_connections", PERSONAL_ID): ["id.example.com", "mail.example.com"],
    ("service_connections", COMPANY_ID): ["reach.example.com"],
}
# Fields a release added to rows that were already there, with the only value an upgrade may give them; some follow from the row.
ADDED_FIELDS = {
    "service_connections": {
        "client_origin": "own",
        "private_account": None,
        "choice": lambda row: "with" if row["scope"] == "company" else None,
        "credential_sign_in": None,
        "credential_version": None,
        "account_binding": None,
    },
    "service_sign_ins": {"client_origin": "own", "outcome_account": None, "choice": None, "switches_on": False, "switch_seen_at": None, "synth_id": None, "switched_on": None},
    GRANTS: {"choice": "with"},
}


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def schema_tables(engine):
    present = set(sa.inspect(engine).get_table_names())
    current = set(CONNECTION_TABLES) & present
    assert not current or current == set(CONNECTION_TABLES), "only part of the connection schema is installed"
    assert GRANTS not in present or current, "connection grants need the account schema"
    return sorted(current | ({GRANTS} & present))


def seed_accounts(engine, cipher, owner):
    from deerflow.persistence.service_connections.model import ConnectionClientRow, ConnectionServiceRow, ServiceConnectionRow, ServiceSignInRow

    now = datetime.now(UTC)
    assert cipher is not None, "the wrapping secret must be available in the signed Gateway"
    with engine.begin() as db:
        db.execute(ConnectionServiceRow.__table__.insert(), [dict(service_id=service, enabled=enabled, enabled_by=owner, enabled_at=now) for service, enabled in (("sample-board", True), ("sample-mail", True))])
        db.execute(
            ConnectionClientRow.__table__.insert().values(
                client_key="sample-suite",
                client_id="fixture-client",
                client_secret_enc=cipher.wrap("connection-client:sample-suite:secret", "fixture-client-secret"),
                source="provided",
                redirect_uri="https://fixture.example/api/connections/callback",
                set_by=owner,
                set_at=now,
            )
        )
        for scope, row_id in (("personal", PERSONAL_ID), ("company", COMPANY_ID)):
            values = dict(id=row_id, scope=scope, owner_user_id=owner if scope == "personal" else None, connected_by=owner, connected_at=now, state_since=now, scopes_granted=[], version=3)
            if scope == "personal":
                values.update(
                    service_id="sample-mail",
                    method="sign-in",
                    client_id="fixture-client",
                    state="connected",
                    access_token_enc=cipher.wrap(f"service-connection:{row_id}:access", "fixture-access"),
                    refresh_token_enc=cipher.wrap(f"service-connection:{row_id}:refresh", "fixture-refresh"),
                )
            else:
                values.update(
                    service_id="sample-reach",
                    method="key",
                    state="needs-reconnect",
                    state_reason="key-refused",
                    access_token_enc=cipher.wrap(f"service-connection:{row_id}:key", json.dumps({"token": "fixture-key", "account_id": "fixture-location"})),
                )
                if "choice" in {column["name"] for column in sa.inspect(db).get_columns("service_connections")}:
                    values["choice"] = "with"
            db.execute(ServiceConnectionRow.__table__.insert().values(**values))
        db.execute(
            ServiceSignInRow.__table__.insert().values(
                state_hash=STATE,
                user_id=owner,
                service_id="sample-mail",
                scope="personal",
                client_id="fixture-client",
                code_verifier_enc=cipher.wrap(f"service-sign-in:{STATE}:verifier", "fixture-verifier"),
                return_to="/workspace",
                created_at=now,
                expires_at=now + timedelta(minutes=10),
            )
        )


def switch_on_personal(engine, instance, owner):
    """The personal account, switched on for one synth, as a release before the choice of amounts left it."""
    with engine.begin() as db:
        grants = sa.Table(GRANTS, sa.MetaData(), autoload_with=db)
        chosen = {"choice": "with"} if "choice" in grants.c else {}
        if not db.scalar(sa.select(sa.func.count()).select_from(grants).where(grants.c.agent_instance_id == instance, grants.c.connection_id == PERSONAL_ID)):
            db.execute(grants.insert().values(agent_instance_id=instance, connection_id=PERSONAL_ID, user_id=owner, granted_at=datetime.now(UTC), **chosen))


def verify_ciphertext(name, row, cipher):
    if name == "connection_clients":
        assert cipher.unwrap("connection-client:sample-suite:secret", row["client_secret_enc"]).key == "fixture-client-secret"
    if name == "service_sign_ins":
        assert cipher.unwrap(f"service-sign-in:{STATE}:verifier", row["code_verifier_enc"]).key == "fixture-verifier"
    if name == "service_connections":
        if row["id"] == PERSONAL_ID:
            for field in ("access", "refresh"):
                expected = f"fixture-{field}" + ("-after-upgrade" if row["version"] == 4 else "")
                assert cipher.unwrap(f"service-connection:{PERSONAL_ID}:{field}", row[f"{field}_token_enc"]).key == expected
        elif row["id"] == COMPANY_ID:
            assert json.loads(cipher.unwrap(f"service-connection:{COMPANY_ID}:key", row["access_token_enc"]).key) == {"token": "fixture-key", "account_id": "fixture-location"}


def stored_snapshot(engine, cipher, *, check_host_binding=False):
    snapshot = {}
    bindings = {}
    with engine.connect() as db:
        for name in schema_tables(engine):
            table = sa.Table(name, sa.MetaData(), autoload_with=db)
            rows = [dict(row) for row in db.execute(sa.select(table).order_by(*table.primary_key.columns)).mappings()]
            for row in rows:
                verify_ciphertext(name, row, cipher)
                # Left out only with the expected value: any other one changes the digest.
                for field, value in ADDED_FIELDS.get(name, {}).items():
                    if field in row and row[field] == (value(row) if callable(value) else value):
                        del row[field]
                if "issued_hosts" in row:
                    if check_host_binding and row["issued_hosts"] is not None:
                        key = next(iter(table.primary_key.columns)).name
                        bindings[name, row[key]] = row["issued_hosts"]
                    # Compare old fields only after checking the new host values separately.
                    if check_host_binding or row["issued_hosts"] is None:
                        del row["issued_hosts"]
            snapshot[name] = {"count": len(rows), "digest": digest(rows)}
            if name == GRANTS:
                snapshot[name]["bindings_sha256"] = digest([[row["agent_instance_id"], row["connection_id"], row["user_id"]] for row in rows])
    if check_host_binding:
        assert bindings == EXPECTED_ISSUED_HOSTS, "the upgrade did not bind credentials to the expected hosts"
    return snapshot


def new_empty_tables(saved, tables):
    for name, old in saved.items():
        assert tables.get(name) == old, f"existing {name} data changed"
    new = sorted(tables.keys() - saved.keys())
    assert all(tables[name]["count"] == 0 for name in new), f"new tables did not start empty: {new}"
    return new


def compare_upgrade(saved, candidate):
    assert saved["files"] == candidate["files"], "existing by-address configuration, token or grant changed"
    return {"preserved_tables": sorted(saved["tables"]), "new_empty_tables": new_empty_tables(saved["tables"], candidate["tables"]), "by_address": "preserved"}


def compare_candidate_write(before, after, owner, instance):
    assert before != after, "the candidate left no observable change"
    if GRANTS not in before:
        return None
    bindings = [[instance, PERSONAL_ID, owner]] if instance else []
    grants = after[GRANTS]
    assert grants["count"] == len(bindings) and grants["bindings_sha256"] == digest(bindings), "the candidate did not persist the expected personal grant bindings"
    return grants


def compare_restore(saved, restored, new_tables):
    assert set(new_tables).isdisjoint(restored["tables"]), "the restored database still contains a candidate-only table"
    assert restored == saved, "the older snapshot did not restore its exact connection data"
    return {"tables": restored["tables"], "by_address": "restored", "candidate_tables_absent": sorted(new_tables)}


def address_files(owner, instance, actor, endpoint, *, seed=False):
    from deerflow.agent_instances import connections
    from deerflow.config.extensions_config import ExtensionsConfig, atomic_write_extensions_config, read_raw_extensions_config
    from deerflow.mcp.user_config import read_user_mcp_config, user_mcp_config_path

    path = ExtensionsConfig.resolve_config_path()
    raw = read_raw_extensions_config(path)
    personal = read_user_mcp_config(owner)
    if seed:
        definition = dict(type="http", url=endpoint, enabled=True, tool_name_prefix=True, headers={"Authorization": f"Bearer {TOKEN}"})
        servers = raw.setdefault("mcpServers", {})
        assert ACTIVE not in servers and INACTIVE not in servers and PERSONAL not in personal["mcpServers"]
        servers[ACTIVE], servers[INACTIVE] = definition, dict(definition, enabled=False)
        atomic_write_extensions_config(path, raw)
        personal["mcpServers"][PERSONAL] = dict(definition, enabled=False)
        atomic_write_extensions_config(user_mcp_config_path(owner), personal)
        if instance:
            choice = next(row for row in connections.list_connections(instance, manager=True) if row["name"] == ACTIVE)
            connections.change_grant(instance, choice["id"], actor, give=True)
            raw = read_raw_extensions_config(path)
    # A real discovery and call must still work with the saved, literal token.
    config = ExtensionsConfig.model_validate({"mcpServers": {ACTIVE: raw["mcpServers"][ACTIVE]}})
    from deerflow.mcp.tools import get_mcp_tools_by_server

    async def call():
        result = await get_mcp_tools_by_server(config, server_names={ACTIVE}, raise_on_error=True)
        [tool] = result[ACTIVE].tools
        assert "echo:upgrade-proof" in str(await tool.ainvoke({"text": "upgrade-proof"}))

    asyncio.run(call())
    grants = {}
    if instance:
        grants = raw.get("agentConnections", {}).get("agents", {}).get(instance, {})
        assert any(item.name == ACTIVE for item in connections.granted_connections(instance)), "the old synth grant stopped authorizing the connection"
    return digest([raw["mcpServers"][ACTIVE], raw["mcpServers"][INACTIVE], personal["mcpServers"][PERSONAL], grants])


def candidate_change(engine, cipher, owner, instance):
    """Leave a candidate-only marker on the disk, so restore must remove an observable change."""
    tables = schema_tables(engine)
    if not tables:
        return False
    with engine.connect() as db:
        populated = bool(db.scalar(sa.text("SELECT count(*) FROM service_connections")))
    if not populated:
        seed_accounts(engine, cipher, owner)
    now = datetime.now(UTC)
    # Before the transaction below, which SQLite would otherwise hold against this one.
    if GRANTS in tables and instance:
        with engine.connect() as db:
            seeded = bool(db.scalar(sa.text("SELECT count(*) FROM service_connections WHERE id=:id"), {"id": PERSONAL_ID}))
        if seeded:
            switch_on_personal(engine, instance, owner)
    with engine.begin() as db:
        if populated:
            accounts = sa.Table("service_connections", sa.MetaData(), autoload_with=db)
            updated = db.execute(
                accounts.update()
                .where(accounts.c.id == PERSONAL_ID)
                .values(
                    version=4,
                    access_token_enc=cipher.wrap(f"service-connection:{PERSONAL_ID}:access", "fixture-access-after-upgrade"),
                    refresh_token_enc=cipher.wrap(f"service-connection:{PERSONAL_ID}:refresh", "fixture-refresh-after-upgrade"),
                )
            )
            assert updated.rowcount == 1
        switches = sa.Table("connection_services", sa.MetaData(), autoload_with=db)
        db.execute(switches.insert().values(service_id="rehearsal-after-snapshot", enabled=False, enabled_by=owner, enabled_at=now))
    return True


def main(action, owner, instance, actor):
    from deerflow.config.app_config import AppConfig
    from deerflow.persistence.bootstrap import _MIGRATIONS_DIR

    engine = sa.create_engine(AppConfig.from_file().database.app_sync_sqlalchemy_url)
    try:
        tables = schema_tables(engine)
        versions = Path(_MIGRATIONS_DIR) / "versions"
        assert bool(tables) == (versions / "0060_connection_sign_in.py").is_file(), "the database lacks the connection tables shipped by this image"
        assert (GRANTS in tables) == (versions / "0061_synth_connection_grants.py").is_file(), "the database lacks the personal grant table shipped by this image"
        cipher = None
        if tables:
            from app.connections.cipher import connections_cipher

            cipher = connections_cipher(os.environ)
        if action == "candidate-write":
            return {"changed": candidate_change(engine, cipher, owner, instance)}
        assert action in {"seed", "inspect", "inspect-upgrade"}
        if action == "seed" and tables:
            seed_accounts(engine, cipher, owner)
            if GRANTS in tables and instance:
                switch_on_personal(engine, instance, owner)
        files = address_files(owner, instance, actor, "http://host.docker.internal:18080/rehearsal-mcp", seed=action == "seed")
        snapshot = {"files": files, "tables": stored_snapshot(engine, cipher)}
        if action == "inspect-upgrade" and (versions / "0064_connection_issued_hosts.py").is_file():
            snapshot["tables_before_host_binding"] = stored_snapshot(engine, cipher, check_host_binding=True)
        return snapshot
    finally:
        engine.dispose()


if __name__ == "__main__":
    print(json.dumps(main(*sys.argv[1:]), sort_keys=True))
