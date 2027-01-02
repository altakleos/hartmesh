"""Evidence from a trusted host. The complete reader set is independent of membership."""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select

from deerflow.access.teams import Denied, Roster, require
from deerflow.persistence.clock import in_utc
from deerflow.persistence.teams import TeamRow, TeamStayRow
from deerflow.persistence.user.model import UserRow


@dataclass(frozen=True, repr=False)
class Reader:
    person: str
    created: str
    visible: bool


@dataclass(frozen=True, repr=False)
class Collection:
    id: str
    instance: str
    generation: int
    team: str
    kind: str
    version: str
    readers: tuple[Reader, ...]


@dataclass(frozen=True, repr=False)
class Entry:
    collection: str
    item: str
    identity: str
    version: str
    kind: str
    number: int
    revision: int


def _identifier(value, *, dashed=False):
    require(type(value) is str and len(value) == (36 if dashed else 32))
    try:
        parsed = UUID(value)
    except ValueError:
        raise Denied("Invalid identifier") from None
    require(parsed.int and value == (str(parsed) if dashed else parsed.hex))


async def require_reader(session, collection, key, person, created):
    """The host versions ownership, readership and disclosure together."""
    require(type(collection) is Collection and collection.id == key and type(collection.kind) is str and collection.kind in ("main", "specialist"))
    for value in (key, collection.instance, collection.version):
        _identifier(value)
    require(type(collection.generation) is int and collection.generation > 0)
    _identifier(collection.team, dashed=True)
    require(await session.get(TeamRow, collection.team) is not None)
    readers = {}
    for r in collection.readers:
        require(type(r) is Reader and type(r.visible) is bool and type(r.created) is str and len(r.created) <= 40)
        _identifier(r.person, dashed=True)
        require(r.person not in readers)
        readers[r.person] = r.created
    require(readers.get(person) == created.isoformat())
    accounts = await session.execute(select(UserRow.id, UserRow.created_at).where(UserRow.id.in_(readers), UserRow.released_at.is_(None)))
    require(readers == {key: in_utc(at).isoformat() for key, at in accounts})
    stays = select(TeamStayRow).where(TeamStayRow.team_id == collection.team, TeamStayRow.user_id == person, TeamStayRow.left_at.is_(None))
    stay = (await session.scalars(stays.limit(2))).one_or_none()
    require(stay is not None and stay.role in ("member", "manager"))
    return stay


def require_ordinary(entry, collection, item, row):
    require(type(entry) is Entry and type(entry.kind) is str and entry.kind == "ordinary" and entry.collection == collection.id and entry.item == item)
    _identifier(entry.identity)
    _identifier(entry.version)
    require(type(entry.number) is int and entry.number == row.n and row.n > 0)
    require(type(entry.revision) is int and entry.revision == row.revision and row.revision > 0)


def require_editor(stay, policy, action):
    """Only after account eligibility and read admission in this transaction."""
    require(type(action) is str and action in ("change_note", "remove_note"))
    eligible = frozenset((stay.user_id,))
    Roster(None, None, {stay.user_id: stay.role}, eligible, eligible).authorize(policy, stay.user_id, action)
