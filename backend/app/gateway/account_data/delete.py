"""Deletes an account for good.

One transaction, under the installation's lock, decides whether it may be deleted,
frees the seat and the address, and takes away whatever would let anybody read
something of the person's. It cannot be undone. The rest, which can take minutes, it
leaves to the server (``removal``), by the ``account_work`` row it writes: that row
goes on by itself after a restart and is there until nothing is left.

The routes and the operator's ``release-seat`` both come here.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import column, delete, inspect, or_, select, table, union
from sqlalchemy.ext.asyncio import AsyncSession

from app.gateway.account_data.register import Gone
from app.gateway.account_data.selection import emptied
from app.gateway.auth import account_acts, account_holds, account_rules, account_work
from app.gateway.auth.mode import sign_on_only
from deerflow.agent_instances import ownership
from deerflow.agent_instances.contract import PRIVATE
from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER
from deerflow.config.paths import get_paths
from deerflow.features.resources import StorageFeatureLinkRow
from deerflow.persistence.agent_instances.model import AgentConversationParticipantRow, AgentConversationRow, AgentInstanceGrantRow, AgentInstanceRow
from deerflow.persistence.channel_connections.sql import forget_unused_codes
from deerflow.persistence.mcp_oauth_tokens.model import McpOAuthTokenRow
from deerflow.persistence.memory_clearings import keep_instance_names
from deerflow.persistence.personal_access_tokens.model import PersonalAccessTokenRow
from deerflow.persistence.projects.model import ProjectRow
from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow
from deerflow.persistence.service_connections.model import ServiceConnectionRow, ServiceSignInRow, SynthConnectionGrantRow
from deerflow.persistence.service_connections.sql import released_sign_ins
from deerflow.persistence.spaces.files import SpaceBackingRow, SpaceFileOperationRow
from deerflow.persistence.spaces.model import SpaceRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.persistence.user.access import AccountActRow, DisabledIdentityRow, disabled_at, issuer_key, local_account
from deerflow.persistence.user.model import UserPreferenceRow, UserRow
from deerflow.persistence.user.password_link import PasswordLinkRow
from deerflow.persistence.user.preferences import FIRST_SYNTH_OFFER_ANSWERED
from deerflow.spaces.contract import PrincipalRef, SpaceConflict
from deerflow.spaces.recovery import SpaceRecovery
from deerflow.spaces.service import SpaceFiles
from deerflow.utils.file_io import run_file_io

if TYPE_CHECKING:
    from app.connections.service import ConnectionService
    from app.gateway.auth.repositories.sqlite import SQLiteUserRepository

logger = logging.getLogger(__name__)

NOTHING, EVERYTHING = "nothing", "everything"


class Refused(Exception):
    """Nothing was changed. ``code`` is the word for the page and the command."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _not_found() -> Refused:
    return Refused("not_found", "There is no such account, or it was deleted before.")


@dataclass(frozen=True)
class Deletion:
    """What was done, and what the caller still has to see to after the commit."""

    account_id: str
    identity: tuple[str, str]
    at: datetime
    # False: this very act was done before, and only its answer is given again.
    acted: bool = True
    counts: dict[str, Any] = field(default_factory=dict)
    slot: str | None = None
    # Connections a service can be asked to cancel, by their id. Their rows wait for that, so that ``removal`` goes on with them.
    cancellations: Mapping[str, Any] = field(default_factory=dict, repr=False)
    sessions: Any = field(default=None, repr=False)
    work: tuple[account_work.Claim, ...] = ()

    async def cancel_connections(self) -> int:
        """Ask the services once to cancel the access, and forget it whatever they say; how many said they did."""
        return await cancel_and_forget(self.sessions, self.account_id, self.cancellations)


