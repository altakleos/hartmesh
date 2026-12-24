"""The stored role and where it comes from are written together, by one function."""

import ast
import re
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy.exc import OperationalError
from support.account_installation import ISSUER, PASSWORD, set_up
from support.account_installation import account_databases as account_databases
from support.account_installation import database_options as database_options
from support.account_installation import installation as installation

from app.gateway.account_export import administrator_sources_export_document
from app.gateway.auth import account_rules
from app.gateway.auth.models import User
from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER

BACKEND = Path(__file__).parents[1]
NOW = datetime(2026, 12, 23, 9, tzinfo=UTC)


async def _company(installation, name, role="admin"):
    user = await installation.users.create_user(User(email=f"{name}@example.com", system_role=role, oauth_provider="sso", oauth_id=f"sub-{name}", oauth_issuer=ISSUER))
    return str(user.id)


async def _sign_in(installation, account_id, role, **values):
    await installation.users.record_sign_in(account_id, system_role=role, oauth_issuer=ISSUER, last_sign_in_at=NOW, **values)


async def _kept(installation):
    """The stored role and the sources of every account."""
    sources = await installation.rows("administrator_sources")
    return {row["id"]: (row["system_role"], sorted(source["source"] for source in sources if source["account_id"] == row["id"])) for row in await installation.rows("users")}


@pytest.mark.asyncio
async def test_whoever_sets_up_the_installation_has_been_an_administrator_since_the_start(installation):
    async with installation.browser() as browser:
        assert (await set_up(browser)).status_code == 201
    (row,) = await installation.rows("administrator_sources")
    (account,) = await installation.rows("users")
    assert (row["account_id"], row["source"], row["by_kind"], row["by_id"]) == (account["id"], "start", None, None)
    assert row["at"] is not None
    assert account["system_role"] == "admin"


@pytest.mark.asyncio
async def test_the_first_sign_in_of_a_company_administrator_is_the_provider_s(installation):
    toni, casey = await _company(installation, "toni"), await _company(installation, "casey", "user")
    assert await _kept(installation) == {toni: ("admin", ["provider"]), casey: ("user", [])}


@pytest.mark.asyncio
async def test_a_later_sign_in_gives_and_takes_both_together(installation):
    toni, casey = await _company(installation, "toni"), await _company(installation, "casey", "user")
    await _sign_in(installation, casey, "admin")
    assert await _kept(installation) == {toni: ("admin", ["provider"]), casey: ("admin", ["provider"])}
    (since,) = [row["at"] for row in await installation.rows("administrator_sources") if row["account_id"] == toni]
    await _sign_in(installation, toni, "admin")
    assert since in [row["at"] for row in await installation.rows("administrator_sources") if row["account_id"] == toni], "the same answer again is no news"
    await _sign_in(installation, toni, "user")
    assert await _kept(installation) == {toni: ("user", []), casey: ("admin", ["provider"])}


@pytest.mark.asyncio
async def test_the_last_administrator_keeps_the_role_and_its_source(installation):
    toni = await _company(installation, "toni")
    await _sign_in(installation, toni, "user")
    assert await _kept(installation) == {toni: ("admin", ["provider"])}


@pytest.mark.asyncio
async def test_an_address_that_was_taken_meanwhile_changes_neither_role_nor_source_twice(installation):
    toni, casey = await _company(installation, "toni"), await _company(installation, "casey", "user")
    await _sign_in(installation, casey, "admin", email="toni@example.com")
    assert await _kept(installation) == {toni: ("admin", ["provider"]), casey: ("admin", ["provider"])}
    assert {row["email"] for row in await installation.rows("users")} == {"toni@example.com", "casey@example.com"}


@pytest.mark.asyncio
async def test_a_limit_ends_every_source_and_lifting_it_gives_none_back(installation):
    toni, casey = await _company(installation, "toni"), await _company(installation, "casey")
    await installation.write("INSERT INTO administrator_sources (account_id, source, by_kind, by_id) VALUES (:casey, 'here', 'administrator', :toni)", casey=casey, toni=toni)
    assert await installation.users.limit_role(ISSUER, "sub-casey", "user") == (True, 1, 1)
    assert await _kept(installation) == {toni: ("admin", ["provider"]), casey: ("user", [])}
    await _sign_in(installation, casey, "admin")
    assert (await _kept(installation))[casey] == ("user", []), "nothing stands above the limit"
    assert await installation.users.lift_role_limit(ISSUER, "sub-casey")
    assert (await _kept(installation))[casey] == ("user", [])
    await _sign_in(installation, casey, "admin")
    assert (await _kept(installation))[casey] == ("admin", ["provider"])


