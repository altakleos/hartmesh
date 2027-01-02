"""Policy deployment and its consequences on an installation's real team records."""

import asyncio
import json
from contextlib import contextmanager

import pytest
from sqlalchemy import event
from test_team_operations import account_databases as account_databases
from test_team_operations import database_options as database_options
from test_team_operations import installation as installation
from test_team_operations import teams as teams

from app.gateway.auth import account_acts, account_rules
from app.gateway.auth.repositories.sqlite import SQLiteUserRepository
from app.gateway.teams import Denied, Deployment, Teams
from deerflow.access.team_policy import PolicyError, default_policy, parse
from deerflow.persistence.user.model import UserRow

pytestmark = pytest.mark.asyncio


def proposal(**changes):
    data = json.loads(default_policy().text)
    for action, roles in changes.items():
        data["actions"][action].update(roles)
    return json.dumps(data)


async def group(teams):
    key = await teams.create("admin", "Drafting")
    for person in ("bee", "cat"):
        await teams.add("admin", key, person)
    return key


async def adopt(installation, **changes):
    deploy = Deployment(installation.sf)
    raw = proposal(**changes)
    report = await deploy.preview(raw)
    assert await deploy.apply(report, raw) == report.revision + 1
    return report.after


@pytest.mark.parametrize("manager", [True, False])
async def test_promotion_in_return_uses_the_new_role(teams, installation, manager):
    key = await group(teams)
    deploy = Deployment(installation.sf)
    raw = proposal(promote={"member": True, "manager": manager})
    review = await deploy.preview(raw)
    assert not review.before.mutual_promotion and review.after.mutual_promotion is manager
    with pytest.raises(Denied):
        await teams.promote("bee", key, "cat")
    await deploy.apply(review, raw)
    with pytest.raises(Denied):
        await teams.promote("bee", key, "bee")
    await teams.promote("bee", key, "cat")
    await teams.rename("cat", key, "Sketches")
    with pytest.raises(Denied):
        await teams.rename("bee", key, "Premature")
    if manager:
        await teams.promote("cat", key, "bee")
        await teams.rename("bee", key, "Design")
    else:
        with pytest.raises(Denied):
            await teams.promote("cat", key, "bee")
    assert (await teams.roster(key)).people == {"admin": "manager", "cat": "manager", "bee": "manager" if manager else "member"}


async def test_self_appointment_cannot_be_used_for_others(teams, installation):
    key = await group(teams)
    result = await adopt(installation, promote_self={"member": True})
    assert result.self_promotion and not result.mutual_promotion
    with pytest.raises(Denied):
        await teams.promote("bee", key, "cat")
    await teams.promote("bee", key, "bee")
    await teams.rename("bee", key, "Updated")
    with pytest.raises(Denied):
        await teams.promote("bee", key, "bee")
    assert (await teams.roster(key)).people["cat"] == "member"


ISSUER = "https://issuer.example.test/realm"


@pytest.mark.parametrize(("left", "right", "distinct"), [(ISSUER, ISSUER, False), (ISSUER + "/", ISSUER, False), (None, ISSUER, False), (ISSUER, None, False), (ISSUER, ISSUER + "-other", True)])
async def test_sign_in_identity_limits_cross_account_appointments(teams, installation, left, right, distinct):
    async with installation.sf.begin() as session:
        for person, issuer in (("bee", left), ("cat", right)):
            row = await session.get(UserRow, person)
            row.oauth_provider = "login-" + person
            row.oauth_id = "subject"
            row.oauth_issuer = issuer
            row.password_hash = None
    key = await group(teams)
    await teams.promote("admin", key, "bee")
    await teams.leave("admin", key)
    assert (await teams.roster(key)).able == {"bee", "cat"}
    if distinct:
        await teams.promote("bee", key, "cat")
        await teams.demote("bee", key, "cat")
        await teams.leave("bee", key, successor="cat")
        assert (await teams.roster(key)).acting_managers == ("cat",)
    else:
        with pytest.raises(Denied):
            await teams.promote("bee", key, "cat")
        with pytest.raises(Denied):
            await teams.leave("bee", key, successor="cat")
        assert (await teams.roster(key)).people == {"bee": "manager", "cat": "member"}
        await teams.leave("bee", key)
        assert (await teams.roster(key)).no_acting_manager
        other = await group(teams)
        await teams.add("admin", other, "fox")
        await teams.promote("admin", other, "bee")
        await teams.leave("admin", other)
        for successor in (None, "cat"):
            with pytest.raises(Denied):
                await teams.leave("bee", other, successor=successor)
        await teams.leave("bee", other, successor="fox")
        assert (await teams.roster(other)).people == {"cat": "member", "fox": "manager"}
    for person in ("bee", "cat"):
        history = await teams.history(person)
        assert len(history) == (1 if distinct else 2)
        assert all(stay.user_id == person and (stay.left_at is None) == (person == "cat") for stay in history)


