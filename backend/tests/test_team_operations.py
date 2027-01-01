import asyncio
import json
from datetime import UTC, datetime

import pytest
import pytest_asyncio
from support.account_installation import account_databases as account_databases
from support.account_installation import database_options as database_options
from support.account_installation import installation as installation

from app.gateway.auth import account_rules
from app.gateway.teams import Denied, Deployment, Teams
from deerflow.access.team_policy import PolicyError, default_policy
from deerflow.persistence.user.model import UserRow

pytestmark = pytest.mark.asyncio
NOW = datetime(2026, 1, 1, tzinfo=UTC)


@pytest_asyncio.fixture
async def teams(installation, monkeypatch):
    monkeypatch.setattr(account_rules, "sign_in_ways", lambda: account_rules.SignInWays())
    async with installation.sf.begin() as s:
        for name in ["admin", "bee", "cat", "fox"]:
            s.add(UserRow(id=name, email=name + "@example.test", system_role="admin" if name == "admin" else "user", password_hash="stand-in"))
    return Teams(installation.sf, clock=lambda: NOW)


async def test_separate_rosters_and_stays(teams):
    assert (await teams.roster(None)).acting_managers == ("admin",)
    root = await teams.create("admin", "Office")
    await teams.add("admin", root, "bee")
    await teams.promote("admin", root, "bee")
    sub = await teams.create("bee", "Print", root)
    await teams.add("bee", sub, "cat")
    await teams.leave("cat", sub)
    await teams.add("bee", sub, "cat")
    await teams.remove("bee", sub, "cat")
    stays = await teams.history("cat")
    assert len(stays) == 2 and stays[0].n < stays[1].n
    assert all(x.joined_at == x.left_at == NOW for x in stays)
    assert (await teams.roster(sub)).people == {"bee": "manager"}
    with pytest.raises(Denied):
        await teams.rename("admin", sub, "Hidden")
    await teams.rename("bee", sub, "Paper")
    assert (await teams.roster(sub)).name == "Paper"


async def test_stay_numbers_survive_reopening_and_role_changes(teams, installation):
    east = await teams.create("admin", "East")
    west = await teams.create("admin", "West")
    await teams.add("admin", west, "bee")
    for _ in range(4):
        await teams.add("admin", east, "bee")
        await teams.leave("bee", east)
    await teams.add("admin", east, "bee")
    joined = await teams.history("bee")
    reopened = Teams(installation.sf)
    for change, role in ((reopened.promote, "manager"), (reopened.demote, "member")):
        await change("admin", east, "bee")
        records = await reopened.history("bee")
        numbers = [x.n for x in records]
        assert numbers == sorted(set(numbers)) == [x.n for x in joined]
        assert [(x.team_id, x.joined_at, x.left_at) for x in records] == [(west, NOW, None)] + [(east, NOW, NOW)] * 4 + [(east, NOW, None)]
        assert [x.role for x in records] == ["member"] * 5 + [role]


async def test_unknown_targets_and_unrelated_members(teams, installation):
    from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER
    from deerflow.persistence.user.access import DisabledIdentityRow

    team = await teams.create("admin", "East")
    await teams.add("admin", team, "fox")
    async with installation.sf.begin() as session:
        (await session.get(UserRow, "cat")).released_at = NOW
        session.add(DisabledIdentityRow(issuer=LOCAL_ACCOUNT_ISSUER, subject="bee", disabled_at=NOW))
    for person in ("missing", "bee", "cat"):
        with pytest.raises(Denied):
            await teams.add("admin", team, person)
    for actor, parent in (("admin", "private"), ("fox", team), ("fox", None)):
        with pytest.raises(Denied):
            await teams.create(actor, "Elsewhere", parent)


async def test_departure_and_denials(teams):
    t = await teams.create("admin", "Print")
    await teams.add("admin", t, "bee")
    for operation in (teams.leave("admin", t), teams.demote("admin", t, "admin"), teams.promote("bee", t, "bee"), teams.add("admin", t, "bee"), teams.create("bee", "Wrong"), teams.move("admin", t, t)):
        with pytest.raises(Denied):
            await operation
    await teams.remove("admin", t, "admin", successor="bee")
    assert (await teams.roster(t)).acting_managers == ("bee",)
    await teams.leave("bee", t)
    result = await teams.roster(t)
    assert result.nobody_on and result.no_acting_manager


async def test_policy_only_changes_actions_on_apply(teams, installation):
    t = await teams.create("admin", "Paper")
    await teams.add("admin", t, "bee")
    rules = json.loads(default_policy().text)
    rules["actions"]["add"]["member"] = True
    raw = json.dumps(rules)
    deploy = Deployment(installation.sf)
    check = await deploy.preview(raw)
    with pytest.raises(Denied):
        await teams.add("bee", t, "cat")
    with pytest.raises(PolicyError):
        await deploy.apply(check, default_policy().text)
    assert await deploy.apply(check, raw) == 2
    with pytest.raises(PolicyError):
        await deploy.apply(check, raw)
    await teams.add("bee", t, "cat")
    with pytest.raises(Denied):
        await teams.promote("bee", t, "cat")
    original = default_policy().text
    assert await deploy.apply(await deploy.preview(original), original) == 3
    with pytest.raises(Denied):
        await teams.add("bee", t, "fox")
    assert (await teams.roster(t)).people["cat"] == "member"
    await installation.write("UPDATE team_policy SET digest='broken'")
    with pytest.raises(PolicyError):
        await teams.rename("admin", t, "bad")
    await teams.leave("cat", t)


