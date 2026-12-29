# User persistence

`user_preferences` stores independent `(user_id, key)` rows in the shared SQL
database. PATCH writes the supplied keys in one transaction. Disjoint edits
commute, and same-field writes use the last committed value.

The Gateway's browser preferences cover notification enablement, default
model, conversation mode, reasoning effort, locale, completed first reply,
theme ID, and the first synth offer choice. The offer takes a Boolean. Its
write locks a current seat on PostgreSQL and uses SQLite's writer transaction.
Seat release deletes the offer choice in the same transaction as the name,
and every `first_page_rows` row (`../first_page/`), whose writes hold the account first.

The API requires a browser session and a matching `X-Expected-User-Id` stale-tab
check. It rejects PAT, internal, and auth-disabled callers. See
`backend/docs/API.md` for the HTTP contract.

Local credential writes use `rehash_password` / `replace_password`, never a whole-user update. Rehash compares the verified hash and token version without changing other fields. Interactive password changes compare both and return 409 on a stale request; operator resets increment the persisted version unconditionally. SQL `RETURNING` supplies the write's cookie version before commit; do not reload it after commit and adopt a concurrent reset's version. Email casing is preserved on unchanged legacy addresses.

Password/rehash predicates exclude released seats; whole-user and sign-in writes
lock a fresh row and reject `released_at`, including after a sign-in rollback.
The nullable `users.display_name` is set at SSO creation and refreshed by the
targeted sign-in write. Seat release clears it in the account transaction.
Every name goes through `directory.py::clean_display_name` first.
Local disablement uses a private reserved issuer plus immutable account ID in
`disabled_identities`, never email or synthetic OAuth linkage. Exclude that issuer
from provider subject-only fallback. Issuer normalization is Python `issuer_key`;
SQL trim does not implement its whitespace rules. Identity-wide enablement must
check every covered account for seat release before changing disablement or holds.
`get_user_by_id` reads the account and these rows in one query and matches them with
`turned_off`; a read that locks the account asks `disabled_at` after the lock instead,
or it would miss a disablement it waited for.


`im_notifications.py` stores shared proactive-IM choices in the separate
`im_notification_preferences` owner/provider table (0041), without a users FK:
IM binding owners include the synthetic local `default` identity. Opt-out and
terminal cancellation of pending/sending outbox rows share one transaction;
reenabling never reopens them. PostgreSQL enqueue/patch lock preference rows in
provider order; SQLite uses the enclosing writer transaction. Browser preference
storage is unchanged. The app owns route auth, CSRF and stale-viewer checks.

Account creation and sign-in write `display_name_search` alongside
`display_name`. Seat release clears both. Keep the normalization in the
backfill migration frozen. The normalized value is private account data
and appears only in the account archive.

`account_acts` keeps what was done to an account. Write it only through
`app/gateway/auth/account_acts.py::record`, in the session that makes the change:
ids and counts, never a name, an address or a credential. A repeated command that
changes nothing is no act; registration and the first set-up are none either.

Every door that gives a session stamps `last_sign_in_at` first and waits about
a second for a lock, not the usual 30 (`_impatient_session`). When it can't be
written, an account is let in as it is stored and the log says so, except one
with `sign_ins_recorded` and no time: letting it in would make "never signed
in" false. Nor is one let in as an administrator whose company just took that
away, unless they are the last one. A door with a transaction of its own uses `stamp_sign_in`.
A `sign_ins_recorded` row without a stamp has never signed in, except at a
Gateway of an earlier release that ran beside this one and stamps no password
sign-in. Never delete an account on that alone: refuse when it has a chat or a file.

