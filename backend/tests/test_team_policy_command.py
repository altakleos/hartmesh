"""One installation at a time. Exercise the operator workflow and the next team operation."""

import asyncio
import hashlib
import io
import json
import os
import re
import sys
from contextlib import contextmanager, nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from support.account_installation import account_databases as account_databases
from test_team_policy import table as earlier
from test_team_policy import with_notes as table
from test_team_policy import with_responses
from test_team_policy_pack import digest, install

from app import team_policy as command
from app.gateway.auth import account_rules
from app.gateway.auth.repositories.sqlite import SQLiteUserRepository
from app.gateway.teams import Denied, Deployment, Teams
from deerflow.access.team_policy import PolicyError
from deerflow.persistence.bootstrap import bootstrap_schema
from deerflow.persistence.teams import TeamPolicyRow
from deerflow.persistence.user.model import UserRow

pytestmark = [pytest.mark.asyncio, pytest.mark.skipif(os.name != "posix", reason="Private terminal and descriptor-relative pack reads")]
RENAME = table(rename={"member": True})


def config(options, pack):
    url = sa.make_url(options["url"])
    if options["backend"] == "sqlite":
        database = {"backend": "sqlite", "sqlite_dir": str(Path(url.database).parent)}
    else:
        database = {"backend": "postgres", "postgres_url": options["url"]}
    return {"database": {**database, "echo_sql": True}, "product_pack": {"path": str(pack)}, "private": "PRIVATE"}


def database(account_databases, folder):
    options = account_databases()
    if options["backend"] == "sqlite":
        folder.mkdir()
        target = Path(sa.make_url(options["url"]).database).rename(folder / "deerflow.db")
        options["url"] = f"sqlite+aiosqlite:///{target}"
    return options


@pytest.fixture
def store(account_databases, tmp_path):
    return database(account_databases, tmp_path / "one")


@pytest.fixture
def second(account_databases, tmp_path):
    return database(account_databases, tmp_path / "two")


@pytest_asyncio.fixture
async def site(store, tmp_path, monkeypatch):
    monkeypatch.setattr(account_rules, "sign_in_ways", lambda: account_rules.SignInWays())
    pack = tmp_path / "product"
    pack.mkdir()
    (pack / "pack.json").write_text('{"format":2,"revision":"same"}', encoding="utf-8")
    path = tmp_path / "config.yaml"
    monkeypatch.setenv("DEER_FLOW_CONFIG_PATH", str(path))
    path.write_text(json.dumps(config(store, pack)), encoding="utf-8")
    engine = create_async_engine(store["url"])
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with sessions.begin() as session:
        for name in ["a", "b", "c"]:
            session.add(UserRow(id=name, email=f"{name}-PRIVATE@example.test", system_role="user" if name == "b" else "admin", password_hash="stand-in"))

    async def current():
        async with sessions() as session:
            row = await session.get(TeamPolicyRow, 1)
            return (row.revision, row.digest, json.loads(row.rules)) if row else None

    try:
        yield SimpleNamespace(engine=engine, sessions=sessions, teams=Teams(sessions), path=path, pack=pack, current=current, store=store)
    finally:
        await engine.dispose()


@contextmanager
def terminal(monkeypatch, answer, *, piped=False, fail=None):
    output = SimpleNamespace(code=None, text="", flushed=False)

    class Display(io.StringIO):
        def flush(self):
            output.text = self.getvalue()
            if fail and fail(output.text):
                raise BrokenPipeError("PRIVATE")
            output.flushed = True

        def fileno(self):
            return slave

    class Input(io.StringIO):
        def readline(self, *args):
            assert output.flushed
            match = re.search(r"Type ([a-f0-9]+) to apply", output.text)
            assert match, output.text
            output.code = match.group(1)
            return answer(output.code)

        def fileno(self):
            return reader if piped else slave

    master, slave = os.openpty()
    reader, writer = os.pipe()
    try:
        with monkeypatch.context() as change:
            display, error = Display(), io.StringIO()
            change.setattr(sys, "stdout", display)
            change.setattr(sys, "stdin", Input())
            change.setattr(sys, "stderr", error)
            yield output
            output.text = display.getvalue()
            output.error = error.getvalue()
            assert "PRIVATE" not in output.text + output.error
            assert "://" not in output.text + output.error
            assert "password" not in output.text + output.error
            if output.text.startswith("{"):
                output.review = json.JSONDecoder().raw_decode(output.text)[0]
    finally:
        for fd in master, slave, reader, writer:
            os.close(fd)


