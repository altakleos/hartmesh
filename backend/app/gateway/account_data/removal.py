"""Removes what is left of a deleted account, until a whole look finds nothing.

``account_work`` calls this for every account whose deletion was committed, once its
running work has ended, and again until nothing is left: after a failure, after a
restart, and in whichever Gateway takes the row. So every step is safe to repeat and
goes by the account's id alone; its sign-in may have a new account by then.

Nothing is concluded from a missing row. A step answers with what it *found*, also
when it removed it, and the work ends only after one look in which every step, the
last over all tables of the register, found nothing. In doubt something stays.
"""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
import time
from collections import defaultdict
from collections.abc import Awaitable, Callable
from pathlib import Path

import sqlalchemy as sa

from app.gateway.account_data.chats import UNPROVED, ChatRemains, Outcome, Proof, _contents_are_shared, delete_chat, delete_rowless_chat, whose
from app.gateway.account_data.delete import _remove_connections, cancel_and_forget
from app.gateway.account_data.register import FOLDERS, Gone, Whose
from app.gateway.account_data.selection import allowed, deleted_accounts, in_chats_of_nobody, leads_to_chats, leads_to_rowless_chats, left, left_behind, marks_of_no_conversation, names_of_chats, statements, still_shared, with_what_hangs_on
from app.gateway.auth.account_work import BECAUSE, Claim, Open
from app.gateway.auth.credential_file import _CREDENTIAL_FILENAME
from deerflow.agents.memory.backends.deermem.deermem.core.paths import retrieval_index_directory
from deerflow.agents.memory.backends.deermem.deermem.core.retrieval import forget_user
from deerflow.agents.memory.manager import MemoryManager, MemoryName, PersonMemoryName, resolve_deermem_storage_path
from deerflow.agents.memory.names import memory_text
from deerflow.agents.memory.reach import backend_of_people
from deerflow.agents.memory.removals import remove_from, takes_names
from deerflow.config.memory_config import get_memory_config
from deerflow.config.paths import get_paths
from deerflow.persistence import memory_items
from deerflow.persistence.agent_instances.model import AgentConversationParticipantRow, AgentConversationRow, AgentInstanceRow
from deerflow.persistence.memory_clearings import InstanceMemoryNameLeftRow, MemoryClearingPendingRow, MemoryClearingRow, MemoryClearings, everybodys_names_with, instance_names, instance_names_left
from deerflow.persistence.service_connections.model import ServiceConnectionRow
from deerflow.persistence.spaces.files import SpaceBackingRow
from deerflow.persistence.spaces.model import SpaceRow
from deerflow.persistence.telegram_bots.model import TelegramBotLinkRow
from deerflow.persistence.thread_meta import ThreadMetaRepository
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.persistence.user.access import AccountWorkRow
from deerflow.persistence.user.model import UserRow
from deerflow.utils.file_io import await_drained, run_file_io
from deerflow.utils.thread_id import thread_id_from_storage_name

logger = logging.getLogger(__name__)

# Why a conversation that waits does so when none of its places failed.
_STILL_WORKS = "work in it that may not have ended"
_BY_CONTENT = "pictures and long answers are kept by content, and nothing says whose they are"
_PROGRESS = "a memory service keeps how far it read each conversation, and nothing says whose that was"
_REFUSED = "the memory service refused to delete"
# How long whoever deletes an account has for asking the services themselves.
ASKED_FIRST_SECONDS = 30.0
STEPS = ("connections", "chat_apps", "chats", "memory", "files", "contents", "space", "rows")
# Where the register has folders of a person's conversations, one for each.
_OF_CHATS = tuple(folder.path.removesuffix("/{thread}") for folder in FOLDERS if folder.whose is Whose.CHAT and "{person}" in folder.path and folder.path.endswith("/{thread}"))
# How many conversations one statement names.
AT_ONCE = 500
# A lease that still runs is work that has not stopped, so the last look waits for it.
_ANY_TIME = 1e18