`SQLiteUserRepository.serialize_accounts` is the installation's lock. Whoever
writes a role, a refusal, a limit, a seat or a new account takes it first in the
transaction, on both databases; password rehashing, local sign-in stamps and
ending sessions do not. Order: Space allocation, installation, first
administrator, Space roles, identity, `disabled_identities` and `role_limits`,
connect codes, person keys, Spaces by id, conversations (`threads_meta`),
`users` by id, synths by id, a person's own connections and their grants,
`scheduled_tasks` by id, then their `scheduled_task_details`, times and
`scheduled_task_pieces`, `channel_connections` by id, hold records, access
tokens, `password_links`, `administrator_sources`. Whoever holds rows of a person's cleared
memories (`memory_clearings_pending` by token, then the main chat's row of
`memory_clearings`, then its others) takes nothing after them but `agent_instance_memory`
and `memory_items`, in that order; only the removal of an account does. A synth has tasks of its own, so whoever changes its
owner or deletes it locks all their rows in one pass after it, before anything
beside them (`timed_tasks._lock_tasks`; forced in `test_synth_task_locks_forced.py`).
Schedules come before the connections because a schedule's notice holds its schedule and
then takes a bot's link, and whoever holds a link takes its connection. For the
same reason connecting a bot takes the owner's `users` row before the link, and
the refusal never waits for a link or for a bot's connect code. This is the one order for everybody, also where no account changes; a
path may leave steps out, never go back. Whoever looks at a second Space after a
synth, as an import does at its source, names it in `read_later`, so it is locked
with the Home. The row of an ordinary chat a file is
imported from may come last: who holds one waits for no synth. Never take the
installation's lock while holding one of the later ones. Whoever changes an account
takes no row of large jobs, runs or Telegram links with it. Whoever stores work takes the
account first, shared, and only after a conversation: before the run clock,
occurrences, runs and jobs. Whoever removes a conversation's history
(`DbRunEventStore.delete_by_thread`) takes the conversation before the clock too. The other way round everything stands still: the
recovery of schedules holds a schedule in one transaction and waits for the clock
in another, and PostgreSQL sees no circle there. Delete files outside the lock.
`tests/test_account_lock.py` records the order, `tests/test_account_lock_forced.py`
forces who meets whom, `tests/test_account_before_work_forced.py` for stored work.

`app/gateway/auth/account_rules.py` decides under that lock. An able
administrator has the role after the limit, is on, not released, past set-up, has
a password unless the account is a company one (`able`) and has a way to sign in that is configured here. While none is, those who only have
to finish their set-up count instead. Turning off, limiting and releasing
refuse to take the last one; a sign-in whose claim would, stores the rest and
leaves the role. A route that acts for an administrator passes
`require_acting_administrator` as `admit`, so the caller is asked again there.

What has to come back is recorded in the transaction that turns the account off
(`app/gateway/auth/account_holds.py`): schedules and chat apps in
`identity_holds`, the person's connections switched on for synths in
`held_connection_grants`. Never hold something in a step of its own: a command that
dies in between would lose it. `hold_again` holds what a request let in before the
refusal made, and does nothing once the person is on. Turning on returns the
connections in its own transaction; each schedule and chat app returns under
`while_on`, with its record removed there. Whoever takes a person out of a synth or
deletes one removes the held grant too, after the live one.
`account_returned_work` keeps the ids of what really came back, by the act that turned
the account on. `app/gateway/auth/returned_work.py` tells the person what of it works at
that moment, until they say that they read it; the next refusal takes the row away.
Whether a held schedule runs is the person's to say: a write that changes its
status while the account is on calls `_decided_by_the_person`, any other edit does
not, and a restore whose record is gone is rolled back. A chat app needs none:
only a refusal leaves it `held`.

Nothing begins for an account that is off, also not for a request that was let in
before. Whoever stores something that runs calls `hold_account` (`access.py`) as the
first thing in that transaction and raises `AccountIsOff` when it would store; a path
that holds the conversation or the SQLite write lock already calls `account_stays_on`.
If the owner is not known yet, read it unlocked, as an occurrence does. A task that
already runs on another server is stored with its cancel request instead. A new kind of work needs this and a case in both
`tests/test_account_off_starts_nothing.py` and `tests/test_account_before_work_forced.py`.

What still has to end or come back is one `account_work` row, written last in the
transaction that turns the account off, on, or deletes it. `app/gateway/auth/account_work.py`
does the work, in the commands and in every Gateway's loop, and is the only writer.
A step lists first, then asks `still_mine`, then ends by id: never end by owner,
or turning on in between loses what the person just started. No step takes an
account's row together with a run, a job or a bot's link. A new kind of work gets a step
there, its counts in `detail`, and `until` only where its end is certain, and a
line in `_everything_left`: the row goes only when that one statement finds nothing.
A provider that can't tell whether a sandbox has ended leaves the row unconfirmed. What
only one process holds (streams, exports, tool sessions, browsers) ends in
`app/gateway/account_ends.py`, by asking whose account is off, each in a task of
its own: one that hangs may hold up neither the loop nor another account. A
browser or a tool session that never closes is only asked again and logged; the final
statement can't see it, so the row may go while one is still open in its process.
The same look ends a stream whose session is older than `users.token_version`. A write
that raises it but gives the browser a new cookie goes inside `open_streams.session_replaced`,
or that browser loses its open answer. Only an answer is moved there, never the live
browser view, which has no end of its own (`tests/test_ended_session_ends_stream.py`).
A look reads all these accounts in one statement per 500, judged by `turned_off`: don't ask per person.
`account_acts.changed` is false for a request that changed nothing; `last` skips it.