def approve(code):
    return code + "\n"


async def run(monkeypatch, answer=None, *, status=0, **options):
    with terminal(monkeypatch, answer, **options) as output:
        result = await command._run(answer is not None)
    assert result == status, (output.text, output.error)
    return output


async def test_permissions_change_only_on_confirmation(site, monkeypatch):
    t = site.teams
    key = await t.create("a", "Choir")
    await t.add("a", key, "b")
    install(site.pack, RENAME)

    async def refused():
        with pytest.raises(Denied):
            await t.rename("b", key, "Duet")
        assert await site.current() == (1, digest(table()), table())

    await refused()
    inspection = (await run(monkeypatch)).review
    assert inspection["active"] == {**table(), "revision": 1, "sha256": digest(table())}
    assert inspection["proposed"] == {**RENAME, "sha256": digest(RENAME)}
    assert inspection["differs"] and inspection["gained"] == [["rename", "member"]] and inspection["lost"] == []
    await refused()
    cancelled = await run(monkeypatch, lambda _: "\n", status=1)
    assert cancelled.review == inspection
    await refused()
    approved = await run(monkeypatch, approve)
    assert approved.review == inspection
    assert "Committed revision 2" in approved.text and digest(RENAME) in approved.text.split("Committed")[1]
    assert await site.current() == (2, digest(RENAME), RENAME)
    await t.rename("b", key, "Duet")
    with pytest.raises(Denied):
        await t.rename("c", key, "Other")
    retry = await run(monkeypatch, approve)
    assert not retry.review["differs"] and not retry.code and "already" in retry.text
    assert await site.current() == (2, digest(RENAME), RENAME)
    install(site.pack, table())
    await site.engine.dispose()
    t = Teams(site.sessions)
    await t.rename("b", key, "Ensemble")
    restored = await run(monkeypatch, approve)
    assert restored.review["lost"] == [["rename", "member"]]
    assert await site.current() == (3, digest(table()), table())
    assert (await t.roster(key)).name == "Ensemble"
    with pytest.raises(Denied):
        await t.rename("b", key, "Other")
    await t.rename("a", key, "Quartet")


async def test_review_old_and_new_formats_in_the_operator_terminal(site, monkeypatch):
    install(site.pack, earlier())
    withdrawn = (await run(monkeypatch, approve)).review
    assert withdrawn["lost"] == [[a, r] for a in ("accept_work", "answer") for r in ("manager", "member")] + [["change_note", "manager"], ["remove_note", "manager"]]
    assert await site.current() == (2, digest(earlier()), earlier())
    install(site.pack, with_responses(answer={"manager": False}, accept_work={"member": False}))
    report = (await run(monkeypatch)).review
    assert report["gained"] == [["accept_work", "manager"], ["answer", "member"]]
    assert "answer" in report["after"]["member_only"] and "accept_work" in report["after"]["manager_only"]
    assert "earlier questions" in str(report["before"]["warnings"])
    assert "team work" in str(report["before"]["warnings"])
    assert await site.current() == (2, digest(earlier()), earlier())
    assert (await run(monkeypatch, approve)).review == report
    assert (await site.current())[0] == 3


