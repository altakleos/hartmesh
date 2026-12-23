# User persistence

`user_preferences` stores independent `(user_id, key)` rows in the shared SQL
database. PATCH writes the supplied keys in one transaction. Disjoint edits
commute, and same-field writes use the last committed value.

The Gateway's browser preferences cover notification enablement, default
model, conversation mode, reasoning effort, locale, completed first reply,
theme ID, and the first synth offer choice. The offer takes a Boolean. Its
write locks a current seat on PostgreSQL and uses SQLite's writer transaction.
Seat release deletes the offer choice in the same transaction as the name.

The API requires a browser session and a matching `X-Expected-User-Id` stale-tab
check. It rejects PAT, internal, and auth-disabled callers. See
`backend/docs/API.md` for the HTTP contract.

Local credential writes use `rehash_password` / `replace_password`, never a whole-user update. Rehash compares the verified hash and token version without changing other fields. Interactive password changes compare both and return 409 on a stale request; operator resets increment the persisted version unconditionally. SQL `RETURNING` supplies the write's cookie version before commit; do not reload it after commit and adopt a concurrent reset's version. Email casing is preserved on unchanged legacy addresses.

Password/rehash predicates exclude released seats; whole-user and sign-in writes
lock a fresh row and reject `released_at`, including after a sign-in rollback.
The nullable `users.display_name` is set at SSO creation and refreshed by the
targeted sign-in write. Seat release clears it in the account transaction.
Local disablement uses a private reserved issuer plus immutable account ID in
`disabled_identities`, never email or synthetic OAuth linkage. Exclude that issuer
from provider subject-only fallback. Issuer normalization is Python `issuer_key`;
SQL trim does not implement its whitespace rules. Identity-wide enablement must
check every covered account for seat release before changing disablement or holds.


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
away. A door with a transaction of its own uses `stamp_sign_in`.
A `sign_ins_recorded` row without a stamp has never signed in, except at a
Gateway of an earlier release that ran beside this one and stamps no password
sign-in. Never delete an account on that alone: refuse when it has a chat or a file.

`installation_facts.administrator_existed` closes `/initialize` for good. Every
write that stores or takes away the administrator role calls
`note_administrator` first, before it locks any `users` row.
