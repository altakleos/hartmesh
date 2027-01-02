"""Controlled addition of named readers. No host source or application registration.

The source is a server-owned, bounded read under the thread lock. Every
publication, eligibility change and context change must advance its version,
including reversals. The host must hold that exclusion through commit.
"""

import asyncio
import hashlib
import json
import time
import unicodedata
from dataclasses import dataclass, field
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import Float, ForeignKey, String, delete, func, select
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from deerflow.access import synths
from deerflow.agent_instances import conversation_people as people
from deerflow.agent_instances.contract import SHARED, AgentDenied, ResidentFilesBusy
from deerflow.config.review_wait import installation_wait, validate_wait
from deerflow.persistence.agent_instances.model import AgentConversationParticipantRow, AgentConversationRow, AgentInstanceRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.persistence.thread_reads.colleagues import high_water
from deerflow.persistence.user.access import disabled_at
from deerflow.persistence.user.model import UserRow
from deerflow.spaces.contract import PrincipalRef

MAX_SELECTION = 32
MAX_PEOPLE = 128
MAX_RECORDS = 64
RETENTION = 7 * 86400


class _Base(DeclarativeBase):
    pass


schema = _Base.metadata


class AdditionRow(_Base):
    __tablename__ = "chat_additions"
    key: Mapped[str] = mapped_column(String(32), primary_key=True)
    chat: Mapped[str] = mapped_column(ForeignKey(ThreadMetaRow.thread_id, ondelete="CASCADE"), index=True)
    incarnation: Mapped[str] = mapped_column(String(32))
    requester: Mapped[str] = mapped_column(ForeignKey(UserRow.id, ondelete="CASCADE"))
    fingerprint: Mapped[str] = mapped_column(String(64))
    intent: Mapped[str | None] = mapped_column(String(64))
    count: Mapped[int]
    state: Mapped[str] = mapped_column(String(16))
    deadline: Mapped[float | None] = mapped_column(Float)
    purge: Mapped[float] = mapped_column(Float, index=True)


class AdditionPersonRow(_Base):
    __tablename__ = "chat_addition_people"
    request: Mapped[str] = mapped_column(ForeignKey(AdditionRow.key, ondelete="CASCADE"), primary_key=True)
    person: Mapped[str] = mapped_column(ForeignKey(UserRow.id, ondelete="CASCADE"), primary_key=True, index=True)
    proposed: Mapped[bool]
    handle: Mapped[str | None] = mapped_column(String(32), unique=True)
    answer: Mapped[str | None] = mapped_column(String(12))
    withdrawn: Mapped[bool] = mapped_column(default=False)


async def forget_account(session, user_id):
    """Controlled account release calls this before removing or retiring a person."""
    affected = select(AdditionPersonRow.request).where(AdditionPersonRow.person == user_id)
    await session.execute(delete(AdditionRow).where((AdditionRow.requester == user_id) | AdditionRow.key.in_(affected)).execution_options(synchronize_session=False))


class Unavailable(Exception):
    """Give no detail about a hidden person or conversation."""


def _require(ok):
    if not ok:
        raise Unavailable()


_Key = Annotated[str, Field(min_length=1, max_length=128)]
_Id = Annotated[str, Field(min_length=1, max_length=36)]


class _Record(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True, hide_input_in_errors=True)


class Entry(_Record):
    key: _Key
    kind: Literal["file", "message", "reply"]
    text: str = Field(max_length=4096)
    revision: _Key


class _Contribution(Entry):
    writer: _Id | None


class _Proof(_Record):
    permissions: dict[_Id, Annotated[list[_Key], Field(max_length=64)]] = Field(max_length=MAX_PEOPLE)
    version: int = Field(gt=0, le=2**63 - 1)
    scope: Literal["direct-specialist"]
    instance: _Key
    incarnation: _Key
    context: list[Literal["display"]] = Field(min_length=1, max_length=1)
    outstanding: list[str] = Field(max_length=0)
    writer_accounts: dict[_Id, _Key] = Field(max_length=MAX_PEOPLE)
    former: dict[_Id, int] = Field(max_length=MAX_PEOPLE)
    directory: dict[_Id, Annotated[dict[_Id, _Key | None], Field(max_length=MAX_PEOPLE)]] = Field(max_length=MAX_PEOPLE)
    directory_default: Literal["email", "hidden"]
    entries: list[_Contribution] = Field(max_length=512)