@pytest.mark.parametrize("previous", [earlier, with_responses])
@pytest.mark.parametrize("disabled,enabled", [("change_note", "remove_note"), ("remove_note", "change_note")])
async def test_first_note_review_and_reversal(site, monkeypatch, previous, disabled, enabled):
    old = previous(rename={"member": True})
    candidate = table(rename={"member": True}, **{disabled: {"member": True, "manager": False}})
    # Preserve all earlier grants when moving up from either format.
    if old["version"] == 1:
        for action in ("answer", "accept_work"):
            candidate["actions"][action] = {"member": False, "manager": False}
    install(site.pack, old)
    await run(monkeypatch, approve)
    await site.engine.dispose()
    install(site.pack, candidate)
    await bootstrap_schema(site.engine, backend=site.store["backend"])
    report = (await run(monkeypatch)).review
    assert await site.current() == (2, digest(old), old)
    assert report["gained"] == sorted([[disabled, "member"], [enabled, "manager"]]) and not report["lost"]
    before, after = report["before"], report["after"]
    assert not any("pinning" in w for w in before["warnings"])
    warnings = after["warnings"]
    assert any("pinning" in w and "managers" in w and "change or remove" in w for w in warnings)
    assert any("New members" in w and disabled in w for w in warnings)
    assert any("Becoming a manager" in w and enabled in w and disabled in w for w in warnings)
    assert any("demote" in w and enabled in w and disabled in w for w in warnings)
    assert disabled in after["member_only"] and enabled in after["manager_only"]
    assert after[disabled] == ["member"] and after[enabled] == ["manager"]
    assert before[disabled] == before[enabled] == []
    assert all(term in str(report["warnings"]).lower() for term in ("specialist", "outside", "entire text", "storage limits", "not live"))

    def change_grant(code):
        install(site.pack, table(**{enabled: {"member": True}}))
        return approve(code)

    assert "again" in (await run(monkeypatch, change_grant, status=1)).error
    assert await site.current() == (2, digest(old), old)
    install(site.pack, candidate)
    assert (await run(monkeypatch, approve)).review == report
    assert await site.current() == (3, digest(candidate), candidate)
    install(site.pack, old)
    reverse = (await run(monkeypatch, approve)).review
    assert reverse["before"] == after and reverse["after"] == before
    assert reverse["lost"] == report["gained"] and not reverse["gained"]
    assert await site.current() == (4, digest(old), old)


async def test_transfers_require_both_grants_and_never_allow_a_cycle(site, monkeypatch):
    t = site.teams
    destination = await t.create("a", "Distribution")
    sources = []
    for _ in range(3):
        key = await t.create("c", "Warehouse")
        await t.add("c", key, "a")
        sources.append(key)
    below = await t.create("c", "Shelf", sources[0])
    await t.add("c", below, "a")
    await t.promote("c", below, "a")
    for index, (move, receive) in enumerate([(True, True), (False, True), (True, False)]):
        install(site.pack, table(move={"member": move, "manager": False}, receive={"manager": receive}))
        output = await run(monkeypatch, approve)
        if index == 0:
            assert output.review["after"]["moves"] == [["member", "manager"]]
            with pytest.raises(Denied):
                await t.move("a", sources[0], below)
            await t.move("a", sources[0], destination)
        else:
            assert output.review["after"]["moves"] == []
            with pytest.raises(Denied):
                await t.move("a", sources[index], destination)
    assert (await t.roster(sources[0])).parent_id == destination


