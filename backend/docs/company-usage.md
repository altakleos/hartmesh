# Reviewing a company connection

`app.connections.usage.company_usage` is an internal reader. It has no
route, tool, background job or effect on disconnection. The extension API
does not expose the grant file, assignment authority or protected receipts.
Keep this read with the host that can check all three.

Pass the authenticated Gateway request, catalogue service ID, trusted
`installation` and, when installed, the existing [action store](action-store.md)
as `history`. Use the same current SQL primary as the connection service.
Never take the history, identity or work binding from a client. Leave SQL
parameter logging disabled. The session must have company administrator
authority and permission to read synths. The host checks the session,
account, role ceilings, installed service, switch, sharing and task access
again after reading history. It checks the current route policy within
the authenticated session's permissions. It compares the visible switches
before and after each database snapshot. A missing task table causes a
fresh check of grants alone. The answer grants no permission for any
later operation.

## Reading an answer

* `None` means the preview is unavailable. A missing, personal or
  by-address connection has no preview.
* `grants` lists visible shared synths with the connection switched on.
  `None` here means the switches could not be established. An empty first
  page means there are no visible switches. `choice` is the synth's current
  saved setting when displayable. A null setting says nothing about which
  tools can be called. The company limit and other dispatch checks still
  apply. Use `next_grant` as `after` with the same service on the next call.
  Every page is a new read. Restart after a change of connection or settings.
* `recorded_tasks` contains current task identifiers, grouped by synth
  and kind. Each means a protected submission reached the service, possibly
  only to ask a question. It says nothing about an effect, a current
  decision or the next run. This sample is independent of grant paging.
  An owner can still inspect an association after turning the switch off.
  Another person with access sees a connection only while it is switched
  on and available to that synth.
* Always preserve the qualifications `coverage="examples"` and
  `private_work_excluded=True`. Other work may exist. Even an empty
  sample cannot establish absence of calls. The existing company totals
  have a wider audience than the individual switches and are unchanged.

## Evidence and bounds

For direct work the trusted caller obtains `assignment_origin(store,
execution, attempt)` from `deerflow.agent_instances.call_origin` after
binding the live host attempt. Use the returned value as the controlled
authority's work, and the original requester as actor. For a
[scheduled launch](scheduled-delivery.md) use the existing
`FinalSteps.origin` work instead. For both, use the company authority
owner `company`, the credential-bound [review](action-review.md) path and
its ordinary admissions. This reader never provisions history or starts
a call.

The reader matches the existing sealed origin including the connection
row, company scope, service, destination, tool and work. It checks the
retained attempt against the protected action. A successful settlement,
an acknowledged submission or a validated service question can qualify.
The validated question round survives closure until replaced or reclaimed.
For scheduled work the piece must bind the same assignment, activation,
requester, run and thread. Its sealed schedule epoch and occurrence must
identify that action. Only the parent is listed. A sign-in or rename
preserving the row may preserve matches across different accounts. A
replacement row starts separately.

Each permission pass normally reads the extensions file twice, for
four reads in total. A failed task query can add one more read when
the preview checks grants again in a fresh transaction. Only
shared synths the viewer can open enter the ordered grant search. The
page size defaults to 50 and is at most 100. Older directories above the
installation limit are read in batches of 100. The sample considers up to
100 accessible synths in identifier order and 100 eligible bound attempts
in attempt identifier order, with both work and schedule permissions in
SQL before the limit. Two passes intersect these identities. Database
filtering costs depend on the viewer's directory and work.

There is one bounded encrypted snapshot per nonempty candidate read
(8 MiB, up to 1,024 actions and 1,024 attempts). The scheduled links
use one additional query for at most 100 identified occurrences. A link or
prior projection over 65,536 characters is omitted. At most the first 64 described tools in catalogue order
are checked per candidate. These operational limits bound comparisons
and the size of the projection. They do not change execution, settings or
retention. Older installations, missing tables or links, a changed tool
list or destination, removed work and normal history reclamation can all
leave gaps. Ordinary run events never supply missing proof.