async def cancel_and_forget(sessions, account_id: str, cancellations: Mapping[str, Any]) -> int:
    """The rows go after the services were asked: a process that ends in between leaves them for ``removal``."""
    if not cancellations:
        return 0
    from app.connections.accounts import cancel_access

    results = await asyncio.gather(*(cancel_access(item) for item in cancellations.values()), return_exceptions=True)
    async with sessions() as session, session.begin():
        await session.execute(delete(ServiceConnectionRow).where(ServiceConnectionRow.id.in_(list(cancellations)), ServiceConnectionRow.owner_user_id == account_id))
    return sum(result is True for result in results)


def login_throttle_store():
    from app.gateway.auth.login_throttle import current_login_throttle_store
    from deerflow.config.app_config import get_app_config
    from deerflow.config.auth_config import LocalAuthConfig

    try:
        local = get_app_config().auth.local
    except FileNotFoundError:
        local = LocalAuthConfig()
    return current_login_throttle_store(local)


async def _forget_tries(users: SQLiteUserRepository, account_id: str, address: str) -> None:
    """Forget the wrong passwords counted under the address, unless somebody else has it by now. They run out by themselves too."""
    try:
        store = await run_file_io(login_throttle_store)
        await store.clear_own(account_id)
        if await users.get_user_by_email(address) is None:
            await store.clear_account(address)
    except Exception as error:  # noqa: BLE001 - the account is deleted whatever becomes of this
        logger.warning("The wrong passwords counted for the deleted account %s stay until they run out (%s)", account_id, type(error).__name__)


async def with_data(session: AsyncSession, account_ids: Sequence[str]) -> set[str]:
    """Of these people, who has a chat or a file, or something else they made themselves; one query for any number."""
    whose = (ThreadMetaRow.user_id, AgentConversationParticipantRow.user_id, AgentInstanceRow.owner_id, ProjectRow.user_id, ScheduledTaskRow.user_id, SpaceFileOperationRow.actor_id)
    found = set(await session.scalars(union(*(select(owner).where(owner.in_(account_ids)) for owner in whose))))

    def files() -> set[str]:
        paths = get_paths()
        return {one for one in account_ids if one not in found and any(path.is_symlink() or not path.is_dir() for path in paths.user_dir(one).rglob("*"))}

    return found | await run_file_io(files)


async def has_data(session: AsyncSession, account_id: str) -> bool:
    return bool(await with_data(session, [account_id]))


def never_came(row: UserRow) -> bool:
    """Whether it is certain that nobody signed in to the account."""
    return row.sign_ins_recorded and row.last_sign_in_at is None


def losing(row: UserRow, *, made: bool, off: bool, shut: bool) -> str | None:
    """``delete_loses`` of an account that is not deleted. ``shut``: it can't sign in here, on or off."""
    if never_came(row) and not made:
        return NOTHING
    return EVERYTHING if off or shut else None


async def delete_loses(session: AsyncSession, row: UserRow) -> str | None:
    """What is lost by deleting this account now: ``nothing``, ``everything``, or None while it can't be deleted."""
    if row.released_at is not None:
        return None
    made = never_came(row) and await has_data(session, row.id)
    return losing(row, made=made, off=await disabled_at(session, row) is not None, shut=local_account(row) and await run_file_io(sign_on_only))


async def _refuse_or_go_on(session: AsyncSession, row: UserRow, *, one_step: bool, allow_no_administrator: bool) -> bool:
    """Whether the account is still on; raises when it may not be deleted. The caller holds every lock."""
    off = await disabled_at(session, row) is not None
    if not off:
        loses = await delete_loses(session, row) if one_step else None
        if loses is None and one_step and row.sign_ins_recorded and row.last_sign_in_at is None:
            raise Refused("has_data", "This account has a chat or a file. Turn it off first.")
        if loses is None:
            raise Refused("not_off", "This account is on. Turn it off first.")
    if not allow_no_administrator:
        await account_rules.refuse_last(session, [row.id])
        await account_rules.refuse_last_release(session, row)
    return not off