async def test_concurrent_moves_and_repeated_admission(teams):
    a = await teams.create("admin", "First")
    b = await teams.create("admin", "Second")
    for left, right in [(teams.move("admin", a, b), teams.move("admin", b, a)), (teams.add("admin", a, "bee"), teams.add("admin", a, "bee"))]:
        results = await asyncio.gather(left, right, return_exceptions=True)
        assert sum(isinstance(r, Denied) for r in results) == 1 and results.count(None) == 1


async def test_company_reads_and_role_changes(teams, installation):
    from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER
    from deerflow.persistence.user.access import DisabledIdentityRow

    async def promote():
        await installation.write("UPDATE users SET system_role='admin' WHERE id='bee'")

    _, view = await asyncio.gather(promote(), teams.roster(None))
    assert (view.people["bee"] == "manager") == ("bee" in view.acting_managers)
    assert (await teams.roster(None)).acting_managers == ("admin", "bee")
    async with installation.sf.begin() as session:
        session.add(DisabledIdentityRow(issuer=LOCAL_ACCOUNT_ISSUER, subject="bee", disabled_at=NOW))
    view = await teams.roster(None)
    assert view.people["bee"] == "manager" and view.acting_managers == ("admin",)
    with pytest.raises(Denied):
        await teams.create("bee", "Test")
    await installation.write("DELETE FROM disabled_identities")
    assert (await teams.roster(None)).acting_managers == ("admin", "bee")
    await installation.write("UPDATE users SET system_role='user' WHERE id='bee'")
    assert (await teams.roster(None)).people["bee"] == "member"


async def test_provider_eligibility_and_recognized_identity(teams, installation, monkeypatch):
    from deerflow.persistence.user.access import RoleLimitRow

    root = await teams.create("admin", "Paper")
    for user in ("bee", "cat"):
        await teams.add("admin", root, user)
    for user, issuer in [("admin", "https://one.test"), ("bee", "https://one.test/"), ("cat", None)]:
        await installation.write("UPDATE users SET oauth_provider=:name,oauth_issuer=:issuer,oauth_id='same' WHERE id=:name", name=user, issuer=issuer)
    for user in ("bee", "cat"):
        with pytest.raises(Denied):
            await teams.promote("admin", root, user)
        with pytest.raises(Denied):
            await teams.leave("admin", root, successor=user)
    async with installation.sf.begin() as session:
        session.add(RoleLimitRow(issuer="https://one.test", subject="same", role="user", limited_at=NOW))
    assert (await teams.roster(None)).people["admin"] == "member"
    await installation.write("UPDATE users SET oauth_id=id")
    monkeypatch.setattr(account_rules, "sign_in_ways", lambda: account_rules.SignInWays(passwords=False, providers={"admin": "https://one.test", "bee": "https://one.test"}))
    assert "cat" in (await teams.roster(root)).on
    for op in (teams.leave("cat", root), teams.leave("admin", root), teams.leave("admin", root, successor="cat"), teams.add("admin", root, "fox")):
        with pytest.raises(Denied):
            await op
    await teams.leave("admin", root, successor="bee")
    assert (await teams.roster(root)).acting_managers == ("bee",)
    monkeypatch.setattr(account_rules, "sign_in_ways", lambda: account_rules.SignInWays(providers={"cat": "https://two.test"}))
    with pytest.raises(Denied):
        await teams.rename("bee", root, "No")
    await teams.leave("cat", root)


async def test_waiting_and_last_manager(teams, installation):
    t = await teams.create("admin", "Paper")
    await teams.add("admin", t, "bee")
    await installation.write("UPDATE users SET password_hash=NULL")
    view = await teams.roster(t)
    assert view.no_acting_manager and not view.nobody_on
    with pytest.raises(Denied):
        await teams.leave("admin", t)
    await installation.write("UPDATE users SET password_hash='fake' WHERE id='admin'")
    await teams.leave("admin", t)
    view = await teams.roster(t)
    assert view.no_acting_manager and not view.nobody_on


async def test_atomic_creation_and_two_demotions(teams, installation):
    from sqlalchemy.exc import OperationalError

    with installation.failing("INSERT INTO team_stays"), pytest.raises(OperationalError):
        await teams.create("admin", "Orphan")
    assert not await installation.rows("teams")
    t = await teams.create("admin", "Paper")
    await teams.add("admin", t, "bee")
    await teams.promote("admin", t, "bee")
    results = await asyncio.gather(teams.demote("admin", t, "bee"), teams.demote("bee", t, "admin"), return_exceptions=True)
    assert sum(isinstance(r, Denied) for r in results) == 1 and results.count(None) == 1
    assert len((await teams.roster(t)).acting_managers) == 1


async def test_deep_hierarchy(teams, installation):
    from deerflow.persistence.teams import TeamRow

    root = await teams.create("admin", "Top")
    async with installation.sf.begin() as s:
        parent = root
        for i in range(1100):
            key = str(i)
            s.add(TeamRow(id=key, parent_id=parent, name="Row"))
            parent = key
    last = await teams.create("admin", "End")
    await installation.write("UPDATE teams SET parent_id=:key WHERE id=:last", key=parent, last=last)
    with pytest.raises(Denied):
        await teams.move("admin", root, last)
    assert (await teams.roster(root)).parent_id is None