async def test_indirect_effects_are_visible_and_advisory(site, monkeypatch):
    changes = table(promote={"member": True}, add={"member": True, "manager": False}, rename={"member": True, "manager": False}, demote={"manager": False})
    install(site.pack, changes)
    output = (await run(monkeypatch, approve)).review
    assert output["gained"] == [["add", "member"], ["promote", "member"], ["rename", "member"]]
    assert output["lost"] == [["add", "manager"], ["demote", "manager"], ["rename", "manager"]]
    before, after = output["before"], output["after"]
    assert before["demote"] == ["manager"] and not before["mutual_promotion"]
    assert after["demote"] == [] and after["mutual_promotion"] and not after["self_promotion"]
    assert after["member_only"] == ["rename", "add"]
    assert after["manager_only"] == ["create", "remove", "move", "receive", "change_note", "remove_note"]
    assert not any("pinning" in w for w in after["warnings"])
    assert after["readmission_after_removal"] == [["manager", "member"]]
    assert after["readmission_after_departure"] == ["member"]
    assert "Different people" in str(after["warnings"]) and "grant [rename, add]" in str(after["warnings"])
    assert "each other" in str(after["warnings"]) and "each other" not in str(before["warnings"])
    assert all(word in str(output["warnings"]) for word in ["issuer", "Company", "successor", "last acting manager", "eligible"])
    install(site.pack, table(promote_self={"member": True}, promote={"manager": False}, remove={"manager": False}))
    next_review = (await run(monkeypatch, approve)).review
    assert next_review["before"] == after
    after = next_review["after"]
    assert after["self_promotion"] and not after["mutual_promotion"]
    assert after["readmission_after_removal"] == [] and after["readmission_after_departure"] == ["manager"]
    install(site.pack, table(promote={"manager": False}))
    last = (await run(monkeypatch, approve)).review
    assert "even when promotions are disabled" in str(last["warnings"])
    assert (await site.current())[0] == 4


async def test_fresh_code_and_complete_terminal_display_are_required(site, monkeypatch):
    install(site.pack, RENAME)
    first = await run(monkeypatch, lambda _: "yes\n", status=1)
    again = await run(monkeypatch, lambda _: approve(first.code), status=1)
    assert first.code and first.code != again.code
    install(site.pack, table(add={"member": True}))
    await run(monkeypatch, lambda _: approve(first.code), status=1)
    await run(monkeypatch, lambda _: "", status=1)

    def interrupt(_):
        raise KeyboardInterrupt

    await run(monkeypatch, interrupt, status=1)
    await run(monkeypatch, approve, piped=True, status=1)
    await run(monkeypatch, lambda _: "yes\n", piped=True, status=1)
    failed = await run(monkeypatch, approve, fail=lambda text: "Type " in text, status=1)
    assert failed.code is None
    assert await site.current() == (1, digest(table()), table())


async def test_reopen_the_installed_directory_for_each_confirmation(site, monkeypatch):
    file = install(site.pack, RENAME)

    def swap(code):
        old = site.pack.rename(site.pack.with_name("old"))
        install(site.pack, table(add={"member": True}))
        (site.pack / "pack.json").write_bytes((old / "pack.json").read_bytes())
        return approve(code)

    def replace(code):
        install(site.pack, RENAME)
        return approve(code)

    def remove(code):
        file.unlink()
        return approve(code)

    for change in swap, replace, remove:
        refused = await run(monkeypatch, change, status=1)
        assert "again" in refused.error
        assert await site.current() == (1, digest(table()), table())
    install(site.pack, RENAME)

    def other_area(code):
        file.write_text(json.dumps(RENAME, sort_keys=True), encoding="utf-8")
        (site.pack / "themes").mkdir()
        (site.pack / "themes/themes.json").write_text("PRIVATE", encoding="utf-8")
        return approve(code)

    await run(monkeypatch, other_area)
    assert await site.current() == (2, digest(RENAME), RENAME)


@pytest.mark.parametrize("replacement", ["changed", "invalid", "absent"])
async def test_result_reports_the_last_pack_comparison(site, monkeypatch, replacement):
    path = install(site.pack, RENAME)
    original = Deployment.apply

    async def swap_after_read(self, review, raw):
        if replacement == "changed":
            install(site.pack, table())
        elif replacement == "invalid":
            path.write_text("PRIVATE", encoding="utf-8")
        else:
            path.unlink()
            path.parent.rmdir()
        return await original(self, review, raw)

    monkeypatch.setattr(Deployment, "apply", swap_after_read)
    output = await run(monkeypatch, approve)
    assert await site.current() == (2, digest(RENAME), RENAME)
    receipt = output.text.split("Committed revision 2")[1]
    if replacement == "changed":
        assert "different" in receipt and digest(table()) in receipt
    else:
        assert "comparison unavailable" in receipt and replacement in receipt