def _identity_of(row: UserRow) -> tuple[str, str] | None:
    if local_account(row):
        return LOCAL_ACCOUNT_ISSUER, row.id
    return (issuer_key(row.oauth_issuer), row.oauth_id) if row.oauth_issuer else None


async def delete_account(
    users: SQLiteUserRepository,
    account_id: str,
    *,
    actor: account_acts.Actor,
    admit: Callable[[AsyncSession], Awaitable[object]] | None = None,
    asked: account_acts.Asked | None = None,
    identity: tuple[str, str] | None = None,
    one_step: bool = False,
    again: bool = False,
    allow_no_administrator: bool = False,
    connections: ConnectionService | None = None,
    holder: str | None = None,
) -> Deletion:
    """Delete the account, or raise and change nothing.

    It must be off. With ``one_step`` it may also be on if nobody ever signed in to it
    and nothing was made in it, or if it can't sign in here. The last administrator
    stays, unless ``allow_no_administrator``; ``admit`` asks under the lock whether the
    caller still may. ``asked`` is the press this answers: sent twice, it acts once,
    and it waits less for a lock. ``again`` begins the removal anew
    for an account that was deleted before, also by an earlier release. ``identity`` is
    needed only for an account linked before its issuer was recorded. A caller that
    gives ``holder`` ends the running work itself first.

    Raises ``Refused``, ``account_rules.OwnAccount`` or ``LastAdministrator``.
    """
    from app.gateway.storage_spaces import serialize_role_assignment

    address = None
    async with users.acting_session(asked) as session, session.begin():
        if session.get_bind().dialect.name == "postgresql":
            await SpaceFiles._serialize_allocation(session)
        await users.serialize_accounts(session)
        if admit is not None:
            await admit(session)
        if asked is not None and (before := await session.get(AccountActRow, asked.act_id)) is not None:
            if (before.act, before.actor_kind, before.actor_id, before.account_id) != (account_acts.DELETED, actor.kind, actor.id, account_id):
                raise Refused("act_id_used", "This act was already used for something else.")
            return Deletion(account_id, (before.issuer, before.subject), before.at, acted=False)
        found = await session.get(UserRow, account_id)
        if found is None or (found.released_at is not None and not again):
            raise _not_found()
        if actor.id == account_id:
            raise account_rules.OwnAccount()
        identity = identity or _identity_of(found) or await account_work.identity_of(session, account_id)
        if identity is None:
            raise Refused("not_off", "This account is on. Turn it off first.")
        await serialize_role_assignment(session)
        await users._hold_identity(session, *identity)
        refusal = await session.get(DisabledIdentityRow, identity, with_for_update=True)
        await forget_unused_codes(session, [account_id], of_bots=False)
        # The person's key and the Spaces come before the account's row, as
        # whoever changes a synth or assigns a Space takes them.
        await ownership.hold_people(session, [account_id])
        leaving = AgentInstanceRow.status != "deleted", or_(AgentInstanceRow.sharing == PRIVATE, AgentInstanceRow.status == "provisioning")
        homes = set(await session.scalars(select(AgentInstanceRow.home_id).where(AgentInstanceRow.owner_id == account_id, AgentInstanceRow.home_id.is_not(None), *leaving)))
        company = await session.get(StorageFeatureLinkRow, ("hm.company-space", "company"))
        user = await session.get(StorageFeatureLinkRow, ("hm.user-space", "human:" + account_id))
        spaces = {}
        for identifier in sorted({link.space_id for link in (company, user) if link is not None} | homes):
            spaces[identifier] = (await session.execute(select(SpaceRow).where(SpaceRow.id == identifier).with_for_update())).scalar_one_or_none()
        current = await session.get(UserRow, account_id, with_for_update=True, populate_existing=True)
        if not any(row.id == account_id for row in await users._covered_rows(session, *identity)):
            raise Refused("not_found", "The selected account no longer belongs to this identity")
        first = current.released_at is None
        was_on = first and await _refuse_or_go_on(session, current, one_step=one_step, allow_no_administrator=allow_no_administrator)
        now = datetime.now(UTC)
        if was_on:
            # A deleted identity stays out. Only here: one deleted before may have been let in again since, with another account.
            if any(row.id != account_id and row.released_at is None for row in await users._covered_rows(session, *identity)):
                raise Refused("not_off", "Another account signs in the same way. Turn it off first.")
            if refusal is None:
                session.add(DisabledIdentityRow(issuer=identity[0], subject=identity[1], disabled_at=now))
            await ownership.accounts_turned_off(session, [account_id], now=now)
        synths = await ownership.lock_synths_of(session, account_id)
        owned = [row for row in synths if row.owner_id == account_id]
        # A private synth leaves with its owner, and nobody else finishes creating
        # one. A shared synth stays with the people it is shared with.
        deleted = [row for row in owned if ownership.leaves_with_owner(row)]
        if not {row.home_id for row in deleted} <= {*spaces, None}:
            raise SpaceConflict("The synths of this account changed during seat release")
        space, slot = await _own_space(session, account_id, spaces.get(user.space_id) if user is not None else None, linked=user is not None)
        if first:
            address = current.email
            current.released_at = now
            current.token_version += 1
            if space is not None and space.status != "deleted":
                _mark_deleted(session, space, account_id)
        if first or await account_acts.last(session, account_id, account_acts.DELETED) is None:
            # An account an earlier release let go is deleted only now that somebody asks for it.
            account_acts.record(session, account_acts.DELETED, actor=actor, account_id=account_id, identity=identity, at=now, act_id=asked.act_id if asked is not None else None)
        # The person's own connections before the tasks of the synths, as everybody locks them.
        await session.execute(delete(SynthConnectionGrantRow).where(SynthConnectionGrantRow.user_id == account_id))
        removed, cancellations = await session.run_sync(_remove_connections, account_id, connections)
        await _delete_synths(session, deleted, spaces, account_id, now, others=[row.id for row in synths])
        counts: dict[str, Any] = {
            "synths": {
                "deleted": len(deleted),
                "ownerless_final": await ownership.seat_released(session, synths, account_id, now=now),
                "sharing_removed": await ownership.remove_sharing(session, account_id),
            }
        }
        await session.flush()
        # The name is kept for the list of deleted company accounts before it is taken away here.
        await session.execute(emptied(UserRow.__tablename__, Gone(account_id)))
        counts["conversations"] = {"to_delete": await ownership.conversations_left_empty(session, account_id)}
        gone = [row.id for row in owned if row in deleted or row.status == "deleted"]
        await _purge_search_rows(session, account_id, gone)
        counts["connections"] = {"deleted": removed}
        await session.execute(delete(UserPreferenceRow).where(UserPreferenceRow.user_id == account_id, UserPreferenceRow.key == FIRST_SYNTH_OFFER_ANSWERED))
        await session.execute(delete(McpOAuthTokenRow).where(McpOAuthTokenRow.owner_user_id == account_id))
        # In the order everybody locks them: what is held, the access tokens, the links to choose a password, what is left to do.
        await account_holds.forget(session, account_id)
        await session.execute(delete(PersonalAccessTokenRow).where(PersonalAccessTokenRow.user_id == account_id))
        await session.execute(delete(PasswordLinkRow).where(PasswordLinkRow.account_id == account_id))
        work = await account_work.begin(session, [account_id], account_work.DELETING, holder=holder)
        # What can't be stored fails here, where it is still certain that nothing changed.
        await session.flush()
        done = Deletion(account_id, identity, current.released_at, counts=counts, slot=slot, cancellations=cancellations, sessions=users.sessions, work=work)
    if address is not None:
        await _forget_tries(users, account_id, address)
    return done