class Removal:
    def __init__(self, app, sf) -> None:
        self._app, self._sf = app, sf
        # Said to be gone in this process: not asked again unless the last look finds something.
        self._gone: dict[str, set[str]] = {}
        self._forgotten: set[str] = set()
        # For a memory service that keeps each memory under a name: every name asked for so far.
        self._names: dict[str, set[MemoryName]] = {}
        # Without a row of their own and not finished at this look: what names them has to stay.
        self._unfinished: dict[str, set[str]] = {}

    async def look(self, mine: Claim, still: Callable[[str], Awaitable[bool]]) -> list[Open] | None:
        """Remove what there is; what was found or could not be removed. None: the work is no longer ours."""
        account_id, found = mine.account_id, []
        self._unfinished[account_id] = set()
        async with self._sf() as session:
            account = await session.get(UserRow, account_id)
        if account is None or account.released_at is None:
            raise RuntimeError("Only what is left of a deleted account is removed")
        for word in STEPS:
            if not await still(word):
                return None
            try:
                if word == "chats":
                    number = await self._chats(mine, still)
                elif word == "rows":
                    number = await self._rows(mine, {item.word for item in found})
                else:
                    number = await getattr(self, f"_{word}")(mine)
            except Exception as error:  # noqa: BLE001 - one step that fails must not hold back the others
                logger.warning("What is left of account %s is not removed yet: %s (%s)", account_id, word, type(error).__name__)
                number = 1
            if number is None:
                return None
            numbers = number if isinstance(number, dict) else {word: number}
            found += [Open(name, len(count), which=frozenset(count)) if isinstance(count, set) else Open(name, count) for name, count in numbers.items() if count]
        if not found or any(item.word == "rows" for item in found):
            # Something was still there, so every conversation is asked about again.
            self._gone.pop(account_id, None)
        if not found:
            self._forgotten.discard(account_id)
            self._names.pop(account_id, None)
            self._unfinished.pop(account_id, None)
        return found

    async def left_behind(self, session) -> list[str]:
        """Accounts whose removal had ended and that have something to remove again: a conversation they shared is gone since."""
        there = await _tables(session)
        found = {str(account_id) for name, question in left_behind() if name in there for account_id in await session.scalars(question)}
        # Whoever only added files to it has no row that says so.
        folders = await run_file_io(_folders_of, sorted(set(await session.scalars(deleted_accounts())) - found))
        used = await _still_used(session, {thread_id for _account, ids in folders for thread_id in ids})
        found |= {account_id for account_id, ids in folders if not ids & used}
        return sorted(found - set(await session.scalars(sa.select(AccountWorkRow.account_id).where(AccountWorkRow.account_id.in_(found)))))

    # --- what the person has ------------------------------------------------------------

    async def _named(self, account_id: str) -> list[str]:
        """Every conversation some trace of the person's names, also one whose own row is missing."""
        person, bound = AgentConversationParticipantRow, AgentConversationRow
        async with self._sf() as session:
            queries = [
                sa.select(ThreadMetaRow.thread_id).where(ThreadMetaRow.user_id == account_id),
                sa.select(person.thread_id).where(person.user_id == account_id, person.left_at.is_(None)),
                sa.select(bound.thread_id).where(bound.instance_id.in_(_private_synths(account_id))),
                *(query for _name, query in names_of_chats(await self._whole(account_id))),
            ]
            named = {str(thread_id) for query in queries for thread_id in await session.scalars(query) if thread_id}
        named |= {thread_id for _path, ids in await run_file_io(_chat_folders, account_id) for thread_id in ids}
        return sorted(named)

    async def _theirs(self, account_id: str) -> dict[str, bool]:
        """Those that may go, and those whose own row is missing while nobody else is in them: only looking tells what is left of one. True for one that nothing but the person's own rows still names."""
        named, theirs = await self._named(account_id), {}
        async with self._sf() as session:
            synths = tuple(await session.scalars(_private_synths(account_id)))
            for start in range(0, len(named), AT_ONCE):
                some = named[start : start + AT_ONCE]
                may_go = set(await session.scalars(allowed(Whose.CHAT, Gone(account_id, thread_ids=some, synth_ids=synths))))
                there = set(await session.scalars(sa.select(ThreadMetaRow.thread_id).where(ThreadMetaRow.thread_id.in_(some))))
                there |= set(await session.scalars(still_shared(AgentConversationParticipantRow.user_id != account_id, AgentConversationParticipantRow.thread_id.in_(some))))
                theirs |= {thread_id: thread_id not in may_go for thread_id in some if thread_id in may_go or thread_id not in there}
        return theirs

    async def _whole(self, account_id: str, thread_ids=()) -> Gone:
        async with self._sf() as session:
            synths = tuple(await session.scalars(_private_synths(account_id)))
            homes = sa.select(AgentInstanceRow.home_id).where(AgentInstanceRow.id.in_(synths), AgentInstanceRow.home_id.is_not(None))
            spaces = tuple(await session.scalars(sa.select(SpaceRow.id).where(sa.or_(sa.and_(SpaceRow.custodian_kind == "human", SpaceRow.custodian_id == account_id), SpaceRow.id.in_(homes)))))
        return Gone(account_id, thread_ids=thread_ids, synth_ids=synths, space_ids=spaces)

    # --- the steps ----------------------------------------------------------------------

    async def _connections(self, mine: Claim) -> int:
        """Access a service was not asked to cancel yet. Whoever deletes the account asks first; this goes on when that process ended."""
        own = sa.and_(ServiceConnectionRow.owner_user_id == mine.account_id, ServiceConnectionRow.scope == "personal")
        async with self._sf() as session:
            waiting = await session.scalar(sa.select(sa.func.count()).select_from(ServiceConnectionRow).where(own))
        if not waiting or time.time() < mine.asked_at + ASKED_FIRST_SECONDS:
            return waiting
        async with self._sf() as session, session.begin():
            _removed, cancellations = await session.run_sync(_remove_connections, mine.account_id, getattr(self._app.state, "connection_service", None))
        await cancel_and_forget(self._sf, mine.account_id, cancellations)
        return waiting

    async def _chat_apps(self, mine: Claim) -> int:
        """The bots stop when their links are gone; what else a chat app has are rows."""
        async with self._sf() as session:
            links = await session.scalar(sa.select(sa.func.count()).select_from(TelegramBotLinkRow).where(TelegramBotLinkRow.owner_user_id == mine.account_id))
        if links:
            from app.telegram_bots.config import TelegramBotsConfig
            from app.telegram_bots.links import BotLinkRepository
            from deerflow.persistence.channel_connections import ChannelConnectionRepository

            # The settings only limit how many bots there may be; a broken one must not keep these.
            repository = BotLinkRepository(self._sf, ChannelConnectionRepository(self._sf), TelegramBotsConfig())
            await repository.remove_all_for_owner(mine.account_id, actor_id="host", detail={"by": "account-deleted"})
        return links

    async def _chats(self, mine: Claim, still) -> dict[str, int | set[str]] | None:
        """How many conversations wait, and which of them for each reason."""
        gone, unfinished = self._gone.setdefault(mine.account_id, set()), self._unfinished[mine.account_id]
        because: dict[str, set[str]] = defaultdict(set)
        if nobodys := await self._nobodys(mine.account_id):
            because[UNPROVED] |= nobodys
        waiting = len(nobodys)
        for thread_id, leftover in (await self._theirs(mine.account_id)).items():
            if thread_id in gone:
                continue
            if not await still("chats"):
                return None
            try:
                try:
                    outcome = await delete_chat(self._app, mine.account_id, thread_id)
                except ChatRemains:
                    if not leftover:
                        raise
                    outcome = await delete_rowless_chat(self._app, mine.account_id, thread_id)
            except Exception as error:  # noqa: BLE001 - one that fails must not hold back the others
                waiting += 1
                if leftover and getattr(error, "theirs", True):
                    unfinished.add(thread_id)
                for reason in error.failures if isinstance(error, ChatRemains) else [type(error).__name__]:
                    because[reason].add(thread_id)
                continue
            if outcome is Outcome.LATER:
                waiting += 1
                because[_STILL_WORKS].add(thread_id)
                if leftover:
                    unfinished.add(thread_id)
            elif outcome is Outcome.GONE:
                gone.add(thread_id)
        if waiting:
            logger.warning("%d conversations of the deleted account %s are not removed yet: %s", waiting, mine.account_id, ", ".join(f"{reason} ({len(which)})" for reason, which in because.items()))
        return {"chats": waiting, **{f"chats{BECAUSE}{reason}": which for reason, which in because.items()}}

    async def _nobodys(self, account_id: str) -> set[str]:
        """Conversations whose own row gives no owner, from before accounts, with something of this person's in them. Whose they are has to be decided by somebody.

        One that is proved to be theirs gets them as its owner, and goes with their others.
        """
        named = {thread_id for _path, ids in await run_file_io(_chat_folders, account_id) for thread_id in ids}
        async with self._sf() as session:
            there = await _tables(session)
            for name, question in in_chats_of_nobody(account_id):
                if name in there:
                    named |= set(await session.scalars(question))
            listed, exist = sorted(named), set()
            for start in range(0, len(listed), AT_ONCE):
                exist |= set(await session.scalars(sa.select(ThreadMetaRow.thread_id).where(ThreadMetaRow.thread_id.in_(listed[start : start + AT_ONCE]), ThreadMetaRow.user_id.is_(None))))
        waiting = set()
        for thread_id in exist:
            proof = await whose(self._app, self._sf, account_id, thread_id, going=True)
            if proof is Proof.DOUBT:
                waiting.add(thread_id)
            elif proof is Proof.THEIRS:
                await ThreadMetaRepository(self._sf).claim_unowned(thread_id, account_id)
        return waiting

    async def _memory(self, mine: Claim) -> dict[str, int]:
        taken = await self._out_of_synths(mine.account_id)
        found = await self._own_memory(mine)
        return {**found, "memory": found.get("memory", 0) + taken}

    async def _out_of_synths(self, account_id: str) -> int:
        """Take the person out of where synths' items come from; what the items say stays. How many named them.

        One synth at a time, under the locks of whoever changes its memory. A save that is
        under way holds the account it names, and this comes after the deletion of that.
        """
        async with self._sf() as session:
            synths = await session.run_sync(memory_items.synths_naming, account_id)
            dialect = session.get_bind().dialect.name
        changed = 0
        for synth_id in synths:
            after: int | None = 0
            while after is not None:
                async with self._sf() as session, session.begin():
                    if dialect == "sqlite":
                        await session.execute(sa.text("BEGIN IMMEDIATE"))
                    await session.execute(sa.select(AgentInstanceRow.id).where(AgentInstanceRow.id == synth_id).with_for_update())
                    after, number = await session.run_sync(_take_out, synth_id, account_id, after)
                changed += number
        if changed:
            logger.info("%d items in the memories of %d synths no longer name account %s", changed, len(synths), account_id)
        return changed

    async def _own_memory(self, mine: Claim) -> dict[str, int]:
        account_id = mine.account_id
        try:
            # Whatever memory service is in use now. A write that was let in before may still come into it, so every look asks.
            found = await run_file_io(_forget_files, account_id)
        except Exception as error:  # noqa: BLE001 - whatever refuses, the work stays open and says so
            logger.warning("The index of memories keeps what it holds of account %s (%s)", account_id, type(error).__name__)
            return {"memory": 1, f"memory{BECAUSE}{_REFUSED}": 1}
        if (manager := await asyncio.to_thread(_memory_with_names)) is not None:
            return await self._memory_by_names(account_id, manager) or {"memory": found}
        if account_id in self._forgotten and not await run_file_io((get_paths().user_dir(account_id) / "memory.json").exists):
            return {"memory": found}
        if (reason := await run_file_io(_forget_memory, account_id)) is not None:
            return {"memory": 1, f"memory{BECAUSE}{reason}": 1}
        self._forgotten.add(account_id)
        return {"memory": found}

    async def _memory_by_names(self, account_id: str, manager: MemoryManager) -> dict[str, int]:
        """Ask for every name the memories of the person and of their private synths ever had, those in use too; what is still left.

        Every look reads the names anew, as a run that was going may have given an agent its
        first one, and asks for all of them, as the service may have stored something since.
        The last look comes after the rows went, so the names are kept here.
        """
        names = self._names.setdefault(account_id, set())
        now = [*await MemoryClearings(self._sf).names_so_far(account_id, current=True)]
        async with self._sf() as session:
            synths = await instance_names_left(session, account_id)
            for synth in synths:
                now += instance_names(synth.instance_id, synth.number)
            # Also what others had with these synths: their rows stay.
            now += await everybodys_names_with(session, {synth.instance_id for synth in synths})
        # The service never got these, and they would hold up all the others for ever.
        if unusable := {_whose(name) for name in now if name not in names and not _is_a_name(name)}:
            logger.warning("Nothing is asked of the memory service for what is noted of account %s under %s: that names no memory", account_id, ", ".join(sorted(map(repr, unusable))))
        names.update(now)
        if not await remove_from(manager, [name for name in dict.fromkeys((*now, *names)) if _is_a_name(name)]):
            return {}
        return {"memory": 1, f"memory{BECAUSE}{_REFUSED}": 1}

    async def _files(self, mine: Claim) -> int:
        account_id = mine.account_id
        found = await self._waiting_files(account_id)
        folders = await run_file_io(_chat_folders, account_id)
        async with self._sf() as session:
            used = await _still_used(session, {thread_id for _path, ids in folders for thread_id in ids}, AgentConversationParticipantRow.user_id != account_id)
        kept = used | self._unfinished[account_id]
        address = await run_file_io(_address_of_first_password)
        async with self._sf() as session:
            nobody = address is not None and await session.scalar(sa.select(UserRow.id).where(sa.func.lower(UserRow.email) == address.lower())) is None
        return found + await await_drained(run_file_io(_remove_folders, account_id, {path for path, ids in folders if not ids & kept}, {path for path, ids in folders if ids & kept}, nobody))

    async def _contents(self, _mine: Claim) -> dict[str, int]:
        """What may hold something of the person's and says of nobody whose it is, so that it can't be removed here.

        It stays open while there is any: also with no conversation left, and whatever memory is in use now.
        """
        found = {}
        if await run_file_io(_contents_are_shared):
            found[_BY_CONTENT] = 1
        if progress := await run_file_io(_progress_files):
            found[_PROGRESS] = progress
        return {"contents": sum(found.values()), **{f"contents{BECAUSE}{reason}": number for reason, number in found.items()}} if found else {}

    async def _waiting_files(self, account_id: str) -> int:
        """Files of messages the person never sent, also in a conversation that stays."""
        from app.gateway import run_input_files

        waiting = await run_file_io(_messages_that_wait, account_id)
        for stage, manifest in waiting:
            handle = (manifest.get("backing") or {}).get("handle")
            async with self._sf() as session:
                reclaimed = handle is not None and await session.get(SpaceBackingRow, handle) is None
            if reclaimed:
                # The files went with the Space.
                await run_file_io(lambda stage=stage: (get_paths().base_dir / "queued-inputs" / f"{stage}.json").unlink(missing_ok=True))
            else:
                await run_input_files.discard_input_files(manifest["thread_id"], account_id, stage, app=self._app)
        return len(waiting)

    async def _space(self, mine: Claim) -> int:
        """How many Spaces are not proved empty. The storage's own pass empties them, a big one outside every lock."""
        gone = await self._whole(mine.account_id)
        async with self._sf() as session:
            waiting = set(await session.scalars(allowed(Whose.SPACE, gone))) - set(await session.scalars(allowed(Whose.RECLAIMED, gone)))
        if waiting and time.time() < mine.deadline_at and (wake := getattr(self._app.state, "storage_recheck_wake", None)) is not None:
            wake.set()
        return len(waiting)

    async def _rows(self, mine: Claim, waiting: set[str]) -> int:
        """The last look: everything the register names, and then its removal in one transaction.

        While a conversation waits, whatever still says that the person had it stays;
        so do the links of the bots while those have not gone.
        """
        account_id = mine.account_id
        whole, named = await self._whole(account_id), await self._theirs(account_id)
        # One that came up since the conversations were asked about waits for the next look.
        rowless = self._unfinished[account_id] | {thread_id for thread_id, leftover in named.items() if leftover} - self._gone.get(account_id, set())
        held = (leads_to_chats() if "chats" in waiting else set()) | (leads_to_rowless_chats() if rowless else set()) | (with_what_hangs_on([TelegramBotLinkRow.__tablename__]) if "chat_apps" in waiting else set())
        held |= with_what_hangs_on([ServiceConnectionRow.__tablename__]) if "connections" in waiting else set()
        # While the memory is there, so is what says that its earlier content was forgotten.
        held |= {MemoryClearingRow.__tablename__, MemoryClearingPendingRow.__tablename__, InstanceMemoryNameLeftRow.__tablename__} if "memory" in waiting else set()
        theirs = list(named) if "chats" not in waiting else []
        found: set[str] = set()
        async with self._sf() as session:
            dialect = session.get_bind().dialect.name
            there = await _tables(session) - held
            for start in range(0, max(len(theirs), 1), AT_ONCE):
                asked = Gone(account_id, thread_ids=theirs[start : start + AT_ONCE], synth_ids=whole.synth_ids, space_ids=whole.space_ids, now=_ANY_TIME)
                found |= {name for name, question in left(asked, dialect) if name in there and await session.scalar(question) is not None}
            marks, one, forget_marks = marks_of_no_conversation()
            stray = not waiting and not found and marks in there and await session.scalar(one) is not None
            if stray:
                found.add(marks)
        if not found:
            return 0
        logger.info("What is left of account %s goes now: %s", account_id, ", ".join(sorted(found)))
        async with self._sf() as session, session.begin():
            if dialect == "sqlite":
                await session.execute(sa.text("BEGIN IMMEDIATE"))
            for name, statement in statements(whole, dialect):
                if name in there and name != AccountWorkRow.__tablename__:
                    await session.execute(statement)
            if stray:
                await session.execute(forget_marks)
        return len(found)


