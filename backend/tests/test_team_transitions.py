"""Changes of company authority, team ancestry and account availability."""

import json

import pytest
from test_password_links import OWN, _make, _person
from test_team_operations import NOW
from test_team_operations import account_databases as account_databases
from test_team_operations import database_options as database_options
from test_team_operations import installation as installation
from test_team_operations import teams as teams

from app.gateway.auth import account_rules, password_links
from app.gateway.teams import Denied, Deployment, Teams
from deerflow.access.team_policy import default_policy
from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER
from deerflow.persistence.user.access import DisabledIdentityRow, RoleLimitRow

pytestmark = pytest.mark.asyncio
ISSUER = "https://company.example.test"


async def test_empty_company_has_no_implicit_actor(installation):
    teams = Teams(installation.sf)
    company = await teams.roster(None)
    assert not company.people and company.nobody_on and company.no_acting_manager
    for actor in ("anonymous", "internal"):
        with pytest.raises(Denied):
            await teams.create(actor, "Office")
    assert not await installation.rows("teams") and not await installation.rows("team_stays")


async def _provider_admin(installation):
    await installation.write("UPDATE users SET oauth_provider='company', oauth_issuer=:issuer, oauth_id='first' WHERE id='admin'", issuer=ISSUER)


async def test_creation_and_receipt_at_the_company_follow_independent_rules_and_current_roles(teams, installation):
    await _provider_admin(installation)
    parent = await teams.create("admin", "Office")
    await teams.add("admin", parent, "bee")
    await teams.promote("admin", parent, "bee")
    # Give both people a fresh source for every move, before changing any rule.
    sources = {actor: [await teams.create(actor, str(i), parent) for i in range(6)] for actor in ("admin", "bee")}
    deploy = Deployment(installation.sf)
    data = json.loads(default_policy().text)

    async def check(index, actor, create, receive):
        company = await teams.roster(None)
        source = sources[actor][index]
        assert (await teams.roster(source)).people == {actor: "manager"}
        if create:
            made = await teams.create(actor, "Root")
            assert (await teams.roster(made)).people == {actor: "manager"}
        else:
            with pytest.raises(Denied):
                await teams.create(actor, "Root")
        if receive:
            await teams.move(actor, source, None)
        else:
            with pytest.raises(Denied):
                await teams.move(actor, source, None)
        assert (await teams.roster(source)).parent_id == (None if receive else parent)
        assert await teams.roster(None) == company

    await check(0, "bee", False, False)
    await check(0, "admin", True, True)
    for index, (action, role, member, manager) in enumerate(
        [
            ("create", "member", (True, False), (True, True)),
            ("receive", "member", (True, True), (True, True)),
            ("create", "manager", (True, True), (False, True)),
            ("receive", "manager", (True, True), (False, False)),
        ],
        start=1,
    ):
        data["actions"][action][role] = role == "member"
        raw = json.dumps(data)
        review = await deploy.preview(raw)
        expected = ((action, role),)
        assert (review.gained, review.lost) == ((expected, ()) if role == "member" else ((), expected))
        await deploy.apply(review, raw)
        await check(index, "bee", *member)
        await check(index, "admin", *manager)

    async with installation.sf.begin() as session:
        session.add(RoleLimitRow(issuer=ISSUER, subject="first", role="user", limited_at=NOW))
    assert (await teams.roster(None)).people["admin"] == "member"
    await check(5, "admin", True, True)


async def test_move_needs_one_person_at_both_ends_and_preserves_the_subtree(teams, installation):
    old = await teams.create("admin", "Old")
    destination = await teams.create("admin", "Destination")
    await teams.add("admin", old, "bee")
    await teams.promote("admin", old, "bee")
    source = await teams.create("bee", "Source", old)
    child = await teams.create("bee", "Child", source)
    await teams.add("bee", child, "cat")
    await teams.remove("admin", old, "bee")
    await teams.add("bee", source, "admin")
    await teams.add("admin", destination, "bee")
    for actor in ("admin", "bee"):
        with pytest.raises(Denied):
            await teams.move(actor, source, destination)
    assert (await teams.roster(source)).parent_id == old
    await teams.promote("admin", destination, "bee")
    assert "bee" not in (await teams.roster(old)).people
    before = sorted(await installation.rows("team_stays"), key=lambda row: row["n"])
    await teams.rename("bee", source, "Moved")
    await teams.move("bee", source, destination)
    moved = await teams.roster(source)
    assert (moved.name, moved.parent_id) == ("Moved", destination)
    assert (await teams.roster(child)).parent_id == source
    assert (await teams.roster(destination)).parent_id is None
    assert sorted(await installation.rows("team_stays"), key=lambda row: row["n"]) == before
    with pytest.raises(Denied):
        await teams.rename("admin", child, "Inherited")