async def test_only_the_installed_directory_can_supply_permissions(site, tmp_path, monkeypatch):
    other = tmp_path / "alternate"
    install(other, RENAME)
    monkeypatch.setenv("HARTMESH_PRODUCT_PAYLOAD", str(other))
    monkeypatch.setenv("PACK", str(site.pack))
    settings = config(site.store, site.pack)
    settings["product_pack"]["path"] = "$PACK"
    site.path.write_text(json.dumps(settings), encoding="utf-8")
    assert "absent" in (await run(monkeypatch)).review["pack"]
    assert not (await run(monkeypatch, approve, status=1)).code
    (site.pack / "access").symlink_to(other / "access", target_is_directory=True)
    assert "invalid" in (await run(monkeypatch, approve, status=1)).review["pack"]
    assert await site.current() == (1, digest(table()), table())


async def test_target_swap_between_inspection_and_approval(site, second, monkeypatch):
    install(site.pack, RENAME)
    initial = site.path.read_bytes()
    first = (await run(monkeypatch)).review

    def redirect(code):
        site.path.write_text(json.dumps(config(second, site.pack)), encoding="utf-8")
        return approve(code)

    refused = await run(monkeypatch, redirect, status=1)
    assert "again" in refused.error
    other = (await run(monkeypatch)).review
    assert other["active"] == first["active"] and other["target"] != first["target"]
    assert await site.current() == (1, digest(table()), table())
    site.path.write_bytes(initial)
    other_rules = table(remove={"manager": False})
    original = Deployment.apply

    async def concurrent_edit(self, review, raw):
        async with site.sessions.begin() as session:
            row = await session.get(TeamPolicyRow, 1)
            row.rules = json.dumps(other_rules)
            row.digest = digest(other_rules)
        return await original(self, review, raw)

    monkeypatch.setattr(Deployment, "apply", concurrent_edit)
    refused = await run(monkeypatch, approve, status=1)
    assert "again" in refused.error
    assert await site.current() == (1, digest(other_rules), other_rules)


async def test_local_postgres_copies_with_the_same_catalogue(monkeypatch, tmp_path):
    asyncpg = pytest.importorskip("asyncpg")
    from deerflow.config.database_config import DatabaseConfig

    # Keep paths, table OID and server answers fixed. Let the actual dialect
    # and driver choose a socket, stopping just before the network call.
    async def connect(*, addr, **kwargs):
        return SimpleNamespace(_addr=addr)

    monkeypatch.setattr(asyncpg.connect_utils, "_connect_addr", connect)
    row = SimpleNamespace(db="same", address=None, port=None, schema_name="public", relation=17013)

    async def coordinates(query):
        db = DatabaseConfig(backend="postgres", postgres_url="postgresql://operator:PRIVATE@/same" + query)
        engine = create_async_engine(db.app_sqlalchemy_url)
        try:
            args, options = engine.dialect.create_connect_args(engine.url)
            driver = await asyncpg.connect(*args, **options)
            connection = SimpleNamespace(
                engine=engine,
                begin=nullcontext,
                exec_driver_sql=AsyncMock(return_value=SimpleNamespace(one=lambda: row)),
                execution_options=AsyncMock(),
                get_raw_connection=AsyncMock(return_value=SimpleNamespace(driver_connection=driver)),
            )
            return await command._target(connection, (tmp_path / "config.yaml", db, tmp_path / "pack"))
        finally:
            await engine.dispose()

    one = await coordinates("?host=/tmp/PRIVATE-a&port=5433")
    two = await coordinates("?host=/tmp/PRIVATE-b&port=5434")
    assert one["host_sha256"] == hashlib.sha256(b"/tmp/PRIVATE-a").hexdigest()
    assert two["host_sha256"] == hashlib.sha256(b"/tmp/PRIVATE-b").hexdigest()
    assert (one["configured_port"], two["configured_port"]) == (5433, 5434)
    assert "PRIVATE" not in str([one, two])
    monkeypatch.setenv("PGHOST", "/tmp/PRIVATE-b")
    monkeypatch.setenv("PGPORT", "5434")
    assert await coordinates("") == two
    with pytest.raises(ValueError):
        await coordinates("?host=/tmp/PRIVATE/.s.PGSQL.unknown")


