"""Run one phase of the administrators' rehearsal, for a company sign-in, under the installed code of a release image.

The Compose rehearsal signs people in with passwords. Here the same three images
work on a SQLite database whose people come from a company sign-in: their
sign-ins go through the installed code that a callback uses, without a network,
and the operator's commands are the installed ones.
"""

import asyncio
import contextlib
import io
import json
import os
import sqlite3
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import sqlalchemy as sa
from _compose_administrators_fixture import compare_return, compare_upgrade, read, remove_sources

ISSUER = "https://id.example/realms/one"
CLAIM = "groups"
CLAIM_ROLES = {"managers": "admin", "staff": "user"}
#: ana and bo come from the list, kim too but is turned off, toni has a password, casey is no administrator.
LISTED = ("ana", "bo", "kim")
PEOPLE = ("ana", "bo", "kim", "toni", "casey")


def address(name):
    return f"{name}@example.com"


def configure(directory, *, listed=(), claims=False):
    """The settings of an installation with a company sign-in only, read anew."""
    from deerflow.config.app_config import reset_app_config

    provider = {"display_name": "Example", "issuer": ISSUER, "client_id": "rehearsal"}
    if claims:
        provider |= {"access_claim": CLAIM, "access_values": list(CLAIM_ROLES), "access_roles": CLAIM_ROLES}
    elif listed:
        provider["admin_emails"] = [address(name) for name in listed]
    settings = {
        "sandbox": {"use": "deerflow.sandbox.local:LocalSandboxProvider"},
        "database": {"backend": "sqlite", "sqlite_dir": str(directory)},
        "auth": {"local": {"enabled": False}, "oidc": {"enabled": True, "providers": {"sso": provider}}},
    }
    path = directory / "config.yaml"
    path.write_text(json.dumps(settings), encoding="utf-8")
    # The image's own folders are read-only for whoever runs this.
    os.environ |= {"DEER_FLOW_CONFIG_PATH": str(path), "DEER_FLOW_HOME": str(directory / "home")}
    reset_app_config()


async def with_accounts(work):
    """Start the database as a Gateway does and give its accounts to *work*."""
    from app.gateway.auth.local_provider import LocalAuthProvider
    from app.gateway.auth.repositories.sqlite import SQLiteUserRepository
    from deerflow.config.app_config import get_app_config
    from deerflow.persistence.engine import close_engine, get_session_factory, init_engine_from_config

    await init_engine_from_config(get_app_config().database)
    try:
        return await work(LocalAuthProvider(SQLiteUserRepository(get_session_factory())))
    finally:
        await close_engine()


def start():
    async def nothing(_accounts):
        return None

    asyncio.run(with_accounts(nothing))


def sign_in(name, *, group=None):
    """One company sign-in; the role the account has after it."""
    from app.gateway.auth.oidc import OIDCIdentity
    from app.gateway.auth.user_provisioning import get_or_provision_oidc_user
    from deerflow.config.app_config import get_app_config

    claims = {CLAIM: [group]} if group else {}
    identity = OIDCIdentity(provider="sso", subject=f"sub-{name}", email=address(name), email_verified=True, name=name.title(), claims=claims, id_token_claims=claims)

    async def come(accounts):
        await get_or_provision_oidc_user("sso", get_app_config().auth.oidc.providers["sso"], identity, accounts)
        return (await accounts.get_user_by_oauth("sso", identity.subject)).system_role

    return asyncio.run(with_accounts(come))


def is_refused(name):
    from fastapi import HTTPException

    try:
        sign_in(name)
    except HTTPException as refused:
        return refused.status_code == 403
    return False


def command(*words):
    """An operator command as the installed module runs it: its exit status and its one document."""
    from app.gateway.auth import accounts

    said = io.StringIO()
    with contextlib.redirect_stdout(said):
        status = accounts.main([*words, "--wait-seconds", "0"])
    return status, json.loads(said.getvalue().splitlines()[-1])


def listed_sources():
    status, document = command("list")
    assert status == 0, document
    return {account["email"].split("@")[0]: [[source["source"], source["by"], source["at"]] for source in account["administrator_sources"]] for account in document["accounts"]}


def copy(source, target):
    with contextlib.closing(sqlite3.connect(source)) as original, contextlib.closing(sqlite3.connect(target)) as destination:
        original.backup(destination)


def look(database):
    engine = sa.create_engine(sa.URL.create("sqlite", database=str(database)))
    try:
        with engine.connect() as connection:
            return read(connection)
    finally:
        engine.dispose()


def removal(database):
    """Take the migration's own way back on a copy: its refusal, with everything as it was, or None with the roles kept."""
    with TemporaryDirectory(dir=database.parent) as scratch:
        tried = Path(scratch) / database.name
        copy(database, tried)
        before = look(tried)
        engine = sa.create_engine(sa.URL.create("sqlite", database=str(tried)))
        try:
            with engine.begin() as connection:
                refusal = remove_sources(connection)
        finally:
            engine.dispose()
        after = look(tried)
        assert after == (before if refusal else {**before, "sources": None}), "the way back changed more than the sources"
        return refusal


