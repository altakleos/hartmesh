# Human-input requests and Attention

**Attention** gives people a durable inbox for questions attached
to a synth's assignments. Each row opens its assignment.
The question, reason and expected response are shared with everyone with access.
HartMesh handles attribution, current access and history. Domain rules
and specialist validation remain in skills and optional trusted plugins.

The owner creates and manages requests. During explicit Work
execution, the agent can ask for input and assess the exact set of factual
replies, or revise an inadequate factual question. Human decisions and outcome
acceptance remain authenticated human actions.
Saving a response never starts or resumes a run. An inbox entry proves availability
in the application, not that a person noticed it. No external notification,
email, reminder or background activation is implied.

## Discovery and permissions

**Waiting for you** shows the owner's open questions, decisions and results.
**Answered** shows replies waiting for the synth. Both lists load all pages.
**All** includes shared and closed requests, with 50 more rows per press of
**Show older**. A question link opens its assignment and records the read version.
A link to an assignment resolves through its questions. An assignment without a
question is available from the synth's Assignments tab. Counts reflect current access and action eligibility
before pagination. The navigation refreshes every 30 seconds while mounted;
account changes retire queries and in-flight actions. Failed access revalidation
hides protected cached details and counts.

Every question goes to the synth's owner, whoever that is when it is read, and
nobody passes it on. It names no recipient: `human_input_requests.recipient_id` is
written by nothing, and empty means the owner. The questions of a synth without an
owner wait, and the next owner sees them unchanged. Attention remains available
whenever synths are enabled, including while their execution is unavailable.

Access permits shared reads. The owner alone replies, withdraws, decides and
reviews; anyone else with access gets `not-owner` (403), and while nobody owns the
synth, `ownerless` (409). Provider `agents:read` and `agents:write` are additional
ceilings. A question carries `can_answer` and `can_decide`, true for the owner who
may write while it is not closed and still stands for its assignment, and
`can_recover_response` and `can_recover_management`, true for the owner who may
write whether or not it still stands. Authorized
history and deliberate management remain available. PATs and caller-selected
human/nonhuman identities are not accepted.

## Responses, decisions and files

An information response becomes **Awaiting check**, preserving the blocker until
qualified assessment or an explicit scope change by the owner. A later “cannot provide”
reply does not erase already supplied information. Decision/review requests stay
Pending after context, file references or free text such as “approved”. Only the
exact authorized Work decision or outcome acceptance closes them as resolved.
Reading is independent and never resolves a request.

There is one live request per Work, matching its single current blocker or
submitted outcome. Scope changes supersede the request; cancellation withdraws it.
An information/decision request may be explicitly withdrawn with a reason, which
clears that blocker without claiming the information was assessed. A submitted
review requires the existing Work Changes requested/Cancel/Accept controls.
History retains prior responses and the actions of earlier releases.

The owner can upload one file at a time from the answer form. Each upload
uses the library’s existing 64 MiB limit and name collision handling. Save
waits for confirmed uploads. The response names each returned library path
once, including any suffix added by the server. Retrying a response reuses
the saved references. Leaving the page keeps draft text only. A file already
saved stays in the library and can be selected again.

References follow the rule for [assignment sources](AGENT_WORK.md#sources-limits-and-api).
References do not upload, copy, verify contents or mount a resource for the agent. Its workspace mounts its own files at `/mnt/spaces/home` read-write and
the company's Shared folder at `/mnt/user-data/shared` read-only, and none of the
requester's My Files or Projects. Give a file through the agent’s Files tab or
the message box of its conversation at any time, whether its workspace is running
or closed. The Gateway writes it directly through the file routes; there is no
exclusive write window. Upload and response are separate: preserve an uploaded file if
response persistence is uncertain, and retry the exact response operation.
Binding decisions recheck READ on their original and response-attached sources.
Outcome acceptance remains explicitly statement-only, with current file contents
unchecked.

## API and limits

| Method/path | Operation |
| --- | --- |
| `POST /api/agent-instances/{instance}/work/{work}/requests` | Create a request against expected Work/assignment revisions |
| `GET /api/human-input` | `view=pending\|answered\|all`, optional Work/instance filter, counts and page |
| `GET /api/human-input/{id}` | Current authorized request and available controls |
| `GET /api/human-input/{id}/responses` | Attributed responses, oldest first |
| `GET /api/human-input/{id}/history` | Request operations, newest first |
| `POST /api/human-input/{id}/responses` | Text/choice/reference with exact request/assignment revision |
| `POST /api/human-input/{id}/commands` | Withdraw with current row/request revision |
| `POST /api/human-input/{id}/read` | Mark a seen row revision read, without changing content revisions |

Request purpose is `information`, `decision` or `review`. Review creation requires
a canonical outcome in the `submitted` state. State is
`pending`, `answered` (information only), or `closed` with a reason of `resolved`,
`superseded` or `withdrawn`.

Question, reason, expected response, response text and each choice are limited
to 4096 characters; there are at most 16 choices and 16 references per command,
200 responses per request, and 100 records per history/list page. Relative file
paths are at most 1024 characters. Pagination offsets are bounded to 100000.
Revisions are positive 31-bit integers and operation IDs are 32-character UUID hex.

Responses append against request/source revisions, not the row revision, so two
independent same-question responses both survive. Every write has an exact actor-bound
receipt; retry the same operation ID and body after uncertain persistence.
Canonical Work `decide`/`accept` commands with a live request require
`request_basis: {id, revision, request_revision, response_ids}` naming every
currently assessed response. Legacy `input` must use the linked request instead.
Work edits/cancellation and request closure commit in the same SQL transaction.
No filesystem operation or run launch occurs in that transaction.

## Optional plugin facade

Trusted `PluginContribution(api_version=5, human_input_api_version=1)` backend
actions receive `ActionContext.human_input`, a dependency-free
`deerflow_extension_api.human_input.HumanInputActions` interface. It is bound to
the authenticated human and the current action lifetime. Older plugins retain
their existing context; unsupported hosts reject v5. Model tools receive no
human-input handle, and passive artifact presentations remain non-executable.

`await context.human_input.call(operation, payload)` accepts `list`, `get`,
`responses`, `history`, `create`, `respond`, `command` or `work_command`. Payload
contains the API path/query arguments and, for writes, the canonical JSON command
under `body`. Actor identities, authority objects and unknown arguments are
rejected. Each call rechecks the installed/enabled plugin, action authorization,
human identity, provider ceilings and source grants. Retained handles stop working
when the action exits. Missing capability raises `NotImplementedError`; it never
means an empty successful result. Browser pages call their existing authenticated
backend actions and need no second module loader or lifecycle.

Generic controls remain usable without a plugin. Missing specialist validation
stays unavailable; it never counts as acceptance.

## Schema change

Additive migration `0039_human_input` follows `0038_agent_work`. It adds
`human_input_requests`, `human_input_responses`, `human_input_events` and
`human_input_reads`. No user/chat cascade can erase used requests; downgrade
refuses used data. Existing Work tables, adopted definition hashes, consumer
file formats and runtime configuration versions are unchanged.

Migration `0040_work_execution` adds explicit human/nonhuman attribution to request
creation and history events. Existing records default to human attribution.
Replies remain human-attributed. **Open the assignment** selects the exact source assignment.
**Resume** is a separate authorized action after a reply is saved.