@pytest.mark.asyncio
async def test_a_limit_lowers_a_password_account_too(installation):
    await _company(installation, "toni")
    casey = str((await installation.provider.create_user("casey@example.com", PASSWORD, system_role="admin")).id)
    assert (await _kept(installation))[casey] == ("admin", ["start"])
    assert await installation.users.limit_role(LOCAL_ACCOUNT_ISSUER, casey, "user") == (True, 1, 1)
    assert (await _kept(installation))[casey] == ("user", [])
    assert await installation.users.limit_role(LOCAL_ACCOUNT_ISSUER, casey, "user") == (False, 0, 0)


@pytest.mark.asyncio
async def test_somebody_limited_before_their_first_sign_in_gets_no_source(installation):
    await installation.users.limit_role(ISSUER, "sub-casey", "user")
    casey = await _company(installation, "casey")
    assert await _kept(installation) == {casey: ("user", [])}


@pytest.mark.asyncio
async def test_what_a_gateway_of_an_earlier_release_wrote_beside_this_one_counts(installation):
    """It stores the role alone. The next write here brings the sources into line and never the role."""
    toni, casey, bo = [await _company(installation, name, role) for name, role in (("toni", "admin"), ("casey", "admin"), ("bo", "user"))]
    await installation.write("UPDATE users SET system_role = 'user' WHERE id = :id", id=casey)
    await installation.write("UPDATE users SET system_role = 'admin' WHERE id = :id", id=bo)
    await _sign_in(installation, casey, "user")
    await _sign_in(installation, bo, "admin")
    assert await _kept(installation) == {toni: ("admin", ["provider"]), casey: ("user", []), bo: ("admin", ["provider"])}


@pytest.mark.asyncio
@pytest.mark.parametrize("says", ["user", "admin"])
async def test_no_source_outlives_a_role_that_an_earlier_release_took_away(installation, says):
    """There the operator limits somebody and lifts it again: the stored role stays lowered, and the sources stay as they were."""
    toni, casey = await _company(installation, "toni"), await _company(installation, "casey")
    for source in ("here", "start"):
        await installation.write("INSERT INTO administrator_sources (account_id, source, by_kind, by_id) VALUES (:casey, :source, 'administrator', :toni)", casey=casey, toni=toni, source=source)
    await installation.write("UPDATE users SET system_role = 'user', token_version = token_version + 1 WHERE id = :casey", casey=casey)
    await _sign_in(installation, casey, says)
    assert (await _kept(installation))[casey] == ((says, ["provider"]) if says == "admin" else ("user", []))


@pytest.mark.asyncio
async def test_no_source_of_a_password_account_outlives_its_role_either(installation):
    await _company(installation, "toni")
    casey = str((await installation.users.create_user(User(email="casey@example.com", password_hash="x", system_role="admin"))).id)
    assert (await _kept(installation))[casey] == ("admin", ["start"])
    await installation.write("UPDATE users SET system_role = 'user' WHERE id = :casey", casey=casey)
    async with installation.sf() as session, session.begin():
        assert await account_rules.settle_role(session, casey) == "user"
    assert (await _kept(installation))[casey] == ("user", [])


@pytest.mark.asyncio
async def test_an_administrator_without_a_recorded_source_gets_one_and_keeps_the_role(installation):
    toni = await _company(installation, "toni")
    casey = str((await installation.users.create_user(User(email="casey@example.com", password_hash="x", system_role="admin"))).id)
    await installation.write("DELETE FROM administrator_sources")
    for account_id in (toni, casey):
        async with installation.sf() as session, session.begin():
            assert await account_rules.settle_role(session, account_id) == "admin"
    assert await _kept(installation) == {toni: ("admin", ["provider"]), casey: ("admin", ["start"])}