@dataclass(frozen=True)
class Person:
    name: str | None
    identifier: str


@dataclass(frozen=True, repr=False)
class View:
    state: str
    handle: str | None = None
    deadline: float | None = None
    missing: tuple[str, ...] = ()
    people: tuple[Person, ...] = ()
    history: tuple[Entry, ...] = ()
    writable: bool | None = None
    opens: tuple[str, ...] = ()
    includes_later: bool = False
    replies_may_repeat_private_details: bool = False
    agreed: bool = False

    @property
    def total(self):
        return len(self.people)

    def filtered(self, term):
        return tuple(p for p in self.people if term.casefold() in f"{p.name or ''} {p.identifier}".casefold())


@dataclass(repr=False)
class _Review:
    fingerprint: str
    voters: set[str]
    cards: dict[str, tuple[Person, ...]]
    history: dict[str, tuple[Entry, ...]]
    writable: bool
    additions: list
    visible: dict[str, str] = field(default_factory=dict)


def _label(proof, viewer, account):
    default = account.email if proof.directory_default == "email" else None
    return proof.directory.get(viewer, {}).get(account.id, default)


def _person(proof, viewer, account):
    label = _label(proof, viewer, account)
    _require(label and label.strip() and len(label) <= 320)
    return Person(account.display_name, label)


def _cards(proof, accounts, targets, viewers):
    cards = {}
    for viewer in viewers:
        offered = tuple(_person(proof, viewer, accounts[uid]) for uid in targets)
        unique = {unicodedata.normalize("NFKC", p.identifier).strip().casefold() for p in offered}
        _require(len(unique) == len(targets))
        cards[viewer] = offered
    return cards


async def _account_rows(session, ids):
    _require(len(ids) <= MAX_PEOPLE)
    rows = await session.scalars(select(UserRow).where(UserRow.id.in_(ids)).order_by(UserRow.id).with_for_update())
    return {u.id: u for u in rows}


async def _active(session, user):
    return user and not user.disabled and user.released_at is None and not user.needs_setup and await disabled_at(session, user) is None


