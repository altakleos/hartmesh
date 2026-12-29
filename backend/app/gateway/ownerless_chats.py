"""Conversations that no row gives an owner, for the operator: which there are, and whose one is to be.

Usage:
    python -m app.gateway.ownerless_chats list
    python -m app.gateway.ownerless_chats assign CHAT ACCOUNT

Nobody can open such a conversation, except the person it is proved to be from, who
becomes its owner with the next visit. One that was written while sign-in was off, or
in the terminal program, names an owner that is no account; several people may have
written in it, so nobody gets it by visiting it. ``list`` changes nothing. Under
``without_owner`` it gives the ids of these conversations, with ``author`` where one is
proved and ``why`` where none is. Who is ``named`` then has replies in it and may still
be the wrong person, so ``before_assign`` says to ask first. Under ``changed_hands`` are
conversations with an owner that somebody else had begun, as far as the records tell:
that person may have taken one over by its address, or was given it on purpose.
``assign`` leaves those alone.

``assign`` enters the account, by its id or its email address, as the owner of one
conversation without any. That cannot be done while a reply is written in it, and never
with a synth's conversation or with one that only a person whose account was deleted is
named in. Nothing else is moved, so two things are not shown to the new owner: files
kept in the folder of another person or of nobody (``files_elsewhere``), and in the
message history the replies recorded for another person or for nobody
(``replies_of_others``). The assistant itself goes on with the whole conversation.

Each prints one JSON document on one line, with ``command``, ``returncode`` (also the
exit status), ``note`` and, after a refusal, ``error``. No words, titles or names of
people are ever printed, only ids, dates and numbers.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, NoReturn

import sqlalchemy as sa

from app.gateway.account_data.chats import Proof, _folders, _folders_of, states_are_missing, whose
from app.gateway.auth.account_acts import DELETED
from deerflow.persistence.agent_instances.model import AgentConversationRow
from deerflow.persistence.models.run_event import RunEventRow
from deerflow.persistence.run import RunRepository
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.thread_meta import ThreadMetaRepository
from deerflow.persistence.thread_meta.beginning import EARLIER
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.persistence.user.access import AccountActRow
from deerflow.persistence.user.model import UserRow
from deerflow.runtime.checkpointer.thread_spans import checkpoint_time, list_thread_spans
from deerflow.runtime.user_context import DEFAULT_USER_ID
from deerflow.utils.time import coerce_iso

_REPLIES = RunRow.operation_kind == "run"


class Refusal(Exception):
    """The command changed nothing; the document says why."""


def _dates(*times: datetime | None) -> dict[str, str | None]:
    known = [coerce_iso(time) for time in times if time is not None]
    return {"first": min(known, default=None), "last": max(known, default=None)}


async def _accounts(session) -> tuple[set[str], set[str]]:
    """The ids of the accounts there are, and of those that were deleted or let go."""
    people = {person.id: person.released_at for person in await session.execute(sa.select(UserRow.id, UserRow.released_at))}
    deleted = set(await session.scalars(sa.select(AccountActRow.account_id).where(AccountActRow.act == DELETED, AccountActRow.account_id.is_not(None))))
    here = {person for person, released_at in people.items() if released_at is None}
    return here, set(people) - here | (deleted - here)


async def read_all(app, sf, spans) -> dict[str, Any]:
    began = {span.thread_id: checkpoint_time(span.first_checkpoint_id) for span in spans}
    ended = {span.thread_id: checkpoint_time(span.latest_checkpoint_id) for span in spans}
    async with sf() as session:
        here, deleted = await _accounts(session)
        rows = {row.thread_id: row for row in await session.execute(sa.select(ThreadMetaRow.thread_id, ThreadMetaRow.user_id, ThreadMetaRow.created_at))}
        synths = set(await session.scalars(sa.select(AgentConversationRow.thread_id)))
        runs = defaultdict(list)
        for run in await session.execute(sa.select(RunRow.thread_id, RunRow.user_id, RunRow.created_at).where(_REPLIES).order_by(RunRow.created_at, RunRow.run_id)):
            runs[run.thread_id].append(run)
        named = defaultdict(set)
        for event in await session.execute(sa.select(RunEventRow.thread_id, RunEventRow.user_id).distinct()):
            named[event.thread_id].add(event.user_id)
    for chat, replies in runs.items():
        named[chat] |= {reply.user_id for reply in replies}

    without = []
    no_account = {chat for chat, row in rows.items() if row.user_id is not None and row.user_id not in here | deleted}
    ownerless = no_account | {chat for chat, row in rows.items() if row.user_id is None} | ({*named, *began} - set(rows))
    for chat in sorted(ownerless - synths):
        people = sorted(person for person in named[chat] if person is not None)
        times = [reply.created_at for reply in runs[chat]]
        entry = {"chat": chat, "has_row": chat in rows, "replies": len(times), "named": people, **_dates(*times[:1], *times[-1:], began.get(chat), ended.get(chat))}
        if len(people) == 1 and people[0] in here and await whose(app, sf, people[0], chat) is Proof.THEIRS:
            without.append(entry | {"author": people[0]})
            continue
        # The person named can have come upon it later, and that shows only in what is older than their replies.
        began_it = len(people) == 1 and await whose(app, sf, people[0], chat, going=True) is Proof.THEIRS
        # Unless something is lost: then that can't be told, and their own states can hold somebody else's words.
        missing = began_it and await states_are_missing(app, chat)
        entry["why"] = _why(chat in no_account and rows[chat].user_id, people, None in named[chat], deleted, began_it, missing)
        without.append(entry | ({"before_assign": "ask who is named whose it is; being named does not prove it"} if here.intersection(people) else {}))
    changed = []
    for chat, row in sorted(rows.items()):
        if row.user_id is None or chat in synths | no_account:
            continue
        first = runs[chat][0] if runs[chat] else None
        # Words from before both the row and the owner's first reply were somebody else's.
        older = chat in began and all(began[chat] < _utc(time) for time in (row.created_at, first and first.created_at) if time is not None)
        if (first is not None and first.user_id != row.user_id) or older:
            changed.append({"chat": chat, "owner": row.user_id, "first_reply_for": first and first.user_id, "words_are_older_than_the_owners": older, **_dates(first and first.created_at, began.get(chat), ended.get(chat))})
    return {"without_owner": without, "changed_hands": changed}


def _utc(time: datetime) -> datetime:
    return datetime.fromisoformat(coerce_iso(time))


def _why(owner: str | bool, people: list[str], unnamed: bool, deleted: set[str], began_it: bool, missing: bool) -> str:
    if DEFAULT_USER_ID in (owner, *people):
        return "written while sign-in was off, or by a program without an account"
    if owner:
        return "its owner is no account here"
    if people and deleted.issuperset(people):
        return "it is of a person whose account was deleted, and stays as the deletion left it"
    if len(people) > 1:
        return "replies are recorded for more than one person"
    if not people:
        return "no reply is recorded for a person"
    if unnamed:
        return "some replies are recorded for nobody"
    if missing:
        return "something of it is missing, so it can't be told whether the person named had begun it or came later"
    if began_it:
        return "nothing in it is older than the first reply of the person named, but not all of it is proved to be theirs, like a new title or a goal"
    return "something in it is older than the first reply of the person named, or is another's or nobody's"


async def assign(app, sf, chat: str, account: str) -> dict[str, Any]:
    async with sf() as session:
        accounts = [person for person in await session.scalars(sa.select(UserRow).where(sa.or_(UserRow.id == account, sa.func.lower(UserRow.email) == account.lower())))]
        if len(accounts) != 1 or accounts[0].released_at is not None:
            raise Refusal("there is no such account")
        person = accounts[0].id
        if await session.get(AgentConversationRow, chat) is not None:
            raise Refusal("this is a synth's conversation, which has its own people")
        row = await session.get(ThreadMetaRow, chat)
        here, deleted = await _accounts(session)
        before = row.user_id if row is not None else None
        if before is not None and before in here | deleted:
            raise Refusal("this conversation has an owner")
        named = {who for of in (RunRow, RunEventRow) for who in await session.scalars(sa.select(of.user_id).where(of.thread_id == chat).distinct())} - {None}
        if named and named <= deleted:
            raise Refusal("this conversation is of a person whose account was deleted")
        if await session.scalar(sa.select(RunRow.run_id).where(RunRow.thread_id == chat, RunRow.status.in_(("pending", "running"))).limit(1)) is not None:
            raise Refusal("something is still working in this conversation; try again when it is over")
        others = await session.scalar(sa.select(sa.func.count()).select_from(RunRow).where(RunRow.thread_id == chat, _REPLIES, RunRow.user_id.is_distinct_from(person)))
    from app.gateway.unowned_chats import anything_saved

    if row is None and not await anything_saved(app, chat):
        raise Refusal("there is no such conversation")
    elsewhere = await asyncio.to_thread(_files_elsewhere, person, chat)
    threads = ThreadMetaRepository(sf)
    if before is not None:
        entered = await _handed_on(sf, chat, before, person)
    elif row is not None:
        entered = await threads.claim_unowned(chat, person)
    else:
        try:
            entered = bool(await threads.create(chat, user_id=person, beginning=EARLIER))
        except sa.exc.IntegrityError:
            entered = False
    if not entered:
        raise Refusal("this conversation got an owner meanwhile")
    return {"chat": chat, "owner": person, "files_elsewhere": elsewhere, "replies_of_others": others}


async def _handed_on(sf, chat: str, before: str, person: str) -> bool:
    """Enter *person* where still nobody but *before*, who is no account, is entered. The dates of the row stay."""
    row = sa.table(ThreadMetaRow.__tablename__, sa.column("thread_id"), sa.column("user_id"))
    async with sf() as session, session.begin():
        return (await session.execute(sa.update(row).where(row.c.thread_id == chat, row.c.user_id == before).values(user_id=person))).rowcount > 0


def _files_elsewhere(person: str, chat: str) -> int:
    own = _folders_of(person, chat)
    return sum(1 for folder in _folders(chat) if folder not in own for path in Path(folder).rglob("*") if path.is_file() and not path.is_symlink())


async def _run(arguments) -> dict[str, Any]:
    from deerflow.config import get_app_config
    from deerflow.persistence.engine import close_engine, get_session_factory, init_engine_from_config
    from deerflow.runtime.checkpointer import checkpointer_context, make_checkpointer
    from deerflow.runtime.events.store import make_run_event_store

    config = get_app_config()
    if config.database.backend == "memory":
        raise Refusal("without a database nothing of a conversation is kept that this command could read")
    await init_engine_from_config(config.database)
    try:
        sf = get_session_factory()
        async with make_checkpointer(config) as saver:
            app = SimpleNamespace(state=SimpleNamespace(checkpointer=saver, run_store=RunRepository(sf), run_event_store=make_run_event_store(config.run_events)))
            if arguments.command == "assign":
                return await assign(app, sf, arguments.chat, arguments.account)

            def spans():
                with checkpointer_context() as beside:
                    return list_thread_spans(getattr(beside, "source_saver", beside), order_by="first")

            return await read_all(app, sf, await asyncio.to_thread(spans))
    finally:
        await close_engine()


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:  # noqa: ARG002 - deliberately not echoed
        raise Refusal("usage: list | assign CHAT ACCOUNT")


def _arguments(argv: list[str] | None) -> argparse.Namespace:
    parser = _Parser(prog="python -m app.gateway.ownerless_chats", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", add_help=False)
    one = commands.add_parser("assign", add_help=False)
    one.add_argument("chat", metavar="CHAT")
    one.add_argument("account", metavar="ACCOUNT")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    document: dict[str, Any] = {"command": None, "returncode": 1}
    # What is logged on the way can hold words of a conversation; the document is the whole answer.
    logging.disable(logging.CRITICAL)
    try:
        arguments = _arguments(argv)
        document["command"] = arguments.command
        document |= asyncio.run(_run(arguments))
        document |= {"returncode": 0, "note": "nothing was changed" if arguments.command == "list" else "only the owner was entered; what is counted here stays where it is and is not shown to them"}
    except Refusal as exc:
        document |= {"error": str(exc), "note": "refused; nothing was changed"}
    except Exception as exc:  # noqa: BLE001 - the document is the answer, whatever failed
        document |= {"error": type(exc).__name__, "note": "failed; run it again"}
    finally:
        logging.disable(logging.NOTSET)
    print(json.dumps(document, sort_keys=True), flush=True)
    return document["returncode"]


if __name__ == "__main__":
    sys.exit(main())