@pytest.mark.asyncio
async def test_a_source_that_cannot_be_stored_leaves_the_role_as_it_was(installation):
    await _company(installation, "toni")
    casey = await _company(installation, "casey", "user")
    before = await installation.rows("users"), await _kept(installation)
    with installation.failing("INSERT INTO administrator_sources") as met, pytest.raises(OperationalError):
        await _sign_in(installation, casey, "admin")
    assert met and (await installation.rows("users"), await _kept(installation)) == before


@pytest.mark.asyncio
async def test_turning_off_and_on_leaves_the_source(installation):
    from app.gateway.auth import account_acts

    toni, casey = await _company(installation, "toni"), await _company(installation, "casey")
    await installation.users.disable_identity(ISSUER, "sub-casey", actor=account_acts.OPERATOR)
    assert await _kept(installation) == {toni: ("admin", ["provider"]), casey: ("admin", ["provider"])}
    await installation.users.enable_identity(ISSUER, "sub-casey", actor=account_acts.OPERATOR)
    assert await _kept(installation) == {toni: ("admin", ["provider"]), casey: ("admin", ["provider"])}


@pytest.mark.asyncio
async def test_the_export_says_where_one_s_own_role_comes_from(installation):
    toni, casey, bo = [await _company(installation, name, role) for name, role in (("toni", "admin"), ("casey", "user"), ("bo", "user"))]
    await installation.write("INSERT INTO administrator_sources (account_id, source, by_kind, by_id, at) VALUES (:casey, 'here', 'administrator', :toni, :at)", casey=casey, toni=toni, at=NOW)
    assert await administrator_sources_export_document(casey) == [{"account_id": casey, "source": "here", "by_kind": "administrator", "by_id": toni, "at": "2026-12-23T09:00:00+00:00"}]
    assert await administrator_sources_export_document(bo) is None


# -- Nobody else writes the role --------------------------------------------

#: Statements in text. ``users`` is written by the ORM everywhere else.
IN_TEXT = re.compile(r"\b(update\s+users\b|insert\s+into\s+users\b)[^;]*system_role", re.IGNORECASE | re.DOTALL)


def _role_writes(tree):
    """Where the column is given a value: in ``values(...)``, in a new row, in a dict for one, or on an attribute of a row."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            called = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
            named = [keyword.arg for keyword in node.keywords]
            if called in {"values", "UserRow", "setattr"} and ("system_role" in named or any(isinstance(part, ast.Constant) and part.value == "system_role" for argument in node.args for part in ast.walk(argument))):
                yield node
        elif isinstance(node, ast.Assign | ast.AnnAssign | ast.AugAssign):
            for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                for part in ast.walk(target):
                    if isinstance(part, ast.Attribute) and part.attr == "system_role" and ast.unparse(part.value) not in {"user", "existing"}:
                        yield node
                    if isinstance(part, ast.Subscript) and isinstance(part.slice, ast.Constant) and part.slice.value == "system_role":
                        yield node
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and IN_TEXT.search(node.value):
            yield node


def _writers():
    found = set()
    for path in [*(BACKEND / "app").rglob("*.py"), *(BACKEND / "packages/harness/deerflow").rglob("*.py")]:
        source = path.read_text(encoding="utf-8")
        if "/migrations/" in str(path) or "system_role" not in source or not re.search(r"UserRow|\busers\b", source):
            continue
        for function in ast.walk(ast.parse(source)):
            if isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef) and next(_role_writes(function), None):
                found.add(f"{path.relative_to(BACKEND)}:{function.name}")
    return found


def test_one_function_writes_the_stored_role():
    assert _writers() == {"app/gateway/auth/account_rules.py:settle_role"}


@pytest.mark.parametrize(
    "line",
    [
        "update(UserRow).values(system_role=role)",
        "update(UserRow).values({'system_role': role})",
        "UserRow(id=1, system_role=role)",
        "row.system_role = role",
        "stamp['system_role'] = role",
        "setattr(row, 'system_role', role)",
        "text('UPDATE users SET system_role = 1')",
    ],
)
def test_a_new_writer_is_found(line):
    assert next(_role_writes(ast.parse(line)), None) is not None
