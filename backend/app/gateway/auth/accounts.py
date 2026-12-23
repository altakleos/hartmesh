"""Turn one account off or on, end its sessions, limit its role, release its address, or list every account.

An operator command run inside the deployment, in the manner of
``reset_admin``. The page "People" (``app.gateway.routers.people``) turns an
account off and on with the same functions. Accounts are
addressed by the identity provider's issuer and subject, which exist before
an account does; an email is accepted only when it resolves to exactly one
provider account. The schema's uniqueness is ``(provider, subject)``, so a
deployment with two providers configured at one issuer can have two accounts
for one subject: that pair is then refused, naming both, rather than acting
on whichever row came back first -- except by the role-limit verbs, whose
limit is the person's and so reaches both.

Usage:
    python -m app.gateway.auth.accounts list
    python -m app.gateway.auth.accounts disable --issuer URL --subject SUB
    python -m app.gateway.auth.accounts disable --email who@example.com
    python -m app.gateway.auth.accounts enable --issuer URL --subject SUB [--restore-held]
    python -m app.gateway.auth.accounts end-sessions --issuer URL --subject SUB
    python -m app.gateway.auth.accounts end-sessions --email who@example.com --end-running-work
    python -m app.gateway.auth.accounts release-email --issuer URL --subject SUB
    python -m app.gateway.auth.accounts limit-role --issuer URL --subject SUB [--role user] [--end-running-work]
    python -m app.gateway.auth.accounts lift-role-limit --issuer URL --subject SUB
    python -m app.gateway.auth.accounts disable --issuer URL --subjects SUB SUB ...   (also enable, limit-role, lift-role-limit)

Every form is idempotent and prints one JSON document on stdout, with the
verdict and what was done. Three exit statuses: ``0`` means done; ``1`` means
the command refused and changed nothing (the document then carries ``error``;
with ``--subjects`` it means some identity was refused or failed, below);
``2`` means it did what was asked but could not confirm all of it: a run it
cancelled had not stopped (named under ``runs_unconfirmed``), or a surface
had not been confirmed stopped (named under ``surfaces_unconfirmed`` -- a
run's ``running_work``, or something it could not hold or end).
A malformed command line is a refusal like any other: a document and ``1``,
never argparse's usage text and the ``2`` that would read as "unconfirmed".
A caller that runs this through a remote runner may not see its exit status,
so the document is the answer.

What ``disable`` does, and where the fact lives: one row in
``disabled_identities`` keyed by ``(issuer, subject)``. Every read of the
account derives ``disabled_at`` from it, and every path that acts for an
account refuses: the session cookie and personal access tokens at their next
request (``app.gateway.auth.mode.require_live_account``, ``authenticate_pat``),
the browser WebSocket, the LangGraph auth hook, an internal caller's owner
header (``owner_is_refused``), and every process-internal launch for the
owner -- a due scheduled task, a channel message, an MCP task notification
(``services._refuse_launch_for_refused_owner``). Sign-in is refused before
an account is created or returned (``user_provisioning``). A run that a
request authenticated just before the refusal committed was able to start is
one the command's second look cancels (below). The refusal transaction
also advances ``token_version`` for every covered account it sees. The
follow-up pass ends any sessions discovered later and revokes personal
access tokens. Re-enabling the identity retires any remaining personal
channel codes and receipts before withdrawing the refusal.

A connection that authenticated once never reads the refusal again: an SSE
stream, a streaming download, the browser WebSocket. This command does not
close them. A run's stream ends because the run is cancelled (below); a
download already in progress completes; a WebSocket stays open until its
client closes it or the Gateway restarts. The command is written to take a
record of what each Gateway process closed and kept (``sweeps``), and
reports those surfaces only when it is given one; this build has none, so
they are not in the document.

It also ends the account's running work. The refusal stops the next request
and the next launch, but a run already executing was the one path left: a
tool call can run for minutes, keep writing files and calling out through
the sandbox's network, and deliver its result into a thread after the
person was removed. Every non-terminal run the account owns is cancelled
through the same durable request a person's own cancel makes, which the
owning worker applies -- including a run owned by another worker. The
command then waits, bounded, for each to reach a terminal status and
reports what it saw: ``runs_found``, ``runs_cancelled``, the ids under
``runs_finished_first`` of any that completed on their own before the
cancellation reached them, and the ids under ``runs_unconfirmed`` of any
that did not stop -- which is a failure carrying ``returncode`` 2, never a
silent success. ``--wait-seconds`` moves the bound. What it cancels is
every account the refusal covers, not only the one named: one identity can
hold an account under each configured provider, and both are refused. After
the wait it looks once more, for a run that a request authenticated just
before the refusal inserted meanwhile.

In the transaction that records the refusal each shared synth of those
accounts loses its owner, recording who it was, and keeps working for the
people it is shared with; a private synth stays with its owner and waits. No
synth that loses its owner keeps a pending lifecycle operation, and those the
person began on other synths are given up too (``synths``: ``ownerless``,
``operations_abandoned``). ``enable`` gives back those that still have no owner
(``owner_again``). ``release-seat`` is final: it deletes the person's private
synths and those still being created, takes the owner of the shared ones, and
removes their access to every other. It deletes no conversation of a synth it
leaves; it counts those nobody remains in, which the Gateway deletes within a
minute (``conversations``: ``to_delete``).

``end-sessions`` does the same only when asked, with
``--end-running-work``: demoting an administrator is not removing them, and
their run keeps going unless the deployer says otherwise.

What ``release-email`` is for: ``users.email`` is unique, so one address
belongs to one account for good. That is right while the account is
someone's and wrong once it is nobody's. A company that deletes a person and
invites them again, or gives a departed person's address to someone new,
sends a *new* subject carrying an address an old account still holds; every
sign-in of theirs is refused and no deployer command could change it. This
one gives up a turned-off account's address, recording what it held
(``users.email_released_from``, migration ``0027_account_access``), and leaves everything else
about the account alone.

What ``limit-role`` is for: demoting an administrator at the provider reaches
nothing here until they sign in again, and the provider can be restored from
a backup whose claim says ``admin`` -- so a demotion the next sign-in could
override would hand the role back between the deployer's passes. The limit
is one row in ``role_limits`` keyed by ``(issuer, subject)`` (migration
``0027_account_access``), valid before an account exists and covering every account the
identity holds. Every read of an account derives its role from it, the way
the turned-off state is derived, so every path that reads the stored role --
a session's next request and what it may see of other people's runs, a run a
personal access token starts, a scheduled or channel launch -- takes the
limited role at once. The stored column is kept at or below it too: the
limit lowers it in its own transaction, a sign-in stores the lower of its
claim and the limit in the statement that stores the role, a first sign-in
applies it again inside the insert's transaction, and ``lift-role-limit``
leaves the column where the limit held it, so lifting changes nothing until
a sign-in reads the role again. On PostgreSQL, whose statements read other
tables as of their own start, all of these take one transaction lock per
identity, so none of them can act on a limit it read before another
committed. The limit ends the sessions of every covered account, as
``end-sessions`` does but in the transaction that records the limit, so a
command interrupted after it leaves none open; and it leaves a run already
executing alone unless
``--end-running-work`` is given, which cancels only runs admitted with a
role above the limit: such a run keeps the role it started with, which
matters only where something reads a run's role -- ``authorization.enabled``,
or ``guardrails`` with a provider -- and the document names which of those
this deployment has (``role_read_by``). A re-run with nothing to lower
changes nothing (``changed`` is false) and signs nobody out, and work the
person starts afterwards is not above the limit, so a deployer may re-apply
its record every pass, with or without the flag. With
local passwords on it refuses to limit the last administrator, because
nobody could administer the installation then.
Durable native batches recheck their saved role against the current account
on their own: a demotion cancels those items even without the flag.

The ``disable`` and role-limit documents say when each surface stopped:
``started_at`` (UTC), ``elapsed_ms`` for the whole command, and under
``surfaces`` one entry per surface with its ``action``, its ``count``,
``stopped_after_ms`` on a monotonic clock from the command's start, and
``stopped_at``, that offset added to ``started_at``. A surface refused or
limited at its next use reports the commit. ``running_work`` reports when
the run rows went terminal (``confirmed_by: run_status``). A surface the
command could not confirm is named under ``surfaces_unconfirmed`` and makes
the exit status 2; ``runs_unconfirmed`` keeps naming only runs. A channel
message is refused at its next use (``channel_ingress``), before any work is
done for the person.

What the document does not cover is not reported as done. A surface is in
the document only when the command was given the store that lets it look:
what a Gateway process keeps for a person between requests (a parked
sandbox, a pooled MCP session, a browser, a queued memory update), and a
channel message waiting to be processed are not
examined in this build and are absent from ``surfaces``. The Gateway
stops a parked sandbox where its provider can. A background MCP task the person started
keeps running at its remote server; cancel it there if that matters.
Native subagent batches are cancelled durably. Cancelled items that were
ever claimed remain unconfirmed (exit 2), even on repeated commands: this
schema has no acknowledgement that the worker or its external effects
stopped. Never-claimed items can be confirmed cancelled from their rows.

Rejoining revives nothing. ``disable`` holds what could start work for the
person again -- every covered account's active schedules, paused, and its
connected channel bindings, which then route nothing -- and names them under
``held`` (``schedules``, ``channel_bindings``), counting the Telegram bots among
those bindings from the stored record (``telegram_bots``, the same key under
``restored``), so a re-run prints the same number. All of it is held, and recorded for
the identity (``identity_holds``, migration ``0027_account_access``), in the refusal's own transaction, so a
command stopped right after it has lost nothing. So are the person's own connections that were switched on
for synths (``held_connection_grants``, migration ``0083_held_while_off``). The second look holds
what a request let in before the refusal still made. It also ends
the work waiting to run for them, which would otherwise run once they are
enabled again: queued scheduled occurrences, manual triggers included
(``scheduled_occurrences``). A launch already in flight is refused for its
owner (``OwnerRefusedLaunchError``) and ends the same way instead of being
retried, and a schedule's pause survives the scheduler's bookkeeping after
it. Both looks do this, the second once the runs are over. After ``enable``
the held schedules and bindings stay off
until their owner turns them on; ``enable --restore-held`` turns back on
exactly what the record names and nothing the owner paused themselves, each
schedule at its next occurrence from now (a ``once`` schedule whose time
passed stays paused). Every ``enable`` discards the record -- a plain one
before it withdraws the refusal, a restoring one target by target as it
settles each -- so a restore never reaches past the last ``enable``, except
to what an earlier restore could not turn back on, which stays recorded for
a re-run. ``list`` shows every record still held (``holds``). ``disable`` also
forgets the connect codes the person had not used, so none binds a chat
account or turns a held binding back on.

The last administrator: ``disable``, ``limit-role`` and ``release-seat``
refuse what would leave nobody who is on, past their set-up and able to sign
in here with the administrator role: ``error`` is ``last_administrator``,
nothing changes and the exit status is 1. ``--allow-no-administrator`` does it
all the same. One lock for the installation decides, so two commands at the
same moment cannot take one administrator each.

Many people in one call: ``disable``, ``enable``, ``limit-role`` and
``lift-role-limit`` take ``--subjects``, several subjects at one issuer, at
most ``MAX_BATCH_SUBJECTS``. Each step is taken for every identity before
the next, so every refusal or limit commits and every run is asked to stop
before the command waits, and then it waits once for them all: a batch
costs one wait, not one per person. The document carries one entry per
identity under ``identities`` -- the document the one-subject form prints,
which is a batch of one -- and ``totals`` across them. An identity the
command refuses or cannot finish is its own entry (``refused`` or
``failed``, with ``error``) and does not stop the others; a fault in a step
they share, such as the one wait, fails every identity it left unfinished,
each still with its entry. One person's slow run leaves that person
unconfirmed, not everyone. The exit status is the worst: 1 if some identity
was refused or failed, which here means *some*, not that nothing changed;
else 2 if any was unconfirmed; else 0.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.gateway.auth import account_acts, account_holds, account_rules, account_work, people_page
from app.gateway.auth.models import User
from app.gateway.auth.repositories.sqlite import ReleasedAccount, SQLiteUserRepository
from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER
from deerflow.persistence.user.access import LIMIT_ROLES, issuer_key, limited_role, local_account
from deerflow.persistence.user.administrator_source import PROVIDER, AdministratorSourceRow

if TYPE_CHECKING:
    from app.connections.service import ConnectionService

logger = logging.getLogger(__name__)

#: What a Gateway process keeps for a person between requests. Reported only
#: where a process record exists (``sweeps``); this build runs without one, so
#: these surfaces end with the runs that hold them and are not confirmed here.
RETAINED_SURFACES: tuple[str, ...] = ("sandboxes", "mcp_sessions", "browsers", "memory_updates")

#: The owner a process records for what it could not attribute to an account.
ANY_OWNER = "*"

#: How long a Gateway process counts as live after its last beat.
LIVE_WINDOW_SECONDS = 90.0

COMMANDS = ("list", "disable", "enable", "end-sessions", "release-email", "release-seat", "limit-role", "lift-role-limit")

#: The way back in for somebody who has lost their password, also for the only administrator. Not there before the page "People" is.
NEW_LINK = "new-link"

#: Repairs an installation in which no administrator can sign in. Offered with ``ADMINISTRATORS_READY`` only.
MAKE_ADMINISTRATOR = "make-administrator"

#: Why ``make-administrator`` refuses, by the code the rules give.
NOT_MADE = {
    "not_found": "the account was deleted",
    "claim_decides": "the company's sign-in says with each sign-in who is an administrator; change it there",
    "turned_off": "the account is turned off; turn it on first with accounts enable",
    "role_limit": "a role limit is set for this person; withdraw it first with accounts lift-role-limit",
    "cannot_sign_in": "the account's way of signing in is not offered here",
}


def _commands() -> tuple[str, ...]:
    return (
        *COMMANDS,
        *((NEW_LINK,) if people_page.PEOPLE_PAGE_READY else ()),
        *((MAKE_ADMINISTRATOR,) if people_page.ADMINISTRATORS_READY else ()),
    )


#: The forms that take many identities at one issuer in one call (``--subjects``).
BATCH_COMMANDS = ("disable", "enable", "limit-role", "lift-role-limit")

#: The most identities one call takes. Each is its own argv word, so the
#: command line is about the subjects' own length plus one byte each -- a
#: hundred 255-byte subjects are 26 KB, far inside Linux's 128 KB per word and
#: 2 MB in all; a runner's own limit may be lower. The time is one wait
#: (``--wait-seconds``) plus the work done for each identity in turn, which is
#: a few database round trips: the compose profile's README states measured
#: figures.
MAX_BATCH_SUBJECTS = 100

#: The forms that take ``--end-running-work``; ``disable`` always ends the work.
ENDS_WORK_ON_REQUEST = ("end-sessions", "limit-role")

#: The commands that could leave nobody to administer the installation, and so stop at the last one.
TAKES_ADMINISTRATORS = ("disable", "limit-role", "release-seat")

# Where a released address goes. ``.example`` is reserved by RFC 2606: it can
# never be registered, so no person can ever hold an address there and nothing
# can be delivered to one. It is also an address the account record accepts,
# which the special-use domains are not -- ``@released.invalid`` is refused by
# the model's email validator, and a row it could not read back would raise on
# every later read of that account.
RELEASED_EMAIL_DOMAIN = "released.example"


def released_email_for(user_id: str) -> str:
    """The address a released account holds. Derived from its id, so releasing twice is the same address."""
    return f"released-{user_id}@{RELEASED_EMAIL_DOMAIN}"


ACTIVE_SCHEDULE_STATUSES = frozenset({"enabled", "running"})

#: A run has stopped once its row reads one of these.
TERMINAL_RUN_STATUSES = frozenset({"success", "error", "timeout", "interrupted"})

#: How long to wait for the runs this command cancelled to reach a terminal
#: status. The owning worker applies a durable cancellation on its next
#: observation -- every five seconds without a lease heartbeat, every
#: ``lease_seconds / 3`` with one -- and then has to unwind the graph and the
#: tool call around it, which on a remote sandbox includes bounded abort
#: requests of its own. Waiting costs nothing when the runs stop (the wait ends
#: as soon as they do), and reporting a run unconfirmed that was merely slow
#: sends the deployer looking for a fault that is not there, so the default is
#: generous; ``--wait-seconds`` moves it.
DEFAULT_RUN_WAIT_SECONDS = 120.0

#: How often the command re-reads the rows it is waiting on.
RUN_WAIT_POLL_SECONDS = 0.5

#: What ``disable``'s run wait leaves of ``--wait-seconds`` for the Gateway
#: processes' second look, which confirms what the runs left behind: a run
#: that outlasts the wait must not leave that look no time, or every
#: identity in the call reads as unconfirmed for one person's slow run. The
#: processes look every second; at most a quarter of a short wait.
SECOND_LOOK_RESERVE_SECONDS = 5.0

#: Exit status when the command did what was asked but could not confirm that
#: every run it cancelled had stopped. Distinct from 1, which means the command
#: refused and changed nothing: an offboarding script has to be able to tell
#: "turned off, one run still unwinding" from "did not run".
EXIT_UNCONFIRMED_RUNS = 2


class CommandError(Exception):
    """A refusal the document reports; the exit status is 1. ``note`` explains an ``error`` that is a fixed word."""

    note: str | None = None


class LastAdministratorStays(CommandError):
    """The command would leave nobody who can administer the installation."""

    note = "nothing changed: this would leave the installation without an administrator who is on and can sign in here; make someone else an administrator first, or pass --allow-no-administrator to do it all the same"

    def __init__(self) -> None:
        super().__init__(account_rules.LastAdministrator.code)


#: What a surface entry says was done to it.
ACTION_LOWERED = "lowered"
ACTION_ENDED = "ended"
ACTION_LIMITED_AT_NEXT_USE = "limited_at_next_use"
ACTION_ALREADY_LIMITED = "already_limited"
ACTION_LEFT_ALONE = "left_alone"
ACTION_LIFTED = "lifted"
ACTION_REFUSED_AT_NEXT_USE = "refused_at_next_use"
ACTION_REVOKED = "revoked"
#: Turned off until restored (``enable --restore-held``) or turned on by its owner.
ACTION_HELD = "held"
#: A surface some live Gateway process has no way to end (``gateway_processes.unreached``).
ACTION_NOT_REACHED = "not_reached"

#: What a ``running_work`` stop time was confirmed from: the run rows reached
#: a terminal status. The cancellation also attempts to kill the sandbox
#: command in flight, which this process cannot observe.
CONFIRMED_BY_RUN_STATUS = "run_status"

#: A ``running_work`` stop time that is also when every live process
#: confirmed it had stopped the sandboxes the runs used, and with them the
#: command in flight, its children and anything the runs left running.
CONFIRMED_BY_SANDBOX_GONE = "sandbox_gone"

#: What a connection surface's stop time was confirmed from: every live
#: Gateway process recorded that it had looked for refused owners after the
#: refusal committed, and what it ended (``app.gateway.refusal_watch``).
CONFIRMED_BY_GATEWAY_RECORD = "gateway_record"

#: The connections a Gateway process holds open for an account after it
#: authenticated once (``app.gateway.owner_connections``).
CONNECTION_SURFACES = ("websockets", "sse_streams", "downloads")

#: What a durable MCP task's and a subagent batch's stop time was confirmed
#: from: the row reached a terminal status. A task's cancellation is carried
#: out remotely by a Gateway's task loop. A batch's is applied to its rows at
#: once, and its stop time is also when every live process confirmed it had
#: stopped the items it was executing (``app.gateway.durable_work``).
CONFIRMED_BY_BATCH_STATUS = "batch_status"

#: What the Gateway processes end of the durable work, at their look.
DURABLE_PROCESS_SURFACES = ("subagent_batches",)

#: What a cancelled subagent batch's items say, instead of "Cancelled by user".
BATCH_CANCEL_REASON = account_work.JOB_ENDED

#: Surfaces whose state outlives the process that kept it: a sandbox's
#: container keeps running after its Gateway is gone, so with no live process
#: to confirm them they are unconfirmed, never "nothing held".
OUTLIVE_THEIR_PROCESS = ("sandboxes",)

#: How often the command re-reads the processes' record while it waits.
SWEEP_WAIT_POLL_SECONDS = 0.2

#: What ``disable`` holds, by the surface that reports it and the kind its
#: record names: an active schedule (paused) and a connected channel binding
#: (routes nothing). Only ``enable --restore-held`` turns either back on.
HELD_SURFACES = {"schedules": "schedule", "channel_bindings": "channel_binding"}

#: The work waiting to run for the person that ``disable`` ends, so none of
#: it runs once they are enabled again: queued scheduled occurrences (manual
#: triggers included), task notifications, and channel messages still waiting
#: to be processed (dead letters included).
QUEUED_WORK_SURFACES = ("scheduled_occurrences", "channel_receipts")

#: What an ended channel message says.
CHANNEL_RECEIPT_OWNER_REFUSED = "owner_refused"


def _surface_of(kind: str) -> str:
    """The surface that reports a held target of ``kind``."""
    return next(surface for surface, held_kind in HELD_SURFACES.items() if held_kind == kind)


def _sealed_role_above(row: dict[str, Any], limit: str) -> bool:
    """Whether a run was admitted with a role above ``limit``; a run whose role is not recorded counts as above."""
    projection = row.get("principal_projection_json")
    sealed = projection.get("role") if isinstance(projection, dict) else None
    if not isinstance(sealed, str):
        return True
    return limited_role(sealed, limit) != sealed


@dataclass
class _DurableWork:
    """The subagent batches ``disable`` asked to stop, by id and owner, across both of its looks."""

    batches: dict[str, str] = field(default_factory=dict)
    batches_ended: set[str] = field(default_factory=set)
    batches_stopped_ms: int | None = None
    #: Asked and failed: the next look asks again.
    failed: set[str] = field(default_factory=set)
    # Cancellation clears leases but cannot acknowledge execution cleanup.
    unconfirmed_items: set[str] = field(default_factory=set)


@dataclass
class _Held:
    """What ``disable`` held after the refusal, which holds everything it finds itself, and ended of the work waiting to run."""

    #: The look for what a request still made could not be done.
    look_failed: bool = False
    ended: dict[str, int] = field(default_factory=lambda: dict.fromkeys(QUEUED_WORK_SURFACES, 0))
    #: What the latest look found still in a Gateway's hands -- a launch in
    #: flight, a notification a task loop holds, a message being processed:
    #: its own path reads the refusal, and until it has, it is not ended.
    left: dict[str, int] = field(default_factory=lambda: dict.fromkeys(QUEUED_WORK_SURFACES, 0))
    #: Surfaces whose ending raised on the latest look.
    ended_failed: set[str] = field(default_factory=set)
    #: When each surface last changed: the look that held or ended something.
    at_ms: dict[str, int] = field(default_factory=dict)
    #: Connect codes the person had not used yet, forgotten so none binds.
    connect_codes: int = 0


@dataclass
class _Disabling:
    """One identity through ``disable``'s steps; a batch takes every identity through each step before the next."""

    identity: tuple[str, str]
    account: User | None
    clock: SurfaceClock
    recorded: bool = False
    #: The accounts whose work this command ends itself.
    claims: tuple[account_work.Claim, ...] = ()
    sessions_ended: frozenset[str] = frozenset()
    tokens_revoked: int = 0
    synths: dict[str, int] = field(default_factory=dict)
    committed: int = 0
    document: dict[str, Any] = field(default_factory=dict)
    accounts: list[User] = field(default_factory=list)
    channels: int = 0
    #: What the refusal held in its own transaction.
    refused: account_holds.Held = field(default_factory=account_holds.Held)
    held: _Held = field(default_factory=_Held)
    work: _DurableWork = field(default_factory=_DurableWork)
    runs_ended_at: int = 0
    #: Its document is complete; a fault in a step shared with the others no longer reaches it.
    finished: bool = False
    #: What stopped this identity's steps; the others go on.
    failure: Exception | None = None


