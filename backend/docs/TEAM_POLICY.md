# Team record permissions

A provider can change what each role permits across one installation. These
permissions govern only team records. A team role opens no files, conversations,
tasks or other resources. There is no user, model or public policy interface.

## Format

Use the complete [initial JSON table](../packages/harness/deerflow/access/team_policy.json)
as a starting point. Its two fields are the integer `version` (currently 1)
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

Use `default_policy()` only to initialize the installation during creation or
first upgrade. Subsequent checks use the database row. Parse the stored rules
and verify the format, positive revision and digest before use. The digest
is SHA-256 of UTF-8 JSON including the format version, with keys sorted and
no optional whitespace. Reordering object keys leaves the review unchanged.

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
