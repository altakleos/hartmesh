"""Credential changes made after a rollback cannot inherit earlier proof."""

import sqlalchemy as sa
from test_migration_0059_synths import Seed
from test_migration_0059_synths import template as template

PREVIOUS = "0111_schedule_sources"
REVISION = "0112_connection_binding"
TABLE = "service_connections"
EMPTY = {"credential_sign_in": None, "credential_version": None, "account_binding": None}


def test_upgrade_and_rollback_preserve_connections_and_discard_proof(template):
    db = template.copy()
    db.upgrade(PREVIOUS)
    seed = Seed(db)
    seed.add(TABLE, id="mine", service_id="mail", scope="personal", owner_user_id="ana", method="sign-in", client_id="client", state="connected", version=3)
    seed.add(TABLE, id="shared", service_id="mail", scope="company", method="key", state="connected", choice="without", version=5)
    seed.flush()
    old = db.rows(TABLE, key="id")
    db.upgrade(REVISION)
    assert db.rows(TABLE, key="id") == {key: value | EMPTY for key, value in old.items()}

    def install(connection):
        table = sa.Table(TABLE, sa.MetaData(), autoload_with=connection)
        connection.execute(table.update().values(credential_sign_in="a" * 32, credential_version=table.c.version, account_binding={"proof": "private"}))

    db.run(install)
    assert all(row["account_binding"] for row in db.rows(TABLE))
    db.downgrade(PREVIOUS)
    assert db.rows(TABLE, key="id") == old
    db.write("UPDATE service_connections SET access_token_enc='changed', version=version+1")
    changed = db.rows(TABLE, key="id")
    db.upgrade(REVISION)
    assert db.rows(TABLE, key="id") == {key: value | EMPTY for key, value in changed.items()}