async def _own_space(session, account_id, space, *, linked):
    """The person's own Space and its place, or nothing where they have none; a link to anything else stops the deletion."""
    if not linked:
        return None, None
    if space is None or (space.mode, space.custody_kind, space.custodian_kind, space.custodian_id, space.feature_namespace, space.feature_controller, space.feature_metadata_version) != (
        "native",
        "personal",
        "human",
        account_id,
        None,
        None,
        None,
    ):
        raise SpaceConflict("Release requires the exact owned user Space")
    backing = await session.get(SpaceBackingRow, space.backing_handle)
    return space, backing.slot_id if backing is not None else None


def _mark_deleted(session, space, account_id) -> None:
    space.status = "deleted"
    SpaceRecovery._advance(session, space, PrincipalRef("human", account_id), "delete", {"retained_backups": False, "retained_binding": True, "by": "host", "cause": "seat-released"})


async def _delete_synths(session, deleted, spaces, account_id, now, *, others) -> None:
    # Whatever backend is in use: the one in use when the removal runs is asked.
    await keep_instance_names(session, account_id, [row.id for row in deleted])
    await ownership.forget(session, [row.id for row in deleted], person=account_id, others=others)
    for synth in deleted:
        if synth.home_id is None:
            if synth.status != "provisioning":
                raise SpaceConflict("Only an unfinished creation may have no Space")
            for grant in (await session.scalars(select(AgentInstanceGrantRow).where(AgentInstanceGrantRow.instance_id == synth.id))).all():
                await session.delete(grant)
            await session.flush()
            await session.delete(synth)
            continue
        home = spaces[synth.home_id]
        if home is None or (home.mode, home.custody_kind, home.custodian_kind, home.custodian_id, home.feature_namespace, home.feature_controller, home.feature_metadata_version) != (
            "native",
            "company",
            None,
            None,
            None,
            None,
            None,
        ):
            raise SpaceConflict("Release requires the exact Home of the synth")
        if synth.generation >= 2**31 - 1:
            raise SpaceConflict("Synth generation cannot advance")
        synth.status = "deleted"
        synth.generation += 1
        synth.updated_at = now
        if home.status != "deleted":
            _mark_deleted(session, home, account_id)