async def test_target_includes_effective_schema_or_open_file(site, monkeypatch):
    install(site.pack, RENAME)
    target = (await run(monkeypatch)).review["target"]
    if site.engine.dialect.name == "postgresql":
        assert target["schema"] == "public" and target["database"] == site.engine.url.database
        async with site.engine.begin() as conn:
            await conn.exec_driver_sql("create schema other")
            await conn.exec_driver_sql("create table other.team_policy as select * from public.team_policy")
        data = config(site.store, site.pack)
        data["database"]["postgres_schema"] = "other"
        site.path.write_text(json.dumps(data), encoding="utf-8")
        other = await run(monkeypatch, approve)
        assert other.review["target"]["schema"] == "other"
        assert (await run(monkeypatch)).review["active"]["revision"] == 2
    else:
        info = Path(site.engine.url.database).stat()
        assert (target["device"], target["inode"]) == (info.st_dev, info.st_ino)
    assert await site.current() == (1, digest(table()), table())


async def test_missing_database_is_never_created(site, monkeypatch, tmp_path):
    install(site.pack, RENAME)
    data = config(site.store, site.pack)
    absent = tmp_path / "absent"
    url = site.engine.url.set(database="missing_" + Path(site.engine.url.database).stem)
    if site.engine.dialect.name == "sqlite":
        data["database"]["sqlite_dir"] = str(absent)
    else:
        data["database"]["postgres_url"] = url.render_as_string(hide_password=False)
    site.path.write_text(json.dumps(data), encoding="utf-8")
    for action in None, approve:
        error = await run(monkeypatch, action, status=1)
        assert "database" in error.error and not error.code
    assert not absent.exists()
    if site.engine.dialect.name == "postgresql":
        async with site.engine.connect() as conn:
            assert not await conn.scalar(sa.text("SELECT 1 FROM pg_database WHERE datname=:name"), {"name": url.database})


@pytest.mark.parametrize("fault", ["DELETE FROM team_policy", "UPDATE team_policy SET digest='PRIVATE'", "UPDATE team_policy SET rules='PRIVATE'", "UPDATE team_policy SET version=42"])
async def test_invalid_state_cannot_be_overwritten(site, monkeypatch, fault):
    key = await site.teams.create("a", "Test")
    install(site.pack, RENAME)
    async with site.engine.begin() as conn:
        await conn.exec_driver_sql(fault)
        old = (await conn.exec_driver_sql("SELECT * FROM team_policy")).all()
    for action in None, approve:
        output = await run(monkeypatch, action, status=1)
        assert "active" in output.error and output.code is None
        assert output.review["target"]["backend"] == site.store["backend"]
        assert output.review["active"] is None and output.review["differs"] is None
    with pytest.raises(PolicyError):
        await site.teams.rename("a", key, "Blocked")
    async with site.engine.connect() as conn:
        assert (await conn.exec_driver_sql("SELECT * FROM team_policy")).all() == old


