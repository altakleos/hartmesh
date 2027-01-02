# Team permissions

A provider can change what each role permits across one installation. These
permissions cover team records, responses to direct questions and planned
changes to ordinary team notes. A role alone opens no files, chats, tasks
or memories. There is no public policy interface.

## Format

Use the complete [initial JSON table](../packages/harness/deerflow/access/team_policy.json)
as a starting point. Its two fields are the integer `version` (1, 2 or 3)
and the `actions` object. Every action needs a boolean for each applicable role.
Only `promote_self` omits `manager`. The parser rejects duplicate keys, omissions,
extra fields and values such as `0` or `"false"`. No expressions are evaluated.

For example, replacing the `add` row with `{"member":true,"manager":false}` would
let ordinary members admit others and withdraw that power from managers. To
let both roles admit others, set both values to true. Review the full document
even for a single change.

| Action | Where to check the actor's current role | Effect |
| --- | --- | --- |
| `create` | Proposed parent | Create a team and manage that new team |
| `rename` | Team | Change its name |
| `add` | Team | Admit an ordinary member |
| `remove` | Team | End another person's membership |
| `promote` | Team | Appoint another member as manager |
| `promote_self` | Team | Become a manager |
| `demote` | Team | Return a manager to ordinary membership, including oneself |
| `move` | Moving team | Authorize the move at its source |
| `receive` | Destination | Accept the moving team |
| `answer` | Addressed team | Reply in the team's name (versions 2 and 3) |
| `accept_work` | Addressed team | Commit the team to work with a fixed acknowledgement (versions 2 and 3) |
| `change_note` | Team that owns the collection | Replace an ordinary note's text (version 3) |
| `remove_note` | Team that owns the collection | Delete one ordinary note (version 3) |

The [version 1 table](../packages/harness/deerflow/access/team_policy_v1.json)
ends at `receive`. The [version 2 table](../packages/harness/deerflow/access/team_policy_v2.json)
adds `answer` and `accept_work`. Fresh databases allow both roles to do both.
Review each of the four response grants
independently. Even with all four off, a new member with read access
can see past questions and tasks. Consider which powers a new member gains
and how promotion and demotion can change who speaks for the team.

Only version 3 includes note permissions. Fresh installations enable both
for managers alone. Neither action implies the other and managers inherit
no member grants. The [note check](team-notes.md) uses the same policy for
the main bot and each specialist. It also requires read access and an active
team. It confers no control over a bot, learning or pinned rules. No live
memory uses these permissions.

The supported operations, role vocabulary and safety checks belong to the
server. A new operation needs an implementation before the format can admit
it. The actor needs a usable account and a role in each required place. The
company can act as parent or destination using current account roles. Neither
creation nor a move changes those roles. A move requires one account to meet
both checks and cannot introduce a cycle. A parent role supplies no role below it.

## Reading the review

`deerflow.access.team_policy.preview` compares validated policies without
looking up any people. Read `gained` and `lost` as pairs of action and role.
Read the common `warnings` and compare `before` and `after`, including their
own warnings. These describe possibilities, independent of current staffing.
They do not prevent adoption.

- `manager_only` lists powers gained on promotion and lost on demotion.
  `member_only` gives the reverse. A creator takes manager powers in a
  separate team and retains the original role in the parent.
- `change_note` and `remove_note` list the roles with each direct permission.
  Admission can extend these powers to a new member. An editor can replace
  all the words that any reader sees, even outside the team. Disabling deletion
  cannot ensure retention, and storage limits can also cause loss. In the
  planned pinning system a manager can still pin a note and then change or
  remove the resulting rule.
- `self_promotion` is a direct route. `mutual_promotion` needs an ordinary
  member to appoint a colleague and that new manager to appoint the first
  member. These accounts must have distinct recognized identities. Equal
  provider subjects with equal normalized issuers or a missing issuer cannot
  qualify as separate identities. Different sign-ins can still belong to the
  same person.
- `moves` lists possible pairs of source and destination roles **for one
  account**. In contrast, `readmission_after_removal` lists the roles that
  can remove a manager and subsequently admit that person as an ordinary
  member. Different people can perform those steps. `readmission_after_departure`
  lists who can admit someone who left voluntarily, even with removal disabled.