async def _purge_search_rows(session, account_id, synth_ids) -> None:
    """The offline command and the Gateway serialize on the seat and on the rows of the deleted synths."""
    connection = await session.connection()
    ordinary = select(ThreadMetaRow.thread_id).where(
        ThreadMetaRow.user_id == account_id,
        ~select(AgentConversationRow.thread_id).where(AgentConversationRow.thread_id == ThreadMetaRow.thread_id).exists(),
    )
    personal = select(AgentConversationRow.thread_id).where(AgentConversationRow.instance_id.in_(synth_ids))
    for name in ("hm_message_search_words", "hm_message_search_threads"):
        if await connection.run_sync(lambda sync, name=name: inspect(sync).has_table(name)):
            index = table(name, column("thread_id"))
            await session.execute(delete(index).where(or_(index.c.thread_id.in_(ordinary), index.c.thread_id.in_(personal))))


def _remove_connections(db, account_id, service):
    """Borrow the account writer. Only cancellable plaintext leaves this transaction; what can't be cancelled is deleted in it."""
    from app.connections.accounts import cancellation_for

    owned = select(ServiceConnectionRow).where(ServiceConnectionRow.scope == "personal", ServiceConnectionRow.owner_user_id == account_id).order_by(ServiceConnectionRow.id).with_for_update()
    rows = db.scalars(owned).all()
    cancellations = {}
    for row in rows:
        if service is not None and (cancellation := cancellation_for(service, row, db)):
            cancellations[row.id] = cancellation
        else:
            db.delete(row)
    db.execute(delete(ServiceSignInRow).where(released_sign_ins(account_id)))
    return len(rows), cancellations
