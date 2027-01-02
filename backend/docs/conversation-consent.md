# Controlled conversation additions

This harness path has no Gateway, tool, extension, channel or worker caller.
The public participant operation continues to add one account. Its locked
conversation checks, recipient checks and row initialization are shared with
the experiment. A plugin cannot atomically change application participation
and record a decision through the current contribution points.

## Caller and evidence

Only isolated tests install the two tables and construct `Additions`. Supply
authenticated human principals and a local, transaction-aware directory.
Call `issue` to reserve a server-generated operation ID for the requester and
conversation incarnation. An unused ID can expire without changing a review.
Pass that ID to `review` as `operation` with one exact selection of accounts.
Editing uses a fresh operation and passes the prior requester's handle as
`replace`. Keep both values to retry after a lost response. A retry returns
the current permitted view. Reusing the operation for a different selection
or replacement fails. Editing retires the earlier review while preserving
any expiry and its missing answers. Filtering a returned view has
no effect on the selection. Use `submit` on the final handle. Each writer has
a separate random handle for that version via `inbox`. An answer is bound to
the account, handle and action. Withdrawal is a separate transition after
agreement. Lost responses can be checked with `status` or by repeating the
same command. An unknown result conveys no authority to retry under a new
identity. Completion reports an earlier addition. Always use the ordinary
conversation rule for current access.

The synthetic source supplies these missing facts under exclusion.

* The authenticated requester's effective permissions. The same three
  checks as the existing participant route apply throughout the wait.
  Require `agents:read`, `agents:write` and `threads:write`. Withdrawal and
  restoration must each advance the source version.
* The exact scope, binding and incarnation. Only a direct conversation with
  a specialist qualifies. The host certifies coverage of the full visible
  sequence, including edits, earlier replies and files. Every item has an
  immutable key and revision. Human file contributions count independently.
  Original writer account creation timestamps prevent a replacement account
  with a recycled ID from inheriting a vote, even on a fresh review.
* Each former writer's authorized prefix of that sequence. It must cover
  their contributions. The consequence applies to the whole conversation.
  No title or later item is sent to a former writer. Only authorized directory
  identifiers may be used. A directory entry permits the display name with
  that identifier. The explicit fallback is email or hidden.
* The inputs that can survive into a later answer and any work still able
  to publish. Only the reviewed display may remain. Unfinished work or any
  additional context prevents sharing. No actual model context is rebuilt.
* A monotonic version covering all of the above and all eligibility and
  audience changes, even if immediately reversed. Never reuse a version on
  deletion, recreation or recovery. Each mutation must take the same thread
  lock or hold equivalent exclusion through commit. The fixture serializes
  source revisions by locking the evidence row. It stores synthetic contents
  outside the decision tables. Ordinary journals cannot provide these proofs.

The harness checks live SQL memberships, grant timestamps, account versions,
persisted identity disablement and event high water alongside this proof.
It uses the normal locked conversation permission and synth identity checks.
Admission reserves
the SQLite writer or locks the PostgreSQL thread, accounts in ID order and
the synth. The source must perform only bounded local reads, without taking
account or synth locks itself. Synthetic evidence updates never wait for
those resources. Never perform remote work in the transaction. Each
participant gets the usual new participation ID, current SQL read position
and cleared list preferences. A late deadline during insertion rolls back
the batch. Writing here describes synth status. The normal execution and
storage rules still apply.

## Storage and deployment

The installation's `action_review_wait_seconds` sets the absolute expiry at
submission. Absent values use 72 hours. Invalid values prevent new waits.
No startup migration, configuration switch or backfill is provided. Create
`conversation_consent.schema` explicitly **only in a disposable, isolated
database** after creating the application tables, with foreign keys enabled.
Keep SQL parameters, evidence, views and handles out of logs, model inputs
and shared projections. The private records contain references, a fingerprint,
votes, timing and outcome. They store no message, file or directory contents.

Resource ceilings limit one selection to 32 accounts, a review to 128 distinct
accounts, 512 contributions and 1 MiB of serialized facts, and each chat to
64 operations including unused IDs. Reject overflow. The fixture checks
the payload size in SQL before decoding. IDs and drafts expire seven days
after issuance. Keep receipts for up to seven days after a decision,
replacement, detected invalidation or deadline. Closing a review preserves
any earlier cleanup cutoff. Run `cleanup` in batches of 64. Purged handles
never create anything. Thread deletion cascades. The controlled lifecycle
must call `forget_account` inside each release or deletion transaction.
Hard deletion also removes the person's rows by foreign key. Missing people
invalidate the entire record.

Before rollback stop all controlled callers and drop the separate metadata.
Old workers know nothing of these decisions and must never share a live
database with the experiment. Discard all pending evidence on restoration
or source incompatibility. Enabling this requires independently verified
history, directory and context sources, integration with every deletion and
publication path, and a new review of existing sharing behavior.
