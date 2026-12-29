"""What only this process can end for somebody whose account is off.

Streams it is sending, an export it prepared, tool sessions and browsers it
keeps, and the sandboxes it owns. Of somebody whose account is on it ends the
streams opened with a session that has been ended, and nothing else. Every
Gateway process looks by itself, at the people it holds something for, so nobody
has to tell it, and a process that starts holds nothing.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy import and_, func, literal, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.gateway import open_streams
from app.gateway.auth.account_work import LATER_SECONDS, RESTORING, RUNNING, AccountWork, Reach
from deerflow.agent_instances.contract import PRIVATE
from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.persistence.user.access import AccountWorkRow, DisabledIdentityRow, turned_off
from deerflow.persistence.user.model import UserRow
from deerflow.utils.task_end import wait_and_tell

logger = logging.getLogger(__name__)

#: How long a browser or a tool session may take to close before it is given up for this look.
CLOSE_SECONDS = 10.0
#: The most accounts one statement of a look reads; more people take more statements.
ACCOUNTS_PER_STATEMENT = 500


def _browsers() -> Any | None:
    try:
        from deerflow.community.browser_automation import get_browser_session_manager
    except ImportError:  # an installation without the browser's own packages opens none
        return None

    return get_browser_session_manager()


def _tool_sessions() -> Any:
    from deerflow.mcp.session_pool import get_session_pool

    return get_session_pool()


async def _accounts(session: AsyncSession, user_ids: list[str]) -> list[tuple[UserRow, list[DisabledIdentityRow]]]:
    """These accounts, each with what may be held against it, which ``turned_off`` judges."""
    accounts: dict[str, tuple[UserRow, list[DisabledIdentityRow]]] = {}
    # Two joins of one equality each: with one join on either, a database compares every account with every row held.
    by_id, by_subject = aliased(DisabledIdentityRow), aliased(DisabledIdentityRow)
    # Under an account's own id only what was turned off here counts (a company sign-in whose subject is that id is
    # found by its subject), and naming the issuer lets the key find it: it leads the key, the subject alone does not.
    own_id = and_(by_id.issuer == literal(LOCAL_ACCOUNT_ISSUER, literal_execute=True), by_id.subject == UserRow.id)
    query = select(UserRow, by_id, by_subject).outerjoin(by_id, own_id).outerjoin(by_subject, by_subject.subject == UserRow.oauth_id)
    for start in range(0, len(user_ids), ACCOUNTS_PER_STATEMENT):
        for row, *found in await session.execute(query.where(UserRow.id.in_(user_ids[start : start + ACCOUNTS_PER_STATEMENT]))):
            accounts.setdefault(row.id, (row, []))[1].extend(fact for fact in found if fact is not None)
    return list(accounts.values())


class HereEnds:
    """``synths``: the registry of the synths' containers, in the one Gateway that has them."""

    def __init__(
        self,
        reach: Reach,
        *,
        exports: Callable[[], Any | None] = lambda: None,
        browsers: Callable[[], Any] = _browsers,
        tool_sessions: Callable[[], Any] = _tool_sessions,
        synths: Callable[[], Any | None] = lambda: None,
    ) -> None:
        self._reach, self._exports, self._browsers, self._tool_sessions, self._synths = reach, exports, browsers, tool_sessions, synths
        self._asked: dict[str, float] = {}
        # What is being ended now, each by itself: one that hangs holds up neither the loop nor another account.
        self._ending: dict[tuple[str, str], asyncio.Task] = {}

    def _end(self, kind: str, whose: str, ending: Callable[[], Awaitable[Any]], *, seconds: float | None = None) -> None:
        """End one thing beside the loop, unless that is still going on; the next look finds what is still held."""
        key = (kind, whose)
        if key in self._ending:
            return

        async def end() -> None:
            try:
                async with asyncio.timeout(seconds):
                    await ending()
            except Exception as error:  # noqa: BLE001 - tried again at the next look
                logger.warning("Failed to end a %s of an account that is off (%s)", kind, type(error).__name__)

        task = self._ending[key] = asyncio.create_task(end(), name="account-ends-" + kind)
        task.add_done_callback(lambda _task: self._ending.pop(key, None))

    async def settled(self) -> None:
        """Until everything that is being ended now has ended, or its time is over."""
        await asyncio.gather(*self._ending.values(), return_exceptions=True)

    async def stop(self) -> None:
        for task in self._ending.values():
            task.cancel()
        await wait_and_tell(self._ending.values())

    async def look(self, working: set[str]) -> None:
        """End what is held here; ``working``: the accounts this process has claimed, whose sandboxes it stops there."""
        exports, sessions, browsers = self._exports(), self._tool_sessions(), self._browsers()
        threads = browsers.threads() if browsers is not None else []
        held = open_streams.owners() | sessions.owners() | (exports.owners() if exports is not None else set())
        off: set[str] = set()
        versions: dict[str, int] = {}
        async with self._reach.sf() as session:
            browsing = dict((await session.execute(select(ThreadMetaRow.thread_id, ThreadMetaRow.user_id).where(ThreadMetaRow.thread_id.in_(threads)))).tuples().all()) if threads else {}
            held |= {owner for owner in browsing.values() if owner}
            for row, facts in await _accounts(session, sorted(held)):
                versions[row.id] = row.token_version
                if row.released_at is not None or turned_off(row, facts) is not None:
                    off.add(row.id)
            work = AccountWorkRow
            stopping = dict((await session.execute(select(work.account_id, work.state).where(work.kind != RESTORING))).tuples().all())
        open_streams.end_older_sessions(versions)
        if off:
            open_streams.end_for_owners(off)
            if exports is not None:
                exports.end_for_owners(frozenset(off))
            for owner in sorted(off & sessions.owners()):
                self._end("tool session", owner, lambda owner=owner: sessions.close_for_owners({owner}), seconds=CLOSE_SECONDS)
            for thread, owner in browsing.items():
                if owner in off:
                    self._end("browser", thread, lambda thread=thread: browsers.close_session(thread), seconds=CLOSE_SECONDS)
        if stopping:
            await self._stop_synths(set(stopping))
        self._stop_sandboxes({account for account in stopping if account not in working}, stopping)

    def _stop_sandboxes(self, accounts: set[str], states: dict[str, str]) -> None:
        """The process that works on an account can't stop a container that this one owns."""
        now = time.monotonic()
        self._asked = {account: at for account, at in self._asked.items() if account in states}
        due = sorted(account for account in accounts if account not in self._asked or states[account] == RUNNING or now - self._asked[account] >= LATER_SECONDS)
        # One that is not started here owns nothing.
        provider = self._reach.sandboxes(False) if due and self._reach.sandboxes is not None else None
        if provider is None:
            return
        self._asked.update(dict.fromkeys(due, now))
        for account in due:
            # Its thread can't be ended, so it gets no time limit and is not started twice.
            self._end("sandbox", account, lambda account=account: asyncio.to_thread(provider.stop_for_user, account))

    async def _stop_synths(self, accounts: set[str]) -> None:
        """Stop the containers of these people's private synths, and with them what a run left going in one.

        One that is in use is noted and stops with the run that uses it. A shared
        synth goes on for the others it is shared with.
        """
        registry = self._synths()
        homes = {entry.home_id: entry for entry in registry.homes.values() if entry.attachment_id is not None} if registry is not None else {}
        if not homes:
            return
        synth = AgentInstanceRow
        async with self._reach.sf() as session:
            theirs = await session.scalars(select(synth.home_id).where(synth.home_id.in_(homes), synth.sharing == PRIVATE, func.coalesce(synth.owner_id, synth.previous_owner_id).in_(accounts)))
            due = [homes[home] for home in theirs]
        for entry in due:
            self._end("container of a synth", entry.home_id, lambda entry=entry, container=entry.attachment_id: registry.request_recycle(entry.instance_id, entry.home_id, container, "idle"))