def _take_out(session, synth_id: str, account_id: str, after: int) -> tuple[int | None, int]:
    try:
        held = memory_items.lock(session, memory_items.of_bot(synth_id))
    except LookupError:
        return None, 0  # The synth went with its memory meanwhile.
    return memory_items.take_out_person(session, held, account_id, after=after)


async def _tables(session) -> set[str]:
    return await (await session.connection()).run_sync(lambda connection: set(sa.inspect(connection).get_table_names()))


async def _still_used(session, thread_ids: set[str], *others) -> set[str]:
    """The conversations that still exist, or that somebody among *others* is in: their files stay where they are."""
    listed, used = sorted(thread_ids), set()
    for start in range(0, len(listed), AT_ONCE):
        some = listed[start : start + AT_ONCE]
        used |= set(await session.scalars(sa.select(ThreadMetaRow.thread_id).where(ThreadMetaRow.thread_id.in_(some))))
        used |= set(await session.scalars(still_shared(AgentConversationParticipantRow.thread_id.in_(some), *others)))
    return used


def _private_synths(account_id: str) -> sa.Select:
    """The person's private synths that were deleted with the account; the rows stay, without a name."""
    synth = AgentInstanceRow
    return sa.select(synth.id).where(sa.func.coalesce(synth.owner_id, synth.previous_owner_id) == account_id, synth.sharing == "private", synth.status == "deleted")