async def test_setup_blocks_a_manager_until_completed(teams, installation):
    key = await teams.create("admin", "Office")
    await installation.write("UPDATE users SET needs_setup=:pending WHERE id='admin'", pending=True)
    for place in (None, key):
        view = await teams.roster(place)
        assert view.people["admin"] == "manager" and "admin" in view.on and view.no_acting_manager
    with pytest.raises(Denied):
        await teams.create("admin", "Root")
    with pytest.raises(Denied):
        await teams.rename("admin", key, "No")
    await installation.write("UPDATE users SET needs_setup=:pending WHERE id='admin'", pending=False)
    await teams.rename("admin", key, "Yes")
    assert (await teams.roster(key)).acting_managers == ("admin",)


async def test_a_manager_waiting_for_a_password_link_keeps_the_same_stay(teams, installation):
    person = await _person(installation)
    key = await teams.create("admin", "Office")
    await teams.add("admin", key, person)
    await teams.leave("admin", key, successor=person)
    [original] = await teams.history(person)
    link = await _make(installation, person)
    waiting = await teams.roster(key)
    assert waiting.people == {person: "manager"} and waiting.on == {person} and waiting.no_acting_manager
    with pytest.raises(Denied):
        await teams.rename(person, key, "No")
    assert await password_links.choose(installation.users, link.key, OWN)
    await teams.rename(person, key, "Ready")
    assert (await teams.roster(key)).acting_managers == (person,)
    [restored] = await teams.history(person)
    assert original.n == restored.n and restored.left_at is None


async def test_single_sign_on_only_keeps_the_local_stay_without_counting_it(teams, installation, monkeypatch):
    await _provider_admin(installation)
    key = await teams.create("admin", "Office")
    await teams.add("admin", key, "bee")
    [original] = await teams.history("bee")
    monkeypatch.setattr(account_rules, "sign_in_ways", lambda: account_rules.SignInWays(passwords=False, providers={"company": ISSUER}))
    view = await teams.roster(key)
    assert view.people["bee"] == "member" and view.on == {"admin"}
    with pytest.raises(Denied):
        await teams.promote("admin", key, "bee")
    with pytest.raises(Denied):
        await teams.leave("bee", key)
    monkeypatch.setattr(account_rules, "sign_in_ways", lambda: account_rules.SignInWays())
    await teams.promote("admin", key, "bee")
    [restored] = await teams.history("bee")
    assert restored.n == original.n and restored.role == "manager"


async def test_reactivation_restores_only_surviving_stays_and_roles(teams, installation):
    retained, ended = [await teams.create("admin", name) for name in ("Retained", "Ended")]
    for key in (retained, ended):
        await teams.add("admin", key, "bee")
        await teams.promote("admin", key, "bee")
    async with installation.sf.begin() as session:
        session.add_all(DisabledIdentityRow(issuer=LOCAL_ACCOUNT_ISSUER, subject=user, disabled_at=NOW) for user in ("admin", "bee"))
    view = await teams.roster(retained)
    assert view.people == {"admin": "manager", "bee": "manager"} and view.nobody_on and view.no_acting_manager
    await installation.write("DELETE FROM disabled_identities WHERE subject='admin'")
    assert (await teams.roster(retained)).acting_managers == ("admin",)
    await teams.demote("admin", retained, "bee")
    await teams.remove("admin", ended, "bee")
    with pytest.raises(Denied):
        await teams.promote("admin", retained, "bee")
    await installation.write("DELETE FROM disabled_identities WHERE subject='bee'")
    view = await teams.roster(retained)
    assert view.on == {"admin", "bee"} and view.people["bee"] == "member" and view.acting_managers == ("admin",)
    assert (await teams.roster(ended)).people == {"admin": "manager"}
    assert [(stay.team_id, stay.role, stay.left_at) for stay in await teams.history("bee")] == [(retained, "member", None), (ended, "manager", NOW)]


async def test_even_all_grants_preserve_hierarchy_account_and_company_boundaries(teams, installation):
    root = await teams.create("admin", "Office")
    child = await teams.create("admin", "Paper", root)
    await teams.add("admin", root, "bee")
    data = json.loads(default_policy().text)
    for grants in data["actions"].values():
        for role in grants:
            grants[role] = True
    deploy = Deployment(installation.sf)
    raw = json.dumps(data)
    await deploy.apply(await deploy.preview(raw), raw)
    async with installation.sf.begin() as session:
        session.add(DisabledIdentityRow(issuer=LOCAL_ACCOUNT_ISSUER, subject="bee", disabled_at=NOW))
    company = await teams.roster(None)
    with pytest.raises(Denied):
        await teams.move("admin", root, child)
    with pytest.raises(Denied):
        await teams.rename("bee", root, "Disabled")
    with pytest.raises(Denied):
        await teams.promote("admin", None, "cat")
    with pytest.raises(Denied):
        await teams.rename("fox", child, "Unrelated")
    assert await teams.roster(None) == company
    assert (await teams.roster(root)).parent_id is None
    assert (await teams.roster(child)).parent_id == root
