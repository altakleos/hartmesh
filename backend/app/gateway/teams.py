"""Internal team operations. Nothing here is registered with a router or tool."""

from contextlib import asynccontextmanager
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import select

from app.gateway.auth import account_rules
from app.gateway.auth.people_list import cannot_sign_in
from app.gateway.auth.repositories.sqlite import SQLiteUserRepository
from deerflow.access import team_policy
from deerflow.access.teams import Denied as Denied
from deerflow.access.teams import Roster, distinct, require
from deerflow.persistence.readers import one_moment, reader_session
from deerflow.persistence.team_history import stays
from deerflow.persistence.teams import TeamPolicyRow, TeamRow, TeamStayRow
from deerflow.persistence.user.access import local_account
from deerflow.persistence.user.model import UserRow
from deerflow.utils.file_io import run_file_io


async def _active(session):
    row = await session.get(TeamPolicyRow, 1)
    if row is None or type(row.revision) is not int or row.revision < 1:
        raise team_policy.PolicyError("Team policy unavailable")
    policy = team_policy.parse(row.rules)
    if row.version != policy.version or row.digest != policy.digest:
        raise team_policy.PolicyError("Team policy does not match its recorded version")
    return row, policy


class Deployment:
    """Only provider maintenance can commit a reviewed policy change."""

    def __init__(self, sessions):
        self.sessions = sessions

    async def current(self):
        """Read one verified row even when there is no proposal to review."""
        async with reader_session(self.sessions) as session:
            row, policy = await _active(session)
            return row.revision, policy

    async def preview(self, raw):
        revision, active = await self.current()
        return team_policy.preview(active, revision, team_policy.parse(raw))

    async def apply(self, review, raw):
        async with self.sessions.begin() as session:
            await SQLiteUserRepository.serialize_accounts(session)
            row, active = await _active(session)
            candidate = team_policy.parse(raw)
            if type(review) is not team_policy.Preview or team_policy.preview(active, row.revision, candidate) != review:
                raise team_policy.PolicyError("Review the policy again")
            row.revision += 1
            row.rules, row.version, row.digest = candidate.text, candidate.version, candidate.digest
            return row.revision


def able_to_act(row, ways):
    """Additional requirements for an account already known to be on."""
    return ways.open_to(row) and not row.needs_setup and (not local_account(row) or row.password_hash is not None)


async def _accounts(session):
    rows = (await session.scalars(select(UserRow).where(UserRow.released_at.is_(None)).order_by(UserRow.id))).all()
    ways = await run_file_io(account_rules.sign_in_ways)
    refusals = await account_rules.Refusals.read(session)
    active = {r.id for r in rows if not refusals.is_off(r) and not cannot_sign_in(r, ways)}
    eligible = {r.id for r in rows if r.id in active and able_to_act(r, ways)}
    roles = {r.id: "manager" if refusals.role(r) == "admin" and ways.open_to(r) else "member" for r in rows}
    return {r.id: r for r in rows}, Roster(None, None, roles, frozenset(active), frozenset(eligible))


class _View:
    def __init__(self, session, accounts, company):
        self.session, self.accounts, self.company = session, accounts, company

    async def team(self, key):
        require(isinstance(key, str) and key)
        row = await self.session.get(TeamRow, key)
        require(row is not None)
        return row

    async def current(self, key):
        team = await self.team(key)
        query = select(TeamStayRow).where(TeamStayRow.team_id == key, TeamStayRow.left_at.is_(None)).order_by(TeamStayRow.n)
        current = {stay.user_id: stay for stay in await self.session.scalars(query) if stay.user_id in self.accounts}
        roles = {user: stay.role for user, stay in current.items()}
        return Roster(team.name, team.parent_id, roles, self.company.on.intersection(roles), self.company.able.intersection(roles)), current

    async def roster(self, key):
        if key is None:
            return self.company
        return (await self.current(key))[0]

    async def authorize(self, actor, key, action):
        _, policy = await _active(self.session)
        roster = await self.roster(key)
        roster.authorize(policy, actor, action)
        return roster


def _name(value):
    require(isinstance(value, str) and value.strip() and "\x00" not in value)
    return value.strip()


class Teams:
    """Use the authenticated account ID. None denotes the company only in parent and roster questions."""

    def __init__(self, sessions, *, clock=lambda: datetime.now(UTC)):
        self.sessions, self.clock = sessions, clock

    async def roster(self, team):
        async with one_moment(self.sessions) as session:
            return await _View(session, *await _accounts(session)).roster(team)

    async def history(self, person):
        async with one_moment(self.sessions) as session:
            return await stays(session, person)

    @asynccontextmanager
    async def _change(self, actor):
        async with self.sessions.begin() as session:
            await SQLiteUserRepository.serialize_accounts(session)
            view = _View(session, *await _accounts(session))
            require(actor in view.company.able)
            yield view

    async def create(self, actor, name, parent=None):
        async with self._change(actor) as view:
            await view.authorize(actor, parent, "create")
            key = str(uuid4())
            view.session.add(TeamRow(id=key, name=_name(name), parent_id=parent))
            await view.session.flush()
            view.session.add(TeamStayRow(team_id=key, user_id=actor, role="manager", joined_at=self.clock()))
            return key

    async def rename(self, actor, team, name):
        async with self._change(actor) as view:
            row = await view.team(team)
            await view.authorize(actor, team, "rename")
            row.name = _name(name)

    async def move(self, actor, team, destination):
        async with self._change(actor) as view:
            row = await view.team(team)
            await view.authorize(actor, team, "move")
            await view.authorize(actor, destination, "receive")
            parents = dict((await view.session.execute(select(TeamRow.id, TeamRow.parent_id))).all())
            seen = {team}
            cursor = destination
            while cursor is not None:
                require(cursor not in seen and cursor in parents)
                seen.add(cursor)
                cursor = parents[cursor]
            row.parent_id = destination

    async def add(self, actor, team, person):
        async with self._change(actor) as view:
            require(team is not None)
            roster = await view.authorize(actor, team, "add")
            require(person in view.company.on and person not in roster.people)
            view.session.add(TeamStayRow(team_id=team, user_id=person, role="member", joined_at=self.clock()))

    async def promote(self, actor, team, person):
        async with self._change(actor) as view:
            roster, current = await view.current(team)
            require(person in roster.on and roster.people[person] == "member")
            if person != actor:
                require(distinct(view.accounts[actor], view.accounts[person]))
            _, policy = await _active(view.session)
            roster.authorize(policy, actor, "promote_self" if actor == person else "promote")
            current[person].role = "manager"

    async def demote(self, actor, team, person):
        async with self._change(actor) as view:
            roster, current = await view.current(team)
            _, policy = await _active(view.session)
            roster.authorize(policy, actor, "demote")
            require(roster.people.get(person) == "manager" and roster.may_lose_manager(person))
            current[person].role = "member"

    async def leave(self, actor, team, *, successor=None):
        await self.remove(actor, team, actor, successor=successor)

    async def remove(self, actor, team, person, *, successor=None):
        async with self._change(actor) as view:
            roster, current = await view.current(team)
            require(person in current)
            if actor == person:
                roster.check_departure(actor, successor, view.accounts)
                if successor is not None:
                    current[successor].role = "manager"
            else:
                _, policy = await _active(view.session)
                roster.authorize(policy, actor, "remove")
                require(successor is None and roster.may_lose_manager(person))
            current[person].left_at = self.clock()
