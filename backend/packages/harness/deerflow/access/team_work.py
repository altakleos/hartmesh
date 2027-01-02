"""Intersect current membership with the controlled host's team-wide work rights."""

from sqlalchemy import and_, func, select

from deerflow.access.teams import Roster, require
from deerflow.persistence.team_responses import TeamTaskRow, TeamWorkPermissionRow
from deerflow.persistence.teams import TeamStayRow


def require_responder(roster, person, policy, action):
    roles = {key: stay.role for key, (stay, _, _) in roster.items()}
    eligible = frozenset(key for key, (_, _, able) in roster.items() if able)
    require(action in ("answer", "accept_work", "another"))
    # Only the unambiguous case is supported for additional work.
    Roster(None, None, roles, eligible, eligible).authorize(policy, person, "accept_work" if action == "another" else action)


def _valid_evidence():
    # Validate in SQL before the ORM can coerce malformed SQLite values to True.
    grant = TeamWorkPermissionRow
    return and_(grant.can_create.in_((False, True)), grant.can_read.in_((False, True)), func.length(grant.version) == 32, grant.stay > 0)


async def work_audience(session, team, roster, person):
    """Require a current, explicit decision for each possible reader at creation."""
    query = select(TeamWorkPermissionRow).where(TeamWorkPermissionRow.team_id == team, TeamWorkPermissionRow.user_id.in_(roster), _valid_evidence())
    rules = {r.user_id: r for r in await session.scalars(query)}
    readers = {}
    for key, (stay, created, eligible) in roster.items():
        if not eligible:
            continue
        rule = rules.get(key)
        require(rule is not None and rule.stay == stay.n and rule.account_created == created and len(rule.version) == 32)
        if rule.can_read:
            readers[key] = rule.version
    require(person in readers and rules[person].can_create)
    return readers


def readable_tasks(person, created):
    """Check account eligibility before querying. Apply this scope before any paging."""
    grant = TeamWorkPermissionRow
    stay = TeamStayRow
    return (
        select(TeamTaskRow)
        .join(grant, grant.team_id == TeamTaskRow.team_id)
        .join(stay, stay.n == grant.stay)
        .where(grant.user_id == person, grant.account_created == created, grant.can_read, _valid_evidence(), stay.user_id == person, stay.team_id == grant.team_id, stay.left_at.is_(None), stay.role.in_(("member", "manager")))
    )