@dataclass
class _Limiting:
    """One identity through ``limit-role``'s steps, as ``_Disabling``."""

    identity: tuple[str, str]
    clock: SurfaceClock
    recorded: bool = False
    changed: bool = False
    accounts: list[User] = field(default_factory=list)
    runs: dict[str, Any] = field(default_factory=dict)
    document: dict[str, Any] = field(default_factory=dict)
    failure: Exception | None = None


@dataclass
class _RunsEnded:
    """What ``_end_running_work`` saw of one identity's runs."""

    facts: dict[str, Any]
    #: When its last run was seen stopped, or, with none, when it was found to have none (``time.monotonic``).
    ended_at: float


@dataclass
class _ProcessLook:
    """What the live Gateway processes had done about one check when the command stopped waiting for them."""

    check: int
    live: list[Any]
    #: The live processes that had not acted on the check.
    waiting: list[str]
    confirmed_at_ms: int


async def _each(states: list[Any], step: Any) -> None:
    """Take every identity not yet stopped through ``step``, in turn; one that fails is stopped and the others go on."""
    for state in states:
        if state.failure is not None:
            continue
        try:
            await step(state)
        except Exception as exc:  # noqa: BLE001 - one identity's failure must not stop the others; its entry says what failed
            logger.warning("Stopped on %s: %s", state.identity, exc)
            state.failure = exc


async def _together(*steps: Any) -> list[Any]:
    """Run ``steps`` at once and return their results; the first that raised is raised once every one is done, so none is left running."""
    results = await asyncio.gather(*steps, return_exceptions=True)
    for result in results:
        if isinstance(result, BaseException):
            raise result
    return results


class SurfaceClock:
    """When each surface stopped, measured from the command's start.

    One anchor: ``started_at`` is read once, and every entry's wall time is
    that plus its monotonic offset, so a wall-clock step during the command
    cannot make two of its own times disagree. The caller anchors them on its
    own clock with ``elapsed_ms``.
    """

    def __init__(self) -> None:
        self._start = time.monotonic()
        self.started_at = datetime.now(UTC)
        self.surfaces: dict[str, dict[str, Any]] = {}
        self.unconfirmed: list[str] = []

    def now_ms(self) -> int:
        return self.ms_at(time.monotonic())

    def ms_at(self, monotonic: float) -> int:
        """``monotonic`` (a ``time.monotonic`` reading) as an offset from the command's start."""
        return int((monotonic - self._start) * 1000)

    def stopped(self, surface: str, action: str, count: int, *, at_ms: int | None = None, **facts: Any) -> None:
        """Record that ``surface`` stopped ``at_ms`` (now when omitted)."""
        offset = self.now_ms() if at_ms is None else at_ms
        self.surfaces[surface] = {"action": action, "count": count, "stopped_after_ms": offset, "stopped_at": (self.started_at + timedelta(milliseconds=offset)).isoformat(), **facts}

    def not_stopped(self, surface: str, action: str, count: int, *, unconfirmed: bool, **facts: Any) -> None:
        """Record a surface with no stop time: left running on purpose, or not confirmed."""
        self.surfaces[surface] = {"action": action, "count": count, "stopped_after_ms": None, "stopped_at": None, **facts}
        if unconfirmed:
            self.unconfirmed.append(surface)

    def document(self) -> dict[str, Any]:
        return {"started_at": self.started_at.isoformat(), "elapsed_ms": self.now_ms(), "surfaces": self.surfaces, "surfaces_unconfirmed": sorted(self.unconfirmed)}

    def fork(self) -> SurfaceClock:
        """A clock for one identity of a batch: the command's start, its own surfaces."""
        child = SurfaceClock()
        child._start = self._start
        child.started_at = self.started_at
        return child


def run_role_readers(config: Any) -> tuple[str, ...]:
    """What in this deployment reads a run's role while it executes.

    ``authorization`` (``authorization.enabled``) drives the sandbox and tool
    authorization and fixes the tool set when a run starts; ``guardrails``
    (enabled, with a provider) passes the role to every tool-call decision.
    With neither -- the compose profile has neither -- a run's role is carried
    and read by nothing, so a run started before a demotion can do nothing its
    owner's new role could not.
    """
    readers: list[str] = []
    if getattr(getattr(config, "authorization", None), "enabled", False):
        readers.append("authorization")
    guardrails = getattr(config, "guardrails", None)
    if getattr(guardrails, "enabled", False) and getattr(guardrails, "provider", None) is not None:
        readers.append("guardrails")
    return tuple(readers)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _account_document(user: User) -> dict[str, Any]:
    return {
        "id": str(user.id),
        "email": user.email,
        "role": user.system_role,
        "provider": user.oauth_provider,
        "issuer": issuer_key(user.oauth_issuer) if user.oauth_issuer else None,
        "subject": user.oauth_id,
        "disabled": user.disabled_at is not None,
        "disabled_at": _iso(user.disabled_at),
        "last_sign_in_at": _iso(user.last_sign_in_at),
        # Released is a column, not the shape of the address: nothing here
        # parses an email to decide what an account is.
        "released": user.released_at is not None or user.email_released_from is not None,
        "released_from": user.email_released_from,
        "released_at": _iso(user.released_at),
        "role_limit": user.role_limit,
    }