# --- in the data folder; no link is followed ---------------------------------------------------


def _chat_folders(account_id: str) -> list[tuple[Path, set[str]]]:
    """The folders of conversations among the person's own, with the ids each name can stand for."""
    base, folders = get_paths().base_dir, []
    for parent in (base / path.format(person=account_id) for path in _OF_CHATS):
        if parent.is_symlink() or not parent.is_dir():
            continue
        for path in parent.iterdir():
            ids = {path.name}
            try:
                ids.add(thread_id_from_storage_name(path.name))
            except ValueError:
                pass
            folders.append((path, ids))
    return folders


def _folders_of(account_ids: list[str]) -> list[tuple[str, set[str]]]:
    return [(account_id, ids) for account_id in account_ids for _path, ids in _chat_folders(account_id)]


def _messages_that_wait(account_id: str) -> list[tuple[str, dict]]:
    found = []
    for marker in (get_paths().base_dir / "queued-inputs").glob("*.json"):
        try:
            text = marker.read_text(encoding="utf-8")
        except FileNotFoundError:
            continue
        # A broken record raises only if it names this person.
        if account_id in text and (manifest := json.loads(text))["user_id"] == account_id:
            found.append((marker.stem, manifest))
    return found


def _whose(name: MemoryName) -> str | None:
    return name.agent_name if isinstance(name, PersonMemoryName) else name.instance_id