@contextmanager
def fail_after_write(installation, table):
    def refuse(_conn, _cursor, statement, *rest):
        if statement.startswith(f"UPDATE {table} "):
            raise RuntimeError("interrupted write")

    engine = installation.engine.sync_engine
    event.listen(engine, "after_cursor_execute", refuse)
    try:
        yield
    finally:
        event.remove(engine, "after_cursor_execute", refuse)


async def test_handover_requires_a_voluntary_last_departure_and_commits_together(teams, installation):
    key = await group(teams)
    await teams.promote("admin", key, "bee")
    await adopt(installation, promote={"manager": False}, remove={"member": True}, demote={"member": True})
    before = await teams.roster(key)
    for person in ("admin", "cat"):
        with pytest.raises(Denied):
            await teams.leave(person, key, successor="fox" if person == "cat" else "cat")
    await teams.add("admin", key, "fox")
    with pytest.raises(Denied):
        await teams.leave("cat", key, successor="fox")
    await teams.remove("fox", key, "fox")
    assert await teams.roster(key) == before
    await teams.remove("bee", key, "bee")
    for operation in (
        teams.promote("admin", key, "cat"),
        teams.promote("cat", key, "cat"),
        teams.remove("cat", key, "admin"),
        teams.remove("cat", key, "admin", successor="cat"),
        teams.demote("cat", key, "admin"),
        teams.remove("admin", key, "admin"),
    ):
        with pytest.raises(Denied):
            await operation
    with fail_after_write(installation, "team_stays"), pytest.raises(RuntimeError, match="interrupted write"):
        await teams.remove("admin", key, "admin", successor="cat")
    assert (await teams.roster(key)).people == {"admin": "manager", "cat": "member"}
    assert (await teams.history("admin"))[0].left_at is None
    await teams.remove("admin", key, "admin", successor="cat")
    await teams.rename("cat", key, "New management")
    with pytest.raises(Denied):
        await teams.rename("admin", key, "Former management")


@pytest.mark.parametrize("admitter", ["admin", "cat"])
async def test_rejoining_after_exclusion_changes_powers(teams, installation, admitter):
    key = await group(teams)
    await teams.promote("admin", key, "bee")
    report = await adopt(installation, demote={"manager": False}, rename={"member": True, "manager": False}, add={"member": admitter == "cat", "manager": admitter == "admin"})
    expected = "manager" if admitter == "admin" else "member"
    assert report.readmission_after_removal == (("manager", expected),)
    assert "rename" in report.member_only
    with pytest.raises(Denied):
        await teams.demote("admin", key, "bee")
    with pytest.raises(Denied):
        await teams.rename("bee", key, "Before")
    await teams.remove("admin", key, "bee")
    with pytest.raises(Denied):
        await teams.add("cat" if admitter == "admin" else "admin", key, "bee")
    await teams.add(admitter, key, "bee")
    await teams.rename("bee", key, "After")
    with pytest.raises(Denied):
        await teams.remove("bee", key, "cat")
    assert [s.role for s in await teams.history("bee")] == ["manager", "member"]