- If only one manager can still act, their role and membership are protected.
  If that manager
  leaves voluntarily, they must appoint an eligible, distinct successor
  in the same operation when one exists. This obligation survives disabling
  promotions. With no eligible successor the manager can still leave.

## Installation and recovery

The [operator workflow](../../deploy/compose/README.md#team-permissions)
uses `python -m app.team_policy` from the backend directory. The offline
pack report and this command share `deerflow.access.team_pack.read_proposal`.
Only the command with `--apply` can submit the installed file for activation.
Treat both the terminal and the configuration as trusted deployment inputs.
The command opens an existing database and keeps the same connection with
no transaction open during confirmation. PostgreSQL queries use the schema
of the visible policy table, which can differ from the first schema in
the search path. SQLite uses the existing file and normal WAL visibility.

Metadata creation seeds version 3 at revision 1. Upgrades from before teams use
the frozen version 1 seed at revision 0107. Later migrations leave the active
rules and revision alone. Subsequent checks use the database row. Parse the stored rules
and verify the format, positive revision and digest before use. The digest
is SHA-256 of UTF-8 JSON including the format version, with keys sorted and
no optional whitespace. Reordering object keys leaves the review unchanged.

Replace all older workers before applying version 3. Older readers reject
it. Upgraded installations keep their existing grants until an operator
reviews and applies a complete proposal. Reversing to version 2 or 1
withdraws all note permissions without undoing completed changes.

Take the installation lock used for membership updates before validating
the policy again. Compare the complete preview, including the prior revision,
both policies and their digests. Reject stale reviews. Store an adopted policy
atomically at the next revision. A retry must leave an already applied change
alone. Reverting rules takes a new review and a new revision. Past decisions
about people and roles stand.

A restart or change of pack files cannot activate or restore rules. Missing,
unsupported or inconsistent stored policy data must prevent operations that
depend on it and surface a fault. Keep account protection and unrelated access
checks independent. Preserve the active table and revision when rolling back
software. Block a downgrade that would discard adopted rules or bypass them.
After restoring data or a crash that could have lost an acknowledged change,
isolate the database from writers. Check the revision and digest along with
the rules against an independent record of the intended grants. Reapply any
missing revocations and inspect again before resuming team changes.

## Storage and account changes

The internal Gateway service reads a roster in a single database snapshot.
Account changes, directory updates and policy activation take the same
installation lock. The company view derives its members from occupied seats
and uses the role shown in People. A disabled account keeps its place but
cannot act. A pending password or setup can also prevent a person from
acting while the account remains on.

Team membership never enters access decisions for files or conversations.
A move changes only the parent link. A promotion leaves the current stay
intact. Leaving ends it and rejoining starts another, ordered by sequence
even when both timestamps coincide. A download lists the account's stays
only if present. Seat release immediately hides them, and account cleanup
removes the rows. No public operation creates teams.

Installations upgrading to revision 0107 start with no teams. The initial
rules load when the policy table is created. Downgrade is refused once
teams exist or the provider has adopted a revision, including an explicit
return to the starting rules.

## Internal team questions

`app.gateway.team_questions.TeamQuestions` has no runtime registration.
It uses Gateway account admission, roster rows and account removal in one
database. An extension cannot currently participate in those transactions.
No change to team policy, resource permissions, search or delivery is needed.

The controlled host supplies a signed-in human's `User` from authentication,
never from the draft. It must show the returned name and full stable team ID
together, the exact text, eligible reader count and audience notice. It calls
`submit` only for a deliberate send of that review. Keep private arguments
and returned values out of logs and model input. There is no delivery receipt.
An open question records only that its reply window has time left.

Review binds the account, session version, team, activity period and current
roster including eligibility. Only a digest is saved for a pending review.
The host can abandon it without sending. A mismatch, expired review or
oversized audience at submission permanently invalidates the pending review.
Every operation checks the installation's current sign-in settings and
refuses access if those settings cannot be read. The actor's account stays
locked through commit to order operations with direct session revocation.
The sign-in rules and provider setting `action_review_wait_seconds` come
from one installation snapshot at submission. The duration uses the same
validation and 72-hour fallback on absence
as other reviews. Existing deadlines do not follow later configuration changes.
All recorded times are UTC. The submission instant is sampled under the lock
immediately before writing. It takes effect only if the transaction commits.

Keep the original creation key for recovery. A successful `recover` returns
the current question or `None` if this account has no committed submission for
the key at that instant. An unavailable result leaves the outcome unknown.
Check again before taking any action. A retry uses the original key and review.
Another question needs a new review and a fresh key. A read checks the asker
or current membership anew. Only the asker can close. Seat release blocks
access immediately and account removal drops both pending and spent claims.
The sent text and times remain team records without an account link.

The test fixture alone writes activity periods, taking the account lock first,
as do all question operations. Each team needs one current period. A finish
sets its end once. A restart marks that period historical and creates a new
one in the same transaction. An attempt always references its original period.
The stored close, period end and deadline determine the result without a sweep.
The first operation to observe expiry records the deadline in `closed_at`,
so a clock adjustment cannot reopen the question. A manual close always
has an earlier timestamp.
Expiry wins a tie with the deadline. For simultaneous earlier events the first
committed close or finish wins. Never backdate a transition or reuse a period.

The following limits bound transaction work and storage per operation.

- UTF-8 byte limits are 16,384 for text, 1,024 for a name and 128 for a key.
  Reviews check at most 256 current stays and 256 matching refusal rows, plus
  one overflow row each. Larger audiences cannot be safely reviewed here.
- An account can hold 64 live reviews for up to 15 minutes each. Run the
  internal `cleanup()` from controlled maintenance until it returns zero.
  It removes up to 64 expired pending reviews at a time. A sent question uses
  one durable message and one private receipt regardless of audience size.
  Reading a question never enumerates prior periods or messages.

Migration `0113_team_questions` adds empty tables. No activity or message
is inferred from previous records. Keep controlled use disabled until all
workers, including account cleanup, understand the schema. Drain older workers
before recording any activity. Downgrade works only with empty tables.
After use, stop writers and fix forward to preserve history.

## Internal responses and work

Only a controlled host may use `app.gateway.team_responses.TeamResponses`.
It shares the question service's authentication, activity periods, lock and
transaction. Hold the same installation lock to change task eligibility.
The fixture records one decision per account and team, with the account
creation time, membership stay, separate read and creation flags and a fresh
version for every change. No caller can supply those rights. Starting work
requires current evidence for each eligible member and an accepting member
allowed to create and read. Other combinations remain unsupported.

Show the complete `preview` privately, including the original question, team,
action, text, audiences and effect. For work, show the future instant with
its offset and time zone. Call `respond` only on deliberate confirmation,
with the exact review and a fresh key. Keep these values out of logs.
Submission checks both audiences, the actor, current role, policy revision,
activity period, timing and terms under the lock. The first successful
decision closes the question once. Acceptance creates the linked task
in the same transaction. Only the fixed acceptance, person, team and time
reach the asker. A separate `another` review after acceptance can create
another task even after the original deadline. It sends no response.

Save the key for `outcome`. On uncertainty, check again with the same key.
An unavailable result leaves the outcome unknown. A successful lookup
returning `None` means no receipt at that instant. Retrying a committed
submission with the same review and key returns its visible result, even
when a competing decision won. A removed task stays absent. Only current
members with read evidence for their current stay can see tasks, including
earlier work. Reading a question or setting up work confers no task rights.
Reverting policy leaves existing responses, tasks and read checks intact.
These tasks have no dispatch, manual start, notification or discovery path.

Response reviews have the same text, audience and lifetime limits as
question reviews, plus 64 bytes for the instant and 128 for the zone.
Cancel unused drafts with `cancel_response`. Run `cleanup_responses()` until
it returns zero to remove expired pending reviews in batches of 64. Lists
also return at most 64 visible tasks. Account deletion removes private
review digests, receipts and work rights. Team records retain the responder
and each setter's original account ID, plus the setter's stay number.
These values preserve attribution after departure without giving control.

Drain older workers before enabling version 2 or recording responses.
Older code cannot interpret those permissions or distinguish responses
from closure. Migration `0114_team_responses` creates empty tables and no
work rights. Downgrade requires all four tables empty. It preserves a valid
active version 1 policy. An explicit downgrade of an unused installation
can also restore the original version 1 defaults in that transaction. This
requires the exact version 2 or 3 seed at revision 1 and no teams, stays,
periods, questions or claims. For adopted policies in either format, approve
a version 1 replacement before crossing this migration. If the target cannot
preserve the stored data, rollback requires a matching pre-upgrade snapshot.
After recording work or responses, preserve the records and fix forward.