class Additions:
    def __init__(self, authority, source, *, clock=time.time):
        self.authority = authority
        self.source = source
        self.clock = clock

    async def _thread(self, session, chat):
        thread = await session.get(ThreadMetaRow, chat, with_for_update=True)
        _require(thread and thread.incarnation)
        return thread

    async def _review(self, session, thread, requester, targets):
        _require(callable(self.source))
        try:
            raw = await self.source(session, thread.thread_id)
            proof = _Proof.model_validate(raw)
            return await self._check(session, thread, requester, targets, proof)
        except (ValidationError, AgentDenied, people.PeopleRefusal, ResidentFilesBusy):
            raise Unavailable() from None

    async def _check(self, session, thread, requester, targets, proof):
        chat = thread.thread_id
        binding = await session.get(AgentConversationRow, chat)
        _require(binding and binding.instance_id == proof.instance and thread.incarnation == proof.incarnation)
        _require({"agents:read", "agents:write", "threads:write"}.issubset(proof.permissions.get(requester, ())))
        _require(len(targets) <= MAX_SELECTION and requester not in targets)
        _require(len({e.key for e in proof.entries}) == len(proof.entries))
        _require(all((e.writer is None) == (e.kind == "reply") for e in proof.entries))
        voters = {e.writer for e in proof.entries if e.writer} | {requester}
        part = AgentConversationParticipantRow
        rows = (await session.scalars(select(part).where(part.thread_id == chat).order_by(part.user_id).limit(MAX_PEOPLE + 1))).all()
        members = {p.user_id: p for p in rows}
        _require(voters <= members.keys())
        ids = voters | set(targets) | members.keys()
        accounts = await _account_rows(session, ids)
        _require(await self.authority.locked_permission(session, chat, requester))
        synth = await session.get(AgentInstanceRow, binding.instance_id)
        _require(synth and synth.sharing == SHARED and synth.status in ("active", "suspended"))
        await people.check_addition(session, binding, synth)
        for uid in voters | set(targets):
            _require(await _active(session, accounts.get(uid)))
        history = {}
        entries = tuple(Entry(**e.model_dump(exclude={"writer"})) for e in proof.entries)
        for uid in voters:
            # A new account using an old ID cannot decide for an earlier author.
            _require(proof.writer_accounts.get(uid) == accounts[uid].created_at.isoformat())
            await self.authority.instances._human(PrincipalRef("human", uid), session=session)
            if members[uid].left_at is None:
                _require(await self.authority._reads(session, chat, uid))
                history[uid] = entries
            else:
                boundary = proof.former.get(uid)
                _require(boundary is not None and 0 <= boundary <= len(entries))
                _require(not any(e.writer == uid for e in proof.entries[boundary:]))
                history[uid] = entries[:boundary]
        checks = [await people.check_person(self.authority, session, chat, synth.id, uid) for uid in targets]
        cards = _cards(proof, accounts, targets, voters)
        visible = {uid: label for uid in voters if (label := _label(proof, requester, accounts[uid]))}
        # Access policy supplies the version of each individual grant. Account,
        # participation and display changes also invalidate the reviewed set.
        grants = []
        for uid in sorted(ids):
            held = synths.shared_with(uid)
            grants.append((uid, await session.scalar(select(held.c.shared_at).where(held.c.instance_id == synth.id))))
        facts = [
            chat,
            requester,
            targets,
            thread.display_name,
            proof.model_dump(),
            synth.owner_id,
            synth.generation,
            synth.status,
            [(r.user_id, r.participation_id, r.added_at, r.left_at) for r in rows],
            [(u.id, u.created_at, u.token_version, u.disabled, u.released_at, u.display_name, u.email) for u in accounts.values()],
            grants,
            await high_water(session, chat),
        ]
        packed = json.dumps(facts, sort_keys=True, default=str, ensure_ascii=False).encode()
        _require(len(packed) <= 1024 * 1024)
        return _Review(hashlib.sha256(packed).hexdigest(), voters, cards, history, synth.status == "active", checks, visible)

    async def issue(self, actor, chat):
        """Reserve an inert operation before any replaceable or repeatable command."""
        _require(isinstance(actor, PrincipalRef) and actor.kind == "human")
        async with self.authority._sf() as session, session.begin():
            await self.authority.instances._reserve_writer(session)
            thread = await self._thread(session, chat)
            snapshot = await self._review(session, thread, actor.subject_id, [])
            now = self.clock()
            await session.execute(delete(AdditionRow).where(AdditionRow.chat == chat, AdditionRow.purge <= now))
            _require(await session.scalar(select(func.count()).select_from(AdditionRow).where(AdditionRow.chat == chat)) < MAX_RECORDS)
            request = AdditionRow(key=uuid4().hex, chat=chat, incarnation=thread.incarnation, requester=actor.subject_id, fingerprint=snapshot.fingerprint, count=0, state="issued", purge=now + RETENTION)
            session.add(request)
            return request.key

    async def review(self, actor, chat, selection, *, operation, replace=None):
        _require(isinstance(actor, PrincipalRef) and actor.kind == "human")
        _require(type(operation) is str and len(operation) == 32)
        _require(replace is None or type(replace) is str and len(replace) == 32)
        _require(type(selection) in (tuple, list) and 0 < len(selection) <= MAX_SELECTION)
        _require(all(type(uid) is str and 0 < len(uid) <= 36 for uid in selection))
        targets = sorted(selection)
        _require(len(set(targets)) == len(targets))
        sender = actor.subject_id
        intent = hashlib.sha256(json.dumps([sender, chat, targets, replace]).encode()).hexdigest()
        async with self.authority._sf() as session, session.begin():
            await self.authority.instances._reserve_writer(session)
            thread = await self._thread(session, chat)
            request = await session.get(AdditionRow, operation)
            now = self.clock()
            _require(request and request.requester == sender and request.chat == chat and request.incarnation == thread.incarnation and request.purge > now)
            if request.state == "issued":
                snapshot = await self._review(session, thread, sender, targets)
                if replace is not None:
                    previous = await self._find(session, sender, replace)
                    _require(previous and previous.chat == chat and previous.incarnation == thread.incarnation and previous.requester == sender and previous.state in ("draft", "waiting", "expired") and previous.purge > now)
                    self._retire(previous, "expired" if previous.deadline is not None and previous.deadline <= self.clock() else "obsolete")
                ids = snapshot.voters | set(targets)
                request.intent, request.fingerprint, request.count, request.state = intent, snapshot.fingerprint, len(ids), "draft"
                refs = {uid: AdditionPersonRow(request=request.key, person=uid, proposed=uid in targets, handle=uuid4().hex if uid in snapshot.voters else None) for uid in ids}
                session.add_all(refs.values())
                return self._view(request, refs, sender, snapshot)
            _require(request.intent == intent)
            receiver = await session.get(AdditionPersonRow, (operation, sender))
            _require(receiver and receiver.handle)
            handle = receiver.handle
        return await self.status(actor, handle)

    @staticmethod
    async def _find(session, uid, handle):
        ref = AdditionPersonRow
        if type(handle) is str and len(handle) == 32:
            return await session.scalar(select(AdditionRow).join(ref, ref.request == AdditionRow.key).where(ref.person == uid, ref.handle == handle))
        return None

    async def inbox(self, actor):
        if not isinstance(actor, PrincipalRef) or actor.kind != "human":
            return ()
        ref = AdditionPersonRow
        async with self.authority._sf() as session:
            keys = await session.scalars(select(ref.handle).join(AdditionRow).where(ref.person == actor.subject_id, ref.handle.is_not(None), ref.answer.is_(None), AdditionRow.state == "waiting").order_by(ref.handle).limit(MAX_RECORDS))
            handles = list(keys)
        return tuple([key for key in handles if (await self.status(actor, key)).state == "waiting"])

    async def status(self, actor, handle):
        return await self._visit(actor, handle, None)

    async def decide(self, actor, handle, action):
        _require(type(action) is str and action in ("submit", "agree", "decline", "withdraw", "cancel"))
        return await self._visit(actor, handle, action)

    async def _visit(self, actor, handle, action):
        if not isinstance(actor, PrincipalRef) or actor.kind != "human":
            return View("unknown")
        uid = actor.subject_id
        wait = None
        if action == "submit":
            # Read configuration outside the SQL transaction. An invalid change
            # must not suppress the receipt of an earlier submission.
            try:
                wait = await asyncio.to_thread(installation_wait)
            except ValueError:
                pass
        async with self.authority._sf() as session, session.begin():
            await self.authority.instances._reserve_writer(session)
            request = await self._find(session, uid, handle)
            if not request:
                return View("unknown")
            thread = await session.get(ThreadMetaRow, request.chat, with_for_update=True)
            if not thread or request.incarnation != thread.incarnation:
                return View("unknown")
            # A peer may have committed while this reader waited on the thread.
            request = await session.get(AdditionRow, request.key, populate_existing=True)
            if not request or request.purge <= self.clock():
                return View("unknown")
            rows = await session.scalars(select(AdditionPersonRow).where(AdditionPersonRow.request == request.key).limit(MAX_PEOPLE + 1))
            refs = {p.person: p for p in rows}
            if len(refs) != request.count:
                self._retire(request, "obsolete")
                return View("unknown")
            if uid not in refs or refs[uid].handle != handle:
                return View("unknown")
            part = AgentConversationParticipantRow
            all_members = set(await session.scalars(select(part.user_id).where(part.thread_id == request.chat).limit(MAX_PEOPLE + 1)))
            if len(all_members | refs.keys()) > MAX_PEOPLE:
                self._retire(request, "obsolete")
                return View("unknown")
            accounts = await _account_rows(session, all_members | refs.keys())
            if not await _active(session, accounts.get(uid)):
                return View("unknown")
            try:
                await self.authority.instances._human(actor, session=session)
            except AgentDenied:
                return View("unknown")
            if action in ("submit", "agree", "decline") and refs[uid].answer:
                _require(refs[uid].answer == action)
            if request.state not in ("draft", "waiting", "expired"):
                return self._view(request, refs, uid, None)
            if request.state == "draft" and uid != request.requester:
                return View("unknown")
            targets = sorted(p.person for p in refs.values() if p.proposed)
            try:
                snapshot = await self._review(session, thread, request.requester, targets)
                _require(snapshot.fingerprint == request.fingerprint and snapshot.voters == {p.person for p in refs.values() if p.handle})
            except Unavailable:
                self._retire(request, "obsolete")
                return self._view(request, refs, uid, None)
            now = self.clock()
            if request.state == "expired" or request.deadline is not None and now >= request.deadline:
                self._retire(request, "expired")
            elif action:
                await self._act(session, request, refs, uid, action, snapshot, now, wait)
            return self._view(request, refs, uid, snapshot)

    def _retire(self, request, state):
        """Close once. The receipt window can shorten an existing cutoff only."""
        if request.state in ("draft", "waiting"):
            request.state = state
            request.purge = min(request.purge, self.clock() + RETENTION)

    async def _act(self, session, request, refs, uid, action, snapshot, now, wait):
        own = refs[uid]
        sender = uid == request.requester
        if own.answer == action:
            return
        if action == "cancel":
            _require(sender)
            own.withdrawn = True
            self._retire(request, "withdrawn")
        elif action == "withdraw":
            _require(own.answer in ("submit", "agree"))
            own.withdrawn = True
            self._retire(request, "withdrawn")
        elif action == "decline":
            _require(not sender and own.answer is None)
            own.answer = action
            self._retire(request, "refused")
        else:
            _require(own.answer is None)
            if action == "submit":
                _require(sender and request.state == "draft")
                request.deadline = now + validate_wait(wait, now=now)
                request.purge = request.deadline + RETENTION
                request.state = "waiting"
            else:
                _require(not sender and request.state == "waiting")
            own.answer = action
            if all(refs[person].answer in ("submit", "agree") for person in snapshot.voters):
                async with session.begin_nested() as savepoint:
                    for row in snapshot.additions:
                        await people.admit_person(session, row, PrincipalRef("human", request.requester), sql_history=True)
                    await session.flush()
                    if self.clock() >= request.deadline:
                        await savepoint.rollback()
                        own.answer = None
                        self._retire(request, "expired")
                    else:
                        self._retire(request, "completed")

    @staticmethod
    def _view(request, refs, uid, snapshot):
        own = refs[uid]
        missing = ()
        if snapshot and request.requester == uid and request.state in ("waiting", "expired"):
            missing = tuple(sorted(label for uid, label in snapshot.visible.items() if refs[uid].answer is None))
        fields = dict(state=request.state, handle=own.handle, deadline=request.deadline, missing=missing, agreed=own.answer in ("submit", "agree") and not own.withdrawn)
        if snapshot and request.state in ("draft", "waiting"):
            return View(**fields, people=snapshot.cards[uid], history=snapshot.history[uid], opens=("messages", "replies", "files"), writable=snapshot.writable, includes_later=True, replies_may_repeat_private_details=True)
        return View(**fields)

    async def cleanup(self):
        async with self.authority._sf() as session, session.begin():
            await self.authority.instances._reserve_writer(session)
            cutoff = self.clock()
            due = select(AdditionRow.key).where(AdditionRow.purge <= cutoff).order_by(AdditionRow.purge).limit(MAX_RECORDS)
            result = await session.execute(delete(AdditionRow).where(AdditionRow.key.in_(due), AdditionRow.purge <= cutoff).execution_options(synchronize_session=False))
            return result.rowcount