def account_work_of(app: Any) -> AccountWork | None:
    """The loop of this Gateway; None without a database and its stores, where no account is ever off."""
    from app.gateway.account_data.removal import Removal
    from app.gateway.auth.repositories.sqlite import SQLiteUserRepository
    from deerflow.persistence.channel_connections import ChannelConnectionRepository
    from deerflow.persistence.engine import get_session_factory
    from deerflow.sandbox.sandbox_provider import get_baseline_sandbox_provider, get_initialized_sandbox_provider

    sf, state = get_session_factory(), app.state
    if sf is None or getattr(state, "run_store", None) is None:
        return None
    reach = Reach(
        sf=sf,
        users=SQLiteUserRepository(sf),
        runs=state.run_store,
        schedules=state.scheduled_task_repo,
        batches=state.subagent_batch_repo,
        tasks=state.mcp_task_repo,
        connections=ChannelConnectionRepository(sf, cipher=getattr(state, "credentials_cipher", None)),
        sandboxes=lambda start: get_baseline_sandbox_provider() if start else get_initialized_sandbox_provider(),
    )
    here = HereEnds(reach, exports=lambda: getattr(state, "account_export", None), synths=lambda: getattr(getattr(state, "resident_runtime", None), "registry", None))
    return AccountWork(reach, here=here, removal=Removal(app, sf))