def _failed_entry(command: str, identity: tuple[str, str], exc: Exception) -> dict[str, Any]:
    """A batch entry for an identity the command refused (``refused``) or could not finish (``failed``); either exits 1, as its single form would."""
    refused = isinstance(exc, CommandError)
    return {
        "command": command,
        "identity": {"issuer": identity[0], "subject": identity[1]},
        "verdict": "refused" if refused else "failed",
        "error": str(exc) if refused else f"{type(exc).__name__}: {exc}",
        "returncode": 1,
        **_note_of(exc),
    }


def _note_of(exc: Exception) -> dict[str, str]:
    note = getattr(exc, "note", None)
    return {"note": note} if note else {}


def _batch_document(command: str, issuer: str, entries: list[dict[str, Any]], clock: SurfaceClock) -> dict[str, Any]:
    """One entry per identity, and totals across them; the exit status is the worst of theirs."""
    refused = sorted(entry["identity"]["subject"] for entry in entries if entry["verdict"] == "refused")
    failed = sorted(entry["identity"]["subject"] for entry in entries if entry["verdict"] == "failed")
    unconfirmed = sorted(entry["identity"]["subject"] for entry in entries if entry["returncode"] == EXIT_UNCONFIRMED_RUNS)
    verdicts: dict[str, int] = {}
    for entry in entries:
        verdicts[entry["verdict"]] = verdicts.get(entry["verdict"], 0) + 1
    totals = {
        "identities": len(entries),
        "verdicts": dict(sorted(verdicts.items())),
        "subjects_refused": refused,
        "subjects_failed": failed,
        "subjects_unconfirmed": unconfirmed,
        "runs_found": sum(entry.get("runs_found", 0) for entry in entries),
        "runs_cancelled": sum(entry.get("runs_cancelled", 0) for entry in entries),
        "runs_finished_first": sorted(run_id for entry in entries for run_id in entry.get("runs_finished_first", [])),
        "runs_unconfirmed": sorted(run_id for entry in entries for run_id in entry.get("runs_unconfirmed", [])),
        "surfaces_unconfirmed": sorted({surface for entry in entries for surface in entry.get("surfaces_unconfirmed", [])}),
        "surfaces_not_reached": sorted({surface for entry in entries for surface in entry.get("surfaces_not_reached", [])}),
    }
    returncode = 1 if refused or failed else EXIT_UNCONFIRMED_RUNS if unconfirmed else 0
    note = f"one entry per identity under `identities`, each the document `{command}` prints for one subject"
    if refused:
        note += "; the identities under `totals.subjects_refused` were refused, and their entries say why: the same call refuses them again until that changes"
    if failed:
        note += "; the identities under `totals.subjects_failed` could not be finished, and may be part-done: re-run this command for them"
    if refused or failed:
        note += "; the others were done all the same, so exit status 1 here means some identity was refused or failed, not that nothing changed"
    if unconfirmed:
        note += "; the identities under `totals.subjects_unconfirmed` have runs or surfaces not yet confirmed stopped; re-run this command for them to see whether they have since"
    return {
        "command": command,
        "issuer": issuer,
        "identities": entries,
        "totals": totals,
        "started_at": clock.started_at.isoformat(),
        "elapsed_ms": clock.now_ms(),
        "returncode": returncode,
        "note": note,
    }