async def test_voluntary_route_survives_disabled_removal_and_demotions(teams, installation):
    key = await group(teams)
    raw = proposal(promote={"manager": False}, demote={"manager": False}, remove={"manager": False}, rename={"member": True, "manager": False})
    deploy = Deployment(installation.sf)
    review = await deploy.preview(raw)
    assert not review.after.readmission_after_removal
    assert review.after.readmission_after_departure == ("manager",)
    assert "successor" in " ".join(review.warnings)
    await deploy.apply(review, raw)
    with pytest.raises(Denied):
        await teams.rename("admin", key, "Before")
    await teams.leave("admin", key, successor="bee")
    await teams.add("bee", key, "admin")
    await teams.rename("admin", key, "After")
    with pytest.raises(Denied):
        await teams.rename("bee", key, "Manager")
    assert [s.role for s in await teams.history("admin")] == ["manager", "member"]


async def test_review_must_match_both_rule_sets_even_at_the_same_revision(teams, installation):
    deploy = Deployment(installation.sf)
    change = proposal(add={"member": True})
    old = await deploy.preview(change)
    before = await installation.rows("team_policy")
    for malformed in ("{", "{}", '{"version":1,"actions":{}}', change.replace('"member": true', '"member": true, "member": true')):
        with pytest.raises(PolicyError):
            await deploy.preview(malformed)
        with pytest.raises(PolicyError):
            await deploy.apply(old, malformed)
    alternate = proposal(rename={"manager": False})
    with pytest.raises(PolicyError):
        await deploy.apply(old, alternate)
    assert await installation.rows("team_policy") == before
    replacement = parse(alternate)
    await installation.write("UPDATE team_policy SET rules=:rules, digest=:digest", rules=replacement.text, digest=replacement.digest)
    fresh = await deploy.preview(change)
    assert fresh.revision == old.revision == 1 and fresh.active.digest != old.active.digest
    with pytest.raises(PolicyError):
        await deploy.apply(old, change)
    assert await deploy.preview(change) == fresh
    assert await deploy.apply(fresh, change) == 2


async def test_failure_rollback_retry_and_restoring_rules_do_not_reuse_reviews(teams, installation):
    key = await group(teams)
    deploy = Deployment(installation.sf)
    raw = proposal(add={"member": True})
    check = await deploy.preview(raw)
    with fail_after_write(installation, "team_policy"), pytest.raises(RuntimeError, match="interrupted write"):
        await deploy.apply(check, raw)
    assert await deploy.preview(raw) == check
    with pytest.raises(Denied):
        await teams.add("bee", key, "fox")
    await deploy.apply(check, raw)  # Simulate losing this return value.
    retry = Deployment(installation.sf)
    with pytest.raises(PolicyError):
        await retry.apply(check, raw)
    await teams.add("bee", key, "fox")
    restore = await retry.preview(default_policy().text)
    assert restore.revision == 2 and restore.active == check.candidate
    assert await retry.apply(restore, default_policy().text) == 3
    with pytest.raises(PolicyError):
        await retry.apply(check, raw)
    assert (await teams.roster(key)).people["fox"] == "member"
    assert (await retry.preview(raw)).revision == 3


async def test_competing_updates_have_a_single_winner(teams, installation):
    key = await group(teams)
    deploy = Deployment(installation.sf)
    proposals = [proposal(rename={"member": True}), proposal(add={"member": True})]
    previews = [await deploy.preview(raw) for raw in proposals]
    results = await asyncio.gather(*(deploy.apply(review, raw) for review, raw in zip(previews, proposals, strict=True)), return_exceptions=True)
    assert results.count(2) == 1 and sum(isinstance(result, PolicyError) for result in results) == 1
    winner = results.index(2)
    state = await deploy.preview(default_policy().text)
    assert state.revision == 2 and state.active == previews[winner].candidate
    operations = [lambda: teams.rename("bee", key, "Revised"), lambda: teams.add("bee", key, "fox")]
    await operations[winner]()
    with pytest.raises(Denied):
        await operations[1 - winner]()