def _is_a_name(name: MemoryName) -> bool:
    try:
        memory_text(name)
    except ValueError:
        return False
    return True


def _memory_with_names() -> MemoryManager | None:
    try:
        manager = backend_of_people()
    except Exception:  # noqa: BLE001 - it is asked for again by ``_forget_memory``, which says why
        return None
    return manager if takes_names(manager) else None


def _forget_memory(account_id: str) -> str | None:
    """Ask the memory in use, which may keep things outside the person's folder; why it did not, or None."""
    try:
        backend_of_people().clear_memory(user_id=account_id)
    except NotImplementedError:
        logger.warning("The memory service keeps what it holds of account %s: it can't delete it", account_id)
        return "the memory service can't delete"
    except Exception as error:  # noqa: BLE001 - a refusal is never taken for a deletion
        logger.warning("The memory service keeps what it holds of account %s (%s)", account_id, type(error).__name__)
        return _REFUSED
    return None


def _forget_files(account_id: str) -> int:
    from deerflow.agents.memory import database_storage, memory_files

    memory = get_memory_config()
    if database_storage.people_in_database():
        memory_files.remove(memory_files.file_settings(memory), account_id)
    config = memory.backend_config or {}
    folders = {retrieval_index_directory(root, path) for root, path in ((resolve_deermem_storage_path(config), config.get("retrieval_index_path")), (str(get_paths().base_dir), None))}
    return sum(forget_user(folder, account_id) for folder in folders if folder is not None)


