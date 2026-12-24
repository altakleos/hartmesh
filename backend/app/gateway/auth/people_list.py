"""Everybody who takes a seat, as the page "People" shows them to an administrator.

One read transaction answers everything, so that the seats and the rows agree,
with the same number of queries for one person and for a hundred. What is not
known is None, and the page then says nothing about it. Synths appear as
numbers only.

What may be done is decided here with the rules that the acts themselves ask
under the installation's lock (``account_rules``); the act decides.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.gateway.account_data import delete as deleting
from app.gateway.auth import account_acts, account_rules, account_work, administrators, password_links, people_page
from app.gateway.auth.mode import is_provider_account
from app.gateway.auth.repositories.sqlite import SQLiteUserRepository
from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.readers import reader_session
from deerflow.persistence.user.access import AccountActRow, given_up_subject, issuer_key, local_account
from deerflow.persistence.user.administrator_source import HERE, PROVIDER, START, AdministratorSourceRow
from deerflow.persistence.user.directory import shown_name
from deerflow.persistence.user.model import UserRow
from deerflow.utils.file_io import run_file_io

LONG_SILENT = timedelta(days=30)

ON, OFF, CANNOT_SIGN_IN = "on", "off", "cannot_sign_in"


class NoAdministrator(Exception):
    """Whoever asks is no administrator any more."""


def _aware(value: datetime) -> datetime:
    """SQLite gives times back without their zone."""
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _iso(value: datetime | None) -> str | None:
    return _aware(value).isoformat() if value is not None else None


def cannot_sign_in(row: UserRow, ways: account_rules.SignInWays) -> bool:
    """A password account where people sign in with the company's only: ``inert`` (``mode.account_refusal``)."""
    return not ways.passwords and not is_provider_account(row)


def _company_sign_in() -> dict[str, Any] | None:
    """How somebody new comes in with a company account; None when nobody does."""
    from deerflow.config.app_config import get_app_config

    try:
        oidc = get_app_config().auth.oidc
    except FileNotFoundError:
        return None
    offered = list(oidc.providers.values()) if oidc.enabled else []
    if not any(provider.auto_create_users for provider in offered):
        return None
    return {"name": (offered[0].display_name.strip() or None) if len(offered) == 1 else None}


def _how_people_sign_in() -> tuple[account_rules.SignInWays, dict[str, Any]]:
    ways = account_rules.sign_in_ways()
    return ways, {"password": ways.passwords, "company": _company_sign_in()}


@dataclass(frozen=True)
class _Synths:
    owned: Mapping[tuple[str, str], int]
    need_owner: Mapping[str, int]

    @classmethod
    async def read(cls, session: AsyncSession) -> _Synths:
        """Counted as "Synth owners" counts them."""
        from deerflow.agent_instances.ownership import ACCOUNT_OFF, LIVE

        synth, number = AgentInstanceRow, func.count()
        owned = select(synth.owner_id, synth.sharing, number).where(synth.owner_id.is_not(None), synth.status != "deleted").group_by(synth.owner_id, synth.sharing)
        waiting = select(synth.previous_owner_id, number).where(synth.owner_id.is_(None), synth.ownerless_reason == ACCOUNT_OFF, synth.status.in_(LIVE)).group_by(synth.previous_owner_id)
        return cls(
            Counter({(owner, sharing): count for owner, sharing, count in await session.execute(owned)}),
            Counter(dict((await session.execute(waiting)).tuples().all())),
        )

    def of(self, account_id: str, *, off: bool) -> dict[str, int]:
        return {"shared": self.owned[account_id, "shared"], "private": self.owned[account_id, "private"], "need_owner": self.need_owner[account_id] if off else 0}


async def _last_acts(session: AsyncSession) -> dict[tuple[str, str], AccountActRow]:
    """The last time each act was really done to each account that takes a seat."""
    act, seated = AccountActRow, select(UserRow.id).where(UserRow.released_at.is_(None))
    order = func.row_number().over(partition_by=(act.account_id, act.act), order_by=(act.at.desc(), act.id)).label("place")
    ranked = select(act.id, order).where(act.changed, act.account_id.in_(seated)).subquery()
    rows = await session.scalars(select(act).join(ranked, ranked.c.id == act.id).where(ranked.c.place == 1))
    return {(row.account_id, row.act): row for row in rows}