Only `app/gateway/account_data/delete.py` deletes an account; it cannot be undone.
Its transaction frees the seat and leaves an `account_work` row of the kind
`deleting`, which nothing may replace. `removal.py` works on that until a whole look
finds nothing: a step answers with what it found, never "done" from a missing row.
In doubt something stays and `accounts list` says why. A new table or folder is
decided in `register.py`; `tests/test_account_goes_completely.py` looks for it, and
its `OPEN` cases say of nobody whose they are and keep the work open.

Whoever had a company account that was deleted is refused at the sign-in until
`app/gateway/account_data/let_in.py` makes them another. The deleted row then has
`given_up_subject` and a refusal for it; whoever lists the deleted leaves it out.
Where a row without an issuer could be one of several people, nothing is done. The
new account is checked at its first sign-in like a new person, and stays as it was
when that is refused, also when somebody else takes the address at that moment.

The page "People" calls the same functions with `asked` (`account_acts.Asked`): the
press is kept under its id, also when it changed nothing, and is answered again
instead of done again. Its list (`app/gateway/auth/people_list.py`) is one read
transaction with a fixed number of queries; a rule over many accounts reads
`account_rules.Refusals` once, never one account at a time. It offers an act exactly
where the act would succeed: a new reason to refuse one goes into both places.

`password_links` holds the links with which people choose a password; only
`app/gateway/auth/password_links.py` writes it. An open link means its account has
no password hash and no pending set-up. Only the key's hash is stored, and emptied
when the link is used or ended. One conditional write on `users`, under the lock,
decides whether a key still opens; put anything new that ends a link in
`_can_be_used`, which also decides whether an ended session is told `new_link`.
`notice_due` is news for the person: a password sign-in sets it for used links nobody
was told of, but not the first one; using a link sets it on every other recent one.
Never log a key, and never hash a password while the lock is held. Turning an
account off and any password set without the link end it for good. `reset_admin` adds
a row `reset` without a key; `/setup` uses it up, and turning the account off leaves
it, as it leaves the one-time password. The page "People" and `accounts new-link`
make the links. For an administrator's account the page asks for the caller's own
password: whether, and that it is still the same, is decided under the lock.

A new access token outlives its session, so creating one holds the `users` row
(`hold_account`) and resolves the session again before it stores anything.

`account_rules.settle_role` is the only writer of `users.system_role` and of
`administrator_sources`, which says where an administrator's role comes from:
`provider`, `here` or `start`. Any source makes an administrator; a limit ends them
all, and lifting it gives none back. An earlier Gateway writes the role alone: the
next write brings the sources into line with it.
`tests/test_administrator_sources.py` finds a second writer.
`app/gateway/auth/administrators.py` gives and ends the role; the page offers
what its two `why_not_` rules allow, and the act asks them again. Sessions go on:
requests look up the stored role. `people_page.ADMINISTRATORS_READY` opens all of this.
`record_sign_in` also reads `admin_emails` each time, under its locks and for
the address the account then holds; an empty list says nothing. `account_rules.sources_now`
then answers `start` in place of `provider`, for the page and its acts, and
stores nothing. A claim (`access_roles`)
leaves the other sources without effect. Never pass the stored role as what a sign-in says.
`accounts make-administrator` writes `here` with the operator as its maker, also before a
first sign-in, and ends an unused link; `accounts list` has them as `administrator_sources`.

`installation_facts.administrator_existed` closes `/initialize` for good. Every
write that stores or takes away the administrator role calls
`note_administrator` first, before it locks any `users` row.

`app/gateway/account_data/chats.py::delete_chat` removes one conversation completely
for the deletion of an account; "Delete chat" does not use it. Something new that a
conversation leaves outside the tables needs a step there, and a case in
`tests/test_chat_goes_completely.py` where that step fails once. It runs with nobody
signed in, so pass `user_id=None` where a store would ask who asks.
