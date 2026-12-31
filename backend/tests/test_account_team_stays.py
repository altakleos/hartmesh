"""A person's team history belongs to their account for its lifetime."""

import asyncio
from datetime import UTC, datetime

import pytest
from support.account_installation import account_databases as account_databases
from support.account_installation import database_options as database_options
from support.account_installation import installation as installation
from test_account_deletion import _local, _loses
from test_account_deletion import data_folder as data_folder
from test_let_in_again import _delete, _let_in, _sign_in

from app.gateway import account_export
from app.gateway.account_data.delete import NOTHING, delete_account
from app.gateway.account_data.removal import Removal
from app.gateway.auth import account_acts, account_rules, account_work
from app.gateway.auth.repositories.sqlite import SQLiteUserRepository
from app.gateway.teams import Denied, Teams
from deerflow.persistence.teams import TeamRow, TeamStayRow

JOINED = datetime(2026, 1, 1, tzinfo=UTC)
LEFT = datetime(2026, 2, 1, tzinfo=UTC)


@pytest.mark.asyncio
@pytest.mark.parametrize("company", [False, True])
async def test_stays_are_private_and_never_follow_a_returning_person(installation, company, data_folder, monkeypatch):
    monkeypatch.setattr(account_rules, "sign_in_ways", lambda: account_rules.SignInWays())
    teams = Teams(installation.sf, clock=lambda: LEFT)
    old = str((await _sign_in(installation)).id) if company else await _local(installation, "toni")
    peer = await _local(installation, "ben")
    async with installation.sf.begin() as session:
        session.add(TeamRow(id="one", name="Parent"))
        await session.flush()
        session.add(TeamRow(id="two", name="Child", parent_id="one"))
        await session.flush()
        session.add_all(
            [
                TeamStayRow(team_id="two", user_id=old, joined_at=JOINED, left_at=LEFT, role="manager"),
                TeamStayRow(team_id="one", user_id=peer, joined_at=JOINED, role="manager"),
                TeamStayRow(team_id="two", user_id=old, joined_at=LEFT, role="member"),
            ]
        )

    export = account_export.team_stays_export_document
    assert await export(old) == [
        {"team_id": "two", "joined_at": JOINED.isoformat(), "left_at": LEFT.isoformat(), "role": "manager"},
        {"team_id": "two", "joined_at": LEFT.isoformat(), "left_at": None, "role": "member"},
    ]
    if company:
        await _delete(installation, old)
    else:
        assert await _loses(installation, old) == NOTHING
        await delete_account(installation.users, old, actor=account_acts.OPERATOR, one_step=True)
    assert await export(old) is None
    assert not await teams.history(old)
    for team in (None, "one", "two"):
        assert old not in (await teams.roster(team)).people
    empty = await teams.roster("two")
    assert empty.nobody_on and empty.no_acting_manager
    assert len(await installation.rows("team_stays")) == 3
    if company:
        new = (await _let_in(installation, old)).account_id
        assert str((await _sign_in(installation)).id) == new
    else:
        new = await _local(installation, "toni")
    assert new != old and await export(new) is None
    assert new in (await teams.roster(None)).people
    assert not await teams.history(new)
    for team in ("one", "two"):
        assert new not in (await teams.roster(team)).people
    await teams.add(peer, "one", new)
    claim = await account_work.claim(installation.sf, old)
    assert claim is not None
    cleanup = Removal(installation.app, installation.sf)
    cleanup._unfinished[old] = set()  # Neither account has any conversations.
    policy = await installation.rows("team_policy")
    assert len(policy) == 1
    for first in (True, False):
        assert bool(await cleanup._rows(claim, set())) is first
        assert await installation.rows("team_policy") == policy
        assert {row["user_id"] for row in await installation.rows("team_stays")} == {new, peer}
        assert await export(new) == [{"team_id": "one", "joined_at": LEFT.isoformat(), "left_at": None, "role": "member"}]
        assert await export(peer) == [{"team_id": "one", "joined_at": JOINED.isoformat(), "left_at": None, "role": "manager"}]
        assert {row["name"]: row["parent_id"] for row in await installation.rows("teams")} == {"Parent": None, "Child": "one"}


@pytest.mark.asyncio
@pytest.mark.parametrize("add_first", [True, False])
async def test_adding_a_member_races_one_step_deletion_in_both_orders(installation, data_folder, monkeypatch, add_first):
    monkeypatch.setattr(account_rules, "sign_in_ways", lambda: account_rules.SignInWays())
    teams = Teams(installation.sf)
    manager = await _local(installation, "manager", system_role="admin")
    member = await _local(installation, "member")
    team = await teams.create(manager, "Office")
    assert await _loses(installation, member) == NOTHING

    # Hold the first transaction until the second reaches the same account lock.
    locked, waiting = asyncio.Event(), asyncio.Event()
    serialize = SQLiteUserRepository.serialize_accounts

    async def pause_first(session):
        if locked.is_set():
            waiting.set()
            await serialize(session)
        else:
            await serialize(session)
            locked.set()
            await waiting.wait()

    async def add_member():
        if add_first:
            return await teams.add(manager, team, member)
        await locked.wait()
        with pytest.raises(Denied):
            await teams.add(manager, team, member)

    async def release():
        if add_first:
            await locked.wait()
        return await delete_account(installation.users, member, actor=account_acts.OPERATOR, one_step=True)

    with monkeypatch.context() as patch:
        patch.setattr(SQLiteUserRepository, "serialize_accounts", staticmethod(pause_first))
        async with asyncio.timeout(15):
            _, deletion = await asyncio.gather(add_member(), release())
    assert deletion.acted
    assert not await teams.history(member)
    assert (await teams.roster(team)).people == {manager: "manager"}
    with pytest.raises(Denied):
        await teams.add(manager, team, member)