async def test_recovery_when_a_revocation_was_lost(site, monkeypatch):
    path = install(site.pack, RENAME)
    await run(monkeypatch, approve)
    async with site.engine.connect() as conn:
        snapshot = (await conn.execute(sa.select(TeamPolicyRow))).mappings().one()
    intended = table()
    install(site.pack, intended)
    assert "Committed revision 3" in (await run(monkeypatch, approve)).text
    assert await site.current() == (3, digest(intended), intended)
    # Only this one row changed after the snapshot. Revert it on an isolated store.
    async with site.engine.begin() as conn:
        await conn.execute(sa.update(TeamPolicyRow).values(**snapshot))
    await site.engine.dispose()
    older = (await run(monkeypatch)).review
    assert older["differs"] and older["active"]["revision"] == 2
    assert older["active"]["sha256"] != digest(intended)
    assert older["active"]["actions"]["rename"]["member"]
    # A backup restoring both the pack and the row looks consistent. Only
    # the independently retained rules expose the lost revocation.
    install(site.pack, RENAME)
    matched = (await run(monkeypatch)).review
    assert matched["active"] == older["active"] and matched["differs"] is False
    assert matched["active"]["sha256"] != digest(intended)
    path.write_text("PRIVATE", encoding="utf-8")
    for state in ("invalid", "absent"):
        if state == "absent":
            path.unlink()
            path.parent.rmdir()
        inspection = (await run(monkeypatch, status=int(state == "invalid"))).review
        assert inspection["active"] == older["active"]
        assert state in inspection["pack"] and inspection["differs"] is None
        assert (await run(monkeypatch, approve, status=1)).code is None
    install(site.pack, intended)
    await run(monkeypatch, approve)
    checked = (await run(monkeypatch)).review
    assert checked["active"] == {**intended, "revision": 3, "sha256": digest(intended)}
    assert checked["differs"] is False


async def test_distinguish_rollback_from_an_unseen_confirmation(site, monkeypatch):
    install(site.pack, RENAME)

    def fail(_session):
        raise RuntimeError("PRIVATE")

    sa.event.listen(sa.orm.Session, "after_flush", fail)
    try:
        result = await run(monkeypatch, approve, status=1)
        assert "inspect" in result.error
    finally:
        sa.event.remove(sa.orm.Session, "after_flush", fail)
    assert await site.current() == (1, digest(table()), table())
    lost = await run(monkeypatch, approve, fail=lambda text: "Committed" in text, status=1)
    assert "inspect" in lost.error
    assert (await run(monkeypatch)).review["active"]["revision"] == 2
    assert not (await run(monkeypatch, approve)).code
    assert await site.current() == (2, digest(RENAME), RENAME)


@pytest.mark.parametrize("revocation_first", [True, False])
async def test_ordering_with_rename_and_another_operator(site, monkeypatch, revocation_first):
    key = await site.teams.create("a", "Before")
    await site.teams.add("a", key, "b")
    install(site.pack, RENAME)
    await run(monkeypatch, approve)
    install(site.pack, table())
    other = Deployment(site.sessions)
    raw = json.dumps(table())
    competing = await other.preview(raw)
    locked, waiting, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    lock = SQLiteUserRepository.serialize_accounts

    async def hold_first(session):
        if locked.is_set():
            waiting.set()
        await lock(session)
        if not locked.is_set():
            locked.set()
            await release.wait()

    monkeypatch.setattr(SQLiteUserRepository, "serialize_accounts", staticmethod(hold_first))

    async def rename():
        if revocation_first:
            with pytest.raises(Denied):
                await site.teams.rename("b", key, "After")
        else:
            await site.teams.rename("b", key, "After")

    async with asyncio.timeout(20), asyncio.TaskGroup() as group:
        if revocation_first:
            group.create_task(run(monkeypatch, approve))
            await locked.wait()
            group.create_task(rename())
        else:
            group.create_task(rename())
            await locked.wait()
            group.create_task(run(monkeypatch, approve))
        await waiting.wait()
        release.set()
    with pytest.raises(PolicyError):
        await other.apply(competing, raw)
    assert await site.current() == (3, digest(table()), table())
    assert (await site.teams.roster(key)).name == ("Before" if revocation_first else "After")