class AccountsCommand:
    """Every form over one users repository, a token store, a schedule store and the run store."""

    def __init__(
        self,
        users: SQLiteUserRepository,
        *,
        tokens: Any | None,
        schedules: Any | None,
        runs: Any | None = None,
        wait_seconds: float = DEFAULT_RUN_WAIT_SECONDS,
        role_readers: tuple[str, ...] = (),
        sweeps: Any | None = None,
        live_window_seconds: float | None = None,
        batches: Any | None = None,
        channel_connections: Any | None = None,
        connection_service: ConnectionService | None = None,
        receipts: Any | None = None,
    ) -> None:
        self._users = users
        self._tokens = tokens
        self._schedules = schedules
        self._runs = runs
        self._sweeps = sweeps
        self._batches = batches
        self._channel_connections = channel_connections
        self._connection_service = connection_service
        self._receipts = receipts
        self._deadline: float | None = None
        self._live_window = LIVE_WINDOW_SECONDS if live_window_seconds is None else live_window_seconds
        self._wait_seconds = wait_seconds
        self._role_readers = role_readers
        self._allow_no_administrator = False

    async def run(
        self,
        command: str,
        *,
        issuer: str | None = None,
        subject: str | None = None,
        email: str | None = None,
        end_running_work: bool = False,
        role: str = LIMIT_ROLES[0],
        restore_held: bool = False,
        subjects: list[str] | None = None,
        account_id: str | None = None,
        allow_no_administrator: bool = False,
    ) -> dict[str, Any]:
        self._allow_no_administrator = allow_no_administrator
        # One bound for the whole command: the run wait, the second look for
        # late runs and the connection wait all end by it, so a caller can
        # size its runner's timeout from --wait-seconds alone.
        self._deadline = time.monotonic() + max(0.0, self._wait_seconds)
        if subjects is not None:
            return await self.run_many(command, issuer=issuer, subjects=subjects, end_running_work=end_running_work, role=role, restore_held=restore_held)
        if command == "list":
            return await self.list()
        if command in ("limit-role", "lift-role-limit"):
            # Started before anything is looked up, so ``elapsed_ms`` is the
            # whole command.
            clock = SurfaceClock()
            # The limit is the person's, so it reaches every account the
            # identity holds: two accounts for one subject are not a guess
            # to refuse here, they are both what is meant.
            identity, _ = await self._resolve(issuer=issuer, subject=subject, email=email, one_account=False, account_id=account_id)
            if command == "limit-role":
                return await self.limit_role(identity, role=role, end_running_work=end_running_work, clock=clock)
            return await self.lift_role_limit(identity, clock=clock)
        if command == NEW_LINK and people_page.PEOPLE_PAGE_READY:
            return await self.new_link(issuer=issuer, subject=subject, email=email, account_id=account_id)
        if command == MAKE_ADMINISTRATOR and people_page.ADMINISTRATORS_READY:
            return await self.make_administrator(issuer=issuer, subject=subject, email=email, account_id=account_id)
        clock = SurfaceClock()
        identity, account = await self._resolve(issuer=issuer, subject=subject, email=email, account_id=account_id, allow_local=command in ("disable", "enable", "end-sessions", "release-seat"))
        if command == "disable":
            document = await self.disable(identity, account, clock=clock)
        elif command == "enable":
            document = await self.enable(identity, account, restore_held=restore_held)
        elif command == "end-sessions":
            document = await self.end_sessions(identity, account, end_running_work=end_running_work)
        elif command == "release-email":
            document = await self.release_email(identity, account)
        elif command == "release-seat":
            document = await self.release_seat(identity, account)
        else:
            raise CommandError(f"unknown command {command!r}; one of {', '.join(_commands())}")
        if identity[0] == LOCAL_ACCOUNT_ISSUER:
            document["identity"] = {"kind": "local", "id": identity[1], "email": account.email}
        return document

    async def run_many(
        self,
        command: str,
        *,
        issuer: str | None,
        subjects: list[str],
        end_running_work: bool = False,
        role: str = LIMIT_ROLES[0],
        restore_held: bool = False,
    ) -> dict[str, Any]:
        """One form for many identities at one issuer: one entry each, the document its single-subject form prints.

        Each step is taken for every identity before the next, so every
        refusal commits and every run is asked to stop before the one wait,
        and the call costs one wait, not one per person. One identity's
        refusal or failure is its entry's, and the others go on.
        """
        if command not in BATCH_COMMANDS:
            raise CommandError(f"--subjects belongs to {', '.join(BATCH_COMMANDS[:-1])} and {BATCH_COMMANDS[-1]}")
        if not (issuer or "").strip():
            raise CommandError("--subjects addresses identities at one --issuer; give it")
        names = list(dict.fromkeys(subject.strip() for subject in subjects))
        if not names:
            raise CommandError("--subjects names nobody")
        if len(names) > MAX_BATCH_SUBJECTS:
            raise CommandError(f"--subjects takes at most {MAX_BATCH_SUBJECTS} identities in one call; {len(names)} were given, so split them across calls")
        if command == "limit-role" and role not in LIMIT_ROLES:
            raise CommandError(f"a role limit holds a person below administrator; --role must be one of: {', '.join(LIMIT_ROLES)}")
        clock = SurfaceClock()
        key = issuer_key(issuer or "")
        entries: list[dict[str, Any] | None] = [None] * len(names)
        resolved: list[tuple[int, tuple[str, str], User | None]] = []
        for index, subject in enumerate(names):
            try:
                if not subject:
                    raise CommandError("an empty subject names nobody")
                identity, account = await self._resolve(issuer=issuer, subject=subject, email=None, one_account=command in ("disable", "enable"))
            except CommandError as exc:
                entries[index] = _failed_entry(command, (key, subject), exc)
                continue
            resolved.append((index, identity, account))
        if command == "disable":
            outcomes: list[dict[str, Any] | Exception] = await self._disable_many([(identity, account, clock.fork()) for _, identity, account in resolved])
        elif command == "limit-role":
            outcomes = await self._limit_many([(identity, clock.fork()) for _, identity, _ in resolved], role=role, end_running_work=end_running_work)
        else:
            outcomes = []
            for _, identity, account in resolved:
                try:
                    outcomes.append(await self.enable(identity, account, restore_held=restore_held) if command == "enable" else await self.lift_role_limit(identity, clock=clock.fork()))
                except Exception as exc:  # noqa: BLE001 - one identity's failure must not stop the others
                    logger.warning("Stopped on %s: %s", identity, exc)
                    outcomes.append(exc)
        for (index, identity, _), outcome in zip(resolved, outcomes, strict=True):
            entries[index] = _failed_entry(command, identity, outcome) if isinstance(outcome, Exception) else outcome
        return _batch_document(command, key, [entry for entry in entries if entry is not None], clock)

    # ── Selecting the account ────────────────────────────────────────────

    async def _resolve(self, *, issuer: str | None, subject: str | None, email: str | None, one_account: bool = True, allow_local: bool = False, account_id: str | None = None) -> tuple[tuple[str, str], User | None]:
        by_identity = issuer is not None or subject is not None
        if account_id is not None:
            if by_identity or email is not None:
                raise CommandError("address the account by ID, email or issuer and subject, not several selectors")
            try:
                identifier = str(UUID(account_id))
            except (ValueError, TypeError, AttributeError):
                raise CommandError("the account ID must be a UUID") from None
            account = await self._users.get_user_by_id(identifier)
            if account is None:
                raise CommandError("no account has this ID")
            if local_account(account):
                if not allow_local:
                    raise CommandError("this command addresses provider accounts")
                return (LOCAL_ACCOUNT_ISSUER, identifier), account
            if not account.oauth_issuer:
                raise CommandError("this provider account has no recorded issuer; address it by issuer and subject")
            return (issuer_key(account.oauth_issuer), account.oauth_id), account
        if by_identity and email is not None:
            raise CommandError("address the account by --issuer and --subject, or by --email, not both")
        if by_identity:
            if not (issuer or "").strip() or not (subject or "").strip():
                raise CommandError("--issuer and --subject go together; give both")
            key = (issuer_key(issuer or ""), (subject or "").strip())
            if key[0] == LOCAL_ACCOUNT_ISSUER:
                raise CommandError("Local accounts are addressed by email or account ID, not by a provider issuer")
            # Uniqueness is (provider, subject); two configured providers may
            # point at one issuer, and then this pair names two accounts.
            # Acting on whichever came back first would be a wrong-target
            # write, so say so and let the deployer address one by its email.
            candidates = await self._users.list_users_by_identity(*key)
            if len(candidates) > 1 and one_account:
                named = ", ".join(sorted(f"{account.oauth_provider} ({account.email})" for account in candidates))
                raise CommandError(f"{len(candidates)} accounts have subject {key[1]!r} at this issuer, one per configured provider: {named}; address one of them by --email")
            return key, (candidates[0] if candidates else None)
        if email is None or not email.strip():
            raise CommandError("address the account by --issuer and --subject, or by --email")
        account = await self._users.get_user_by_email(email.strip())
        if account is None:
            raise CommandError(f"no account has the email {email.strip()!r}; a person with no account is addressed by --issuer and --subject")
        if local_account(account) and allow_local:
            return (LOCAL_ACCOUNT_ISSUER, str(account.id)), account
        if not account.oauth_provider or not account.oauth_id:
            raise CommandError(f"the account with email {email.strip()!r} has no identity-provider identity (a local-password account); this command addresses provider accounts")
        if not account.oauth_issuer:
            raise CommandError(f"the account with email {email.strip()!r} was linked before its issuer was recorded and has not signed in since; address it by --issuer (the provider's configured issuer) and --subject {account.oauth_id!r}")
        return (issuer_key(account.oauth_issuer), account.oauth_id), account

    # ── The forms ────────────────────────────────────────────────────────

    async def list(self) -> dict[str, Any]:
        users = await self._users.list_users()
        accounts = [_account_document(user) for user in users]
        if people_page.ADMINISTRATORS_READY:
            sources = await self._administrator_sources(users)
            for entry in accounts:
                entry["administrator_sources"] = sources[entry["id"]]
        with_account = {(entry["issuer"], entry["subject"]) for entry in accounts if entry["issuer"]}
        # An account linked before its issuer was recorded matches on its
        # subject alone (every read fails closed that way), so an identity it
        # would match is not one "without an account".
        issuerless = {entry["subject"] for entry in accounts if entry["subject"] and not entry["issuer"]}

        local_ids = {entry["id"] for entry in accounts if not entry["provider"]}

        def has_account(issuer: str, subject: str) -> bool:
            if issuer == LOCAL_ACCOUNT_ISSUER:
                return subject in local_ids
            return (issuer, subject) in with_account or subject in issuerless

        without = [{"issuer": issuer, "subject": subject, "disabled_at": _iso(disabled_at)} for issuer, subject, disabled_at in await self._users.list_disabled_identities() if not has_account(issuer, subject)]
        limits_without = [{"issuer": issuer, "subject": subject, "role": role, "limited_at": _iso(limited_at)} for issuer, subject, role, limited_at in await self._users.list_role_limits() if not has_account(issuer, subject)]
        # What each identity's last disable held, which a restore would turn
        # back on: so a deployer can see it before lifting a suspension.
        holds: dict[tuple[str, str], dict[str, list[str]]] = {}
        for issuer, subject, kind, target_id, _ in await self._users.list_all_holds():
            entry = holds.setdefault((issuer, subject), {surface: [] for surface in HELD_SURFACES})
            entry[_surface_of(kind)].append(target_id)
        held = [({"kind": "local", "id": subject, **entry} if issuer == LOCAL_ACCOUNT_ISSUER else {"issuer": issuer, "subject": subject, **entry}) for (issuer, subject), entry in holds.items()]
        without = [({"kind": "local", "id": entry["subject"], "disabled_at": entry["disabled_at"]} if entry["issuer"] == LOCAL_ACCOUNT_ISSUER else entry) for entry in without]
        return {"command": "list", "accounts": accounts, "disabled_without_account": without, "role_limits_without_account": limits_without, "holds": held}

    async def disable(self, identity: tuple[str, str], account: User | None, *, clock: SurfaceClock | None = None) -> dict[str, Any]:
        [outcome] = await self._disable_many([(identity, account, clock or SurfaceClock())])
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    async def _disable_many(self, items: list[tuple[tuple[str, str], User | None, SurfaceClock]]) -> list[dict[str, Any] | Exception]:
        """Turn each identity off, taking every one through each step before the next, so the waits are shared.

        Returns each identity's document, or what stopped it.
        """
        states = [_Disabling(identity, account, clock) for identity, account, clock in items]
        await _each(states, self._disable_refuse)
        if all(state.failure is not None for state in states):
            return [state.failure for state in states]  # type: ignore[misc]
        try:
            # The server leaves these accounts to this command, and goes on where it ends.
            async with account_work.tended(self._users.sessions, [claim for state in states for claim in state.claims]):
                await self._disable_together(states)
        except Exception as exc:  # noqa: BLE001 - every refusal has committed, so each identity's entry must still say how far it got
            logger.warning("Stopped disabling %d identities: %s", len(states), exc)
            for state in states:
                if state.failure is None and not state.finished:
                    state.failure = exc
        return [state.failure if state.failure is not None else state.document for state in states]

    async def _disable_together(self, states: list[_Disabling]) -> None:
        """Every step after the refusals: each identity's own steps in turn, and the waits shared across them."""
        # Asked once the refusals have committed, so a Gateway process that
        # acts on this check reads them too; asked before the slow part, so
        # the processes look while the runs unwind.
        check = await self._sweeps.request_check() if self._sweeps is not None else None
        await _each(states, self._disable_reach)
        covered = [state for state in states if state.failure is None and state.accounts]
        clock = states[0].clock
        # Every run is asked to stop, for every identity, before the one wait;
        # the connections are confirmed while the runs unwind, not after:
        # their stop times are the processes' own, not the run wait's. Both
        # stop short of the deadline, so the second look below has time.
        until = self._deadline_before_second_look()
        runs, look, _ = await _together(
            self._end_running_work([state.accounts for state in covered], relook=True, until=until),
            self._await_processes(check, clock, until=until),
            _each(covered, lambda state: self._end_durable_work(state.accounts, state.work, state.clock)),
        )
        for state, result in zip(covered, runs, strict=True):
            if isinstance(result, Exception):
                logger.warning("Stopped on %s: %s", state.identity, result)
                state.failure = state.failure or result
                continue
            state.document.update(result.facts)
            # Its own runs' stop, not the slowest identity's.
            state.runs_ended_at = state.clock.ms_at(result.ended_at)
        covered = [state for state in covered if state.failure is None]
        await _each(covered, lambda state: self._report_processes(look, check, state.accounts, state.clock, CONNECTION_SURFACES))
        # Nothing to end for an identity with no account, and every surface
        # named all the same, so a caller reads one shape whatever it held.
        await _each([state for state in states if not state.accounts], lambda state: self._disable_finish_without_account(state, look, check))
        covered = [state for state in covered if state.failure is None]
        if not covered:
            return
        # A run that is ending parks its sandbox, and may leave a pooled
        # session or a queued memory update, after the first look: ask
        # again now that the runs are over, and count what either look
        # ended. The same goes for a batch it accepted or a task it submitted.
        await _each(covered, lambda state: self._end_durable_work(state.accounts, state.work, state.clock))
        retained_check = await self._sweeps.request_check() if self._sweeps is not None else None
        retained = await self._await_processes(retained_check, clock)
        await _each(covered, lambda state: self._report_processes(retained, check, state.accounts, state.clock, RETAINED_SURFACES + DURABLE_PROCESS_SURFACES))
        await _each(covered, self._disable_finish)

    def _deadline_before_second_look(self) -> float:
        """The command's deadline less ``SECOND_LOOK_RESERVE_SECONDS``, at most a quarter of the wait; the whole of it with no processes to look."""
        deadline = self._deadline if self._deadline is not None else time.monotonic() + max(0.0, self._wait_seconds)
        if self._sweeps is None:
            return deadline
        return deadline - min(SECOND_LOOK_RESERVE_SECONDS, max(0.0, self._wait_seconds) / 4)

    async def _disable_refuse(self, state: _Disabling) -> None:
        try:
            change = await self._users.disable_identity(*state.identity, actor=account_acts.OPERATOR, allow_no_administrator=self._allow_no_administrator, holder=uuid4().hex)
        except account_rules.LastAdministrator:
            raise LastAdministratorStays() from None
        state.claims = change.work
        state.recorded = change.changed
        state.sessions_ended = change.sessions_ended
        state.tokens_revoked = change.tokens_revoked
        state.synths = {"ownerless": change.ownerless, "operations_abandoned": change.operations_abandoned}
        state.committed = state.clock.now_ms()
        state.refused = change.held
        state.held.connect_codes = change.held.connect_codes

    async def _disable_reach(self, state: _Disabling) -> None:
        """What ends at the refusal's commit: sessions and tokens, and the work that waited to run."""
        issuer, subject = state.identity
        clock, committed = state.clock, state.committed
        # Looked up again only when there was nothing to address: a first
        # sign-in racing the command may have created the account in between,
        # and its session must be ended like any other. Re-resolving
        # unconditionally would throw away the account the deployer actually
        # named -- with --email, the one whose address they typed.
        if state.account is None:
            state.account = await self._users.get_user_by_identity(issuer, subject)
        account = state.account
        state.document = {
            "command": "disable",
            "identity": {"issuer": issuer, "subject": subject},
            "verdict": "disabled" if state.recorded else "already_disabled",
            "account": None,
            "synths": state.synths,
            "sessions_ended": False,
            "tokens_revoked": 0,
            "schedules_held": 0,
            "runs_found": 0,
            "runs_cancelled": 0,
            "runs_finished_first": [],
            "runs_unconfirmed": [],
            "returncode": 0,
        }
        document = state.document
        # The refusal is keyed by (issuer, subject): it is the person at the
        # provider who is turned off, so it covers every account that identity
        # has here, and everything below reaches each of them. The document
        # names the ones besides the account addressed.
        siblings = [other for other in await self._users.list_users_by_identity(issuer, subject) if account is None or str(other.id) != str(account.id)]
        if siblings:
            document["identity_also_covers"] = [{"provider": other.oauth_provider, "email": other.email, "id": str(other.id)} for other in siblings]
        accounts = ([account] if account is not None else []) + siblings
        clock.stopped("sign_in", ACTION_REFUSED_AT_NEXT_USE, len(accounts), at_ms=committed)
        if account is None:
            return
        # The refusal ended every session it saw. End those of any account
        # discovered since then without rotating the other versions twice.
        ended = [str(covered.id) in state.sessions_ended or await self._users.end_sessions(str(covered.id)) for covered in accounts]
        document["sessions_ended"] = any(ended)
        # The refusal revoked the tokens it saw; these came in between.
        document["tokens_revoked"] = state.tokens_revoked + sum([await self._revoke_tokens(covered) for covered in accounts])
        document["schedules_held"] = sum(1 for _, owner in state.refused.schedules if owner == str(account.id))
        clock.stopped("sessions", ACTION_ENDED, len(accounts), at_ms=committed)
        clock.stopped("personal_access_tokens", ACTION_REVOKED, document["tokens_revoked"], at_ms=committed)
        clock.stopped("internal_launches", ACTION_REFUSED_AT_NEXT_USE, len(state.refused.schedules), at_ms=committed)
        state.channels = await self._count_refused_at_next_use(accounts)
        # The refusal held the schedules and the bindings; the work already
        # waiting ends before the slow part too.
        await self._end_waiting(accounts, state.held, clock)
        state.accounts = accounts

    async def _disable_finish_without_account(self, state: _Disabling, look: _ProcessLook | None, check: int | None) -> None:
        clock, committed, document = state.clock, state.committed, state.document
        clock.stopped("sessions", ACTION_ENDED, 0, at_ms=committed)
        clock.stopped("personal_access_tokens", ACTION_REVOKED, 0, at_ms=committed)
        clock.stopped("internal_launches", ACTION_REFUSED_AT_NEXT_USE, 0, at_ms=committed)
        clock.stopped("running_work", ACTION_ENDED, 0, at_ms=committed, confirmed_by=CONFIRMED_BY_RUN_STATUS)
        await self._report_processes(look, check, [], clock, CONNECTION_SURFACES + RETAINED_SURFACES + DURABLE_PROCESS_SURFACES)
        await self._report_durable_work(_DurableWork(), clock, committed=committed, channels=0)
        document["held"] = await self._report_held(state.identity, _Held(), clock, committed=committed)
        document.update(clock.document())
        document["surfaces_not_reached"] = []
        if document["surfaces_unconfirmed"]:
            document["returncode"] = EXIT_UNCONFIRMED_RUNS
        document["note"] = "no account existed for this identity; the refusal is recorded and a sign-in that would create one is refused" + self._surfaces_note(clock)
        state.finished = True

    async def _disable_finish(self, state: _Disabling) -> None:
        clock, committed, document, account = state.clock, state.committed, state.document, state.account
        assert account is not None
        # Looked at again once the runs and tasks are over: a request that
        # authenticated before the refusal may have made a schedule, a run
        # being cancelled may have queued a channel reply, and a task that
        # went terminal has a notification waiting.
        if await self._hold_again(state.identity, state.held, clock):
            await self._end_waiting(state.accounts, state.held, clock)
        await self._report_durable_work(state.work, clock, committed=committed, channels=state.channels)
        document["held"] = await self._report_held(state.identity, state.held, clock, committed=committed)
        sandboxes = clock.surfaces.get("sandboxes", {})
        if document["runs_unconfirmed"]:
            clock.not_stopped("running_work", ACTION_ENDED, document["runs_found"], unconfirmed=True, confirmed_by=CONFIRMED_BY_RUN_STATUS)
        elif sandboxes.get("stopped_after_ms") is not None:
            clock.stopped("running_work", ACTION_ENDED, document["runs_found"], at_ms=sandboxes["stopped_after_ms"], confirmed_by=CONFIRMED_BY_SANDBOX_GONE)
        else:
            clock.stopped("running_work", ACTION_ENDED, document["runs_found"], at_ms=state.runs_ended_at, confirmed_by=CONFIRMED_BY_RUN_STATUS)
        document["account"] = _account_document(await self._users.get_user_by_id(str(account.id)) or account)
        document.update(clock.document())
        document["surfaces_not_reached"] = sorted(name for name, entry in clock.surfaces.items() if entry.get("action") == ACTION_NOT_REACHED)
        if document["surfaces_unconfirmed"]:
            document["returncode"] = EXIT_UNCONFIRMED_RUNS
        document["note"] = self._run_note(
            document,
            done="sessions are refused at their next request; every run this identity had executing was cancelled and its stream ended with it; no new run starts",
            undone="sessions are refused at their next request and no new run starts, but the runs named in `runs_unconfirmed` had not reached a terminal status when the wait ran out; re-run this command to see whether they have since",
        )
        document["note"] += self._surfaces_note(clock)
        async with self._users.sessions() as session:
            document["work"] = (await account_work.standing(session, [str(account.id)])).get(str(account.id))
        if document["work"] is not None:
            document["note"] += "; what is left, such as the sandboxes, is recorded and ended by the server whenever it runs, without this command: `work` says how far that is"
        state.finished = True

    @staticmethod
    def _surfaces_note(clock: SurfaceClock) -> str:
        """What the unconfirmed process surfaces mean, saying only what the processes' record showed."""
        entries = {name: clock.surfaces[name] for name in clock.unconfirmed if name not in ("running_work", "subagent_batches", *HELD_SURFACES, *QUEUED_WORK_SURFACES)}
        note = ""
        if any(entry.get("processes_unconfirmed") for entry in entries.values()):
            note += (
                "; a Gateway process named under the surfaces in `surfaces_unconfirmed` had not recorded that it looked when the wait ran out, "
                "so what it holds for this identity is not confirmed ended; re-run this command to see whether it has since"
            )
        not_ended = [name for name, entry in entries.items() if entry.get("not_ended")]
        if not_ended:
            note += (
                f"; what {', '.join(not_ended)} counts under `not_ended` could not be confirmed ended -- it would not stop, or a Gateway keeps one whose owner it does not know, "
                "such as a sandbox it took over after a restart that carries no owner record (one started by an earlier release, or on a backend that records none), "
                "which its idle timeout ends; re-run this command to see whether it has since"
            )
        if any(name in OUTLIVE_THEIR_PROCESS and entry.get("processes") == 0 and not entry.get("processes_unconfirmed") and entry.get("action") != ACTION_NOT_REACHED for name, entry in entries.items()):
            note += "; no Gateway process is running to confirm the sandboxes stopped, and a sandbox outlives its Gateway; re-run this command once the Gateway is up"
        not_reached = [name for name, entry in entries.items() if entry.get("action") == ACTION_NOT_REACHED]
        if not_reached:
            note += (
                f"; {', '.join(not_reached)} is `not_reached` (listed under `surfaces_not_reached`): the processes named under it have no way to end it in this deployment "
                "(a sandbox provider that cannot stop an owner's sandboxes), so what a run left running there is not confirmed ended, and re-running this command will not change that"
            )
        return note + AccountsCommand._durable_work_note(clock)

    @staticmethod
    def _durable_work_note(clock: SurfaceClock) -> str:
        note = ""
        not_held = [name for name in HELD_SURFACES if name in clock.unconfirmed]
        if not_held:
            note += (
                f"; everything the refusal found is held, but the look for {' and '.join(not_held)} made since by a request it had let in could not be done (counted under `not_ended`): "
                "such a one may still run or route until this command is re-run"
            )
        not_ended = [name for name in QUEUED_WORK_SURFACES if name in clock.unconfirmed]
        if not_ended:
            note += f"; the work waiting to run under {', '.join(not_ended)} could not be ended and may run once the person is enabled again; re-run this command to try again"
        if "subagent_batches" in clock.unconfirmed:
            note += (
                "; subagent batch cancellation is recorded separately from execution stop: `not_ended` includes failed cancellations and "
                "claimed items whose cleanup is unconfirmed. This deployment has no durable worker-stop acknowledgement; "
                "re-running alone cannot confirm those items or any external effects have stopped"
            )
        return note

    async def _count_refused_at_next_use(self, accounts: list[User]) -> int:
        """The channel bindings of these accounts that could route a message when the refusal committed; a message is refused as it arrives."""
        ids = [str(covered.id) for covered in accounts]
        channels = 0
        if self._channel_connections is not None:
            for user_id in ids:
                channels += sum(1 for row in await self._channel_connections.list_connections(user_id) if row.get("status") != "revoked")
        return channels

    async def _hold_again(self, identity: tuple[str, str], held: _Held, clock: SurfaceClock) -> bool:
        """Hold what was made since the refusal; False once the person is on again, when nothing of theirs is touched any more."""
        try:
            found = await self._users.hold_again(*identity)
        except Exception as exc:  # noqa: BLE001 - what the refusal held stays held; this look is unconfirmed and a re-run repeats it
            logger.warning("Failed to look for what to hold for a turned-off identity: %s", exc)
            held.look_failed = True
            return True
        if found is None:
            return False
        held.connect_codes += found.connect_codes
        for surface, targets in (("schedules", found.schedules), ("channel_bindings", found.bindings)):
            if targets:
                held.at_ms[surface] = clock.now_ms()
        return True

    async def _end_waiting(self, accounts: list[User], held: _Held, clock: SurfaceClock) -> None:
        """End the work waiting to run for these accounts."""
        ids = [str(covered.id) for covered in accounts]
        now = datetime.now(UTC)
        if self._schedules is not None:
            try:
                now = await self._schedules.authority_now(fallback=now)
            except Exception as exc:  # noqa: BLE001 - only the times written would differ
                logger.warning("Failed to read the database's clock: %s", exc)
        changed: set[str] = set()
        for surface in self._queued_work_surfaces():
            try:
                ended, left = await self._end_queued_work(surface, ids, now=now) if ids else (0, 0)
            except Exception as exc:  # noqa: BLE001 - one queue that fails must not leave the others waiting
                logger.warning("Failed to end the %s waiting for a turned-off identity: %s", surface, exc)
                held.ended_failed.add(surface)
                continue
            held.ended_failed.discard(surface)
            held.ended[surface] += ended
            held.left[surface] = left
            if ended:
                changed.add(surface)
        looked_at = clock.now_ms()
        for surface in QUEUED_WORK_SURFACES:
            if surface in changed or surface not in held.at_ms:
                held.at_ms[surface] = looked_at

    def _queued_work_surfaces(self) -> tuple[str, ...]:
        """The waiting-work surfaces this command was given a store for.

        A surface it has no store for is not looked at, so it is not reported:
        an ``ended`` with a count of 0 would read as a confirmation that
        nothing was waiting there.
        """
        reachable = {"scheduled_occurrences": self._schedules, "channel_receipts": self._receipts}
        return tuple(surface for surface in QUEUED_WORK_SURFACES if reachable.get(surface) is not None)

    async def _end_queued_work(self, surface: str, user_ids: list[str], *, now: datetime) -> tuple[int, int]:
        """End what waits under ``surface`` to run for these accounts; returns how many ended, and how many a Gateway still has in hand."""
        if surface == "scheduled_occurrences":
            if self._schedules is None:
                return 0, 0
            waiting = await self._schedules.list_queued_occurrences(user_ids)
            # Read again after the list: one that was turned on meanwhile keeps what they start.
            if waiting and not await account_work.still_off(self._users.sessions, user_ids):
                return 0, 0
            ended = await account_work.end_occurrences(self._schedules, user_ids, now=now, occurrences=waiting)
            return ended, await self._schedules.count_launching_occurrences(user_ids)
        if self._receipts is None:
            return 0, 0
        ended = await self._receipts.end_for_owners(user_ids, outcome_code=CHANNEL_RECEIPT_OWNER_REFUSED)
        return ended, await self._receipts.count_claimed_for_owners(user_ids)

    async def _telegram_bots(self, bindings: set[tuple[str, str]]) -> int:
        """Of these (binding, owner) pairs, how many are managed Telegram bots.

        Read from the stored bindings, so a re-run prints the same number.
        """
        if self._channel_connections is None or not bindings:
            return 0
        rows: dict[str, dict[str, Any]] = {}
        for owner in {user_id for _, user_id in bindings}:
            rows.update({str(row["id"]): row for row in await self._channel_connections.list_connections(owner)})
        return sum(1 for target_id, _ in bindings if rows.get(target_id, {}).get("provider") == "telegram" and rows[target_id].get("bot_user_id"))

    async def _report_held(self, identity: tuple[str, str], held: _Held, clock: SurfaceClock, *, committed: int) -> dict[str, list[str]]:
        """Report the held and ended surfaces; returns the identity's whole hold record, by surface."""
        record = await self._users.list_holds(*identity)
        document = {surface: sorted(target_id for kind, target_id, _ in record if kind == held_kind) for surface, held_kind in HELD_SURFACES.items()}
        telegram_bots = await self._telegram_bots({(target_id, user_id) for kind, target_id, user_id in record if kind == HELD_SURFACES["channel_bindings"]})
        for surface in HELD_SURFACES:
            facts: dict[str, Any] = {"connect_codes_ended": held.connect_codes, "telegram_bots": telegram_bots} if surface == "channel_bindings" else {}
            if held.look_failed:
                # ``not_ended`` is 1 for whatever the failed look would have found.
                clock.not_stopped(surface, ACTION_HELD, len(document[surface]), unconfirmed=True, not_ended=1, **facts)
            else:
                clock.stopped(surface, ACTION_HELD, len(document[surface]), at_ms=held.at_ms.get(surface, committed), not_ended=0, **facts)
        for surface in self._queued_work_surfaces():
            # ``not_ended``: what a Gateway still had in hand at the last look,
            # whose own path ends it once it reads the refusal; a re-run sees.
            if surface in held.ended_failed or held.left[surface]:
                clock.not_stopped(surface, ACTION_ENDED, held.ended[surface], unconfirmed=True, not_ended=held.left[surface])
            else:
                clock.stopped(surface, ACTION_ENDED, held.ended[surface], at_ms=held.at_ms.get(surface, committed), not_ended=0)
        return document

    async def _end_durable_work(self, accounts: list[User], work: _DurableWork, clock: SurfaceClock) -> None:
        """Ask each active subagent batch of these accounts to stop; one already asked is asked again only if asking failed.

        The request is the one a person's own cancel makes, attributed to the
        deployer: it is applied to the batch's rows at once, and each Gateway
        stops the items it is executing at its next lease check. Cancelled
        rows do not confirm that execution or external effects have stopped.
        """
        from deerflow.persistence.subagent_batches.sql import BATCH_TERMINAL_STATUSES

        ids = [str(covered.id) for covered in accounts]
        if self._batches is not None:
            unconfirmed: set[str] = set()
            for user_id in ids:
                active = await self._batches.list_active_by_user(user_id)
                if active and not await account_work.still_off(self._users.sessions, [user_id]):
                    active = []
                for row in active:
                    batch_id = str(row["id"])
                    if batch_id in work.batches and batch_id not in work.failed:
                        continue
                    work.batches[batch_id] = user_id
                    try:
                        result = await account_work.cancel_job(self._batches, batch_id, user_id)
                    except Exception as exc:  # noqa: BLE001 - one batch that refuses must not hide the others
                        logger.warning("Failed to cancel subagent batch %s: %s", batch_id, exc)
                        work.failed.add(batch_id)
                        continue
                    work.failed.discard(batch_id)
                    # One that finished on its own before the cancel is ended too.
                    if result is not None and result.get("status") in BATCH_TERMINAL_STATUSES:
                        work.batches_ended.add(batch_id)
                        work.batches_stopped_ms = clock.now_ms()
                unconfirmed |= await self._batches.unconfirmed_cancelled_items(user_id)
            # The latest look: a worker may have confirmed since the one before.
            work.unconfirmed_items = unconfirmed

    async def _report_durable_work(self, work: _DurableWork, clock: SurfaceClock, *, committed: int, channels: int) -> None:
        # Reported only where the command was given a batch store: a surface it
        # does not look at is left out rather than reported as ended.
        if self._batches is not None:
            # The rows' cancel, and what the processes confirmed stopping of the
            # items they were executing (``_confirm_processes``): an executing item
            # reads the rows only at its next lease renewal.
            executions = clock.surfaces.pop("subagent_batches", None)
            batches_not_ended = set(work.batches) - work.batches_ended
            executions_confirmed = not batches_not_ended and (not work.unconfirmed_items if executions is None else "subagent_batches" not in clock.unconfirmed)
            if "subagent_batches" in clock.unconfirmed:
                clock.unconfirmed.remove("subagent_batches")
            process_facts = {key: executions[key] for key in ("processes", "processes_unconfirmed")} if executions is not None else {}
            process_facts.update(batches_terminal=len(work.batches_ended), execution_stop_confirmed=executions_confirmed)
            items_stopped = executions["count"] if executions is not None else 0
            not_ended = len(batches_not_ended) + (executions["not_ended"] if executions is not None else len(work.unconfirmed_items))
            if not_ended or not executions_confirmed:
                clock.not_stopped("subagent_batches", ACTION_ENDED, len(work.batches), unconfirmed=True, confirmed_by=CONFIRMED_BY_BATCH_STATUS, items_stopped=items_stopped, not_ended=not_ended, **process_facts)
            else:
                rows_ms = work.batches_stopped_ms if work.batches else committed
                at_ms = max(rows_ms, executions["stopped_after_ms"]) if executions is not None else rows_ms
                clock.stopped("subagent_batches", ACTION_ENDED, len(work.batches), at_ms=at_ms, confirmed_by=CONFIRMED_BY_BATCH_STATUS, items_stopped=items_stopped, not_ended=0, **process_facts)
        # A channel message would start a run for the person: refused as it arrives.
        clock.stopped("channel_ingress", ACTION_REFUSED_AT_NEXT_USE, channels, at_ms=committed)

    async def _await_processes(self, check: int | None, clock: SurfaceClock, *, until: float | None = None) -> _ProcessLook | None:
        """Wait until every live Gateway process has acted on ``check``, or the wait runs out.

        This process cannot see into a Gateway's memory; each Gateway looks
        for refused owners among what it holds and keeps, and records it. A
        process that stopped beating holds nothing any more and is not waited
        on; one that is beating but has not acted when the wait runs out is
        named (``_report_processes``).
        """
        if self._sweeps is None or check is None:
            return None
        deadline = until if until is not None else self._deadline if self._deadline is not None else time.monotonic() + max(0.0, self._wait_seconds)
        while True:
            live = await self._sweeps.live_processes(window_seconds=self._live_window)
            waiting = sorted(process.process_id for process in live if process.checked_through < check)
            if not waiting or time.monotonic() >= deadline:
                return _ProcessLook(check=check, live=live, waiting=waiting, confirmed_at_ms=clock.now_ms())
            await asyncio.sleep(SWEEP_WAIT_POLL_SECONDS)

    async def _report_processes(self, look: _ProcessLook | None, since_check: int | None, accounts: list[User], clock: SurfaceClock, surfaces: tuple[str, ...]) -> None:
        """Report what the processes ended of ``surfaces`` for these accounts since ``since_check``, as of ``look``.

        A surface is unconfirmed rather than assumed ended when a live process
        had not acted on the look's check, when a process tried to end it and
        could not (``not_ended``), and when one has no way to end it at all
        (``not_reached``).
        """
        if look is None or since_check is None:
            return
        live, waiting, check = look.live, look.waiting, look.check
        counts = dict.fromkeys(surfaces, 0)
        not_ended = dict.fromkeys(surfaces, 0)
        # ``ANY_OWNER`` rows are what a process could not attribute -- a
        # subsystem that failed outright, or a sandbox it adopted without
        # learning whose -- and so may be this identity's.
        owners = [str(covered.id) for covered in accounts] + ([ANY_OWNER] if accounts else [])
        for ending in await self._sweeps.endings_for(owners, since_check=since_check):
            if ending.surface in counts:
                counts[ending.surface] += ending.count
                # Each look tries again what an earlier one could not end, so
                # what is still there is what the looks on ``check`` could not.
                if ending.check_id >= check:
                    not_ended[ending.surface] += ending.failed
        for surface in surfaces:
            # Nothing can be kept for an identity with no account, reachable or not.
            unreached = sorted(process.process_id for process in live if surface in process.unreached) if accounts else []
            # ``processes``: the live processes that confirmed; ``processes_unconfirmed``:
            # the live ones that had not when the wait ran out, whose count is not in ``count``.
            facts = {
                "confirmed_by": CONFIRMED_BY_GATEWAY_RECORD,
                "processes": len(live) - len(waiting),
                "processes_unconfirmed": waiting,
                "processes_unreached": unreached,
                "not_ended": not_ended[surface],
            }
            unvouched = surface in OUTLIVE_THEIR_PROCESS and not live and bool(accounts)
            if unreached:
                clock.not_stopped(surface, ACTION_NOT_REACHED, counts[surface], unconfirmed=True, **facts)
            elif waiting or not_ended[surface] or unvouched:
                clock.not_stopped(surface, ACTION_ENDED, counts[surface], unconfirmed=True, **facts)
            else:
                clock.stopped(surface, ACTION_ENDED, counts[surface], at_ms=look.confirmed_at_ms, **facts)

    async def enable(self, identity: tuple[str, str], account: User | None, *, restore_held: bool = False) -> dict[str, Any]:
        """Withdraw the refusal. What ``disable`` held stays off unless ``restore_held``, and every ``enable`` discards the record of it.

        A plain ``enable`` discards the record and withdraws the refusal in
        one transaction, after checking every covered account for release.
        With ``restore_held`` the refusal goes first
        and each held target leaves the record once it is settled, so a
        re-run finishes a restore that was stopped.
        """
        issuer, subject = identity
        record = await self._users.list_holds(issuer, subject)
        try:
            withdrawn = await self._users.enable_identity(
                issuer, subject, actor=account_acts.OPERATOR, account_id=str(account.id) if account is not None else None, discard_holds=not restore_held, restore_held=restore_held, holder=uuid4().hex
            )
        except ReleasedAccount as exc:
            return {"command": "enable", "error": "released", "id": exc.account_id, "returncode": 1}
        if self._sweeps is not None:
            # So each Gateway takes the person off its refused list now,
            # rather than cut what they open for up to its periodic look.
            await self._sweeps.request_check()
        held = {surface: sorted(target_id for kind, target_id, _ in record if kind == held_kind) for surface, held_kind in HELD_SURFACES.items()}
        restored: dict[str, Any] = {surface: [] for surface in HELD_SURFACES}
        stayed_off: list[dict[str, str]] = []
        if restore_held:
            async with account_work.tended(self._users.sessions, withdrawn.work):
                outcomes = await account_work.restore(self._users, self._schedules, self._channel_connections, identity, record)
                for claim in withdrawn.work:
                    failures = sum(outcome == "restore_failed" for (_, _, user_id), outcome in outcomes if user_id == claim.account_id)
                    await account_work.report(self._users.sessions, claim, [account_work.Open("restores", failures)])
            for (kind, target_id, _), outcome in outcomes:
                surface = _surface_of(kind)
                if outcome == "restored":
                    restored[surface].append(target_id)
                else:
                    stayed_off.append({"surface": surface, "id": target_id, "reason": outcome})
            restored = {surface: sorted(ids) for surface, ids in restored.items()}
        owners = {target_id: user_id for kind, target_id, user_id in record if kind == HELD_SURFACES["channel_bindings"]}
        restored["telegram_bots"] = await self._telegram_bots({(target_id, owners[target_id]) for target_id in restored["channel_bindings"]})
        refreshed = await self._users.get_user_by_id(str(account.id)) if account is not None else None
        failed = [entry for entry in stayed_off if entry["reason"] == "restore_failed"]
        document: dict[str, Any] = {
            "command": "enable",
            "identity": {"issuer": issuer, "subject": subject},
            "verdict": "enabled" if withdrawn else "already_enabled",
            "account": _account_document(refreshed) if refreshed is not None else None,
            "synths": {"owner_again": withdrawn.owner_again},
            # The person's own connections, switched on again for synths.
            "synth_connections": {"returned": withdrawn.grants_again},
            "restore_held": restore_held,
            "held": held,
            "restored": restored,
            "stayed_off": stayed_off,
            # A restore that could not turn something back on is unconfirmed,
            # as in ``disable``: named here, and the exit status is 2.
            "surfaces_unconfirmed": sorted({entry["surface"] for entry in failed}),
            "returncode": EXIT_UNCONFIRMED_RUNS if failed else 0,
            "note": "the person may sign in again; sessions ended and tokens revoked by disable stay ended and revoked; work that was waiting to run for them when they were turned off was ended and does not run",
        }
        if restore_held:
            document["note"] += (
                "; what the disable held is on again, each schedule at its next occurrence from now, except what is named under `stayed_off`: "
                "a `once` schedule whose time passed during the hold (`time_passed`) stays paused, and one changed or removed since (`changed_since`, `gone`) is left as it is"
            )
            if any(entry["reason"] == "turned_off_again" for entry in stayed_off):
                document["note"] += "; the ones whose reason is `turned_off_again` met a new refusal and are still recorded for it"
            if failed:
                document["note"] += "; the ones whose reason is `restore_failed` could not be turned back on and are still recorded; a running Gateway tries them again by itself, or re-run this command with --restore-held to try them now"
            if not record:
                document["note"] += "; no hold was recorded for this identity: its disable held nothing, or an enable without --restore-held has discarded the record since (`list` shows every record still held)"
        elif any(held.values()):
            document["note"] += (
                "; the schedules and channel bindings named under `held` stay off until their owner turns them on again "
                "(resuming a schedule, or connecting the channel again), and the record of them is discarded, so a later --restore-held cannot turn them on"
            )
        return document

    @staticmethod
    async def _purge_released_search_rows(session, account_id, synth_ids):
        """The offline command and the Gateway serialize on the seat and on the rows of the deleted synths."""
        from sqlalchemy import column, delete, inspect, or_, select, table

        from deerflow.persistence.agent_instances.model import AgentConversationRow
        from deerflow.persistence.thread_meta.model import ThreadMetaRow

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

    def _remove_released_connections(self, db, account_id):
        """Borrow the account writer. Only cancellable plaintext leaves this transaction."""
        from sqlalchemy import delete, select

        from app.connections.accounts import cancellation_for
        from deerflow.persistence.service_connections.model import ServiceConnectionRow, ServiceSignInRow
        from deerflow.persistence.service_connections.sql import released_sign_ins

        owned = select(ServiceConnectionRow).where(ServiceConnectionRow.scope == "personal", ServiceConnectionRow.owner_user_id == account_id).order_by(ServiceConnectionRow.id).with_for_update()
        rows = db.scalars(owned).all()
        cancellations = []
        for row in rows:
            if self._connection_service is not None:
                cancellation = cancellation_for(self._connection_service, row, db)
                if cancellation:
                    cancellations.append(cancellation)
            db.delete(row)
        db.execute(delete(ServiceSignInRow).where(released_sign_ins(account_id)))
        return len(rows), cancellations

    async def release_seat(self, identity, account):
        """Retain account rows; host cleanup empties the marked Space in a later pass."""
        from sqlalchemy import delete, or_, select

        from app.gateway.storage_spaces import serialize_role_assignment
        from deerflow.agent_instances import ownership
        from deerflow.agent_instances.contract import PRIVATE
        from deerflow.features.resources import StorageFeatureLinkRow
        from deerflow.persistence.agent_instances.model import AgentInstanceGrantRow, AgentInstanceRow
        from deerflow.persistence.spaces.files import SpaceBackingRow
        from deerflow.persistence.spaces.model import SpaceRow
        from deerflow.persistence.user.access import DisabledIdentityRow
        from deerflow.persistence.user.model import UserPreferenceRow, UserRow
        from deerflow.persistence.user.preferences import FIRST_SYNTH_OFFER_ANSWERED
        from deerflow.spaces.contract import PrincipalRef, SpaceConflict
        from deerflow.spaces.recovery import SpaceRecovery
        from deerflow.spaces.service import SpaceFiles

        if account is None:
            raise CommandError("release-seat requires an existing account")
        account_id = str(account.id)
        slot = None
        counts = {}
        async with self._users._sf() as session, session.begin():
            if session.get_bind().dialect.name == "postgresql":
                await SpaceFiles._serialize_allocation(session)
            await self._users.serialize_accounts(session)
            await serialize_role_assignment(session)
            await self._users._hold_identity(session, *identity)
            disabled = await session.get(DisabledIdentityRow, identity, with_for_update=True)
            # The person's key and the Spaces come before the account's row, as
            # whoever changes a synth or assigns a Space takes them.
            await ownership.hold_people(session, [account_id])
            leaving = AgentInstanceRow.status != "deleted", or_(AgentInstanceRow.sharing == PRIVATE, AgentInstanceRow.status == "provisioning")
            homes = set(await session.scalars(select(AgentInstanceRow.home_id).where(AgentInstanceRow.owner_id == account_id, AgentInstanceRow.home_id.is_not(None), *leaving)))
            company = await session.get(StorageFeatureLinkRow, ("hm.company-space", "company"))
            user = await session.get(StorageFeatureLinkRow, ("hm.user-space", "human:" + account_id))
            parents = {}
            for identifier in sorted({link.space_id for link in (company, user) if link is not None} | homes):
                parents[identifier] = (await session.execute(select(SpaceRow).where(SpaceRow.id == identifier).with_for_update())).scalar_one_or_none()
            current = await session.get(UserRow, account_id, with_for_update=True)
            if current is None:
                raise CommandError("release-seat requires an existing account")
            if not any(row.id == account_id for row in await self._users._covered_rows(session, *identity)):
                raise CommandError("The selected account no longer belongs to this identity")
            if disabled is None:
                return {"command": "release-seat", "error": "not_disabled", "id": account_id, "returncode": 1}
            if current.released_at is None and not self._allow_no_administrator:
                try:
                    await account_rules.refuse_last_release(session, current)
                except account_rules.LastAdministrator:
                    raise LastAdministratorStays() from None
            synths = await ownership.lock_synths_of(session, account_id)
            owned = [row for row in synths if row.owner_id == account_id]
            # A private synth leaves with its owner, and nobody else finishes creating
            # one. A shared synth stays with the people it is shared with.
            deleted = [row for row in owned if ownership.leaves_with_owner(row)]
            gone = [row.id for row in owned if row in deleted or row.status == "deleted"]
            if not {row.home_id for row in deleted} <= {*parents, None}:
                raise SpaceConflict("The synths of this account changed during seat release")
            space = parents.get(user.space_id) if user is not None else None
            if user is not None and (
                space is None
                or (space.mode, space.custody_kind, space.custodian_kind, space.custodian_id, space.feature_namespace, space.feature_controller, space.feature_metadata_version)
                != ("native", "personal", "human", account_id, None, None, None)
            ):
                raise SpaceConflict("Release requires the exact owned user Space")
            if space is not None:
                backing = await session.get(SpaceBackingRow, space.backing_handle)
                slot = backing.slot_id if backing is not None else None
            now = datetime.now(UTC)
            current.display_name = None
            current.display_name_search = None
            await session.execute(delete(UserPreferenceRow).where(UserPreferenceRow.user_id == account_id, UserPreferenceRow.key == FIRST_SYNTH_OFFER_ANSWERED))
            if current.released_at is None:
                current.released_at = now
                if current.email_released_from is None:
                    current.email_released_from = current.email
                current.email = released_email_for(account_id)
                account_acts.record(session, account_acts.DELETED, actor=account_acts.OPERATOR, account_id=account_id, identity=identity, at=now)
                if space is not None:
                    space.status = "deleted"
                    SpaceRecovery._advance(session, space, PrincipalRef("human", account_id), "delete", {"retained_backups": False, "retained_binding": True, "by": "host", "cause": "seat-released"})
            await ownership.forget(session, [row.id for row in deleted])
            for synth in deleted:
                if synth.home_id is None:
                    if synth.status != "provisioning":
                        raise SpaceConflict("Only an unfinished creation may have no Space")
                    grants = (await session.scalars(select(AgentInstanceGrantRow).where(AgentInstanceGrantRow.instance_id == synth.id))).all()
                    for grant in grants:
                        await session.delete(grant)
                    await session.flush()
                    await session.delete(synth)
                    continue
                home = parents[synth.home_id]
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
                    home.status = "deleted"
                    SpaceRecovery._advance(session, home, PrincipalRef("human", account_id), "delete", {"retained_backups": False, "retained_binding": True, "by": "host", "cause": "seat-released"})
            counts["synths"] = {
                "deleted": len(deleted),
                "ownerless_final": await ownership.seat_released(session, synths, account_id, now=now),
                "sharing_removed": await ownership.remove_sharing(session, account_id),
            }
            await session.flush()
            # The Gateway's next pass deletes them; nobody can read them any more.
            counts["conversations"] = {"to_delete": await ownership.conversations_left_empty(session, account_id)}
            await self._purge_released_search_rows(session, account_id, gone)
            deleted_connections, cancellations = await session.run_sync(self._remove_released_connections, account_id)
            await account_holds.forget(session, account_id)
            claims = await account_work.begin(session, [account_id], account_work.DELETING, holder=uuid4().hex)
        # Cancellation cannot interfere with the account transaction or cancel
        # a credential when an unrelated release step rolls back.
        cancelled = 0
        if cancellations:
            from app.connections.accounts import cancel_access

            results = await asyncio.gather(*(cancel_access(item) for item in cancellations), return_exceptions=True)
            cancelled = sum(result is True for result in results)
        counts["connections"] = {"deleted": deleted_connections, "cancelled": cancelled}
        # A retry still reaches unfinished work cleanup after the durable release.
        released = {"command": "release-seat", "released": account_id, **counts, "space": slot}
        try:
            refreshed = await self._users.get_user_by_id(account_id)
            async with account_work.tended(self._users.sessions, claims):
                cleanup = await self.end_sessions(identity, refreshed, end_running_work=True)
        except Exception as exc:
            logger.warning("Account %s is released; cleanup is unconfirmed (%s)", account_id, type(exc).__name__)
            return {**released, "cleanup_pending": True, "error": "cleanup_unconfirmed", "returncode": EXIT_UNCONFIRMED_RUNS}
        return {**cleanup, **released, "cleanup_pending": bool(cleanup.get("returncode"))}

    async def end_sessions(self, identity: tuple[str, str], account: User | None, *, end_running_work: bool = False) -> dict[str, Any]:
        """End an account's sessions, and its running work only when asked.

        The default leaves a run alone on purpose. This form is what a demoted
        administrator gets, and demoting someone is not removing them: their
        work is still theirs to finish, at the role the next sign-in reads.
        ``--end-running-work`` is for the deployer who means the other thing.
        """
        issuer, subject = identity
        if account is None:
            raise CommandError(f"no account exists for subject {subject!r} at issuer {issuer!r}; there are no sessions to end")
        await self._users.end_sessions(str(account.id))
        document: dict[str, Any] = {
            "command": "end-sessions",
            "identity": {"issuer": issuer, "subject": subject},
            "verdict": "sessions_ended",
            "account": _account_document(account),
            "sessions_ended": True,
            "tokens_revoked": 0,
            "note": "every open session is refused at its next request; personal access tokens are untouched; a run already executing keeps going (pass --end-running-work to cancel it); the next sign-in re-reads the claim",
        }
        if not end_running_work:
            # The keys are present either way, zeroed, so one script can read
            # this document without knowing which form produced it.
            document.update({"runs_found": 0, "runs_cancelled": 0, "runs_finished_first": [], "runs_unconfirmed": [], "returncode": 0})
            return document
        [runs] = await self._end_running_work([[account]])
        if isinstance(runs, Exception):
            raise runs
        document.update(runs.facts)
        document["note"] = self._run_note(
            document,
            done="every open session is refused at its next request; every run this account had executing was cancelled; personal access tokens are untouched and the next sign-in re-reads the claim",
            undone="every open session is refused at its next request, but the runs named in `runs_unconfirmed` had not reached a terminal status when the wait ran out; re-run this command to see whether they have since",
        )
        return document

    async def new_link(self, **selector: str | None) -> dict[str, Any]:
        """End the password, the sessions and the access tokens of a password account, and give the link to choose another.

        The same as "New link" on the page, by the operator; the only copy of
        the key is in this document. The date is the one in UTC.
        """
        from app.gateway.auth import password_links
        from app.gateway.auth.local_accounts import AddAccountRefused, refuse_unless_local_passwords

        try:
            await asyncio.to_thread(refuse_unless_local_passwords)
            identity, account = await self._resolve(**selector, allow_local=True)
            if account is None:
                raise CommandError("no account has this identity")
            async with self._users.sessions() as session:
                made = await password_links.make(session, str(account.id), kind=password_links.NEW, actor=account_acts.OPERATOR, today=datetime.now(UTC).date())
                await session.commit()
        except AddAccountRefused:
            raise CommandError("only the company account signs people in here, so nobody has a password to choose") from None
        except password_links.LinkRefused as refused:
            raise CommandError(f"no link was made and nothing changed: {refused}") from None
        except SQLAlchemyError as failed:
            # Never the error itself: it holds what was to be stored.
            raise CommandError(f"the link could not be stored ({type(failed).__name__}); run this again, a second link ends the first") from None
        return {
            "command": NEW_LINK,
            "identity": {"kind": "local", "id": identity[1], "email": account.email},
            "path": f"/start#{made.key}",
            "last_day": made.last_day.isoformat(),
            "instead_of_another": made.instead_of_another,
            "note": "put the address of the installation before the path and give it to this person only; the key is stored nowhere and shown only here. The password, the sessions and the access tokens of before have ended",
            "returncode": 0,
        }

    async def make_administrator(self, **selector: str | None) -> dict[str, Any]:
        """Give the role with the operator as its maker, as a source of its own beside the company's list."""
        from app.gateway.auth import administrators

        identity, account = await self._resolve(**selector, allow_local=True)
        if account is None:
            raise CommandError("no account has this identity")
        try:
            async with self._users.sessions() as session:
                made = await administrators.make_by_operator(session, str(account.id))
                await session.commit()
        except administrators.AdministratorRefused as refused:
            raise CommandError(f"nothing changed: {NOT_MADE[refused.code]}") from None
        except SQLAlchemyError as failed:
            raise CommandError(f"it could not be stored ({type(failed).__name__}); run this again, what is done already is not done twice") from None
        note = "it holds at once; "
        if made.listed:
            note += "the administrators' list names this person too, and until it stops nobody here can end it"
        else:
            note += "administrators here can end it, the administrators' list can't"
        if made.link_waits:
            note += "; the link made for this person still works, and they get in with it"
        elif made.needs_link:
            note += "; " + ("the link that waited for this person has ended" if made.link_ended else "this person has no password") + ": run accounts new-link for them now, nothing else lets them in"
        return {
            "command": MAKE_ADMINISTRATOR,
            "identity": {"kind": "local", "id": identity[1], "email": account.email} if identity[0] == LOCAL_ACCOUNT_ISSUER else {"issuer": identity[0], "subject": identity[1]},
            "verdict": "made" if made.changed else "already",
            "changed": made.changed,
            "link_ended": made.link_ended,
            "account": _account_document(await self._users.get_user_by_id(str(account.id)) or account),
            "note": note,
            "returncode": 0,
        }

    async def _administrator_sources(self, users: list[User]) -> dict[str, list[dict[str, Any]]]:
        """Where each administrator's role comes from, and since when."""
        ways = await asyncio.to_thread(account_rules.sign_in_ways)
        async with self._users.sessions() as session:
            recorded: dict[str, dict[str, AdministratorSourceRow]] = {}
            for row in await session.scalars(select(AdministratorSourceRow)):
                recorded.setdefault(row.account_id, {})[row.source] = row

        def since(row: AdministratorSourceRow | None) -> str | None:
            # SQLite gives times back without their zone.
            return _iso(row.at.replace(tzinfo=UTC) if row.at.tzinfo is None else row.at) if row is not None and row.at is not None else None

        def of(user: User) -> list[dict[str, Any]]:
            rows = recorded.get(str(user.id), {})
            if user.system_role == "admin" and ways.claim_decides(user):
                return [{"source": "claim", "by": None, "at": since(rows.get(PROVIDER))}]
            found = [(source, rows.get(source)) for source in sorted(account_rules.sources_now(user, rows, ways))]
            return [{"source": source, "by": {"kind": row.by_kind, "id": row.by_id} if row and row.by_kind else None, "at": since(row)} for source, row in found]

        return {str(user.id): of(user) for user in users}

    async def limit_role(self, identity: tuple[str, str], *, role: str, end_running_work: bool = False, clock: SurfaceClock | None = None) -> dict[str, Any]:
        """Hold the identity at ``role`` on every account it has here, now and at every later sign-in."""
        if role not in LIMIT_ROLES:
            raise CommandError(f"a role limit holds a person below administrator; --role must be one of: {', '.join(LIMIT_ROLES)}")
        [outcome] = await self._limit_many([(identity, clock or SurfaceClock())], role=role, end_running_work=end_running_work)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    async def _limit_many(self, items: list[tuple[tuple[str, str], SurfaceClock]], *, role: str, end_running_work: bool) -> list[dict[str, Any] | Exception]:
        """Limit each identity, then end the running work above the limit for all of them with one wait; returns each document, or what stopped it."""
        states = [_Limiting(identity, clock) for identity, clock in items]
        await _each(states, lambda state: self._limit_one(state, role))
        limited = [state for state in states if state.failure is None]
        # Only work that still carries a role above the limit: whatever the
        # person starts afterwards runs at the limited role and is theirs to
        # finish, however often the deployer re-applies the limit.
        running = {"role_read_by": list(self._role_readers), "role_above": role}
        if end_running_work:
            try:
                ended = await self._end_running_work([state.accounts for state in limited], above=role)
            except Exception as exc:  # noqa: BLE001 - every limit has committed, so each identity's entry must still say how far it got
                logger.warning("Stopped ending the running work of %d identities: %s", len(limited), exc)
                ended = [exc] * len(limited)
            for state, result in zip(limited, ended, strict=True):
                if isinstance(result, Exception):
                    state.failure = result
                    continue
                runs = state.runs = result.facts
                if runs["runs_unconfirmed"]:
                    state.clock.not_stopped("running_work", ACTION_ENDED, runs["runs_found"], unconfirmed=True, confirmed_by=CONFIRMED_BY_RUN_STATUS, **running)
                else:
                    state.clock.stopped("running_work", ACTION_ENDED, runs["runs_found"], confirmed_by=CONFIRMED_BY_RUN_STATUS, **running)
        else:

            async def left_alone(state: _Limiting) -> None:
                state.runs = {"runs_found": 0, "runs_cancelled": 0, "runs_finished_first": [], "runs_unconfirmed": [], "returncode": 0}
                state.clock.not_stopped("running_work", ACTION_LEFT_ALONE, len(await self._active_runs(state.accounts, above=role)), unconfirmed=False, **running)

            await _each(limited, left_alone)

        async def finish(state: _Limiting) -> None:
            issuer, subject = state.identity
            document: dict[str, Any] = {
                "command": "limit-role",
                "identity": {"issuer": issuer, "subject": subject},
                "role": role,
                "verdict": "limited" if state.recorded else "already_limited",
                "changed": state.changed,
                "accounts": [_account_document(await self._users.get_user_by_id(str(account.id)) or account) for account in state.accounts],
                **state.runs,
                **state.clock.document(),
            }
            if document["surfaces_unconfirmed"]:
                document["returncode"] = EXIT_UNCONFIRMED_RUNS
            document["note"] = self._limit_note(document, end_running_work=end_running_work)
            state.document = document

        await _each(limited, finish)
        return [state.failure if state.failure is not None else state.document for state in states]

    async def _limit_one(self, state: _Limiting, role: str) -> None:
        """Record the limit and lower the stored role in one transaction, ending the sessions there, and say what that did."""
        issuer, subject = state.identity
        clock = state.clock
        try:
            recorded, lowered, ended = await self._users.limit_role(issuer, subject, role, allow_no_administrator=self._allow_no_administrator)
        except account_rules.LastAdministrator:
            raise LastAdministratorStays() from None
        committed = clock.now_ms()
        # Read after the write: a first sign-in racing the command may have
        # created an account in between, and it is covered like any other.
        accounts = await self._users.list_users_by_identity(issuer, subject)
        changed = recorded or lowered > 0
        at_next_use = ACTION_LIMITED_AT_NEXT_USE if changed else ACTION_ALREADY_LIMITED
        clock.stopped("stored_role", ACTION_LOWERED if changed else ACTION_ALREADY_LIMITED, lowered, at_ms=committed)
        clock.stopped("sign_in", at_next_use, len(accounts), at_ms=committed)
        clock.stopped("personal_access_tokens", at_next_use, await self._count_live_tokens(accounts), at_ms=committed)
        clock.stopped("internal_launches", at_next_use, sum([await self._count_schedules(account) for account in accounts]), at_ms=committed)
        # Ended as ``end-sessions`` ends them, so a page that cached the old
        # role signs in again, and in the limit's own transaction, so a
        # command that dies after the commit leaves none open -- but only when
        # something changed: the deployer re-applies its record every pass,
        # and a person whose limit already held must not be signed out every
        # time it does.
        if changed:
            clock.stopped("sessions", ACTION_ENDED, ended, at_ms=committed)
        else:
            clock.stopped("sessions", ACTION_ALREADY_LIMITED, len(accounts), at_ms=committed)
        state.recorded, state.changed, state.accounts = recorded, changed, accounts

    def _limit_note(self, document: dict[str, Any], *, end_running_work: bool) -> str:
        if not document["accounts"]:
            return "no account exists for this identity yet; the limit is recorded and the account a sign-in creates holds this role"
        note = "the role reads the limit at every request; personal access tokens keep working at the limited role; a sign-in whose claim says more stores the limit"
        note += "; sessions that held the old role sign in again" if document["changed"] else "; nothing had changed since the limit was set, so no session was ended"
        if end_running_work:
            return self._run_note(
                document,
                done=note + "; every run these accounts had executing with a role above the limit was cancelled",
                undone=note + "; the runs named in `runs_unconfirmed` had not reached a terminal status when the wait ran out; re-run this command to see whether they have since",
            )
        readers = document["surfaces"]["running_work"]["role_read_by"]
        if readers:
            return note + f"; a run already executing keeps the role it started with, and this deployment reads a run's role ({', '.join(readers)}): pass --end-running-work to cancel it"
        return note + "; a run already executing keeps the role it started with, which nothing in this deployment reads (pass --end-running-work to cancel it anyway)"

    async def lift_role_limit(self, identity: tuple[str, str], *, clock: SurfaceClock | None = None) -> dict[str, Any]:
        """Withdraw the limit. Nothing changes until a sign-in reads the role again."""
        clock = clock or SurfaceClock()
        issuer, subject = identity
        lifted = await self._users.lift_role_limit(issuer, subject)
        committed = clock.now_ms()
        accounts = await self._users.list_users_by_identity(issuer, subject)
        if lifted:
            clock.stopped("role_limit", ACTION_LIFTED, len(accounts), at_ms=committed)
        return {
            "command": "lift-role-limit",
            "identity": {"issuer": issuer, "subject": subject},
            "verdict": "lifted" if lifted else "no_limit",
            "changed": lifted,
            "accounts": [_account_document(account) for account in accounts],
            "note": self._lift_note() if lifted else "no role limit was held for this identity",
            "returncode": 0,
            **clock.document(),
        }

    @staticmethod
    def _lift_note() -> str:
        stays = "the stored role stays where the limit held it until a sign-in reads the role again: the next sign-in, "
        if people_page.ADMINISTRATORS_READY:
            return stays + "from the claim or from the administrators' list; whom an administrator here had made one has to be made one again"
        return stays + "where roles follow the claim; where they come from the administrators' list, only a sign-in that changes the account's address"

    @staticmethod
    def _run_note(document: dict[str, Any], *, done: str, undone: str) -> str:
        """One sentence about the runs, saying only what the rows showed.

        Deliberately not a diagnosis: a run still unwinding a cancelled tool
        call and a Gateway that is not answering produce the same unconfirmed
        row from here, and telling an operator to restart a healthy Gateway
        would take every other person's work down with it.
        """
        note = undone if document["runs_unconfirmed"] else done
        if document["runs_finished_first"]:
            note += "; the runs named in `runs_finished_first` completed on their own before the cancellation reached them, so their results were delivered"
        return note

    async def release_email(self, identity: tuple[str, str], account: User | None) -> dict[str, Any]:
        """Give up the address of an account that is turned off, so a person may hold it again.

        Only an account nobody can use any more: while a person can still
        sign in, their address is theirs. The account keeps its subject, its
        issuer, its role, its turned-off state and everything it holds.
        """
        issuer, subject = identity
        if account is None:
            raise CommandError(f"no account exists for subject {subject!r} at issuer {issuer!r}; there is no address to release")
        if account.disabled_at is None:
            raise CommandError(f"the account of subject {subject!r} at issuer {issuer!r} is not turned off; releasing an address is for an account nobody can use any more, so turn it off first with `disable`")
        released = await self._users.release_email(str(account.id), replacement=released_email_for(str(account.id)))
        refreshed = await self._users.get_user_by_id(str(account.id)) or account
        if released is None:
            return {
                "command": "release-email",
                "identity": {"issuer": issuer, "subject": subject},
                "verdict": "already_released",
                "released": refreshed.email_released_from,
                "account": _account_document(refreshed),
                "note": f"this account gave up its address already; {'the address it held is in `released`' if refreshed.email_released_from else 'which one is no longer recorded'}",
            }
        return {
            "command": "release-email",
            "identity": {"issuer": issuer, "subject": subject},
            "verdict": "released",
            "released": released,
            "account": _account_document(refreshed),
            "note": "a sign-in carrying that address may now create a new account for its own subject; this account keeps its subject, its role, its turned-off state and everything it holds",
        }

    # ── What disable reaches beyond the row ──────────────────────────────

    async def _end_running_work(self, groups: list[list[User]], *, above: str | None = None, relook: bool = False, until: float | None = None) -> list[_RunsEnded | Exception]:
        """Cancel every run each group of accounts has executing, then wait once for them all to stop, until ``until`` at the latest; returns one result per group, or what stopped it.

        The cancellation is the durable request a person's own cancel makes,
        so the owning worker applies it through its normal abort and terminal
        handling -- the same path, whichever worker owns the run. This process
        holds the database and nothing else; it cannot reach into a worker,
        and it must not pretend a write is a stopped run.

        It takes every account the refusal covers, not just the one the
        deployer named. The refusal is keyed by the identity, so a subject with
        an account under each of two configured providers is refused on both;
        leaving one of those accounts' runs writing files would be the same
        defect this exists to close, one account over.

        So it waits and then says what it saw. A run that did not reach a
        terminal status inside the bound is named, not rounded down: an
        operator told "cancelled" while a sandbox command is still writing
        files has been told the wrong thing. A run that reached ``success``
        before the cancellation landed is named too, under
        ``runs_finished_first`` -- it stopped, but it also delivered its result
        into a thread after the person was removed, which the operator should
        hear rather than read as one more run cancelled.

        ``above`` narrows it to runs whose sealed role is above that role, or
        unknown: what a role limit ends is work still carrying the role it
        took away, not work the person started since.

        A request that authenticated just before a refusal or a limit
        committed can still insert a run after the first look. Nothing
        admitted after the commit can -- a refused owner's run is refused as
        it starts, and a limited one runs at the limit -- so one more look
        once the wait is over finds what arrived meanwhile and nothing the
        person started since. A later pass finds anything slower. ``relook``
        asks for that look; ``above`` implies it.

        A group is one identity's accounts. Every group's runs are asked to
        stop before any wait, and the waits are shared, so many identities
        cost one wait, not one each.
        """
        # Listed one identity at a time: a fault reading one identity's runs
        # is that identity's failure, and the others' runs are still asked to stop.
        found: list[dict[str, str] | Exception] = []
        listed_at: list[float] = []
        for accounts in groups:
            try:
                found.append({str(row["run_id"]): user_id for user_id, row in await self._active_runs(accounts, above=above, of_refused=relook)})
            except Exception as exc:  # noqa: BLE001 - one identity's fault must not stop the others
                found.append(exc)
            listed_at.append(time.monotonic())
        terminal: dict[str, tuple[str, float]] = {}
        if any(isinstance(owners, dict) and owners for owners in found):
            terminal = await self._cancel_and_wait({run_id: user_id for owners in found if isinstance(owners, dict) for run_id, user_id in owners.items()}, until=until)
            if above is not None or relook:
                # Every identity is looked at again, not only one that had
                # runs: the wait is its too, and a late run arrives during it.
                late: list[dict[str, str]] = []
                for index, (accounts, owners) in enumerate(zip(groups, found, strict=True)):
                    arrived: dict[str, str] = {}
                    if isinstance(owners, dict):
                        try:
                            arrived = {str(row["run_id"]): user_id for user_id, row in await self._active_runs(accounts, above=above, of_refused=relook) if str(row["run_id"]) not in owners}
                        except Exception as exc:  # noqa: BLE001 - as above
                            found[index] = exc
                    late.append(arrived)
                if any(late):
                    terminal.update(await self._cancel_and_wait({run_id: user_id for arrived in late for run_id, user_id in arrived.items()}, until=until))
                    for owners, arrived in zip(found, late, strict=True):
                        if isinstance(owners, dict):
                            owners.update(arrived)
        results: list[_RunsEnded | Exception] = []
        for owners, at in zip(found, listed_at, strict=True):
            if isinstance(owners, Exception):
                results.append(owners)
                continue
            stopped = {run_id: terminal[run_id] for run_id in owners if run_id in terminal}
            finished_first = sorted(run_id for run_id, (status, _) in stopped.items() if status == "success")
            unconfirmed = sorted(set(owners) - set(stopped))
            facts = {
                "runs_found": len(owners),
                "runs_cancelled": len(stopped) - len(finished_first),
                "runs_finished_first": finished_first,
                "runs_unconfirmed": unconfirmed,
                "returncode": EXIT_UNCONFIRMED_RUNS if unconfirmed else 0,
            }
            results.append(_RunsEnded(facts=facts, ended_at=max([at, *(seen for _, seen in stopped.values())])))
        return results

    async def _cancel_and_wait(self, owners: dict[str, str], *, until: float | None = None) -> dict[str, tuple[str, float]]:
        """Ask for each run's cancellation, then wait until ``until`` at the latest; returns the status each run that stopped reached, and when it was seen."""
        for run_id in owners:
            await account_work.ask_run_to_stop(self._runs, run_id)
        return await self._wait_for_terminal(owners, until=until)

    async def _wait_for_terminal(self, owners: dict[str, str], *, until: float | None = None) -> dict[str, tuple[str, float]]:
        """Poll until every named run is terminal or the wait runs out.

        Returns the status each run that stopped reached, so the caller can
        tell a run it ended from one that finished on its own first, and the
        ``time.monotonic`` it was seen stopped at, so each identity's stop
        time is its own runs'.
        """
        terminal: dict[str, tuple[str, float]] = {}
        pending = list(owners)
        deadline = until if until is not None else self._deadline if self._deadline is not None else time.monotonic() + max(0.0, self._wait_seconds)
        while True:
            still_running: list[str] = []
            for run_id in pending:
                try:
                    # Scoped to the owner: this command only ever waits on a
                    # run it named from that account's own active rows.
                    row = await self._runs.get(run_id, user_id=owners[run_id])
                except Exception as exc:  # noqa: BLE001 - a read that fails is not a stopped run
                    logger.warning("Failed to read run %s while waiting for it to stop: %s", run_id, exc)
                    still_running.append(run_id)
                    continue
                status = None if row is None else row.get("status")
                # A row that is gone cannot still be executing; a row whose
                # status is terminal has stopped. Anything else is pending.
                if row is None:
                    terminal[run_id] = ("absent", time.monotonic())
                elif status in TERMINAL_RUN_STATUSES:
                    terminal[run_id] = (str(status), time.monotonic())
                else:
                    still_running.append(run_id)
            pending = still_running
            if not pending or time.monotonic() >= deadline:
                return terminal
            await asyncio.sleep(min(RUN_WAIT_POLL_SECONDS, max(0.0, deadline - time.monotonic())))

    async def _revoke_tokens(self, account: User) -> int:
        if self._tokens is None:
            return 0
        revoked = 0
        for record in await self._tokens.list_for_user(str(account.id)):
            if record.get("revoked_at") is None and await self._tokens.revoke(str(record["id"]), str(account.id)):
                revoked += 1
        return revoked

    async def _count_live_tokens(self, accounts: list[User]) -> int:
        if self._tokens is None:
            return 0
        return sum([sum(1 for record in await self._tokens.list_for_user(str(account.id)) if record.get("revoked_at") is None) for account in accounts])

    async def _active_runs(self, accounts: list[User], *, above: str | None = None, of_refused: bool = False) -> list[tuple[str, dict[str, Any]]]:
        """Each non-terminal run these accounts own, with its owner; with ``above``, only those sealed above that role.

        ``of_refused``: none once an account is on again, whose runs are its own business.
        """
        if self._runs is None:
            return []
        found: list[tuple[str, dict[str, Any]]] = []
        for account in accounts:
            for row in await self._runs.list_active_by_user(str(account.id)):
                if row.get("run_id") and (above is None or _sealed_role_above(row, above)):
                    found.append((str(account.id), row))
        if of_refused and found and not await account_work.still_off(self._users.sessions, [str(account.id) for account in accounts]):
            return []
        return found

    async def _count_schedules(self, account: User) -> int:
        if self._schedules is None:
            return 0
        tasks = await self._schedules.list_by_user(str(account.id))
        return sum(1 for task in tasks if task.get("status") in ACTIVE_SCHEDULE_STATUSES)