async def _sources(session: AsyncSession) -> dict[str, dict[str, AdministratorSourceRow]]:
    """What is recorded of where each administrator's role comes from."""
    found: dict[str, dict[str, AdministratorSourceRow]] = defaultdict(dict)
    for row in await session.scalars(select(AdministratorSourceRow)):
        found[row.account_id][row.source] = row
    return found


@dataclass
class _Reading:
    caller: str
    now: datetime
    ways: account_rules.SignInWays
    refusals: account_rules.Refusals
    by_id: dict[str, UserRow]
    acts: dict[tuple[str, str], AccountActRow]
    work: dict[str, dict[str, Any]]
    synths: _Synths | None
    links: dict[str, password_links.Standing]
    #: None until ``people_page.ADMINISTRATORS_READY``.
    sources: dict[str, dict[str, AdministratorSourceRow]] | None
    made: set[str]
    seat_free: bool

    def __post_init__(self) -> None:
        found = account_rules.administrators(self.by_id.values(), self.ways, self.refusals)
        self._administrators = {row.id for row in found}
        self._able = {row.id for row in account_rules.able(found)}
        self._last = account_rules.last_ones(found)
        self._by_subject: dict[str, list[UserRow]] = defaultdict(list)
        for row in self.by_id.values():
            if not local_account(row):
                self._by_subject[row.oauth_id].append(row)

    def _covered(self, row: UserRow) -> list[UserRow]:
        """The accounts that are turned off and on together, because they are one person's at the provider."""
        if local_account(row):
            return [row]
        issuer = issuer_of(row, self.ways)
        return [other for other in self._by_subject[row.oauth_id] if not other.oauth_issuer or issuer is None or issuer_key(other.oauth_issuer) == issuer]

    def _may(self, row: UserRow, state: str) -> tuple[list[str], dict[str, str]]:
        """What the server would do now if this caller asked, and why it would not turn the account off."""
        if cannot_sign_in(row, self.ways):
            return [], {}
        if state == OFF:
            return ["turn_on"], {}
        ids = {other.id for other in self._covered(row)}
        if self.caller in ids:
            return [], {"turn_off": "self" if self._able - ids else "self_only_administrator"}
        if self._last and self._last <= ids:
            return [], {"turn_off": "last_administrator"}
        return (["turn_off"] if local_account(row) or issuer_of(row, self.ways) else []), {}

    def _delete_loses(self, row: UserRow, state: str) -> str | None:
        """What deleting the account now would lose; None where it would be refused, as ``delete_account`` refuses it."""
        others = [other for other in self._covered(row) if other.id != row.id]
        if row.id == self.caller or (state != OFF and (any(other.released_at is None for other in others) or not (local_account(row) or issuer_of(row, self.ways)))):
            return None
        if self._last == {row.id} or (self.refusals.role(row) == "admin" and not self._able):
            return None
        return deleting.losing(row, made=row.id in self.made, off=state == OFF, shut=cannot_sign_in(row, self.ways))

    def _may_with_password(self, row: UserRow, state: str) -> list[str]:
        """What only an account with a password of its own knows, and nobody does to themselves."""
        if not local_account(row) or cannot_sign_in(row, self.ways) or row.id == self.caller:
            return []
        return ["new_link", "change_name"] if state == ON else ["change_name"]

    def _add_role(self, person: dict[str, Any], row: UserRow) -> None:
        """Where the role comes from, also of somebody who is off, and what this caller may do about it."""
        recorded = self.sources.get(row.id, {})
        sources = account_rules.sources_now(row, recorded, self.ways)
        if is_one := self.refusals.role(row) == "admin" and self.ways.open_to(row):
            first = next(source for source in (PROVIDER, HERE, START) if source in sources)
            kept = recorded.get(first)
            person["administrator"] = {
                "set_by": "claim" if self.ways.claim_decides(row) else first,
                "by": self._who(kept.by_kind, kept.by_id) if kept is not None and kept.by_kind else None,
                "at": _iso(kept.at) if kept is not None else None,
            }
        if row.id != self.caller:
            what = "no_longer_administrator" if is_one else "make_administrator"
            refused = administrators.why_not_take_back(row, sources, self.ways) if is_one else administrators.why_not_make(row, self.ways, self.refusals)
            if refused is None and is_one and (self._last == {row.id} or (self.refusals.is_off(row) and not self._able)):
                refused = "last_administrator"
            if refused is None:
                person["may"].append(what)
            else:
                person["why_not"][what] = refused
        asking = self.by_id[self.caller]
        person["own_password_for_role"] = row.id != self.caller and account_rules.has_own_password(asking, self.ways)

    def _link(self, row: UserRow) -> dict[str, Any] | None:
        found = self.links.get(row.id)
        if found is None or not local_account(row) or cannot_sign_in(row, self.ways):
            return None
        by = self._who(found.row.made_by_kind, found.row.made_by_id)
        return {
            "kind": found.row.kind,
            "state": "open" if found.open else "over",
            "last_day": found.last_day.isoformat() if found.last_day is not None else None,
            "by": by if by["kind"] != "gone" else None,
            "at": _iso(found.row.made_at),
        }

    def _who_did(self, act: AccountActRow) -> dict[str, str | None]:
        return self._who(act.actor_kind, act.actor_id)

    def _who(self, kind: str, account_id: str | None) -> dict[str, str | None]:
        if kind == "operator":
            return {"kind": "provider", "name": None}
        row = self.by_id.get(account_id or "")
        if row is None or row.released_at is not None:
            return {"kind": "gone", "name": None}
        if row.id == self.caller:
            return {"kind": "you", "name": None}
        return {"kind": "person", "name": _name(row) or row.email}

    def _came(self, row: UserRow, company: bool) -> dict[str, Any]:
        for act, how in ((account_acts.LET_IN, "let_in"), (account_acts.ADDED, "added")):
            if (began := self.acts.get((row.id, act))) is not None:
                return {"how": how, "by": self._who_did(began), "at": _iso(began.at)}
        return {"how": "first_sign_in" if company else "here", "by": None, "at": _iso(row.created_at)}

    def person(self, row: UserRow) -> dict[str, Any]:
        company = not local_account(row)
        state = OFF if self.refusals.is_off(row) else CANNOT_SIGN_IN if cannot_sign_in(row, self.ways) else ON
        unseen = row.sign_ins_recorded and row.last_sign_in_at is None
        silent = company and state == ON and row.last_sign_in_at is not None and self.now - _aware(row.last_sign_in_at) > LONG_SILENT
        change = self.acts.get((row.id, account_acts.TURNED_OFF if state == OFF else account_acts.TURNED_ON))
        may, why_not = self._may(row, state)
        loses = self._delete_loses(row, state)
        may += ["delete"] if loses is not None else []
        may += self._may_with_password(row, state)
        link = self._link(row)
        work = self.work.get(row.id) if state == OFF else None
        if work is not None and cannot_sign_in(row, self.ways):
            # Trying again is turning off again, and that is refused for them.
            work = {**work, "can_retry": False}
        person = {
            "id": row.id,
            "name": _name(row),
            "email": row.email,
            "you": row.id == self.caller,
            "sign_in": "company" if company else "password",
            "state": state,
            "not_signed_in_yet": unseen,
            "group": "off" if state == OFF else "waiting" if (unseen or link is not None) and state == ON else "on",
            "last_sign_in_at": _iso(row.last_sign_in_at),
            "long_silent": silent,
            # The role of a company account comes from the provider's list or from the sign-in.
            "administrator": {"set_by": "provider" if company else None} if row.id in self._administrators else None,
            "last_change": {"act": change.act, "by": self._who_did(change), "at": _iso(change.at)} if change is not None else None,
            "came": self._came(row, company),
            "synths": self.synths.of(row.id, off=state == OFF) if self.synths is not None else None,
            "work": work,
            "link": link,
            "own_password": "new_link" in may and account_rules.needs_own_password(row, self.by_id[self.caller]),
            "may": may,
            "why_not": why_not,
            "delete_loses": loses,
        }
        if self.sources is not None:
            self._add_role(person, row)
        return person

    def deleted(self) -> list[dict[str, Any]]:
        """Whose company account was deleted, each person once with the account they had last; nobody where no company account is of use."""
        if self.ways.providers is not None and not self.ways.providers:
            return []
        taken = {row.email.lower() for row in self.by_id.values()}
        gone = [row for row in self.by_id.values() if row.released_at is not None and not local_account(row) and row.oauth_id != given_up_subject(row.id) and row.email_released_from]
        said, listed = [], set()
        for row in sorted(gone, key=lambda row: _aware(row.released_at), reverse=True):
            if row.id in listed:
                continue
            covered = self._covered(row)
            listed.update(other.id for other in covered)
            address, may, why_not = row.email_released_from, [], {}
            # As ``let_in_again`` refuses it, and in its order.
            if any(other.released_at is None for other in covered) or not (row.oauth_issuer or self._refused_once(row)):
                pass
            elif address.lower() in taken:
                why_not = {"let_in": "address_taken"}
            elif not self.seat_free:
                why_not = {"let_in": "no_seat"}
            else:
                may = ["let_in"]
            name = shown_name((row.released_name or "").strip() or None, address)
            said.append({"id": row.id, "name": name, "email": address, "deleted_at": _iso(row.released_at), "may": may, "why_not": why_not})
        return said

    def _refused_once(self, row: UserRow) -> bool:
        """Whether only one identity can be meant by a row without an issuer."""
        return sum(subject == row.oauth_id and issuer != LOCAL_ACCOUNT_ISSUER for issuer, subject in self.refusals.off) == 1