def _progress_files() -> int:
    """Files of the memory service OpenViking, also one that is no longer in use."""
    roots = {get_paths().base_dir, Path(resolve_deermem_storage_path(get_memory_config().backend_config or {}))}
    folders = [root / "openviking" for root in roots]
    return sum(1 for folder in folders if folder.exists() for path in folder.rglob("*") if path.is_symlink() or not path.is_dir())


def _address_of_first_password() -> str | None:
    try:
        lines = (get_paths().base_dir / _CREDENTIAL_FILENAME).read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return None
    return next((line.partition(":")[2].strip() for line in lines if line.startswith("email:")), None)


def _remove(path: Path) -> None:
    if path.is_symlink() or not path.is_dir():
        path.unlink(missing_ok=True)
    else:
        shutil.rmtree(path)


def _remove_folders(account_id: str, gone: set[Path], kept: set[Path], first_password: bool) -> int:
    """Everything of the person's but the files of conversations that stay; how many things there were.

    ``gone`` and ``kept``: the folders of conversations when they were listed. One
    that came since belongs to whoever writes in that conversation, so it is left
    for the next look, which asks whose it is.
    """
    paths, found = get_paths(), 0
    home, runtime = paths.user_dir(account_id), paths.base_dir / "chat-runtime" / account_id
    # Emptied one by one and then only removed when nothing came into them.
    holders, open_ones = {home, home / "threads", runtime}, []
    waiting = [home, runtime, *(path for path in paths.base_dir.glob(".lark-cli.*.lock") if path.name.startswith(f".lark-cli.{account_id}."))]
    if first_password:
        waiting.append(paths.base_dir / _CREDENTIAL_FILENAME)
    while waiting:
        path = waiting.pop()
        if not path.is_symlink() and not path.exists():
            continue
        if path in holders and path.is_dir() and not path.is_symlink():
            open_ones.append(path)
            waiting.extend(path.iterdir())
        elif path in kept:
            continue
        elif path.parent in (home / "threads", runtime) and path not in gone:
            found += 1
        else:
            _remove(path)
            found += 1
    for path in reversed(open_ones):
        try:
            path.rmdir()
        except OSError:
            pass  # A conversation that stays has its files in it.
    return found
