# Checking a proposed team note edit

This internal check has no route, tool or live memory binding. The isolated
examples use instance memory rows in disposable databases. Only test code
supplies collection records and performs the write. The existing owner check
for managing a synth's memory still applies everywhere it did before.

## What the provider controls

The [team policy](TEAM_POLICY.md) separates replacing a note's text from
deleting the entry. Changing a note can replace every word for everyone who
reads it. A reader may be outside the team. Turning off deletion alone
cannot preserve content or exempt it from storage limits.

Both operations require independent permission to read the note. The check
uses the person's role in the team responsible for the collection. It gives
no special standing to the author, a parent team's manager or the owner of
a shared synth. Main and specialist collections use the same policy.
An edit by hand can protect an item from learning without making it a rule.
Neither operation applies to a pinned rule, a file or a personal memory.

## Review and save

The host must identify the exact collection and item, their versions,
owning team, classification and current readers. Changes to this evidence
must be ordered with the account transaction. A new membership or a new
active period needs a new review, even if all the same people return.

Show the original text, operation, collection, affected audience and, for
an edit, the final text. Keep this information private to the reviewer.
Bind the full set of readers even when some names cannot be shown.
Do not log the review or include it in a conversation.

Check the signed-in account and session under lock. Check the current
policy and membership, activity period, host evidence and item again in
the transaction that saves the change. Keep the memory locked until that
transaction ends. Reject blank edits and any operation that would combine
two entries or displace another one. Keep the existing edit attribution,
previous text and deletion bookkeeping.

## An interrupted operation

If confirmation is lost, check what the person can still read. Never
resubmit the change automatically. The current text alone cannot prove
which edit succeeded. A missing note cannot establish who removed it.
Start a new review before trying again. Never return the proposed text
as part of recovery.

The internal service accepts the original review object once, for up to
15 minutes in the same process. A failed attempt consumes it too. A restart
discards pending reviews. The check covers at most 256 readers and includes
the memory revision, so a change to a different entry can also require a
fresh review. No draft is stored in the database.