# ── Running it inside the deployment ────────────────────────────────────


def deployment_options(config: Any) -> dict[str, Any]:
    """What the command reads from the deployment it runs in: what reads a run's role."""
    return {"role_readers": run_role_readers(config)}


async def _run(
    command: str,
    *,
    issuer: str | None,
    subject: str | None,
    email: str | None,
    end_running_work: bool = False,
    wait_seconds: float = DEFAULT_RUN_WAIT_SECONDS,
    role: str = LIMIT_ROLES[0],
    restore_held: bool = False,
    subjects: list[str] | None = None,
    account_id: str | None = None,
    allow_no_administrator: bool = False,
) -> dict[str, Any]:
    from app.connections.service import build_service
    from deerflow.config import get_app_config
    from deerflow.persistence.channel_connections import ChannelConnectionRepository
    from deerflow.persistence.engine import close_engine, get_session_factory, init_engine_from_config
    from deerflow.persistence.personal_access_tokens import PersonalAccessTokenRepository
    from deerflow.persistence.run import RunRepository
    from deerflow.persistence.scheduled_tasks import ScheduledTaskRepository
    from deerflow.persistence.subagent_batches import SubagentBatchRepository

    config = get_app_config()
    if config.database.backend == "memory":
        raise CommandError("the memory database backend keeps no accounts between processes; this command needs config.database on sqlite or postgres")
    await init_engine_from_config(config.database)
    try:
        session_factory = get_session_factory()
        if session_factory is None:
            raise CommandError("persistence engine not available (check config.database)")
        # No process stop acknowledgement in this build. Batch cancellation
        # is durable, but previously claimed items remain explicitly
        # unconfirmed. Remote MCP tasks are a separate operator surface.
        command_runner = AccountsCommand(
            SQLiteUserRepository(session_factory),
            tokens=PersonalAccessTokenRepository(session_factory),
            schedules=ScheduledTaskRepository(session_factory),
            runs=RunRepository(session_factory),
            batches=SubagentBatchRepository(session_factory),
            channel_connections=ChannelConnectionRepository(session_factory),
            connection_service=await asyncio.to_thread(build_service, config) if command == "release-seat" else None,
            wait_seconds=wait_seconds,
            **deployment_options(config),
        )
        return await command_runner.run(
            command,
            issuer=issuer,
            subject=subject,
            email=email,
            end_running_work=end_running_work,
            role=role,
            restore_held=restore_held,
            subjects=subjects,
            account_id=account_id,
            allow_no_administrator=allow_no_administrator,
        )
    finally:
        await close_engine()