def _name(row: UserRow) -> str | None:
    return shown_name((row.display_name or "").strip() or None, row.email)


def issuer_of(row: UserRow, ways: account_rules.SignInWays) -> str | None:
    """The issuer of a provider account; before one was recorded, the one its next sign-in would record."""
    issuer = row.oauth_issuer or (ways.providers or {}).get(row.oauth_provider or "")
    return issuer_key(issuer) if issuer else None


def _seats(allowed: int, in_use: int) -> dict[str, Any]:
    return {"in_use": in_use, "allowed": allowed, "state": "over" if in_use > allowed else "full" if in_use == allowed else "free"}


async def read(repository: SQLiteUserRepository, *, caller: str, synths: bool, act_id: str | None = None, admitted: bool = False) -> dict[str, Any]:
    """The whole answer for this administrator; ``admitted`` when the act that is answered has asked already whether they are one."""
    ways, begin = await run_file_io(_how_people_sign_in)
    async with reader_session(repository.sessions) as session:
        await session.execute(text("BEGIN" if session.get_bind().dialect.name == "sqlite" else "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        by_id = {row.id: row for row in await session.scalars(select(UserRow).order_by(UserRow.created_at, UserRow.id))}
        refusals = await account_rules.Refusals.read(session)
        asking = by_id.get(caller)
        if not admitted and (asking is None or asking.released_at is not None or refusals.is_off(asking) or refusals.role(asking) != "admin"):
            raise NoAdministrator()
        seated = [row for row in by_id.values() if row.released_at is None]
        allowed = await repository.seats_allowed(session) if repository.seats_allowed is not None else None
        reading = _Reading(
            caller=caller,
            now=datetime.now(UTC),
            ways=ways,
            refusals=refusals,
            by_id=by_id,
            acts=await _last_acts(session),
            work=await account_work.standing(session, [row.id for row in seated if refusals.is_off(row)]),
            synths=await _Synths.read(session) if synths else None,
            links=await password_links.standing(session),
            sources=await _sources(session) if people_page.ADMINISTRATORS_READY else None,
            made=await deleting.with_data(session, [row.id for row in seated if deleting.never_came(row)]),
            seat_free=allowed is None or len(seated) < allowed,
        )
        act = await account_acts.of_caller(session, act_id, caller) if act_id is not None else None
        return {
            "seats": _seats(allowed, len(seated)) if allowed is not None else None,
            "begin": begin,
            "people": [reading.person(row) for row in seated],
            "deleted": reading.deleted(),
            "act": {"act_id": act_id, "act": act.act if act is not None else None, "done": act is not None, "at": _iso(act.at) if act is not None else None} if act_id is not None else None,
        }


def person_in(answer: Mapping[str, Any], account_id: str) -> dict[str, Any] | None:
    people: Iterable[dict[str, Any]] = answer["people"]
    return next((person for person in people if person["id"] == account_id), None)