async def test_waiting_rename_sees_revocation_when_it_acquires_the_lock(teams, installation, monkeypatch):
    key = await group(teams)
    await teams.rename("admin", key, "Before")
    deploy = Deployment(installation.sf)
    raw = proposal(rename={"manager": False})
    check = await deploy.preview(raw)
    locked = asyncio.Event()
    waiting = asyncio.Event()
    serialize = SQLiteUserRepository.serialize_accounts

    async def stop_after_acquiring(session):
        await serialize(session)
        if not locked.is_set():
            locked.set()
            await waiting.wait()

    def lock_attempt(_conn, _cursor, statement, *rest):
        if locked.is_set() and ("BEGIN IMMEDIATE" in statement or "pg_advisory_xact_lock" in statement):
            waiting.set()

    monkeypatch.setattr(SQLiteUserRepository, "serialize_accounts", staticmethod(stop_after_acquiring))

    async def rename():
        await locked.wait()
        with pytest.raises(Denied):
            await teams.rename("admin", key, "Too late")

    engine = installation.engine.sync_engine
    event.listen(engine, "before_cursor_execute", lock_attempt)
    try:
        async with asyncio.timeout(15), asyncio.TaskGroup() as tasks:
            update = tasks.create_task(deploy.apply(check, raw))
            tasks.create_task(rename())
    finally:
        event.remove(engine, "before_cursor_execute", lock_attempt)
    assert waiting.is_set() and update.result() == 2
    assert (await teams.roster(key)).name == "Before"


async def restart(database_options):
    from deerflow.persistence.engine import close_engine, get_session_factory, init_engine

    await close_engine()
    await init_engine(**database_options)
    return get_session_factory()


async def test_restart_independent_of_pack_files(teams, installation, database_options, monkeypatch, tmp_path):
    key = await group(teams)
    await adopt(installation, add={"member": True})
    folder = tmp_path / "product"
    folder.mkdir()
    monkeypatch.setenv("HARTMESH_PRODUCT_PAYLOAD", str(folder))
    file = folder / "team_policy.json"
    file.write_text(default_policy().text, encoding="utf-8")
    sessions = await restart(database_options)
    await Teams(sessions).add("bee", key, "fox")
    file.unlink()
    folder.rmdir()
    sessions = await restart(database_options)
    restore = await Deployment(sessions).preview(default_policy().text)
    assert restore.revision == 2 and restore.active.allows("add", "member")
    await Deployment(sessions).apply(restore, default_policy().text)
    assert (await Teams(sessions).roster(key)).people["fox"] == "member"
    await Teams(sessions).remove("admin", key, "fox")
    with pytest.raises(Denied):
        await Teams(sessions).add("bee", key, "fox")


@pytest.mark.parametrize(
    "fault", ["DELETE FROM team_policy", "UPDATE team_policy SET digest='bad'", "UPDATE team_policy SET rules='{'", "UPDATE team_policy SET version=1", "UPDATE team_policy SET version=2", "UPDATE team_policy SET version=4"]
)
async def test_unusable_active_rules_block_changes_but_preserve_accounts(teams, installation, fault, database_options):
    key = await group(teams)
    preview = await Deployment(installation.sf).preview(default_policy().text)
    await installation.write(fault)
    damaged = await installation.rows("team_policy")
    sessions = await restart(database_options)
    service = Teams(sessions)
    with pytest.raises(PolicyError):
        await service.rename("admin", key, "Should fail")
    with pytest.raises(PolicyError):
        await Deployment(sessions).preview(default_policy().text)
    with pytest.raises(PolicyError):
        await Deployment(sessions).apply(preview, default_policy().text)
    assert (await service.roster(key)).name == "Drafting"
    users = SQLiteUserRepository(sessions)
    with pytest.raises(account_rules.LastAdministrator):
        await users.disable_identity(*account_acts.local_identity("admin"), actor=account_acts.OPERATOR)
    await users.disable_identity(*account_acts.local_identity("bee"), actor=account_acts.OPERATOR)
    assert (await service.roster(key)).on == {"admin", "cat"}
    assert await installation.rows("team_policy") == damaged