class _Refusal(Exception):
    """A command line this command will not run; the document says why."""


class _ArgumentParser(argparse.ArgumentParser):
    """Answers a malformed command line with the one document and exit 1, like every other refusal.

    argparse's own answer is usage text on stderr and exit 2, which a caller
    that reads 2 as "done, but a run is unconfirmed" would misread.
    """

    def error(self, message: str) -> None:  # type: ignore[override]
        raise _Refusal(message)


#: The options that take a value: the word after one is never the command.
_VALUED_OPTIONS = ("--issuer", "--subject", "--email", "--id", "--role", "--wait-seconds")


def _command_word(argv: list[str]) -> str | None:
    """The command a refused command line named, for its refusal document: never a flag's value."""
    words = iter(argv)
    # ``--subjects`` takes every word up to the next option.
    in_subjects = False
    for word in words:
        if word.startswith("-"):
            in_subjects = word == "--subjects"
            if word in _VALUED_OPTIONS:
                next(words, None)
        elif not in_subjects and word in _commands():
            return word
    return None


def main(argv: list[str] | None = None) -> int:
    parser = _ArgumentParser(prog="python -m app.gateway.auth.accounts", description="Turn one account off or on, end its sessions, limit its role, release its address, or list every account. Not a network route.")
    parser.add_argument("command", choices=_commands())
    parser.add_argument("--issuer", help="the identity provider's issuer URL, as configured")
    parser.add_argument("--subject", help="the person's subject at that issuer")
    parser.add_argument("--email", help="the account's current email")
    parser.add_argument("--id", dest="account_id", help="stable account UUID; use it to retry cleanup after release changed the email")
    parser.add_argument(
        "--subjects",
        nargs="+",
        action="extend",
        metavar="SUB",
        help=(
            f"{', '.join(BATCH_COMMANDS)} only: many people at one --issuer in one call, at most {MAX_BATCH_SUBJECTS}; repeatable, and "
            "--subjects=SUB passes a subject that begins with a dash. The document then carries one entry per identity and totals"
        ),
    )
    parser.add_argument(
        "--end-running-work",
        action="store_true",
        help="end-sessions and limit-role only: also cancel the runs the account has executing (disable always does)",
    )
    parser.add_argument(
        "--restore-held",
        action="store_true",
        help="enable only: turn back on exactly the schedules and channel bindings the matching disable held, each schedule at its next occurrence from now (a plain enable leaves them off and discards the record)",
    )
    parser.add_argument(
        "--allow-no-administrator",
        action="store_true",
        help=f"{', '.join(TAKES_ADMINISTRATORS)} only: do it even if nobody who can administer this installation is left (without it the answer is last_administrator and nothing changes)",
    )
    parser.add_argument("--role", default=None, help=f"limit-role only: the highest role the identity may hold, one of {', '.join(LIMIT_ROLES)} (default {LIMIT_ROLES[0]})")
    parser.add_argument(
        "--wait-seconds",
        type=float,
        default=DEFAULT_RUN_WAIT_SECONDS,
        help=(
            f"the one bound on the command's waits -- for cancelled runs to reach a terminal status, and for every Gateway process to record closing "
            f"the account's connections -- before it reports them unconfirmed (default {DEFAULT_RUN_WAIT_SECONDS:g}; a Gateway looks about once a second)"
        ),
    )
    try:
        args = parser.parse_args(argv)
    except _Refusal as exc:
        command = _command_word(argv if argv is not None else sys.argv[1:])
        print(json.dumps({"command": command, "error": str(exc)}, sort_keys=True), flush=True)
        return 1
    if args.subjects is not None:
        refusal = None
        if args.command not in BATCH_COMMANDS:
            refusal = f"--subjects belongs to {', '.join(BATCH_COMMANDS[:-1])} and {BATCH_COMMANDS[-1]}"
        elif args.subject is not None:
            refusal = "give --subjects or --subject, not both"
        elif args.email is not None or args.account_id is not None or not args.issuer:
            refusal = "--subjects addresses identities at one --issuer; give it, and not --email"
        if refusal is not None:
            print(json.dumps({"command": args.command, "error": refusal}, sort_keys=True), flush=True)
            return 1
    if args.end_running_work and args.command not in ENDS_WORK_ON_REQUEST:
        print(json.dumps({"command": args.command, "error": "--end-running-work belongs to end-sessions and limit-role; disable always ends the account's running work"}, sort_keys=True), flush=True)
        return 1
    if args.restore_held and args.command != "enable":
        print(json.dumps({"command": args.command, "error": "--restore-held belongs to enable"}, sort_keys=True), flush=True)
        return 1
    if args.allow_no_administrator and args.command not in TAKES_ADMINISTRATORS:
        print(json.dumps({"command": args.command, "error": f"--allow-no-administrator belongs to {', '.join(TAKES_ADMINISTRATORS[:-1])} and {TAKES_ADMINISTRATORS[-1]}"}, sort_keys=True), flush=True)
        return 1
    if args.role is not None and args.command != "limit-role":
        print(json.dumps({"command": args.command, "error": "--role belongs to limit-role"}, sort_keys=True), flush=True)
        return 1
    if args.wait_seconds < 0:
        print(json.dumps({"command": args.command, "error": "--wait-seconds cannot be negative"}, sort_keys=True), flush=True)
        return 1
    try:
        document = asyncio.run(
            _run(
                args.command,
                issuer=args.issuer,
                subject=args.subject,
                email=args.email,
                end_running_work=args.end_running_work,
                wait_seconds=args.wait_seconds,
                role=args.role or LIMIT_ROLES[0],
                restore_held=args.restore_held,
                subjects=args.subjects,
                account_id=args.account_id,
                allow_no_administrator=args.allow_no_administrator,
            )
        )
    except CommandError as exc:
        print(json.dumps({"command": args.command, "error": str(exc), **_note_of(exc)}, sort_keys=True), flush=True)
        return 1
    except Exception as exc:  # noqa: BLE001 - the document is the answer, whatever failed
        print(json.dumps({"command": args.command, "error": f"{type(exc).__name__}: {exc}"}, sort_keys=True), flush=True)
        return 1
    print(json.dumps(document, sort_keys=True), flush=True)
    # A run this command could not confirm stopped is a failure the exit
    # status has to carry, not a detail buried in the document -- but its own
    # status, because the refusal *was* recorded and a runbook must not read
    # this as "the command did nothing".
    return int(document.get("returncode", 0))


if __name__ == "__main__":
    sys.exit(main())