def install(directory):
    """The people of the older release: three from the list, one of them off, one with a password and one who is none."""

    async def with_password(accounts):
        await accounts.create_user(address("toni"), "Rehearsal-Person-2026!", system_role="admin")

    configure(directory, listed=LISTED)
    asyncio.run(with_accounts(with_password))
    roles = {name: sign_in(name) for name in (*LISTED, "casey")}
    assert roles == {"ana": "admin", "bo": "admin", "kim": "admin", "casey": "user"}, roles
    status, document = command("disable", "--email", address("kim"))
    assert status == 0 and document["verdict"] == "disabled", document


def upgrade(directory, database, saved):
    """The upgraded people: what is said of them, then the list, the last administrator, a decision made here and a claim."""
    steps = {}
    configure(directory, listed=LISTED)
    start()
    steps["upgrade"] = compare_upgrade(saved, look(database))
    said = listed_sources()
    assert set(said) == set(PEOPLE), said
    names = {name: [source for source, _by, _at in sources] for name, sources in said.items()}
    assert names == {"ana": ["provider"], "bo": ["provider"], "kim": ["provider"], "toni": ["start"], "casey": []}, said
    if saved["sources"] is None:
        assert all(by is None and at is None for sources in said.values() for _source, by, at in sources), said
    steps["list"] = said
    assert removal(database) is None, "nothing was decided here yet, and the sources could not be removed"

    # Without any entry nobody loses the role; with one, whoever is not on it does, at their own next sign-in.
    configure(directory)
    assert sign_in("bo") == "admin", "a sign-in without any entry ended a role"
    configure(directory, listed=("ana",))
    assert sign_in("ana") == "admin" and look_role(database, "bo") == "admin", "a list ends a role at that person's own sign-in only"
    assert sign_in("bo") == "user" and sign_in("casey") == "user", "the list was not read"
    assert is_refused("kim") and look_role(database, "kim") == "admin", "somebody who is off has the role and does not get in"
    steps["administrators' list"] = "read at every sign-in"

    # ana is the last one who can sign in: kim is off, and toni's password opens nothing here.
    before = look(database)
    for verb in ("disable", "limit-role"):
        status, document = command(verb, "--email", address("ana"))
        assert status == 1 and document["error"] == "last_administrator", document
    assert look(database) == before, "a refused command changed something"
    configure(directory, listed=("lou",))
    assert sign_in("ana") == "admin", "the last administrator lost the role at a sign-in"
    steps["last administrator"] = "stays"

    status, document = command("make-administrator", "--email", address("casey"))
    assert status == 0 and document["verdict"] == "made", document
    [[source, by, at]] = listed_sources()["casey"]
    assert source == "here" and by["kind"] == "operator" and at, [source, by, at]
    assert sign_in("ana") == "user" and sign_in("casey") == "admin", "a decision made here outlasts the list, and lets the one before go"
    steps["decision made here"] = [source, by, at]
    steps["refused removal"] = removal(database)
    assert steps["refused removal"], "a decision made here would be forgotten without a word"

    configure(directory, claims=True)
    assert sign_in("ana", group="managers") == "admin" and sign_in("casey", group="staff") == "user", "the claim decides alone"
    assert listed_sources()["ana"][0][0] == "claim"
    steps["claim"] = "decides alone"
    return steps


def look_role(database, name):
    with contextlib.closing(sqlite3.connect(database)) as db:
        return db.execute("SELECT system_role FROM users WHERE email = ?", (address(name),)).fetchone()[0]


def schema(database):
    with contextlib.closing(sqlite3.connect(database)) as db:
        return db.execute("SELECT version_num FROM alembic_version").fetchone()[0]


def go_back(directory, database, saved_copy, way_back, older, candidate):
    """The older image on the upgraded database, which it must refuse when the upgrade changed its schema, then on the copy."""
    configure(directory, listed=LISTED)
    own, upgraded = schema(saved_copy), schema(database)
    try:
        start()
        refusal = None
    except RuntimeError as unknown:
        refusal = str(unknown)
        assert "is not known to this build" in refusal, refusal
    assert (refusal is not None) == (own != upgraded), f"the older image, with the schema {own}, met {upgraded} and {'refused it' if refusal else 'started'}"
    assert look(database) == candidate, "the older image changed the roles"
    if way_back == "snapshot":
        copy(saved_copy, database)
        start()
        compare_return(older, look(database))
        status, document = command("list")
        assert status == 0 and len(document["accounts"]) == len(PEOPLE), document
    return {"older_image_on_upgraded_database": refusal or "starts", "way_back": way_back}


def rehearse(phase, directory, way_back):
    assert phase in ("older", "candidate", "return") and way_back in ("snapshot", "bundle")
    database, saved_copy = directory / "deerflow.db", directory / "saved.db"
    if phase == "older":
        assert not database.exists(), "the older image needs a fresh directory"
        install(directory)
        copy(database, saved_copy)
        report = {"state": look(database)}
    elif phase == "candidate":
        saved = json.loads((directory / "older.json").read_text(encoding="utf-8"))["state"]
        report = {"steps": upgrade(directory, database, saved)}
        report["state"] = look(database)
    else:
        older, candidate = (json.loads((directory / f"{name}.json").read_text(encoding="utf-8"))["state"] for name in ("older", "candidate"))
        report = {"steps": go_back(directory, database, saved_copy, way_back, older, candidate), "state": look(database)}
    (directory / f"{phase}.json").write_text(json.dumps(report, sort_keys=True), encoding="utf-8")
    return report


if __name__ == "__main__":
    phase, folder, way_back = sys.argv[1:]
    print(json.dumps(rehearse(phase, Path(folder), way_back), sort_keys=True))
